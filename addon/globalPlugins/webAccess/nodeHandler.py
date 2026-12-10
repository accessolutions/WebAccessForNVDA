# globalPlugins/webAccess/nodeHandler.py

# This file is part of Web Access for NVDA.
# Copyright (C) 2015-2024 Accessolutions (https://accessolutions.fr)
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.
#
# See the file COPYING.txt at the root of this distribution for more details.


__authors__ = (
	"Frédéric Brugnot <f.brugnot@accessolutions.fr>",
	"Julien Cochuyt <j.cochuyt@accessolutions.fr>",
	"Yannick Plassiard <yan@mistigri.org>",
	"André-Abush Clause <a.clause@accessolutions.fr>",
)


import re
import threading
import time
import weakref
from ast import literal_eval
from functools import lru_cache
from typing import Any
from xml.parsers import expat

import baseObject
import controlTypes
import mouseHandler
import NVDAObjects.IAccessible
from logHandler import log

try:
	# NVDA >= 2026.1 (package layout)
	from NVDAHelper.localLib import VBuf_getTextInRange
except ImportError:
	# NVDA <= 2025.x (legacy module layout)
	import NVDAHelper

	VBuf_getTextInRange = NVDAHelper.VBuf_getTextInRange
from collections.abc import Mapping

import speech
import textInfos
import treeInterceptorHandler
import ui
import winUser
from garbageHandler import TrackedObject

from .nodeMatching import matchesOnSameNode, stepClauseOnPath
from .utils import tryInt
from .webAppLib import playWebAccessSound

TRACE = lambda *args, **kwargs: None
# TRACE = log.info


@lru_cache(maxsize=128)
def _compileRelativePathCriteria(rawExpr: str) -> tuple[tuple[str, Any], ...]:
	from .ruleHandler import getSimpleSearchKwargs

	critData = literal_eval(rawExpr)
	if not isinstance(critData, Mapping):
		raise TypeError("Expected a mapping of criteria")
	return tuple(getSimpleSearchKwargs(critData, raiseOnUnsupported=True).items())


# TRACE = lambda *args, **kwargs: trace.append((args, kwargs))
# trace = []


REASON_FOCUS = 0
REASON_NAVIGATION = 1
REASON_SHORTCUT = 2
_count = 0
countNode = 0
nodeManagerIndex = 0


class DeepCopyWeakRef(weakref.ref):
	"""A weak reference that supports deepcopy of the referenced object"""

	def __deepcopy__(self, memo):
		from copy import deepcopy

		obj = self()
		if obj is not None:
			return type(self)(deepcopy(obj, memo))
		return self


class NodeManager(baseObject.AutoPropertyObject):
	def __init__(self, treeInterceptor, callbackNodeMoveto=None, initialUpdate=True):
		super().__init__()
		global nodeManagerIndex
		nodeManagerIndex = nodeManagerIndex + 1
		self.index = nodeManagerIndex
		self._lock = threading.RLock()
		self._ready = False
		self.identifier = None
		self._lastXMLSignature = None
		self.abortedMidParse = False
		self.treeInterceptor = treeInterceptor
		self.treeInterceptorSize = 0
		self.mainNode = None
		self._previousMainNode = None
		"""The tree of the previous analysis, kept alive until the next one.

		Results only hold weak references to their nodes: Scripts running on the main
		thread while the scheduler thread analyzes the document must not see them die.
		"""
		self._parsedMainNode = None
		self.lastTextNode = None
		self.currentParentNode = None
		self.devNode = None
		self.callbackNodeMoveto = None
		self.updating = False
		self._urls = {}
		self._pendingUrls = {}
		self._pendingUrlsLock = threading.Lock()
		if treeInterceptor is None:
			log.info("nodeManager created with none treeInterceptor")
			return
		self.callbackNodeMoveto = callbackNodeMoveto
		if initialUpdate:
			self.update()

	def _get_treeInterceptor(self):
		if hasattr(self, "_treeInterceptor"):
			ti = self._treeInterceptor
			if isinstance(ti, weakref.ReferenceType):
				ti = ti()
			if ti and ti in treeInterceptorHandler.runningTable:
				return ti
			else:
				self._treeInterceptor = None
				return None

	def _set_treeInterceptor(self, obj):
		if obj:
			self._treeInterceptor = weakref.ref(obj)
		else:
			self._treeInterceptor = None

	def terminate(self):
		self._ready = False
		self._lastXMLSignature = None
		self.abortedMidParse = False
		self.treeInterceptor = None
		self.treeInterceptorSize = 0
		self.mainNode = None
		self._previousMainNode = None
		self.devNode = None
		self.callbackNodeMoveto = None
		self.updating = False
		with self._pendingUrlsLock:
			self._pendingUrls = {}
		self._urls = {}

	def getDocumentUrl(self, node):
		"""The URL of a document node, cached by control identifier.

		It is retrieved through COM objects bound to the main thread. From other
		threads, a not yet known URL is resolved asynchronously on the main thread,
		which then has the rules updated again, and `None` is returned meanwhile.
		"""
		key = node.controlIdentifier
		try:
			return self._urls[key]
		except KeyError:
			pass
		if threading.current_thread() is threading.main_thread():
			url = self._urls[key] = node._fetchUrl()
			return url
		with self._pendingUrlsLock:
			if not self._pendingUrls:
				import wx

				wx.CallAfter(self._resolvePendingUrls)
			self._pendingUrls[key] = weakref.ref(node)
		return None

	def _resolvePendingUrls(self):
		with self._pendingUrlsLock:
			pending = self._pendingUrls
			self._pendingUrls = {}
		resolved = False
		for key, nodeRef in pending.items():
			node = nodeRef()
			if node is None or key in self._urls:
				continue
			self._urls[key] = node._fetchUrl()
			resolved = True
		if resolved and self.isReady:
			from .webAppScheduler import scheduler

			scheduler.send(eventName="nodeManagerUpdated", nodeManager=self, force=True)

	def formatAttributes(self, attrs):
		s = ""
		for a in attrs:
			s = s + f"     {a}: {attrs[a]}\n"
		return s

	# Attributes triggering recursive VBuf/COM queries in `_normalizeControlField`
	# (`table-*headertext`, `placeholder`, MSHTML `description`) whose computed
	# outputs are unused by `NodeField`. Preserved in `attrs` after normalization
	# so CSS attribute selectors (eg. `[placeholder=...]`) still see raw values.
	_SKIP_NORMALIZE_ATTRS = (
		"table-rowheadercells",
		"table-columnheadercells",
		"IAccessible2::attribute_placeholder",
		"HTMLAttrib::aria-placeholder",
		"HTMLAttrib::aria-describedby",
	)

	def _startElementHandler(self, tagName, attrs):
		TRACE(
			f"_startElementHandler(tagName={tagName}, attrs={attrs})",
		)
		# s = self.formatAttributes(attrs)
		# log.info (u"start : %s attrs : %s" % (tagName, s))
		if tagName == "unich":
			data = attrs.get("value", None)
			if data is not None:
				try:
					data = chr(int(data))
				except ValueError:
					data = "\ufffd"
				else:
					if "\ud800" <= data <= "\udfff":
						self._textHasSurrogates = True
				self._CharacterDataHandler(data)
			return
		elif tagName == "control":
			savedAttrs = None
			for key in self._SKIP_NORMALIZE_ATTRS:
				if key in attrs:
					if savedAttrs is None:
						savedAttrs = {}
					savedAttrs[key] = attrs.pop(key)
			attrs = self.info._normalizeControlField(attrs)
			if savedAttrs is not None:
				attrs.update(savedAttrs)
			node = NodeField(
				nodeType="control",
				attrs=attrs,
				parent=self.currentParentNode,
				offset=self.fieldOffset,
				nodeManager=self,
			)
		elif tagName == "text":
			node = NodeField(
				nodeType="format",
				attrs=attrs,
				parent=self.currentParentNode,
				offset=self.fieldOffset,
				nodeManager=self,
			)
			self._textParts = []
			self._textHasSurrogates = False
		else:
			raise ValueError(f"Unknown tag name: {tagName}")
		self.currentParentNode = node
		if self._parsedMainNode is None:
			self._parsedMainNode = node

	def _EndElementHandler(self, tagName):
		TRACE(f"_EndElementHandler(tagName={tagName})")
		if tagName == "unich":
			pass
		elif tagName in ("control", "text"):
			if tagName == "text" and self._textParts:
				text = "".join(self._textParts)
				if self._textHasSurrogates:
					# Characters outside the BMP come as one `unich` per UTF-16 code unit.
					text = text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
				self.currentParentNode.text = text
			self._textParts = None
			parent = self.currentParentNode.parent
			if parent is not None:
				parent.size += self.currentParentNode.size
			self.currentParentNode = parent
		else:
			raise ValueError(f"unknown tag name: {tagName}")

	def _CharacterDataHandler(self, data):
		TRACE(f"_CharacterDataHandler(data={data})")
		p = self.currentParentNode
		if not hasattr(p, "format"):
			raise ValueError("Character data outside of a text field")
		size = len(data)
		p.size += size
		self._textParts.append(data)
		self.fieldOffset += size
		self.lastTextNode = p

	def parseXML(self, XMLText):
		"""Build a new tree from the VirtualBuffer XML and return its root node.

		The current tree (`mainNode`) is left untouched, as it might be in use
		meanwhile from the main thread.
		"""
		parser = expat.ParserCreate("utf-8")
		parser.StartElementHandler = self._startElementHandler
		parser.EndElementHandler = self._EndElementHandler
		parser.CharacterDataHandler = self._CharacterDataHandler
		self.currentParentNode = None
		self.fieldOffset = 0
		self.lastTextNode = None
		self._parsedMainNode = None
		self._textParts = None
		self._textHasSurrogates = False
		# trace[:] = []
		try:
			parser.Parse(XMLText.encode("utf-8"))
			return self._parsedMainNode
		finally:
			self._parsedMainNode = None
			self.currentParentNode = None
			self.lastTextNode = None
			self._textParts = None

	def afficheNode(self, node, level=0):
		if node is None:
			return ""
		indentation = ""
		for unused in range(level):
			indentation += "  "
		if hasattr(node, "text"):
			s = node.text
		elif hasattr(node, "control"):
			s = node.tag
		elif hasattr(node, "format"):
			s = "format"
		else:
			s = "inconnu"
		s = indentation + s + "\n"
		for child in node.children:
			s += self.afficheNode(child, level + 1)
		return s

	def update(self, force=False, ruleManager=None, debug=False, notifyScheduler=True):
		"""Analyze the VirtualBuffer.

		If a RuleManager is specified, it is immediately updated and no
		event is sent to the scheduler.
		"""
		with self._lock:
			self.abortedMidParse = False
			ti = self.treeInterceptor
			if ti is None or not ti.isReady:
				self._ready = False
				if debug:
					log.info("No TreeInterceptor")
				return False
			try:
				info = ti.makeTextInfo(textInfos.POSITION_ALL)
				start = info._startOffset
				end = info._endOffset
			except Exception:
				self._ready = False
				if debug:
					log.exception()
				return False
			if start == end:
				self.treeInterceptorSize = 0
				self._lastXMLSignature = None
				self._ready = False
				if debug:
					log.info("The VirtualBuffer is empty")
				return False
			try:
				text = VBuf_getTextInRange(info.obj.VBufHandle, start, end, True)
			except Exception:
				self._ready = False
				if debug:
					log.exception()
				return False
			if not text:
				self._ready = False
				return False
			signature = (len(text), hash(text))
			if not force and self._ready and signature == self._lastXMLSignature:
				self.treeInterceptorSize = end
				if debug:
					log.info(f"XML unchanged: {signature[0]}")
				if ruleManager:
					return ruleManager.update(nodeManager=self, force=False)
				return True
			self.treeInterceptorSize = end
			self.updating = True
			self.info = info
			# Build the new tree aside: Until swapped, the current one remains consistent
			# with the current identifier, hence with the Results of the RuleManagers.
			try:
				mainNode = self.parseXML(text)
			finally:
				self.info = None
				self.updating = False
			if mainNode is None:
				self._lastXMLSignature = None
				self._ready = False
				if debug:
					log.info("NodeManager.update: parseXML returned None")
				return False
			# Keep the previous tree alive until the next analysis, as it might still be
			# in use from the main thread (eg. a script that checked readiness just before).
			# Older trees are simply released: Nodes only hold weak references to their
			# parent and siblings, so there is no cycle to break.
			self._previousMainNode = self.mainNode
			# Swap the tree before changing the identifier: In-between, the RuleManagers
			# report being ready and still refer to nodes of the previous tree, kept alive.
			self.mainNode = mainNode
			now = time.time()
			if self.identifier is not None and now <= self.identifier:
				now = self.identifier + 1e-6
			self.identifier = now
			if ruleManager:
				# Synchronous update, eg. from WebAccessBmdti.script_refreshResults
				self._lastXMLSignature = signature
				self._ready = True
				return ruleManager.update(nodeManager=self, force=force)
			try:
				postInfo = ti.makeTextInfo(textInfos.POSITION_ALL)
				postSize = postInfo._endOffset
			except Exception:
				self._lastXMLSignature = None
				self._ready = False
				if debug:
					log.exception()
				return False
			if postSize != self.treeInterceptorSize:
				# treeInterceptor has changed during analysis
				self.abortedMidParse = True
				self._lastXMLSignature = None
				self._ready = False
				if debug:
					log.info("VirtualBuffer has changed during analysis")
				if notifyScheduler:
					from . import webAppScheduler

					webAppScheduler.scheduler.send(
						eventName="updateNodeManager",
						treeInterceptor=ti,
					)
				return False
			self._lastXMLSignature = signature
			self._ready = True
			if notifyScheduler:
				from . import webAppScheduler

				webAppScheduler.scheduler.send(
					eventName="nodeManagerUpdated",
					nodeManager=self,
				)
			return True

	def _get_isReady(self):
		return bool(self._ready and self.treeInterceptor and self.treeInterceptor.isReady)

	def searchString(self, text):
		if not self.isReady:
			return []
		return self.mainNode.searchString(text)

	def searchNode(self, roots=None, exclude=None, limit=None, **kwargs):
		if not self.isReady:
			return []
		# t = logTimeStart()
		global _count
		_count = 0
		r = []
		for node in roots or (self.mainNode,):
			if exclude and node in exclude:
				continue
			found = node.searchNode(exclude=exclude, limit=limit, **kwargs)
			r += found
			if limit is not None:
				limit -= len(found)
				if limit <= 0:
					break
		# logTime(u"search %d node %s " % (_count, kwargs), t)
		return r

	def searchOffset(self, offset):
		if not self.isReady:
			return None
		node = self.devNode if self.devNode else self.mainNode
		return node.searchOffset(offset)

	def getCaretNode(self):
		"""
		Returns the node on which the caret is currently placed.
		@param None
		@returns a valid node if Found, None oterwise
		@rtype NodeField
		"""
		if not self.isReady:
			return None
		try:
			info = self.treeInterceptor.makeTextInfo(textInfos.POSITION_CARET)
			return self.searchOffset(info._startOffset)
		except Exception:
			log.debug("Cannot get the caret node", exc_info=True)
			return None

	def getControlIdToPosition(self):
		if not self.isReady:
			return {}
		map: Mapping[tuple[int, int], tuple[int, int]] = {}

		def walk(node):
			# Format nodes only inherit the controlIdentifier of their parent
			# control: considering them would both overwrite the recorded span
			# of the control with a narrower one and report false doubles.
			if hasattr(node, "control"):
				controlId = node.controlIdentifier
				span = (node.offset, node.offset + node.size)
				prev = map.get(controlId)
				if prev is None:
					map[controlId] = span
				elif not (prev[0] <= span[0] and span[1] <= prev[1]):
					# Two distinct controls share the same identifier
					log.debugWarning(f"ControlId double: {controlId} at {prev} and {span}")
			for child in node.children:
				walk(child)

		walk(self.mainNode)
		return {key: startOffset for key, (startOffset, endOffset) in map.items()}


class NodeField(TrackedObject):
	customText = ""

	@classmethod
	def getDeepest(cls, node1, node2):
		"""
		Given two nodes on the same branch, return the one closest to the tip.

		Returns `None` if the two nodes are not on the same branch.
		"""
		if node1 in node2:
			return node1
		if node2 in node1:
			return node2
		if node1 == node2:
			return node1
		return None

	def __init__(self, nodeType, attrs, parent, offset, nodeManager):
		super().__init__()
		self._nodeManager = weakref.ref(nodeManager)
		# Allows to take a snapshot of the document tree
		self._parent = DeepCopyWeakRef(parent) if parent is not None else None
		self.offset = offset
		self.size = 0
		self.children = []
		if nodeType == "text":
			self.size = len(attrs)
			self.text = attrs
			self.customText = attrs
			self.controlIdentifier = parent.controlIdentifier
			self.role = parent.role
		elif nodeType == "format":
			self.format = attrs
			self.controlIdentifier = parent.controlIdentifier
			self.role = 0
		elif nodeType == "control":
			self.control = attrs
			self.name = attrs.get("name", "")
			self.role = attrs["role"]
			self.states = attrs["states"]
			self.controlIdentifier = (
				tryInt(attrs.get("controlIdentifier_docHandle", 0)),
				tryInt(attrs.get("controlIdentifier_ID", 0)),
			)
			self.tag = attrs.get("IAccessible2::attribute_tag")
			if not self.tag:
				self.tag = attrs.get("IHTMLDOMNode::nodeName")
			# tag is reported lowercase in Chrome and FF, but uppercase in IE.
			if self.tag:
				self.tag = self.tag.lower()
			self.id = attrs.get("IAccessible2::attribute_id")
			if not self.id:
				self.id = attrs.get("HTMLAttrib::id")
			self.className = attrs.get("IAccessible2::attribute_class")
			if not self.className:
				self.className = attrs.get("HTMLAttrib::class")
			if not self.className:
				self.className = attrs.get("HTMLAttrib::className")
			self.src = attrs.get("IAccessible2::attribute_src")
			if not self.src:
				self.src = attrs.get("HTMLAttrib::src")
			self.children = []
		else:
			raise ValueError(
				f"Unexpected nodeType: {nodeType}",
			)
		self._previousTextNode = (
			DeepCopyWeakRef(nodeManager.lastTextNode) if nodeManager.lastTextNode is not None else None
		)
		if parent is not None:
			self.index = len(parent.children)
			parent.children.append(self)
		else:
			self.index = 0
		global countNode
		countNode = countNode + 1

	def __del__(self):
		global countNode
		countNode = countNode - 1
		super()

	def __repr__(self):
		if hasattr(self, "text"):
			return f"Node text: {self.text!r}"
		elif hasattr(self, "control"):
			return f"Node {self.tag}: id={self.id}, className={self.className}"
		elif hasattr(self, "format"):
			return "Node format"
		else:
			return "Node unknown"

	@property
	def nodeManager(self):
		return self._nodeManager and self._nodeManager()

	@property
	def parent(self):
		return self._parent and self._parent()

	@property
	def previousTextNode(self):
		return self._previousTextNode and self._previousTextNode()

	@property
	def url(self):
		if self.role != controlTypes.Role.DOCUMENT:
			return None
		nodeManager = self.nodeManager
		if nodeManager is None:
			return None
		return nodeManager.getDocumentUrl(self)

	def _fetchUrl(self):
		url = None
		obj = self.getNVDAObject()
		while obj is not None and obj.role != self.role:
			try:
				obj = obj.parent
			except Exception:
				log.debug("Cannot get the parent object", exc_info=True)
				obj = None
		if obj is not None:
			try:
				url = obj.IAccessibleObject.accValue(obj.IAccessibleChildID)
			except Exception:
				log.debug("Cannot get the document URL", exc_info=True)
				url = None
		return url

	def isReady(self):
		return self.nodeManager and self.nodeManager.isReady

	def checkNodeManager(self):
		if self.nodeManager is None or not self.nodeManager.isReady:
			playWebAccessSound("keyError")
			return False
		else:
			return True

	def searchString(self, text, exclude=None, limit=None):
		"""Searches the current node and its sub-tree for a match with the given text.

		Keyword arguments:
		  text: The text to search for.
		  exclude:
		    If specified, set of children nodes not to explore or  True  to not explore
		    children nodes at all.
		  limit:
		    If set, only return the specified number of first results.

		Returns a list of the matching nodes.
		"""
		if not isinstance(text, list):
			text = [text]
		if hasattr(self, "text"):
			for t in text:
				if t in self.text:
					return [self]
			return []
		elif exclude is not True and hasattr(self, "children"):
			result = []
			for child in self.children:
				if exclude and child in exclude:
					continue
				childResult = child.searchString(
					text,
					exclude=exclude,
					limit=limit,
				)
				result += childResult
				if limit is not None:
					limit -= len(childResult)
					if limit <= 0:
						break
			return result
		return []

	def searchNode(
		self,
		exclude=None,
		relativePath=None,
		limit=None,
		sameNode=False,
		matcher=None,
		**kwargs,
	):
		"""Searches the current node and its sub-tree for a match with the given criteria.

		Keyword arguments:
		  exclude:
		    If specified, set of children nodes not to explore or  True  to not explore
		    children nodes at all.
		  relativePath:
		    If specified, walk the given path from the matched nodes to
		    determine the final result. If the path cannot be walked, no
		    result is returned for the matched node.
		    See `walk` for the path expression syntax.
		  limit:
		    If set, only return the specified number of first results.
		  sameNode:
		    If `False` (default, historical behavior), each criterion can be satisfied
		    by the matched node or by any of its ancestors, and the search does not
		    descend further into a matched node.
		    If `True`, all the criteria must be satisfied by the matched node itself,
		    which must be an element (control field), and matches nested in other
		    matches are returned too. See `searchSameNode`.
		  matcher:
		    If specified, a callable additionally testing each candidate node
		    (eg. a compiled CSS selector). Implies `sameNode`.

		Additional keyword arguments names are of the form:
		  `test_property[#index]`

		All of the keywords must be matched (logical `and`).
		Values are collections, any element can match (logical `or`).
		Supported tests are: `eq`, `notEq`, `in` and `notIn`.

		Properties `text` and `prevText` are mutually exclusive, are only valid
		for the `in` test and do not support multiple values.

		Properties `role` and `states`, being integers, are only valid for
		the `eq` and `notEq` tests.

		Returns a list of the matching nodes.
		"""
		if sameNode or matcher is not None:
			return self.searchSameNode(
				exclude=exclude,
				relativePath=relativePath,
				limit=limit,
				matcher=matcher,
				criteria=kwargs,
			)
		global _count
		nodeList = []
		_count += 1
		found = True
		# Copy kwargs dict to get ready for Python 3:
		for key, searchedValues in list(kwargs.copy().items()):
			if "_" not in key:
				log.warning(f"Unexpected argument: {key}")
				continue
			test, prop = key.split("_", 1)
			prop = prop.rsplit("#", 1)[0]
			if prop in ("text", "prevText"):
				continue
			if test == "any":
				# A disjunction of positive and/or negative literals (see
				# `criteriaExpressions.buildSearchKwargs` and `nodeMatching.stepClauseOnPath`).
				holdsNow, remaining = stepClauseOnPath(self, prop, searchedValues)
				if remaining is None:
					del kwargs[key]
				elif not remaining:
					return []
				else:
					if remaining is not searchedValues:
						kwargs[key] = remaining
					if not holdsNow:
						found = False
				continue
			if not hasattr(self, prop):
				if test in ("eq", "in"):
					found = False
				continue
			candidateValue = getattr(self, prop)
			candidateValues = (candidateValue,)
			if prop == "className":
				if candidateValue is not None:
					candidateValue = candidateValue.strip()
					if candidateValue:
						candidateValues = candidateValue.split(" ")
			elif prop == "states":
				# states is a set
				candidateValues = candidateValue
			else:
				candidateValues = (candidateValue,)
			for candidateValue in candidateValues:
				if test == "eq":
					if candidateValue in searchedValues:
						del kwargs[key]
						break
				elif test == "in":
					if candidateValue and any(
						True for searchedValue in searchedValues if searchedValue in candidateValue
					):
						del kwargs[key]
						break
				elif test == "notEq":
					if candidateValue in searchedValues:
						return []
				elif (
					test == "notIn"
					and candidateValue
					and any(True for searchedValue in searchedValues if searchedValue in candidateValue)
				):
					return []
			else:  # no break
				if test in ("eq", "in"):
					found = False
		if found:
			matches = []
			text = kwargs.get("in_text", [])
			prevText = kwargs.get("in_prevText", "")
			if text != []:
				matches = self.searchString(
					text,
					exclude=exclude,
					limit=limit,
				)
			elif prevText != "":
				if self.previousTextNode is not None and prevText in self.previousTextNode.text:
					matches = [self]
				else:
					return []
			else:
				matches = [self]
			if relativePath:
				candidates = matches
				matches = []
				for candidate in candidates:
					match = candidate.walk(relativePath)
					if match:
						matches.append(match)
						if limit is not None:
							limit -= 1
							if limit <= 0:
								break
			return matches
		if exclude is True:
			return []
		for child in self.children:
			if exclude and child in exclude:
				continue
			childResult = child.searchNode(
				exclude=exclude,
				relativePath=relativePath,
				limit=limit,
				**kwargs,
			)
			nodeList += childResult
			if limit is not None:
				limit -= len(childResult)
				if limit <= 0:
					break
		return nodeList

	def searchSameNode(self, exclude=None, relativePath=None, limit=None, matcher=None, criteria=None):
		"""Searches the current node and its sub-tree for elements satisfying all the criteria.

		Unlike the historical search (see `searchNode`), all the criteria must be satisfied by
		the matched element itself (see `nodeMatching.matchesOnSameNode`), and the elements
		nested in a match are searched too, as `querySelectorAll` would.
		"""
		criteria = criteria or {}
		results = []

		def containsText(node, text):
			return bool(node.searchString(text, exclude=exclude, limit=1))

		def visit(node):
			nonlocal limit
			global _count
			_count += 1
			if (
				hasattr(node, "control")
				and (matcher is None or matcher(node))
				and matchesOnSameNode(node, criteria, containsText)
			):
				match = node.walk(relativePath) if relativePath else node
				if match:
					results.append(match)
					if limit is not None:
						limit -= 1
						if limit <= 0:
							return
			if exclude is True:
				return
			for child in node.children:
				if exclude and child in exclude:
					continue
				if hasattr(child, "text"):
					continue
				visit(child)
				if limit is not None and limit <= 0:
					return

		visit(self)
		return results

	def searchOffset(self, offset):
		if hasattr(self, "text"):
			if offset >= self.offset and offset < self.offset + self.size:
				return self
		elif hasattr(self, "children"):
			for child in self.children:
				node = child.searchOffset(offset)
				if node is not None:
					return node
		return None

	RELATIVE_PATH_CRITERIA = re.compile("^{[^}]*}")

	def walk(self, path):
		"""Walk the node tree and return the destination node.
		Returns None if the given path cannot be walked.
		In the path expression, each character represents a step:
		  - "b": (before) previous text in the document flow
		  - "a": (after) next text in the document flow
		  - "u": (up) parent node
		  - "d": (down) first child node
		  - "l": (left) previous sibling node
		  - "r": (right) next sibling node
		Criteria expressions can be checked on the way. They are introduced by the
		non-moving step "c" (check) and are formatted as a Python dictionary literal.
		Additionally, regular steps can be expressed upper-case, in which case they are
		immediately followed by a criteria expression.
		They allow to walk in the given direction until the criteria are met.
		"""
		node = self
		skipUntil = None
		searchKwargs = None
		for index, step in enumerate(path):
			if skipUntil and index < skipUntil:
				continue
			while True:
				if searchKwargs:
					matches = node.searchNode(
						exclude=step != "d",  # search sub-tree only when walking down.
						limit=1,
						**searchKwargs,
					)
					if matches:
						node = matches[0]
						searchKwargs = None
						break  # continue to the next step
					if step == "c":
						return None
				# No check or no match, keep walking...
				if step == "b":  # First node with lesser offset
					node = node.previousTextNode
					if node is None:
						return None
					node = node.parent
				elif step == "a":  # First node with greater offset
					offset = node.offset
					while True:
						try:
							node = node.children[0]
						except IndexError:
							while True:
								try:
									node = node.parent.children[node.index + 1]
									break
								except (AttributeError, IndexError):
									node = node.parent
									if node is None:
										return None
						if node.offset > offset or searchKwargs:
							break
				elif step == "u":
					node = node.parent
				elif step == "d":
					try:
						node = node.children[0]
					except IndexError:
						return None
				elif step == "l":
					if node.index == 0 or node.parent is None:
						return None
					node = node.parent.children[node.index - 1]
				elif step == "r":
					try:
						node = node.parent.children[node.index + 1]
					except (AttributeError, IndexError):
						return None
				elif step == "c" or step.isupper():
					assert searchKwargs is None
					if step.isupper():
						step = step.lower()
					index = index + 1
					match = self.RELATIVE_PATH_CRITERIA.match(path[index:])
					if not match:
						log.error(
							(
								"Malformed criteria expression in relative path expression "
								"at position {index}: {path}"
							).format(**locals()),
						)
						return None
					try:
						searchKwargs = dict(_compileRelativePathCriteria(match.group()))
					except (ValueError, SyntaxError, TypeError) as e:
						log.error(
							f"Invalid criteria in relative path expression at position {index} ({e}): {path}",
						)
						return None
					skipUntil = index + match.end()
					continue
				else:
					log.error(
						f'Invalid step "{step}" at index {index} in path expression: "{path}"',
					)
					return None
				if node is None:
					return None
				if not searchKwargs:
					break
		return node

	def firstTextNode(self):
		return self.searchOffset(self.offset)

	def nextTextNode(self):
		return self.nodeManager.searchOffset(self.offset + self.size)

	def moveto(self, reason=REASON_FOCUS):
		if not self.checkNodeManager():
			return False
		info = self.nodeManager.treeInterceptor.makeTextInfo(
			textInfos.offsets.Offsets(self.offset, self.offset),
		)
		self.nodeManager.treeInterceptor.selection = info
		if self.nodeManager.callbackNodeMoveto is not None:
			# beep()
			# log.info("node calls onMoveTo")
			self.nodeManager.callbackNodeMoveto(self, reason)
		return True

	def activate(self):
		if not self.checkNodeManager():
			return False
		info = self.getTextInfo()
		self.nodeManager.treeInterceptor._activatePosition(info=info)

	def sayAll(self):
		if self.moveto():
			speech.sayAll.SayAllHandler.readText(speech.sayAll.CURSOR.CARET)
			return True
		else:
			return False

	def getNVDAObject(self):
		if not self.isReady():
			return None
		info = self.getTextInfo()
		if info is None:
			return None
		obj = info.NVDAObjectAtStart
		if obj is not None:
			return obj
		try:
			docHandle, objId = self.controlIdentifier
		except (AttributeError, TypeError, ValueError):
			return None
		if not docHandle or not objId:
			return None
		try:
			# NVDA commit 9afb6fc5b (introduced in 2024.3) changed Gecko IA2 object
			# resolution for iframes, and NVDAObjectAtStart can be None in some cases.
			# Legacy pre-2024.3 fallback path: event-based resolution.
			# This keeps URL-based matching retrocompatible for iframe-driven submodules.
			return NVDAObjects.IAccessible.getNVDAObjectFromEvent(
				docHandle,
				winUser.OBJID_CLIENT,
				objId,
			)
		except Exception:
			log.debug("Cannot get the NVDAObject from event", exc_info=True)
			return None

	def mouseMove(self):
		if not self.checkNodeManager():
			return False
		self.moveto()
		info = self.getTextInfo()
		obj = info.NVDAObjectAtStart
		try:
			(left, top, width, height) = obj.location
		except Exception:
			log.debug("Cannot get the object location", exc_info=True)
			# Translators: Announced when failing to move the mouse to the Result
			ui.message(_("Unable to determine mouse target location"))
			return False
		x = left + (width // 2)
		y = top + (height // 2)
		winUser.setCursorPos(x, y)
		mouseHandler.executeMouseMoveEvent(x, y)

	# 	def __lt__(self, node):
	# 		"""
	# 		Compare nodes based on their offset.
	# 		"""
	# 		if self.offset < node.offset:
	# 			return True
	# 		return False
	#
	# 	def __le__(self, node):
	# 		"""
	# 		Compare nodes based on their offset.
	# 		"""
	# 		if self.offset <= node.offset:
	# 			return True
	# 		return False
	#
	# 	def __gt__(self, node):
	# 		"""
	# 		Compare nodes based on their offset.
	# 		"""
	# 		if self.offset > node.offset:
	# 			return True
	# 		return False
	#
	# 	def __ge__(self, node):
	# 		"""
	# 		Compare nodes based on their offset.
	# 		"""
	# 		if self.offset >= node.offset:
	# 			return True
	# 		return False

	def __contains__(self, node):
		start = node.offset
		end = start + node.size
		# An empty node is within the bounds of both siblings around it: explore every candidate.
		candidates = [self]
		while candidates:
			for child in candidates.pop().children:
				if child == node:
					return True
				if child.offset <= start and child.offset + child.size >= end:
					candidates.append(child)
		return False

	def __len__(self):
		return self.size

	@property
	def innerText(self):
		"""The text of this node and its descendants, each text followed by a space.

		Deprecated: Prefer `getTreeInterceptorText`.
		"""
		if hasattr(self, "text"):
			text = self.text
			if text and not text.endswith("\n"):
				text += " "
			return text
		return "".join(child.innerText for child in self.children)

	def getTextInfo(self):
		if not self.isReady():
			return None
		return self.nodeManager.treeInterceptor.makeTextInfo(
			textInfos.offsets.Offsets(self.offset, self.offset + self.size),
		)

	def getTreeInterceptorText(self):
		info = self.getTextInfo()
		if info:
			return info.text
		else:
			return ""

	def getNodeSpan(self, other):
		"""Shortest sequence of nodes covering exactly the given range

		The range spans from the start of this node to the end of `other`.
		This is used to compute root nodes and excluded nodes when
		contextParent mentions a free zone.
		"""
		start = self.offset
		end = other.offset + other.size
		assert start < end

		container = self
		while not (container.offset <= start and end <= container.offset + container.size):
			parent = container.parent
			if parent is None:
				break
			container = parent
		if container.offset == start and container.size == end - start:
			return [container]

		seq = []

		def collect(node):
			for child in node.children:
				childStart = child.offset
				childEnd = childStart + child.size
				if childStart >= end or (childEnd <= start and child.size):
					continue
				if start <= childStart and childEnd <= end:
					seq.append(child)
				else:
					collect(child)

		collect(container)
		return seq
