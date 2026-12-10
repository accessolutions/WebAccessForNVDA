# globalPlugins/webAccess/webAppLib/html.py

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


__author__ = "Frédéric Brugnot <f.brugnot@accessolutions.fr>"


import contextlib

import api
import controlTypes
import speech
import textInfos
from logHandler import log
from NVDAObjects.IAccessible import IAccessible

REASON_CARET = controlTypes.OutputReason.CARET


# global variable that stores the last valid document tree interceptor
documentTreeInterceptor = None


def searchNext(info, reverse=False, func=None, max=15):
	direction = 1
	if func is None:
		return None
	if reverse:
		direction = -1
	i = 0
	info.move(textInfos.UNIT_LINE, direction)
	while i < max and not func(info):
		info.move(textInfos.UNIT_LINE, direction)
		i += 1
	if i >= max:
		return None
	else:
		return info


def getIEHTMLAttributes(obj):
	try:
		node = obj.HTMLNode
		if node is None:
			return ""
		s = f"tag {node.nodeName}\r\n"
		if node.id is not None:
			s += f"id={node.id}\r\n"
			if node.className is not None:
				s += f"class={node.className}\r\n"
	except Exception:
		log.debug("Unable to retrieve the HTML attributes", exc_info=True)
		return ""

	try:
		if node.src is not None:
			s += f"src={node.src}\r\n"
	except Exception:
		log.debug("Unable to retrieve the src HTML attribute", exc_info=True)
	s += "\r\n"
	return s


def getHTMLAttributes(obj):
	if hasattr(obj, "HTMLNode"):
		return getIEHTMLAttributes(obj)
	if not isinstance(obj, IAccessible):
		return "pas IAccessibe\r\n"
	try:
		attributes = obj.IA2Attributes
	except Exception:
		log.debug("Unable to retrieve the IA2 attributes", exc_info=True)
		attributes = ()
	s = ""
	with contextlib.suppress(KeyError, TypeError):
		s += f"id={attributes['id']}\r\n"
	with contextlib.suppress(KeyError, TypeError):
		s += f"class={attributes['class']}\r\n"
	try:
		tag = attributes["tag"]
	except (KeyError, TypeError):
		tag = "inconnu"
	with contextlib.suppress(KeyError, TypeError):
		s += f"src={attributes['src']}\r\n"
	try:
		if tag == "body":
			url = obj.IAccessibleObject.accValue(obj.IAccessibleChildID)
			s += f"url={url}\r\n"
	except Exception:
		log.debug("Unable to retrieve the URL", exc_info=True)
	return f"tag {tag}\r\n{s}\r\n"


def getFirstChildName(obj):
	# retourne le premier name non nul a partir de l'objet en cours
	if obj is None:
		return ""
	if obj.name is not None and obj.name != "":
		return obj.name
	for o in obj.children:
		name = getFirstChildName(o)
		if name != "":
			return name
	return ""


def getFirstChildDescription(obj):
	# retourne la premiÃ¨re description non nul a partir de l'objet en cours
	if obj is None:
		return ""
	if obj.description is not None and obj.description != "":
		return obj.description
	for o in obj.children:
		description = getFirstChildDescription(o)
		if description != "":
			return description
	return ""


def getElementDescription(obj, max=15):
	s = ""
	while obj and max > 0:
		s += getHTMLAttributes(obj)
		if hasattr(obj, "libParent"):
			obj = obj.libParent
		else:
			p = obj.parent
			obj.libParent = p
			obj = p
		max -= 1
	return s


def setTreeInterceptor(document):
	return
	global documentTreeInterceptor

	if document.treeInterceptor is not None:
		documentTreeInterceptor = document.treeInterceptor


def getTreeInterceptor(focusObject=None):
	ti = None
	try:
		if focusObject is None:
			focusObject = api.getFocusObject()
		ti = focusObject.treeInterceptor
	except Exception:
		log.debug("Unable to retrieve the tree interceptor", exc_info=True)
	if ti is None and documentTreeInterceptor is not None:
		ti = documentTreeInterceptor
	return ti


def getCaretInfo(focusObject=None):
	treeInterceptor = getTreeInterceptor(focusObject=focusObject)
	if not treeInterceptor:
		return None
	return treeInterceptor.makeTextInfo(textInfos.POSITION_CARET)


def getCaretObject():
	info = getCaretInfo()
	if info is None:
		return None
	return info.NVDAObjectAtStart


def moveCaret(info):
	info.collapse()
	info.updateCaret()


def moveFocus(info):
	info.collapse()
	treeInterceptor = getTreeInterceptor()
	treeInterceptor.selection = info


def activatePosition(info=None):
	treeInterceptor = getTreeInterceptor()
	if info is None:
		info = getCaretInfo()
	treeInterceptor._activatePosition(info=info)


def searchString(
	text,
	info=None,
	id=None,
	className=None,
	src=None,
	func=None,
	first=False,
	reverse=False,
	maxAncestors=1,
):
	treeInterceptor = getTreeInterceptor()
	if treeInterceptor is None:
		return None
	if info is None:
		if first:
			info = treeInterceptor.makeTextInfo(textInfos.POSITION_FIRST)
		else:
			info = treeInterceptor.makeTextInfo(textInfos.POSITION_CARET)
	ok = False
	while not ok:
		if info.find(text, reverse=reverse):
			if id is not None or className is not None or src is not None:
				obj = info.NVDAObjectAtStart
				ok = parentsContainsAttributes(obj, id=id, className=className, src=src, max=maxAncestors)
			elif func is not None:
				ok = func(info)
			else:
				ok = True
		else:
			return None
	return info


def nextLine(info=None):
	treeInterceptor = getTreeInterceptor()
	if treeInterceptor is None:
		return None
	if info is None:
		info = treeInterceptor.makeTextInfo(textInfos.POSITION_CARET)
	info.move(textInfos.UNIT_LINE, 1)
	return info


def previousLine(info=None):
	treeInterceptor = getTreeInterceptor()
	if treeInterceptor is None:
		return None
	if info is None:
		info = treeInterceptor.makeTextInfo(textInfos.POSITION_CARET)
	info.move(textInfos.UNIT_LINE, -1)
	return info


def topOfDocument():
	treeInterceptor = getTreeInterceptor()
	info = treeInterceptor.makeTextInfo(textInfos.POSITION_FIRST)
	return info


def getLine(info=None):
	if info is None:
		info = getCaretInfo().copy()
	info.collapse()
	info.expand(textInfos.UNIT_LINE)
	return info.text


def speakLine(info=None):
	if info is None:
		info = getCaretInfo()
		if info is None:
			return
	info = info.copy()
	info.expand(textInfos.UNIT_LINE)
	speech.speakTextInfo(info, unit=textInfos.UNIT_LINE, reason=REASON_CARET)


def formMode():
	try:
		treeInterceptor = getTreeInterceptor()
		treeInterceptor.passThrough = True
	except Exception:
		log.debug("Unable to switch to focus mode", exc_info=True)


def browseMode():
	try:
		treeInterceptor = getTreeInterceptor()
		treeInterceptor.passThrough = False
	except Exception:
		log.debug("Unable to switch to browse mode", exc_info=True)


def parentsContainsAttributes(obj, id=None, className=None, src=None, max=None):
	if max is None:
		max = 30
	if isinstance(id, (tuple, list)):
		ids = id
	elif id is not None:
		ids = [id]
	else:
		ids = []
	if isinstance(className, (tuple, list)):
		classNames = className
	elif className is not None:
		classNames = [className]
	else:
		classNames = []
	if isinstance(src, (tuple, list)):
		srcs = src
	elif src is not None:
		srcs = [src]
	else:
		srcs = []
	while obj and max > 0:
		attributes = getHTMLAttributes(obj)
		for idItem in ids:
			if idItem in attributes:
				return True
		for classNameItem in classNames:
			if classNameItem in attributes:
				return True
		for srcItem in srcs:
			if srcItem in attributes:
				return True
		obj = obj.parent
		max -= 1
	return False


def oneStepTagSearch(dir, focus, nodeType, start):
	target = None
	for itemType in nodeType.split("|"):
		try:
			item = next(focus._iterNodesByType(itemType, dir, start))
		except StopIteration:
			continue
		except Exception:
			log.exception(f"Generic exception while searching for a {itemType} tag")
			return None
		# log.info("Found item %s" %(repr(item)))
		if item is not None and (
			target is None
			or target.textInfo._startOffset > item.textInfo._startOffset
			and dir == "next"
			or target.textInfo._startOffset < item.textInfo._startOffset
			and dir == "previous"
		):
			target = item
	return target


def searchTag_2015(
	nodeType,
	info=None,
	id=None,
	className=None,
	src=None,
	text=None,
	first=False,
	reverse=False,
	func=None,
	max=None,
	moveFocus=False,
):
	if True:
		focus = getTreeInterceptor()
		dir = "next" if not reverse else "previous"
		if info is None:
			if first:
				info = focus.makeTextInfo(textInfos.POSITION_FIRST)
			else:
				info = focus.makeTextInfo(textInfos.POSITION_CARET)
		ok = False
		while not ok:
			item = oneStepTagSearch(dir, focus, nodeType, info)
			if item is None:
				return None
			info = focus.makeTextInfo(
				textInfos.offsets.Offsets(item.textInfo._startOffset, item.textInfo._endOffset),
			)
			if text is not None:
				if isinstance(text, (tuple, list)):
					texts = text
				else:
					texts = [text]
				for textItem in texts:
					if textItem in info.text:
						ok = True
			elif id is not None or className is not None or src is not None:
				obj = info.NVDAObjectAtStart
				ok = parentsContainsAttributes(obj, id=id, className=className, src=src, max=max)
			elif func is not None:
				ok = func(info)
			else:
				ok = True
	else:
		# except Exception as e:
		# log.exception("searchTag exception: %s" % e)
		return None
	return info
	info = focus.makeTextInfo(textInfos.offsets.Offsets(item.textInfo._startOffset, item.textInfo._endOffset))
	if func is not None and not func(info):
		return None
	fieldInfo = info.copy()
	info.collapse()
	info.move(textInfos.UNIT_LINE, 1, endPoint="end")
	if info.compareEndPoints(fieldInfo, "endToEnd") > 0:
		# We've expanded past the end of the field, so limit to the end of the field.
		info.setEndPoint(fieldInfo, "endToEnd")
	info.collapse()
	if moveFocus:
		item.moveTo()
	api.setReviewPosition(info)
	return info
