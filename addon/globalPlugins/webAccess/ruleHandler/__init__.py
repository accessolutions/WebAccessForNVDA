# globalPlugins/webAccess/ruleHandler/__init__.py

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
	"André-Abush Clause <a.clause@accessolutions.fr>",
	"Sendhil Randon <sendhil.randon-ext@francetravail.fr>",
	"Gatien Bouyssou <gatien.bouyssou@francetravail.fr>",
)


import threading
import time
import weakref
from collections import ChainMap
from collections.abc import Callable, Iterator, Mapping, Sequence
from enum import Enum
from functools import lru_cache, partial
from typing import TYPE_CHECKING, Any

import addonHandler
import api
import browseMode
import controlTypes
import core
import inputCore
import mouseHandler
import queueHandler
import scriptHandler
import speech
import textInfos
import ui
import winUser
import wx
from baseObject import AutoPropertyObject, ScriptableObject
from logHandler import log

from .. import nodeHandler, webAppScheduler
from ..criteriaExpressions import getCompiledSearchKwargs
from ..utils import logException
from ..webAppLib import (
	html,
	logTimeStart,
	playWebAccessSound,
)
from . import ruleTypes
from .alternatives import AlternativesMode, mergeResults
from .controlMutation import MUTATIONS, MUTATIONS_BY_RULE_TYPE, MutatedControl
from .gestureBindings import getEffectiveGestures, joinGestures, splitGestures
from .properties import CriteriaProperties, RuleProperties
from .references import (
	Reference,
	buildDependencyGraph,
	evaluateContext,
	findCyclePath,
	findCycles,
	getDependents,
	parseContextExpression,
)
from .searchMode import SearchMode

if TYPE_CHECKING:
	from ..webModuleHandler.webModule import WebModule

Tuple = tuple


addonHandler.initTranslation()

SCRIPT_CATEGORY = "WebAccess"

builtinActions = {
	# Translators: Action name (move to the first result of the rule)
	"moveto": pgettext("webAccess.action", "Move to first"),
	# Translators: Action name (move to the next result of the same rule, wrapping around)
	"movetoNext": pgettext("webAccess.action", "Move to next"),
	# Translators: Action name (move to the previous result of the same rule, wrapping around)
	"movetoPrevious": pgettext("webAccess.action", "Move to previous"),
	# Translators: Action name
	"sayall": pgettext("webAccess.action", "Say all"),
	# Translators: Action name
	"speak": pgettext("webAccess.action", "Speak"),
	# Translators: Action name
	"activate": pgettext("webAccess.action", "Activate"),
	# Translators: Action name
	"mouseMove": pgettext("webAccess.action", "Mouse move"),
}

NAVIGATION_ACTIONS = ("movetoNext", "movetoPrevious")
"""Built-in actions moving among the Results of a rule, relative to the caret.

Meaningless as Auto Actions.
"""

autoActionLabels = {
	# Translators: Auto Action name (move to the result as soon as it appears)
	"moveto": pgettext("webAccess.action", "Move to"),
}
"""Labels of the built-in actions differing when used as Auto Actions.

An Auto Action applies to the Result appearing, not to the first one of the rule.
"""


QUICK_NAV_SOUND_DELAY = 200
"""Milliseconds between a quick navigation sound (loop or error) and the speech following it."""


class _CancellableCall:
	"""A callable that does nothing once cancelled.

	Allows to cancel a call scheduled with `core.callLater` from any thread.
	"""

	def __init__(self, func):
		self.func = func
		self.cancelled = False

	def cancel(self):
		self.cancelled = True

	def __call__(self, *args, **kwargs):
		if not self.cancelled:
			return self.func(*args, **kwargs)


class GestureScope(Enum):
	GLOBAL = "global"
	NORMAL = "normal"
	LOCAL = "local"


class RuleManager(ScriptableObject):
	def __init__(self, webModule):
		super().__init__()
		self._ready = False
		self._webModule = weakref.ref(webModule)
		self._nodeManager = None
		self.nodeManagerIdentifier = None
		self.lock = threading.RLock()
		self._layers = {}
		self._layersIndex = {}
		self._rules = {}
		self._invalidRules: dict[str, dict[str, Mapping[str, Any]]] = {}
		"""Data of the rules that failed to load, per layer, preserved when saving."""
		self._reportedMissingReferences: set[tuple[str, str, str, str]] = set()
		"""References to missing rules already reported, as `(layer, rule, field, name)`."""
		self._reportedRuleErrors: set[tuple[str, str]] = set()
		"""Rules whose evaluation error or reference cycle has already been reported."""
		self._results = []
		self._mutatedControlsById = {}
		self._mutatedControlsByOffset = []
		self.triggeredIdentifiers = {}
		self.lastAutoMoveto = None
		self.lastAutoMovetoTime = 0
		self.lastMoveto = None
		self._lastMovetoKey = None
		"""Identifies the last Result moved to (see `Result._getNavigationKey`), on the root."""
		self.timerCheckAutoAction = None
		self._zone: Zone = None
		self.subModules: SubModules = SubModules(self)
		self._controlIdToPosition: Mapping[str, int] = {}
		"""Used for safer retrieval of the WebModule associated to an object in focus mode
		"""
		self._unknownControlIds: set[tuple[int, int]] = set()
		"""Control ids already reported missing from `_controlIdToPosition` since the last update
		"""
		self._allResults: Sequence[Result] = []
		"""Results for this WebModule and all of its SubModules.
		"""
		self.parentZone: Zone = None
		"""The zone containing this SubModule in its parent WebModule
		"""

	def _get_rootRuleManager(self):
		parent = self.parentRuleManager
		if parent:
			return parent.rootRuleManager
		return self

	def _get_nodeManager(self):
		root = self.rootRuleManager
		if root is not self:
			return root.nodeManager
		return self._nodeManager() if self._nodeManager else None

	def _get_parentRuleManager(self):
		try:
			return self.parentZone.ruleManager
		except AttributeError:
			return None

	def _get_webModule(self):
		# None once terminated
		return self._webModule() if self._webModule is not None else None

	@logException
	def _get_zone(self):
		if self.parentZone is not None:
			return self.parentRuleManager.zone
		else:
			return self._zone

	@logException
	def _set_zone(self, value, force=False):
		if value is None and not force:
			curZone = self.zone
			curResult = curZone.result if curZone is not None else None
			if curResult is not None:
				for candidate in self.iterResultsAtCaret():
					if candidate.zone not in (None, curZone) and candidate.containsResult(curResult):
						value = candidate.zone
						break
		if self.parentZone is not None:
			self.parentRuleManager.zone = value
		else:
			self._zone = value

	def dump(self, layer):
		return {
			**self._invalidRules.get(layer, {}),
			**{name: rule.dump() for name, rule in list(self._layers[layer].items())},
		}

	def load(self, layer, index, data):
		self._reportedMissingReferences.clear()
		self._reportedRuleErrors.clear()
		self._unload(layer)
		self._initLayer(layer, index)
		for ruleName, ruleData in list(data.items()):
			try:
				self._loadRule(layer, ruleName, ruleData)
			except Exception:
				log.exception(
					f"WebModule {self.webModule.name!r} ({layer}): Failed to load rule {ruleName!r}",
				)
				self._invalidRules.setdefault(layer, {})[ruleName] = ruleData
		self._updateReferenceCycles()

	def _updateReferenceCycles(self) -> None:
		"""Disable the rules referring to themselves, directly or not.

		Such rules (#13) would otherwise recurse endlessly, or yield Results depending on
		the order of evaluation. They are disabled (no Result) as a whole, deterministically.
		References are resolved as by `resolveRule`, hence across layers.
		"""
		activeRules = {name: self.resolveRule(name) for name in self._rules}
		activeRules = {name: rule for name, rule in activeRules.items() if rule is not None}
		graph = buildDependencyGraph({name: rule.dump() for name, rule in activeRules.items()})
		inCycle = set()
		for component in findCycles(graph):
			inCycle.update(component)
			path = findCyclePath(graph, component[0])
			log.warning(
				f"WebModule {self.webModule.name!r}: Rules referring to themselves "
				f"through context criteria are disabled: {' → '.join(path or component)}",
			)
		for ruleLayers in self._rules.values():
			for rule in ruleLayers.values():
				rule.inReferenceCycle = activeRules.get(rule.name) is rule and rule.name in inCycle

	def _initLayer(self, layer, index):
		self._layers[layer] = {}
		if index is not None:
			# Insert the new layer at the given position (`dict` has no `move_to_end`)
			others = [name for name in self._layers if name != layer]
			order = others[:index] + [layer] + others[index:]
			self._layers = {name: self._layers[name] for name in order}
		self._layersIndex = {
			layerName: layerIndex for layerIndex, layerName in enumerate(self._layers.keys())
		}

	def loadRule(self, layer: str, name: str, data: Mapping[str, Any]) -> "Rule":
		if layer not in self._layers:
			self._initLayer(layer, None)
		rule = self._loadRule(layer, name, data)
		self._invalidRules.get(layer, {}).pop(name, None)
		self._updateReferenceCycles()
		return rule

	def _loadRule(self, layer: str, name: str, data: Mapping[str, Any]) -> "Rule":
		if data.get("name") != name:
			# Eg. rules converted from format 0.6 with a disambiguated key, such as
			# "Home (*marker)": The key is the identity of the rule within its layer.
			log.warning(
				f"WebModule {self.webModule.name!r} ({layer}): "
				f"Rule {data.get('name')!r} stored as {name!r}, renamed accordingly",
			)
			data = {**data, "name": name}
		rule = self.webModule.createRule(data)
		rule.layer = layer
		self._layers[layer][name] = rule
		self._rules.setdefault(name, {})[layer] = rule
		return rule

	def unload(self, layer):
		self._unload(layer)
		# Rules disabled by a cycle through the unloaded layer may be enabled again
		self._updateReferenceCycles()

	def _unload(self, layer):
		# Deleting by index while iterating skipped items and could raise `IndexError`
		self._results[:] = [result for result in self._results if result.rule.layer != layer]
		for ruleLayers in list(self._rules.values()):
			ruleLayers.pop(layer, None)
		self._layers.pop(layer, None)
		self._invalidRules.pop(layer, None)

	def removeRule(self, rule):
		self.removeResults(rule)
		# Only from its own layer: A homonym in another layer remains
		ruleLayers = self._rules.get(rule.name, {})
		ruleLayers.pop(rule.layer, None)
		if not ruleLayers:
			self._rules.pop(rule.name, None)
		self._layers[rule.layer].pop(rule.name, None)
		self._updateReferenceCycles()

	def getRules(self, layer=None):
		if layer not in (None, False):
			return tuple(self._layers[layer].values())
		return tuple([rule for ruleLayers in self._rules.values() for rule in reversed(ruleLayers.values())])

	def getDependents(self, name: str) -> dict["Rule", list[Reference]]:
		"""The rules referring to the given rule name, with their references to it.

		All the rules of all the layers are considered, including the overridden ones.
		"""
		rules = [rule for ruleLayers in self._rules.values() for rule in ruleLayers.values()]
		dependents = {}
		for rule in rules:
			refs = getDependents({rule.name: rule.dump()}, name).get(rule.name)
			if refs:
				dependents[rule] = refs
		return dependents

	def getActiveRules(self) -> tuple["Rule"]:
		"""The rules evaluated on the page: For each name, the rule of the topmost layer.

		A rule of a higher layer (eg. "user") overrides its homonym of a lower layer
		(eg. an add-on), which is then not evaluated. See also `resolveRule`.
		"""
		return tuple(rule for rule in (self.resolveRule(name) for name in self._rules) if rule is not None)

	def getRule(self, name, layer=None):
		"""The rule of this name in the given layer.

		With no layer (`None`), preferably the rule of the first layer other than "user",
		otherwise the rule of the topmost layer defining it (see `resolveRule`).
		With `False`, the rule of the last loaded layer defining it.
		"""
		ruleLayers = self._rules[name]
		if layer is None:
			for candidate in list(self._layers.keys()):
				if candidate != "user" or len(self._layers) == 1:
					if candidate in ruleLayers:
						return ruleLayers[candidate]
					break
			rule = self.resolveRule(name)
			if rule is None:
				raise LookupError({"name": name, "layer": layer})
			return rule
		if layer is not False:
			return ruleLayers[layer]
		try:
			return next(iter(reversed(ruleLayers.values())))
		except StopIteration:
			raise LookupError({"name": name, "layer": layer})

	def resolveRule(self, name: str) -> "Rule | None":
		"""The rule referred to by name (eg. from context criteria), or `None` if missing.

		This is the rule of the topmost layer defining this name: A rule of the "user"
		layer can refer to a rule of an add-on layer, and a rule overridden by a
		homonym in a higher layer is referred to through its override.

		Unlike `getRule`, it never raises: A reference to a missing rule (renamed,
		deleted, misspelled…) must not prevent the other rules from being evaluated.
		"""
		ruleLayers = self._rules.get(name)
		if not ruleLayers:
			return None
		layersIndex = self._layersIndex
		return max(ruleLayers.values(), key=lambda rule: layersIndex.get(rule.layer, -1))

	def reportRuleError(self, rule: "Rule", message: str) -> None:
		"""Log, once per WebModule load, an error preventing a rule from being evaluated."""
		if self._isNewRuleError(rule):
			log.warning(self._formatRuleError(rule, message))

	def _isNewRuleError(self, rule: "Rule") -> bool:
		"""Whether no error was reported yet for this rule since the WebModule was loaded."""
		key = (rule.layer, rule.name)
		if key in self._reportedRuleErrors:
			return False
		self._reportedRuleErrors.add(key)
		return True

	def _formatRuleError(self, rule: "Rule", message: str) -> str:
		return f"WebModule {self.webModule.name!r}, rule {rule.name!r} ({rule.layer}): {message}"

	def reportMissingReference(self, rule: "Rule", field: str, name: str) -> None:
		"""Log, once per WebModule load, a reference to a missing rule."""
		key = (rule.layer, rule.name, field, name)
		if key in self._reportedMissingReferences:
			return
		self._reportedMissingReferences.add(key)
		log.warning(
			f"WebModule {self.webModule.name!r}, rule {rule.name!r} ({rule.layer}), {field}: "
			f"Rule not found: {name!r}. Considered as not matched.",
		)

	def getResults(self) -> tuple["Result"]:
		"""Get the results for all the layers of this WebModule, excluding SubModules."""
		if not self.isReady:
			return []
		return tuple(self._results)

	def getAllResults(self) -> tuple["Result"]:
		"""Get the results for all the layers of this WebModule and all its SubModules."""
		if not self.isReady:
			return []
		return tuple(self._allResults)

	def getResultsByName(self, name, layer=None):
		return list(self.iterResultsByName(name, layer=layer))

	def iterResultsByName(self, name, layer=None):
		"""The results of the rules of this name, of the given layer or below.

		With no layer (`None` or `False`), the results of the rules of any layer.
		"""
		if not self.isReady:
			return
		layersIndex = self._layersIndex
		maxIndex = None if layer in (None, False) else layersIndex[layer]
		for result in self.getResults():
			rule = result.rule
			if rule.name == name and (maxIndex is None or layersIndex[rule.layer] <= maxIndex):
				yield result

	def iterMutatedControls(self, direction="next", offset=None):
		if self.parentZone is not None:
			raise RuntimeError("Supported on the root RuleManager only")
		for entry in (
			self._mutatedControlsByOffset if direction == "next" else reversed(self._mutatedControlsByOffset)
		):
			if offset is not None:
				if direction == "next":
					if entry.start <= offset:
						continue
				elif direction == "previous":
					if entry.start >= offset:
						continue
				elif direction == "up":
					if not (entry.start < offset <= entry.end):
						continue
				else:
					raise ValueError(
						f"Not supported: direction={direction}",
					)
			yield entry

	def getMutatedControl(self, controlId):
		if self.parentZone is not None:
			raise RuntimeError("Supported on the root RuleManager only")
		return self._mutatedControlsById.get(controlId)

	def removeResults(self, rule):
		# Deleting by index while iterating skipped items
		self._results[:] = [result for result in self._results if result.rule is not rule]

	def getActions(self) -> Mapping[str, str]:
		actions = builtinActions.copy()
		prefix = "action_"
		for key in dir(self.webModule):
			if key[: len(prefix)] == prefix:
				actionId = key[len(prefix) :]
				actionLabel = getattr(self.webModule, key).__doc__ or actionId
				# Prefix to denote custom action
				actionLabel = "*" + actionLabel
				actions.setdefault(actionId, actionLabel)
		return actions

	def getGlobalScript(self, gesture, caret=None, fromParent=False):
		if caret is None:
			ti = self._getTreeInterceptor()
			if ti is None:
				return None
			webModuleAtCaret = ti.webAccess.webModule
			if webModuleAtCaret is None:
				return None
			return webModuleAtCaret.ruleManager.getGlobalScript(gesture, caret=webModuleAtCaret)

		def gen():
			nonlocal caret
			for subMod in self.subModules.all():
				if subMod is not caret:
					yield partial(subMod.ruleManager.getGlobalScript, caret=caret, fromParent=True)
			for result in self.getResults():
				yield partial(result.getSpecialScript, scope=GestureScope.GLOBAL)
			if not fromParent and self.parentZone:
				parent = self.parentRuleManager
				if parent.webModule is not caret:
					yield partial(parent.getGlobalScript, caret=caret)

		for func in gen():
			script = func(gesture)
			if script:
				return script

	def _getTreeInterceptor(self):
		"""The TreeInterceptor this RuleManager has been updated against, if still alive.

		`None` until the first update by the scheduler (eg. right after the WebModule
		has been (re)loaded), while gestures can already be dispatched to `getScript`,
		possibly from another thread (eg. braille display keys from the I/O thread).
		"""
		nodeManager = self.nodeManager
		if nodeManager is None:
			return None
		return nodeManager.treeInterceptor

	def getLocalScript(self, gesture):
		ti = self._getTreeInterceptor()
		if ti is None:
			return None
		caret = ti.selection

		scripts = []
		for result in self.getResults():
			script = result.getSpecialScript(gesture, GestureScope.LOCAL, caret=caret)
			if script:
				scripts.append((result.context, script))

		if scripts:

			def sortKey(pair):
				ctx, _script = pair
				return ctx.endOffset - ctx.startOffset, ctx.startOffset

			scripts.sort(key=sortKey)
			return scripts[0][1]

	def _makeScriptOnceReady(self):
		"""Script resolving the gesture again once this RuleManager is up to date.

		Rather than reporting a rule as not found while an update is pending.
		"""

		def script(gesture):
			if not self.checkReady(catchUp=True):
				return
			func = self.getScript(gesture)
			if func is not None:
				func(gesture)

		return script

	def getScript(self, gesture):
		script = super().getScript(gesture)
		if script:
			return script
		script = self.getLocalScript(gesture)
		if script:
			return script
		for result in self.getResults():
			script = result.getScript(gesture)
			if script is not None:
				return script
		script = self.getGlobalScript(gesture)
		if script:
			return script
		if not self.isReady:
			if any(rule.getScript(gesture) is not None for rule in self.getActiveRules()):
				return self._makeScriptOnceReady()
			return None
		# Handle script_notFound fallback, for the rules actually evaluated
		# (a rule overridden by a homonym in a higher layer is not)
		for rule in self.getActiveRules():
			results = rule.getResults()
			if results:
				# The rule is found: Skip `script_notFound` (the gesture is bound only
				# on unmatched alternatives or disabled on matched ones).
				# Still trigger `script_notFoundLocally` when an active Result binds this
				# gesture in LOCAL scope (meaning caret is outside its region).
				if any(
					identifier in result._specialGestureMap.get(GestureScope.LOCAL, ())
					for result in results
					for identifier in gesture.normalizedIdentifiers
				):
					return rule.script_notFoundLocally
				continue
			func = rule.getScript(gesture)
			if func is not None:
				return func
		return None

	@property
	def hasMutatedControls(self) -> bool:
		return bool(self._mutatedControlsById)

	def getWebModuleForControlId(self, controlId):
		if self.parentZone is not None:
			raise RuntimeError("Supported on the root RuleManager only")
		if not self.isReady:
			return None
		if self.subModules.isEmpty:
			return self.webModule
		try:
			offset = self._controlIdToPosition[controlId]
		except KeyError:
			# Expected for objects not rendered in the VirtualBuffer (zero-length nodes,
			# descendants of combo boxes, lists, trees or of controls named from their content)
			# and for objects rendered since the last update.
			if controlId not in self._unknownControlIds:
				self._unknownControlIds.add(controlId)
				log.debug(f"Unknown controlId: {controlId}")
			# Raised on purpose, to distinguish from returning None meaning "Not Ready"
			raise
		webModule = self.subModules.atPosition(offset)
		if webModule is None:
			webModule = self.webModule
		return webModule

	def _get_isReady(self):
		return not (
			not self._ready
			or not self.nodeManager
			or not self.nodeManager.isReady
			or self.nodeManager.identifier != self.nodeManagerIdentifier
		)

	def _catchUp(self) -> bool:
		"""Update right away if only the update by the scheduler is pending.

		Once the document has been analyzed, the RuleManagers are not ready until
		the scheduler thread updates them. A script (main thread) can perform this
		update itself rather than failing, as `script_refreshResults` does.
		The lock serializes it with the scheduler, which then finds it already done.
		"""
		root = self.rootRuleManager
		nodeManager = root.nodeManager
		if nodeManager is None or nodeManager.updating or not nodeManager.isReady:
			return False
		root.update(nodeManager)
		return self.isReady

	def checkReady(self, catchUp=False):
		"""Report "Not ready" if this RuleManager is not up to date.

		With `catchUp`, the update is performed right away if only the update by the
		scheduler is pending. Only suitable before retrieving Results: Those of the
		previous update would then be stale.
		"""
		ready = self.isReady or (catchUp and self._catchUp())
		if not ready:
			playWebAccessSound("keyError")
			# Translators: Reported when attempting an action while WebAccess is not ready
			ui.message(_("Not ready"))
		return ready

	def cancelCheckAutoAction(self):
		"""Cancel the pending check for auto actions, including in SubModules."""
		try:
			self.timerCheckAutoAction.cancel()
		except AttributeError:
			pass
		self.timerCheckAutoAction = None
		for webModule in self.subModules.all():
			webModule.ruleManager.cancelCheckAutoAction()

	def terminate(self):
		self._ready = False
		self._webModule = None
		self.subModules.terminate()
		try:
			self.timerCheckAutoAction.cancel()
		except AttributeError:
			pass
		self.timerCheckAutoAction = None
		self._nodeManager = None
		self.clear()

	def clear(self):
		self._ready = False
		self._results.clear()
		self._allResults.clear()
		self._mutatedControlsById.clear()
		self._mutatedControlsByOffset.clear()
		self._controlIdToPosition.clear()
		self._unknownControlIds.clear()
		for rule in self.getRules():
			rule.resetResults()

	@logException
	def update(self, nodeManager=None, force=False):
		if self.webModule is None:
			# This instance has been terminated
			return
		with self.lock:
			if nodeManager is None:
				nodeManager = self.nodeManager
			else:
				self._nodeManager = weakref.ref(nodeManager)
			if nodeManager is None or not nodeManager.isReady:
				self._ready = False
				return False
			if not force and self.nodeManagerIdentifier == nodeManager.identifier:
				# Already updated: Keep the pending check for auto actions.
				self._ready = True
				return False
			self._ready = False
			try:
				self.timerCheckAutoAction.cancel()
			except AttributeError:
				pass
			self.timerCheckAutoAction = None
			self.nodeManagerIdentifier = nodeManager.identifier
			logTimeStart()
			self.clear()
			# Do not clear the other mappings in subModules to avoid reloading
			# modules that were already loaded on the last update.
			self.subModules._results.clear()

			# The sub-module to load is determined by each Result, as it can be
			# defined or cancelled by the alternative (Criteria) that matched.
			# Rules that may load a sub-module are processed first, so that the
			# content of sub-modules is excluded from the subsequent searches.
			def mayLoadSubModule(rule):
				return bool(rule.properties.subModule) or any(
					crit.properties.subModule for crit in rule.criteria
				)

			subModuleRules = [rule for rule in self.getActiveRules() if mayLoadSubModule(rule)]
			for rule in subModuleRules:
				results = rule.getResults()
				self._results.extend(results)
				self.subModules._results.extend(
					result
					for result in results
					if result.properties.subModule and self.subModules.canLoad(result)
				)
			if self.subModules._results:
				# Rules referenced by the above were evaluated before all the
				# sub-module zones were known, hence without excluding them.
				for rule in self.getRules():
					if rule not in subModuleRules:
						rule.resetResults()
			for rule in self.getActiveRules():
				if rule not in subModuleRules:
					self._results.extend(rule.getResults())

			def resultSortKey(result):
				# If two Results start at the same offset, sort first the widest
				return result.startOffset, -result.endOffset

			self._results.sort(key=resultSortKey)
			self._allResults.extend(self._results)

			for result in self._results:
				if not (isinstance(result, SingleNodeResult) and result.properties.mutation):
					continue
				if result.properties.mutation not in MUTATIONS:
					self.reportRuleError(
						result.rule,
						f"Unknown mutation: {result.properties.mutation!r}",
					)
					continue
				if result.properties.mutation not in MUTATIONS_BY_RULE_TYPE.get(result.rule.type, ()):
					self.reportRuleError(
						result.rule,
						f"Mutation {result.properties.mutation!r} not supported "
						f"for rule type {result.rule.type!r}",
					)
					continue
				controlId = result.node.controlIdentifier
				entry = self._mutatedControlsById.get(controlId)
				if entry is None:
					entry = MutatedControl(result)
					self._mutatedControlsById[controlId] = entry
					self._mutatedControlsByOffset.append(entry)
				else:
					entry.apply(result)
			self.subModules.update()
			self._allResults.sort(key=resultSortKey)
			if self is self.rootRuleManager:
				if self._mutatedControlsByOffset:
					self._mutatedControlsByOffset.sort(key=lambda m: m.start)
				if not self.subModules.isEmpty:
					self._controlIdToPosition = nodeManager.getControlIdToPosition()
			self._ready = True
			# Zone update check can be performed only once ready
			if self.zone is not None and (
				not self.zone.update()
				or not self.zone.containsTextInfo(
					nodeManager.treeInterceptor.makeTextInfo(textInfos.POSITION_CARET),
				)
			):
				self.zone = None
			# logTime("update marker", t)
			if self.isReady:
				webAppScheduler.scheduler.send(eventName="ruleManagerUpdated", ruleManager=self)
				self.timerCheckAutoAction = _CancellableCall(self.checkAutoAction)
				core.callLater(1000, self.timerCheckAutoAction)
				return True
			else:
				log.error("Not yet")
		return False

	def checkPageTitle(self):
		if self.webModule is None:
			# This instance has been terminated
			return
		title = self.getPageTitle()
		webModule = self.webModule
		if title != webModule.activePageTitle:
			webModule.activePageTitle = title
			webAppScheduler.scheduler.send(
				eventName="webModule",
				name="webModule_pageChanged",
				obj=title,
				webModule=webModule,
			)
			return True
		return False

	def checkAutoAction(self):
		# Runs on the main thread: Do not wait for an ongoing update, which
		# schedules a new check anyway.
		if not self.lock.acquire(blocking=False):
			return
		try:
			if self.webModule is None:
				# This instance has been terminated
				return
			if not self.isReady:
				return
			funcMoveto = None
			movetoRuleKey = None
			firstCancelSpeech = True
			seenIdentifiers = set()
			for result in self.getResults():
				if result.properties.autoAction:
					controlIdentifier = result.node.controlIdentifier
					seenIdentifiers.add(controlIdentifier)
					# check only 100 first characters
					start = result.startOffset
					text = result.ti.makeTextInfo(
						textInfos.offsets.Offsets(
							start,
							min(result.endOffset, start + 100),
						),
					).text
					autoActionName = result.properties.autoAction
					func = getattr(result, f"script_{autoActionName}", None)
					if func is None:
						log.error(
							f"In rule {result.rule.name!r}: Unknown Auto Action {autoActionName!r}",
						)
						continue
					lastText = self.triggeredIdentifiers.get(controlIdentifier)
					if lastText is None or text != lastText:
						self.triggeredIdentifiers[controlIdentifier] = text
						if autoActionName == "speak":
							playWebAccessSound("errorMessage")
						elif autoActionName == "moveto":
							# only if it's a new identifier
							if lastText is None and funcMoveto is None:
								ruleKey = (result.rule.layer, result.rule.name)
								if (
									ruleKey == self.lastAutoMoveto
									and time.time() - self.lastAutoMovetoTime < 4
								):
									# no autoMoveto of same rule before 4 seconds
									continue
								else:
									funcMoveto = func
									movetoRuleKey = ruleKey
							func = None
						if func:
							if firstCancelSpeech:
								speech.cancelSpeech()
								firstCancelSpeech = False
							try:
								queueHandler.queueFunction(
									queueHandler.eventQueue,
									func,
									None,
								)
							except Exception:
								log.exception(
									f'Error in rule "{result.rule.name}" while executing'
									f' autoAction "{autoActionName}"',
								)
			# Forget the controls no longer matched: If shown again, they trigger again.
			for controlIdentifier in self.triggeredIdentifiers.keys() - seenIdentifiers:
				del self.triggeredIdentifiers[controlIdentifier]
			if funcMoveto is not None:
				if firstCancelSpeech:
					speech.cancelSpeech()
					firstCancelSpeech = False
				self.lastAutoMoveto = movetoRuleKey
				self.lastAutoMovetoTime = time.time()
				queueHandler.queueFunction(
					queueHandler.eventQueue,
					funcMoveto,
					None,
				)
		finally:
			self.lock.release()

	def getPageTitle(self):
		with self.lock:
			if not self.isReady:
				return None
			return self._getPageTitle()

	def _getPageTitle(self):
		parts = [
			part
			for part in [
				self._getPageTitle1(),
				self._getPageTitle2(),
			]
			if part
		]
		return " - ".join(parts)

	def _getPageTitleResult(self, ruleType):
		# Do not rely on `_results`, partially filled while updating.
		results = [
			result
			for rule in self.getActiveRules()
			if rule.type == ruleType and not rule._computingResults
			for result in rule.getResults()
		]
		if results:
			return min(results, key=lambda result: result.startOffset)

	def _getPageTitle1(self):
		result = self._getPageTitleResult(ruleTypes.PAGE_TITLE_1)
		if result is not None:
			return result.value
		ti = self._getTreeInterceptor()
		if ti is None:
			return None
		return ti.webAccess.getWindowTitle()

	def _getPageTitle2(self):
		result = self._getPageTitleResult(ruleTypes.PAGE_TITLE_2)
		if result is not None:
			return result.value

	def getPageTypes(self):
		types = []
		with self.lock:
			if not self.isReady:
				return types
			for result in self.getResults():
				if result.rule.type == ruleTypes.PAGE_TYPE and result.rule.name not in types:
					types.append(result.rule.name)
			return types

	def _getIncrementalResult(
		self,
		caret: textInfos.offsets.OffsetsTextInfo,
		previous=False,
		relative=True,
		types=None,
		name=None,
		respectZone=False,
		honourSkip=True,
		predicate: "Callable[[Result], bool] | None" = None,
	):
		if honourSkip:
			caret = caret.copy()
			caret.expand(textInfos.UNIT_CHARACTER)
			skippedZones = []
			for result in self.getResults():
				rule = result.rule
				if not result.properties.skip or rule.type != ruleTypes.ZONE:
					continue
				zone = result.zone
				if not zone.containsTextInfo(caret):
					skippedZones.append(zone)
		# Including SubModules, also when restricted to the current zone (filtered below)
		results = self.rootRuleManager.getAllResults()
		caretOffset = caret._startOffset
		# Results starting at the same offset are sorted widest first: Those after (or
		# before) the last one moved to, if still at the caret, come next (or previous).
		currentIndex = None
		lastKey = self.rootRuleManager._lastMovetoKey
		if relative and lastKey is not None and lastKey[-1] == caretOffset:
			currentIndex = next(
				(
					index
					for index, result in enumerate(results)
					if result.startOffset == caretOffset and result._getNavigationKey() == lastKey
				),
				None,
			)
		indexedResults = list(enumerate(results))
		for index, result in reversed(indexedResults) if previous else indexedResults:
			rule = result.rule
			if types and rule.type not in types:
				continue
			if predicate is not None and not predicate(result):
				continue
			if name:
				if rule.name != name:
					continue
			elif honourSkip:
				if result.properties.skip:
					continue
				if any(zone for zone in skippedZones if zone.containsResult(result)):
					continue
			if (
				not relative
				or (not previous and caretOffset < result.startOffset)
				or (previous and caretOffset > result.startOffset)
				or (
					currentIndex is not None
					and caretOffset == result.startOffset
					and (index < currentIndex if previous else index > currentIndex)
				)
			) and (
				not (respectZone or (previous and relative))
				or not self.zone
				or (
					(not respectZone or self.zone.containsResult(result))
					# If respecting zone restriction or iterating backwards relative to the
					# caret position, avoid returning the current zone itself.
					and not self.zone.equals(result.zone)
				)
			):
				return result
		return None

	def getResultAtCaret(self):
		"""Includes Results from all WebModules active on the document"""
		return next(self.iterResultsAtCaret(), None)

	def iterResultsAtCaret(self):
		"""Includes Results from all WebModules active on the document"""
		ti = self._getTreeInterceptor()
		if ti is None:
			return
		info = ti.makeTextInfo(textInfos.POSITION_CARET)
		yield from self.iterResultsAtTextInfo(info)

	def iterResultsAtObject(self, obj):
		"""Includes Results from all WebModules active on the document"""
		try:
			info = obj.treeInterceptor.makeTextInfo(obj)
		except AttributeError:
			return
		yield from self.iterResultsAtTextInfo(info)

	def iterResultsAtTextInfo(self, info):
		"""Includes Results from all WebModules active on the document"""
		root = self.rootRuleManager
		if not root.isReady:
			return
		results = root.getAllResults()
		if not results:
			return
		if not isinstance(info, textInfos.offsets.OffsetsTextInfo):
			raise TypeError(f"Not supported {type(info)}")
		offset = info._startOffset
		for r in reversed(results):
			if r.startOffset <= offset <= r.endOffset:
				yield r

	def quickNav(
		self,
		previous=False,
		position=None,
		types=None,
		name=None,
		respectZone=False,
		honourSkip=True,
		cycle=True,
		quiet=False,
		predicate: "Callable[[Result], bool] | None" = None,
	):
		"""Move to the next (or previous) Result relative to `position` (default: the caret).

		`predicate`, if any, further restricts the candidate Results.
		"""
		if not self.checkReady(catchUp=True):
			return None

		if position is None:
			# Search first from the current caret position
			position = html.getCaretInfo()

		if position is None:
			playWebAccessSound("keyError")
			# Translators: Reported when attempting an action while WebAccess is not ready
			ui.message(_("Not ready"))
			return None

		# If not found after/before the current position, and cycle is True,
		# return the first/last result.
		for relative in (True, False) if cycle else (True,):
			result = self._getIncrementalResult(
				caret=position,
				previous=previous,
				relative=relative,
				types=types,
				name=name,
				respectZone=respectZone,
				honourSkip=honourSkip,
				predicate=predicate,
			)
			if result:
				if not relative:
					playWebAccessSound("loop")
					# Let the sound be heard before speaking, without blocking the main thread
					core.callLater(QUICK_NAV_SOUND_DELAY, result.script_moveto, None, fromQuickNav=True)
					return True
				break
		else:
			playWebAccessSound("keyError")
			if quiet:
				return False
			elif types == (ruleTypes.ZONE,):
				if self.zone:
					if previous:
						# Translator: Error message in quickNav (page up/down)
						msg = _("No previous zone")
					else:
						# Translator: Error message in quickNav (page up/down)
						msg = _("No next zone")
				else:
					# Translator: Error message in quickNav (page up/down)
					msg = _("No zone")
				core.callLater(QUICK_NAV_SOUND_DELAY, ui.message, msg)
				return False
			if name or predicate is not None:
				if cycle:
					# Translator: Error message in quickNav (page up/down)
					msg = _("No other result")
				elif previous:
					# Translator: Error message in quickNav (page up/down)
					msg = _("No previous result")
				else:
					# Translator: Error message in quickNav (page up/down)
					msg = _("No next result")
			elif cycle:
				# Translator: Error message in quickNav (page up/down)
				msg = _("No marker")
			elif previous:
				# Translator: Error message in quickNav (page up/down)
				msg = _("No previous marker")
			else:
				# Translator: Error message in quickNav (page up/down)
				msg = _("No next marker")
			if respectZone and self.zone:
				msg += " "
				# Translators: Complement to quickNav error message in zone.
				msg += _("in this zone.")
				msg += " "
				# Translators: Hint on how to cancel zone restriction.
				msg += _("Press escape to cancel zone restriction.")
			core.callLater(QUICK_NAV_SOUND_DELAY, ui.message, msg)
			return False
		result.script_moveto(None, fromQuickNav=True)
		return True

	def quickNavToNextLevel1(self):
		self.quickNav(types=(ruleTypes.ZONE,), honourSkip=False)

	def quickNavToPreviousLevel1(self):
		self.quickNav(previous=True, types=(ruleTypes.ZONE,), honourSkip=False)

	def quickNavToNextLevel2(self):
		self.quickNav(types=ruleTypes.ACTION_TYPES)

	def quickNavToPreviousLevel2(self):
		self.quickNav(previous=True, types=ruleTypes.ACTION_TYPES)

	def quickNavToNextLevel3(self):
		self.quickNav(
			types=ruleTypes.ACTION_TYPES,
			respectZone=True,
			honourSkip=False,
			cycle=False,
		)

	def quickNavToPreviousLevel3(self):
		self.quickNav(
			previous=True,
			types=ruleTypes.ACTION_TYPES,
			respectZone=True,
			honourSkip=False,
			cycle=False,
		)

	def quickNavToNextSame(self):
		name = self.lastMoveto
		if not name:
			wx.Bell()
			return
		self.quickNav(
			name=name,
			respectZone=True,
			honourSkip=False,
			cycle=False,
		)

	def quickNavToPreviousSame(self):
		name = self.lastMoveto
		if not name:
			wx.Bell()
			return
		self.quickNav(
			previous=True,
			name=name,
			respectZone=True,
			honourSkip=False,
			cycle=False,
		)


class SubModules(AutoPropertyObject):
	def __init__(self, ruleManager: RuleManager):
		self._ruleManager = weakref.ref(ruleManager)
		self._webModulesByNameAndIndex: Mapping[tuple[str, int, str], WebModule] = {}
		"""Ensure SubModules are not re-instanciated upon update
		"""
		self._webModulesByPosition: Mapping[tuple(int, int), WebModule] = {}
		self._results: Sequence[SingleNodeResult] = []
		"""Results for this WebModule that should load a SubModule (ie. `result.properties.subModule` is set)

		Used in `Criteria.iterResults` to not search for nested matches.
		"""

	def _get_ruleManager(self):
		return self._ruleManager()

	@property
	def isEmpty(self) -> bool:
		return not self._webModulesByPosition

	def all(self) -> Sequence["WebModule"]:
		return tuple(self._webModulesByPosition.values())

	def iterAll(self) -> Iterator["WebModule"]:
		"""Yield all loaded SubModules, including nested ones."""
		for webModule in tuple(self._webModulesByPosition.values()):
			yield webModule
			yield from webModule.ruleManager.subModules.iterAll()

	@logException
	def atPosition(self, offset) -> "WebModule":
		for (start, end), webModule in self._webModulesByPosition.items():
			if start <= offset < end:
				subModule = webModule.ruleManager.subModules.atPosition(offset)
				return subModule if subModule is not None else webModule

	def iterAtPosition(self, offset) -> Iterator["WebModule"]:
		"""Yield the SubModules at the given offset, from the outermost to the innermost."""
		for (start, end), webModule in tuple(self._webModulesByPosition.items()):
			if start <= offset < end:
				yield webModule
				yield from webModule.ruleManager.subModules.iterAtPosition(offset)
				return

	def iterPositions(self) -> Iterator[tuple[int, int]]:
		"""Yield the positions of all the SubModules, including nested ones."""
		for position, webModule in tuple(self._webModulesByPosition.items()):
			yield position
			yield from webModule.ruleManager.subModules.iterPositions()

	def canLoad(self, result: "SingleNodeResult") -> bool:
		"""Whether the SubModule of the given Result can be loaded, reporting why if not.

		The content of the Results whose SubModule cannot be loaded is searched by the
		rules of this WebModule, as if they did not define a SubModule.
		"""
		from ..webModuleHandler import getCatalog

		ruleManager = self.ruleManager
		name = result.properties.subModule
		# The names of this WebModule and of its enclosing ones, to prevent endless nesting
		mgr = ruleManager
		while mgr is not None:
			if mgr.webModule.name == name:
				ruleManager.reportRuleError(
					result.rule,
					f"Sub-module {name!r} not loaded, as it is this WebModule or an enclosing one",
				)
				return False
			mgr = mgr.parentRuleManager if mgr.parentZone is not None else None
		if not any(meta.get("name") == name for ref, meta in getCatalog()):
			ruleManager.reportRuleError(result.rule, f"Sub-module not found: {name!r}")
			return False
		return True

	@logException
	def update(self):
		from ..webModuleHandler import getWebModule

		webModulesByNameAndIndex = self._webModulesByNameAndIndex
		webModulesByPosition = self._webModulesByPosition
		previousByNameAndIndex = webModulesByNameAndIndex.copy()
		webModulesByNameAndIndex.clear()
		webModulesByPosition.clear()
		ruleManager = self.ruleManager
		rootRuleManager = ruleManager.rootRuleManager
		nodeManager = rootRuleManager.nodeManager
		mutatedControlsById = rootRuleManager._mutatedControlsById
		mutatedControlsByOffset = rootRuleManager._mutatedControlsByOffset
		loadedResults = []
		for result in self._results:
			name = result.properties.subModule
			# The sub-module might differ between updates, eg. if another alternative matched
			key = (result.rule.name, result.index, name)
			webModule = previousByNameAndIndex.get(key)
			if not webModule:
				webModule = getWebModule(name)
			else:
				webModule.ruleManager.parentZone.update(result=result)
			if not webModule:
				ruleManager.reportRuleError(result.rule, f"Sub-module not found: {name!r}")
				continue
			loadedResults.append(result)
			webModulesByNameAndIndex[key] = webModule
			webModulesByPosition[(result.startOffset, result.endOffset)] = webModule
			subRuleManager = webModule.ruleManager
			subRuleManager.parentZone = result.zone
			subRuleManager.update(nodeManager)
			ruleManager._allResults.extend(subRuleManager.getAllResults())
			mutatedControlsById.update(subRuleManager._mutatedControlsById)
			mutatedControlsByOffset.extend(subRuleManager._mutatedControlsByOffset)
		self._results[:] = loadedResults
		loaded = webModulesByNameAndIndex.values()
		for webModule in previousByNameAndIndex.values():
			if not any(webModule is other for other in loaded):
				# Releases its profiles: Not thread-safe
				wx.CallAfter(webModule.terminate)

	def terminate(self):
		self._ruleManager = None
		for webModule in self._webModulesByNameAndIndex.values():
			webModule.terminate()
		self._results.clear()
		self._webModulesByNameAndIndex.clear()
		self._webModulesByPosition.clear()


class CustomActionDispatcher:
	"""
	Execute a custom action, eventually overriding a standard action.
	"""

	def __init__(self, actionId, standardFunc):
		self.actionId = actionId
		self.standardFunc = standardFunc
		self.instance = None

	def __get__(self, obj, type=None):
		if obj is None:
			return self
		bound = CustomActionDispatcher(self.actionId, self.standardFunc)
		bound.instance = weakref.ref(obj)  # Avoid cyclic references (cf. NVDA #11499)
		return bound

	def __getattribute__(self, name):
		# Pass functions attributes such as __doc__, __name__,
		# category, ignoreTreeInterceptorPassThrough or resumeSayAllMode.
		# Note: scriptHandler.executeScript looks at script.__func__ to
		# prevent recursion.
		if name not in (
			"__call__",
			"__class__",
			"__get__",
			"actionId",
			"getCustomFunc",
			"instance",
			"standardFunc",
		):
			funcs = []
			if self.instance is not None:
				instance = self.instance()
				if instance is None:
					# The bound instance has been terminated.
					return object.__getattribute__(self, name)
				if instance:
					funcs.append(self.getCustomFunc())
			funcs.append(self.standardFunc)
			for func in funcs:
				if not func:
					continue
				try:
					return getattr(func, name)
				except AttributeError:
					pass
		return object.__getattribute__(self, name)

	def __call__(self, *args, **kwargs):
		if self.instance is not None:
			instance = self.instance()
			if instance is None:
				# The bound instance has been terminated.
				return
			args = (instance,) + args
			func = self.getCustomFunc()
			if func:
				if self.standardFunc:
					kwargs["script"] = self.standardFunc.__get__(instance)
			else:
				func = self.standardFunc
		else:
			func = self.standardFunc
		if not func:
			raise NotImplementedError
		func(*args, **kwargs)

	def getCustomFunc(self):
		if self.instance is None:
			return None
		instance = self.instance()
		if instance is None:
			# The bound instance has been terminated
			return None
		webModule = instance.rule.ruleManager.webModule
		return getattr(webModule, f"action_{self.actionId}", None)


_customActionsClasses = weakref.WeakKeyDictionary()


def getCustomActionsClass(resultClass, webModuleClass):
	"""The subclass of `resultClass` dispatching the custom actions of `webModuleClass`.

	The dispatchers must be class attributes, as `ScriptableObject.bindGesture` looks
	up scripts on the class, but they must not leak to the Results of other WebModules.
	"""
	classes = _customActionsClasses.setdefault(webModuleClass, {})
	cls = classes.get(resultClass)
	if cls is None:
		prefix = "action_"
		attrs = {}
		for key in dir(webModuleClass):
			if key.startswith(prefix):
				actionId = key[len(prefix) :]
				scriptAttrName = f"script_{actionId}"
				attrs[scriptAttrName] = CustomActionDispatcher(
					actionId,
					getattr(resultClass, scriptAttrName, None),
				)
		if attrs:
			cls = type(resultClass)(resultClass.__name__, (resultClass,), attrs)
		else:
			cls = resultClass
		classes[resultClass] = cls
	return cls


class Result(ScriptableObject):
	def __init__(self, criteria, context, index):
		super().__init__()
		self._criteria = weakref.ref(criteria)
		self.context: textInfos.offsets.Offsets = context
		self.index = index
		self.properties = criteria.properties
		rule = criteria.rule
		self._rule = weakref.ref(rule)
		self.zone = Zone(self) if rule.type == ruleTypes.ZONE else None
		self._specialGestureMap = {}
		webModule = rule.ruleManager.webModule
		self.__class__ = getCustomActionsClass(type(self), type(webModule))

		for gestureId, (scope, action) in criteria.getEffectiveGestures().items():
			if scope is GestureScope.NORMAL:
				try:
					self.bindGesture(gestureId, action)
				except Exception:
					# Eg. a custom action no longer defined in the Python code of the WebModule
					log.exception(
						f"Could not bind {gestureId!r} to action {action!r}"
						f" for {webModule.name} / {rule.name}",
					)
			else:
				self.bindSpecialGesture(gestureId, scope, action)

	def __bool__(self):
		return bool(self.rule)

	def __lt__(self, other):
		try:
			return self.startOffset < other.startOffset
		except AttributeError as e:
			raise TypeError(
				f"'<' not supported between instances of '{type(self)}' and '{type(other)}'",
			) from e

	def __repr__(self):
		try:
			return f"<{type(self).__name__} of {self.rule.name!r} at {self.startOffset, self.endOffset}>"
		except Exception:
			log.debug("Cannot represent the Result", exc_info=True)
			return super().__repr__()

	def _get_criteria(self):
		return self._criteria()

	def _get_label(self):
		return self.properties.customName or self.rule.name

	def _get_name(self):
		return self.rule.name

	def _get_rule(self):
		return self._rule()

	def _get_ti(self):
		return self.rule.ruleManager._getTreeInterceptor()

	def _get_value(self):
		customValue = self.properties.customValue
		if customValue:
			return customValue
		raise NotImplementedError

	def _get_startOffset(self):
		raise NotImplementedError

	def _get_endOffset(self):
		raise NotImplementedError

	def script_moveto(self, gesture, fromQuickNav=False, fromSpeak=False):
		rule = self.rule
		if not rule.ruleManager.checkReady():
			return
		if fromSpeak:
			speech.speakMessage(
				# Translators: Speak rule name on "Move to" action
				_("Move to {ruleName}").format(
					ruleName=self.label,
				),
			)
		elif self.properties.sayName:
			speech.speakMessage(self.label)
		treeInterceptor = self.ti
		if not treeInterceptor or not treeInterceptor.isReady:
			return
		treeInterceptor.passThrough = self.properties.formMode
		browseMode.reportPassThrough.last = treeInterceptor.passThrough
		if self.zone:
			rule.ruleManager.zone = self.zone
			# Ensure the focus does not remain on a control out of the zone
			treeInterceptor.rootNVDAObject.setFocus()
		else:
			for result in reversed(rule.ruleManager.getResults()):
				zone = result.zone
				if zone is None:
					continue
				if zone.containsResult(self):
					rule.ruleManager.zone = zone
					break
			else:
				rule.ruleManager._set_zone(rule.ruleManager.parentZone, force=True)
		self.moveto()
		# Refetch the position in case some dynamic content has shrunk as we left it.
		info = treeInterceptor.selection.copy()
		if not treeInterceptor.passThrough:
			info.expand(textInfos.UNIT_LINE)
			speech.speakTextInfo(
				info,
				unit=textInfos.UNIT_LINE,
				reason=controlTypes.OutputReason.CARET,
			)
			return
		focusObject = api.getFocusObject()
		try:
			resultObject = self.getTextInfo().NVDAObjectAtStart
		except Exception:
			log.debug("Cannot get the object of the Result", exc_info=True)
			resultObject = None
		if resultObject == focusObject and focusObject is not None:
			focusObject.reportFocus()

	def script_sayall(self, gesture, fromQuickNav=False):
		if not self.rule.ruleManager.checkReady():
			return
		speech.cancelSpeech()
		if self.properties.sayName:
			speech.speakMessage(self.label)
		treeInterceptor = self.ti
		speechMode = speech.getState().speechMode
		try:
			speech.setSpeechMode(speech.SpeechMode.off)
			treeInterceptor.passThrough = False
			browseMode.reportPassThrough.last = treeInterceptor.passThrough
			self.select()  # FIXME: Shouldn't we move instead?
			html.speakLine()
			api.processPendingEvents()
		except Exception:
			log.exception("Error during script_sayall")
			return
		finally:
			speech.setSpeechMode(speechMode)
		speech.sayAll.SayAllHandler.readText(
			speech.sayAll.CURSOR.CARET,
		)

	def script_activate(self, gesture):
		rule = self.rule
		if not rule.ruleManager.checkReady():
			return
		treeInterceptor = self.ti
		if self.properties.sayName:
			speech.speakMessage(self.label)
		self.activate()
		# Let the activation produce its events before choosing the mode,
		# without blocking the main thread
		core.callLater(100, self._afterActivate, treeInterceptor, self.properties.formMode)

	@staticmethod
	def _afterActivate(treeInterceptor, formMode):
		api.processPendingEvents()
		treeInterceptor.passThrough = formMode
		browseMode.reportPassThrough.last = treeInterceptor.passThrough

	def script_speak(self, gesture):
		repeat = scriptHandler.getLastScriptRepeatCount() if gesture is not None else 0
		if repeat == 0:
			parts = []
			if self.properties.sayName:
				parts.append(self.label)
			parts.append(self.value)
			msg = " - ".join(parts)
			wx.CallAfter(ui.message, msg)
		else:
			self.script_moveto(None, fromSpeak=True)

	def script_movetoNext(self, gesture):
		self.movetoSibling(gesture)

	def script_movetoPrevious(self, gesture):
		self.movetoSibling(gesture, previous=True)

	def getBinding(self, gesture) -> "tuple[GestureScope, str] | None":
		"""The scope and action the given gesture is bound to for this Result, if any."""
		gestures = self.criteria.getEffectiveGestures()
		for identifier in gesture.normalizedIdentifiers:
			binding = gestures.get(identifier)
			if binding is not None:
				return binding
		return None

	def movetoSibling(self, gesture, previous=False):
		"""Move to the next (or previous) Result of the same rule, relative to the caret.

		Wraps around, as quick navigation does. When triggered by a gesture, only the
		Results binding it to the same action in the same scope are candidates (an
		alternative may disable it or announce it as unavailable), restricted to the
		same context when in local scope.
		"""
		rule = self.rule
		binding = self.getBinding(gesture) if gesture is not None else None
		context = self.context

		def predicate(result):
			if result.rule is not rule:
				return False
			if binding is None:
				return True
			if result.getBinding(gesture) != binding:
				return False
			if binding[0] is GestureScope.LOCAL:
				return (result.context.startOffset, result.context.endOffset) == (
					context.startOffset,
					context.endOffset,
				)
			return True

		rule.ruleManager.quickNav(
			previous=previous,
			honourSkip=False,
			predicate=predicate,
		)

	def script_unavailable(self, gesture):
		if self.properties.sayName:
			# Translators: Announced when pressing a gesture bound to the unavailable action with "Speak rule name" enabled
			msg = _("{rule}: Not available here").format(rule=self.label)
		else:
			# Translators: Announced when pressing a gesture bound to the unavailable action
			msg = _("Not available here")
		ui.message(msg)

	def script_mouseMove(self, gesture):
		rule = self.rule
		if not rule.ruleManager.checkReady():
			return
		if self.properties.sayName:
			speech.speakMessage(self.label)
		treeInterceptor = self.ti
		treeInterceptor.passThrough = self.properties.formMode
		browseMode.reportPassThrough.last = treeInterceptor.passThrough
		self.select()
		self.mouseMove()

	def bindSpecialGesture(self, gestureId, scope, action):
		try:
			attrName = f"script_{action}"
			func = getattr(self.__class__, attrName)
			normalizedId = inputCore.normalizeGestureIdentifier(gestureId)
			self._specialGestureMap.setdefault(scope, {})[normalizedId] = func
		except Exception:
			log.exception(
				f"Could not bind to action {action} for {self.rule.ruleManager.webModule.name} / {self.rule.name}",
			)

	def getSpecialScript(self, gesture, scope, caret: textInfos.offsets.Offsets = None):
		gestureMap = self._specialGestureMap.get(scope)
		if not gestureMap:
			return None
		if scope is GestureScope.LOCAL:
			if caret is None:
				raise ValueError(f"caret is mandatory for {scope}")
			ctx = self.context
			if ctx is None or not (ctx.startOffset <= caret._startOffset < ctx.endOffset):
				return None
		for identifier in gesture.normalizedIdentifiers:
			try:
				# Convert to instance method.
				return gestureMap[identifier].__get__(self, self.__class__)
			except KeyError:
				continue

	def activate(self):
		self.ti._activatePosition(info=self.getTextInfo())

	def containsNode(self, node):
		raise NotImplementedError

	def containsResult(self, result):
		return self.startOffset <= result.startOffset and self.endOffset >= result.endOffset

	def getDisplayString(self):
		return " ".join(
			[self.name]
			+ [
				inputCore.getDisplayTextForGestureIdentifier(identifier)[1]
				for identifier in list(self._gestureMap.keys())
			],
		)

	def getText(self):
		return self.getTextInfo().text

	def getTextInfo(self):
		return self.ti.makeTextInfo(
			textInfos.offsets.Offsets(self.startOffset, self.endOffset),
		)

	def mouseMove(self):
		obj = self.getTextInfo().NVDAObjectAtStart
		try:
			(left, top, width, height) = obj.location
		except Exception:
			log.debug("Cannot get the object location", exc_info=True)
			# Translators: Announced when failing to move the mouse to the Result
			ui.message(_("Unable to determine mouse target location"))
			return
		x = left + (width // 2)
		y = top + (height // 2)
		winUser.setCursorPos(x, y)
		mouseHandler.executeMouseMoveEvent(x, y)

	def _getNavigationKey(self):
		"""Identifies this Result across updates, ending with its start offset."""
		rule = self.rule
		return (weakref.ref(rule.ruleManager), rule.layer, rule.name, self.index, self.startOffset)

	def moveto(self):
		rule = self.rule
		rule.ruleManager.lastMoveto = rule.name
		rule.ruleManager.rootRuleManager._lastMovetoKey = self._getNavigationKey()
		info = self.getTextInfo()
		info.collapse()
		self.ti.selection = info

	def select(self):
		self.ti.selection = self.getTextInfo()


class SingleNodeResult(Result):
	def __init__(self, criteria, node, context, index):
		self._node = weakref.ref(node)
		super().__init__(criteria, context, index)

	def _get_node(self):
		return self._node()

	def _get_value(self):
		return self.properties.customValue or self.getText()

	def _get_startOffset(self):
		return self.node.offset

	def _get_endOffset(self):
		node = self.node
		return node.offset + node.size

	def containsNode(self, node):
		return node in self.node


class DualNodeResult(SingleNodeResult):
	def __init__(self, criteria, startNode, endNode, context, index):
		self._endNode = weakref.ref(endNode)
		super().__init__(criteria, startNode, context, index)

	def _get_endOffset(self):
		node = self.endNode
		return node.offset + node.size

	def _get_endNode(self):
		return self._endNode()

	def containsNode(self, node):
		for part in self.node.getNodeSpan(self.endNode):
			if node == part or node in part:
				return True
		return False


class Selector(AutoPropertyObject):
	def __init__(self, criteria, data):
		super().__init__()
		self._criteria = weakref.ref(criteria)
		self.load(data)

	def _get_criteria(self):
		return self._criteria()

	def load(self, data):
		data = data.copy()
		self.contextPageTitle = data.pop("contextPageTitle", None)
		self.contextPageType = data.pop("contextPageType", None)
		self.contextParent = data.pop("contextParent", None)
		self.text = data.pop("text", None)
		self.role = data.pop("role", None)
		self.tag = data.pop("tag", None)
		self.id = data.pop("id", None)
		self.className = data.pop("className", None)
		self.states = data.pop("states", None)
		self.src = data.pop("src", None)
		self.url = data.pop("url", None)
		self.relativePath = data.pop("relativePath", None)
		self.index = data.pop("index", None)
		self.mode = SearchMode(data.pop("mode", None) or SearchMode.SIMPLE.value)
		self.css = data.pop("css", None)
		if data:
			raise ValueError(
				"Unexpected attribute" + ("s" if len(data) > 1 else "") + ": " + ", ".join(list(data.keys())),
			)

	def dump(self):
		data = {}

		def setIfNotDefault(key: str, value: Any, default: Any = None):
			if value != default:
				data[key] = value

		def setIfNotNoneOrEmptyString(key: str, value: str):
			if value and value.strip():
				data[key] = value

		setIfNotNoneOrEmptyString("contextPageTitle", self.contextPageTitle)
		setIfNotNoneOrEmptyString("contextPageType", self.contextPageType)
		setIfNotNoneOrEmptyString("contextParent", self.contextParent)
		setIfNotNoneOrEmptyString("text", self.text)
		setIfNotDefault("role", self.role)
		setIfNotNoneOrEmptyString("tag", self.tag)
		setIfNotNoneOrEmptyString("id", self.id)
		setIfNotNoneOrEmptyString("className", self.className)
		setIfNotNoneOrEmptyString("states", self.states)
		setIfNotNoneOrEmptyString("src", self.src)
		setIfNotNoneOrEmptyString("url", self.url)
		setIfNotNoneOrEmptyString("relativePath", self.relativePath)
		setIfNotDefault("index", self.index)
		setIfNotDefault("mode", self.mode.value, SearchMode.SIMPLE.value)
		setIfNotNoneOrEmptyString("css", self.css)

		return data

	def checkContextPageTitle(self):
		"""
		Check whether the current page satisfies `contextPageTitle`.

		A leading '!' negates the match.
		A leading '\' escapes the first character to allow for a literal
		match.

		No further unescaping is performed past the first character.
		"""
		expr = (self.contextPageTitle or "").strip()
		if not expr:
			return True
		if expr[0] == "!":
			exclude = True
			expr = expr[1:]
		else:
			exclude = False
		expr = expr.removeprefix("\\")
		# TODO: contextPageTitle: Handle '1:' and '2:' prefixes
		# TODO: contextPageTitle: Handle '*' partial match
		candidate = self.criteria.rule.ruleManager._getPageTitle()
		if expr == candidate:
			return not exclude
		return exclude

	def checkContextPageType(self):
		"""
		Check whether the current page satisfies `contextPageType`.

		A boolean expression of rule names (see `references`), each satisfied if the
		rule has Results. A reference to a missing rule is considered as not matched.
		"""
		rule = self.criteria.rule
		mgr = rule.ruleManager

		def isSatisfied(name):
			cptRule = mgr.resolveRule(name)
			if cptRule is None:
				mgr.reportMissingReference(rule, "contextPageType", name)
				return False
			return bool(cptRule.getResults())

		try:
			return evaluateContext(self.contextPageType, isSatisfied)
		except ValueError as e:
			# Eg. a syntax error in an expression saved by hand
			mgr.reportRuleError(rule, f"Invalid contextPageType: {e}")
			return False

	def iterMatches(self) -> Tuple["nodeHandler.NodeField", textInfos.offsets.Offsets]:

		def iterResultsNodes(results):
			for result in results:
				if isinstance(result, DualNodeResult):
					yield from result.node.getNodeSpan(result.endNode)
				elif isinstance(result, SingleNodeResult):
					yield result.node
				else:
					log.warning(f"Not supported in contextParent: {result}")

		criteria = self.criteria
		properties = criteria.properties
		rule = criteria.rule
		mgr = rule.ruleManager
		if not self.checkContextPageTitle():
			return
		if not self.checkContextPageType():
			return
		# Handle contextParent
		rootNodes = set()  # Set of possible parent nodes
		excludedNodes = set()  # Set of excluded parent nodes
		multipleContext = None  # Will be later set to either `True` or `False`
		# A reference to a missing rule is considered as not matched
		try:
			terms = parseContextExpression(self.contextParent)
		except ValueError as e:
			# Eg. a syntax error in an expression saved by hand, or `ContextNotSupported`
			mgr.reportRuleError(rule, f"Invalid contextParent: {e}")
			return
		for term in terms:
			exclude = term.negated
			altRootNodes = set()
			for name in term.names:
				parentRule = mgr.resolveRule(name)
				if parentRule is None:
					mgr.reportMissingReference(rule, "contextParent", name)
					continue
				results = parentRule.getResults()
				if not exclude and results:
					if any(r.properties.multiple for r in results):
						if multipleContext is None:
							multipleContext = True
					else:
						multipleContext = False
				if results:
					nodes = iterResultsNodes(results)
					if exclude:
						excludedNodes.update(nodes)
					else:
						altRootNodes.update(nodes)
			if not exclude and not altRootNodes:
				return
			if exclude:
				continue
			if not rootNodes:
				rootNodes = altRootNodes
				continue
			newRootNodes = set()
			for node1 in rootNodes:
				for node2 in altRootNodes:
					node = nodeHandler.NodeField.getDeepest(node1, node2)
					if node is not None:
						newRootNodes.add(node)
			if not newRootNodes:
				return
			rootNodes = newRootNodes
		try:
			kwargs = dict(
				_compileSelectorSearchKwargs(
					self.text,
					self.role,
					self.tag,
					self.id,
					self.className,
					self.states,
					self.src,
					self.url,
					self.relativePath,
				),
			)
		except ValueError as e:
			# Eg. a syntax error in an expression saved by hand
			mgr.reportRuleError(rule, f"Invalid criteria: {e}")
			return
		if self.mode is SearchMode.SAME_NODE:
			kwargs["sameNode"] = True
		elif self.mode is SearchMode.CSS:
			from ..cssSelectors import CssSyntaxError, getCompiledSelector

			try:
				kwargs["matcher"] = getCompiledSelector(self.css or "")
			except CssSyntaxError as e:
				mgr.reportRuleError(rule, f"Invalid CSS selector {self.css!r}: {e}")
				return
		excludedNodes.update(iterResultsNodes(mgr.subModules._results))
		if excludedNodes:
			kwargs["exclude"] = excludedNodes
		if self.index == 0:
			mgr.reportRuleError(rule, "Invalid index: 0")
			return
		mainNode = mgr.nodeManager.mainNode
		if not rootNodes:
			parentZone = mgr.parentZone
			if parentZone is not None:
				rootNodes = (parentZone.result.node,)
			else:
				rootNodes = (mainNode,)
		elif len(rootNodes) > 1:
			rootNodes = sorted(rootNodes, key=lambda n: n.offset)

		def getContext(root):
			if root is mainNode:
				return None
			return textInfos.offsets.Offsets(
				startOffset=root.offset,
				endOffset=root.offset + root.size,
			)

		if self.index is not None and self.index < 0:
			if multipleContext:
				for root in rootNodes:
					nodes = root.searchNode(limit=None, **kwargs)
					try:
						node = nodes[self.index]
					except IndexError:
						continue
					yield node, getContext(root)
				return
			if len(rootNodes) == 1:
				root = rootNodes[0] if isinstance(rootNodes, (tuple, list)) else next(iter(rootNodes))
				nodes = root.searchNode(limit=None, **kwargs)
				try:
					node = nodes[self.index]
				except IndexError:
					return
				yield node, getContext(root)
				return
			matches = [(node, root) for root in rootNodes for node in root.searchNode(limit=None, **kwargs)]
			try:
				node, root = matches[self.index]
			except IndexError:
				return
			yield node, getContext(root)
			return

		limit = None
		if not properties.multiple:
			limit = self.index or 1  # 1-based

		index = 0
		for root in rootNodes:
			rootLimit = limit
			if multipleContext:
				index = 0
			for node in root.searchNode(limit=rootLimit, **kwargs):
				index += 1  # 1-based
				if self.index:
					if index < self.index:
						continue
					elif index > self.index:
						break
				if limit is not None and not multipleContext:
					limit -= 1
				yield node, getContext(root)
				if not properties.multiple and not multipleContext:
					return


class Criteria(ScriptableObject):
	def __init__(self, rule, data):
		super().__init__()
		self._rule = weakref.ref(rule)
		self.nodeSelector: Selector = None
		self.startSelector: Selector = None
		self.endSelector: Selector = None
		self.gestures = {}
		self.disabledGestures: set[str] = set()
		"""Identifiers of the Rule level gestures disabled for this alternative."""
		self.properties = CriteriaProperties(self)
		self.load(data)

	def _get_rule(self):
		return self._rule()

	def load(self, data):
		data = data.copy()
		self.name = data.pop("name", None)
		self.comment = data.pop("comment", None)
		selector = data.pop("selector", {})
		if len(selector) == 2 and "start" in selector and "end" in selector:
			self.startSelector = Selector(self, selector["start"])
			self.endSelector = Selector(self, selector["end"])
		else:
			self.nodeSelector = Selector(self, selector)
		# A `null` binding disables the Rule level binding for this alternative
		bindings, self.disabledGestures = splitGestures(data.pop("gestures", {}))
		self.gestures = {
			gestureId: (GestureScope(scopeName), action)
			for gestureId, (scopeName, action) in bindings.items()
		}
		self.properties.load(data.pop("properties", {}))
		if data:
			raise ValueError(
				"Unexpected attribute" + ("s" if len(data) > 1 else "") + ": " + ", ".join(list(data.keys())),
			)

	def dump(self):
		data = {}

		def setIfNotDefault(key, value, default=None):
			if value != default:
				data[key] = value

		def setIfNotNoneOrEmptyString(key, value):
			if value and value.strip():
				data[key] = value

		setIfNotNoneOrEmptyString("name", self.name)
		setIfNotNoneOrEmptyString("comment", self.comment)
		if self.nodeSelector is not None:
			data["selector"] = self.nodeSelector.dump()
		else:
			data["selector"] = {
				"start": self.startSelector.dump(),
				"end": self.endSelector.dump(),
			}
		gestures = joinGestures(
			{gestureId: (scope.value, actionId) for gestureId, (scope, actionId) in self.gestures.items()},
			self.disabledGestures,
		)
		setIfNotDefault("gestures", gestures, {})
		setIfNotDefault("properties", self.properties.dump(), {})

		return data

	def getEffectiveGestures(self) -> dict[str, tuple[GestureScope, str]]:
		"""The gesture bindings applying to the Results of this alternative.

		Merges the Rule and Criteria level bindings, the latter replacing the former,
		and omits the Rule level bindings disabled for this alternative.
		Keyed by normalized gesture identifier.
		"""
		return getEffectiveGestures(
			self.rule.gestures,
			self.gestures,
			self.disabledGestures,
			normalize=inputCore.normalizeGestureIdentifier,
		)

	def iterResults(self):
		rule = self.rule
		if self.nodeSelector is not None:
			for index, (node, context) in enumerate(self.nodeSelector.iterMatches()):
				yield rule.createResult(self, node, context, index)
			return
		starts = tuple(self.startSelector.iterMatches())
		ends = tuple(self.endSelector.iterMatches())
		if len(starts) != len(ends):
			return
		matches = tuple(zip(starts, ends))
		if any(start[0].offset > end[0].offset for (start, end) in matches):
			return
		for index, (start, end) in enumerate(matches):
			startNode, startContext = start
			endNode, endContext = end
			context = None
			if startContext is not None:
				context = textInfos.offsets.Offsets(startContext.startOffset, startContext.endOffset)
				if endContext is not None:
					context.endOffset = endContext.endOffset
			yield rule.createResult(self, (startNode, endNode), context, index)

	def script_notFound(self, gesture):
		speech.speakMessage(
			_("{criteriaName} not found").format(
				criteriaName=self.name,
			),
		)


class Rule(ScriptableObject):
	def __init__(self, ruleManager, data):
		super().__init__()
		self.layer = None
		self._ruleManager = weakref.ref(ruleManager)
		self._results = None
		self._computingResults = False
		self.inReferenceCycle = False
		"""Whether this rule refers to itself, directly or not (see `RuleManager._updateReferenceCycles`)."""
		self.alternativesMode = AlternativesMode.FIRST
		self.gestures = {}
		self.disabledGestures: set[str] = set()
		"""Identifiers of the disabled (`null`) gestures at Rule level."""
		self.properties = RuleProperties(self)
		self.load(data)

	def _get_label(self):
		return self.properties.customName or self.name

	def _get_ruleManager(self):
		return self._ruleManager()

	def dump(self):

		def setIfNotDefault(key, value, default=None):
			if value != default:
				data[key] = value

		def setIfNotNoneOrEmptyString(key, value):
			if value and value.strip():
				data[key] = value

		data = {}
		data["name"] = self.name
		data["type"] = self.type
		setIfNotNoneOrEmptyString("comment", self.comment)
		gestures = joinGestures(
			{gestureId: (scope.value, actionId) for gestureId, (scope, actionId) in self.gestures.items()},
			self.disabledGestures,
		)
		setIfNotDefault("gestures", gestures, {})
		if self.criteria:
			items = data["criteria"] = []
			for criteria in self.criteria:
				items.append(criteria.dump())
		setIfNotDefault("alternativesMode", self.alternativesMode.value, AlternativesMode.FIRST.value)
		setIfNotDefault("properties", self.properties.dump(), {})

		return data

	def load(self, data):
		data = data.copy()
		self.name = data.pop("name")
		self.type = data.pop("type")
		self.comment = data.pop("comment", None)
		self.criteria = [Criteria(self, criteria) for criteria in data.pop("criteria", [])]
		self.alternativesMode = AlternativesMode(
			data.pop("alternativesMode", AlternativesMode.FIRST.value),
		)
		bindings, self.disabledGestures = splitGestures(data.pop("gestures", {}))
		self.gestures = {
			gestureId: (GestureScope(scopeName), action)
			for gestureId, (scopeName, action) in bindings.items()
		}
		self.properties.load(data.pop("properties", {}))
		if data:
			raise ValueError(
				"Unexpected attribute" + ("s" if len(data) > 1 else "") + ": " + ", ".join(list(data.keys())),
			)
		self.bindGestures(
			{
				gestureId: ("notFoundLocally" if scope is GestureScope.LOCAL else "notFound")
				for gestureId, (scope, action) in ChainMap(
					self.gestures,
					*(crit.gestures for crit in self.criteria),
				).items()
			},
		)

	def createResult(self, criteria, position, context, index):
		if isinstance(position, tuple):
			assert len(position) == 2
			return DualNodeResult(criteria, *position, context, index)
		else:
			return SingleNodeResult(criteria, position, context, index)

	def resetResults(self):
		self._results = None

	def getDisplayString(self):
		return " ".join(
			[self.name]
			+ [
				inputCore.getDisplayTextForGestureIdentifier(identifier)[1]
				for identifier in list(self._gestureMap.keys())
			],
		)

	def script_notFound(self, gesture):
		speech.speakMessage(
			_("{ruleName} not found").format(
				ruleName=self.label,
			),
		)

	def script_notFoundLocally(self, gesture):
		speech.speakMessage(
			_("{ruleName} not found locally").format(
				ruleName=self.label,
			),
		)

	def getResults(self):
		if self._results is None:
			if self.inReferenceCycle:
				# Reported upon load
				self._results = []
			elif self._computingResults:
				# This rule refers to itself, directly or not, through context criteria (#13).
				# Should have been detected upon load: Defensive guard against endless recursion.
				self.ruleManager.reportRuleError(self, "Reference cycle, considered as not matched")
				return []
			else:
				self._computingResults = True
				try:
					self._results = self._getResults()
				except Exception:
					# Do not prevent the other rules from being evaluated
					ruleManager = self.ruleManager
					if ruleManager._isNewRuleError(self):
						log.exception(ruleManager._formatRuleError(self, "Error while evaluating"))
					self._results = []
				finally:
					self._computingResults = False
		return self._results

	def _getResults(self):
		if self.alternativesMode is AlternativesMode.ALL:
			results = mergeResults(result for criteria in self.criteria for result in criteria.iterResults())
			# The index of a Result is its position among the Results of its Rule
			# (used to identify zones and sub-modules across updates)
			for index, result in enumerate(results):
				result.index = index
				if result.zone is not None:
					result.zone.index = index
			return results
		for criteria in self.criteria:
			results = list(criteria.iterResults())
			if results:
				return results
		return []


@lru_cache(maxsize=128)
def _compileUrlSearchKwargs(expr: str) -> tuple[tuple[str, tuple[str, ...]], ...]:
	items = []
	for andIndex, part in enumerate(expr.split(" ")):
		part = part.strip()
		eq = []
		notEq = []
		in_ = []
		notIn = []
		for item in part.split("|"):
			item = item.strip()
			if not item:
				continue
			if item[0] == "!":
				item = item[1:].strip()
				if not item:
					continue
				if item[0] == "=":
					notEq.append(item[1:].strip())
				else:
					notIn.append(item)
			else:
				if item[0] == "=":
					eq.append(item[1:].strip())
				else:
					in_.append(item)
		for test, values in (
			("eq", eq),
			("notEq", notEq),
			("in", in_),
			("notIn", notIn),
		):
			if values:
				items.append((f"{test}_url#{andIndex}", tuple(values)))
	return tuple(items)


@lru_cache(maxsize=512)
def _compileSelectorSearchKwargs(
	text: str | None,
	role: int | str | None,
	tag: str | None,
	id_: str | None,
	className: str | None,
	states: str | None,
	src: str | None,
	url: str | None,
	relativePath: str | None,
) -> tuple[tuple[str, Any], ...]:
	items: list[tuple[str, Any]] = []
	if relativePath and relativePath.strip():
		items.append(("relativePath", relativePath))
	if text and text.strip():
		if text[0] == "<":
			items.append(("in_prevText", text[1:]))
		else:
			items.append(("in_text", text))
	for prop, val in (
		("role", role),
		("tag", tag),
		("id", id_),
		("className", className),
		("states", states),
		("src", src),
	):
		if val is None:
			continue
		if isinstance(val, int):
			if not val:
				continue
			val = str(val)
		elif not val or not val.strip():
			continue
		items.extend(getCompiledSearchKwargs(prop, val))
	if url and url.strip():
		items.extend(_compileUrlSearchKwargs(url))
	return tuple(items)


def getSimpleSearchKwargs(
	critData: Mapping[str, Any],
	raiseOnUnsupported: bool = False,
) -> Mapping[str, Any]:
	kwargs = {}
	for prop, expr in critData.items():
		if prop in ("contextPageTitle", "contextPageType", "contextParent", "mode", "css"):
			continue
		if prop not in (
			"className",
			"id",
			"relativePath",
			"role",
			"src",
			"states",
			"tag",
			"text",
			"url",
		):
			if raiseOnUnsupported:
				raise ValueError(
					"Unsupported criteria: {prop}={expr!r}".format(**locals()),
				)
			continue
		if not expr:
			continue
		if prop == "relativePath":
			kwargs["relativePath"] = expr
			continue
		if isinstance(expr, int):
			expr = str(expr)
		if prop == "text":
			if expr[0] == "<":
				kwargs["in_prevText"] = expr[1:]
				continue
			kwargs["in_text"] = expr
			continue
		if prop != "url":
			# A boolean expression (see `criteriaExpressions`). For "className", spaces
			# separate class names, as an implicit "and" operator. Role and states are
			# integer identifiers and only support exact/negated matches.
			# Raises `ValueError` (eg. `ExpressionSyntaxError`) if invalid.
			kwargs.update(getCompiledSearchKwargs(prop, expr))
			continue
		# For "url", only space is treated as "and" operator, as URLs may contain
		# "&" or parentheses: The historical parsing is kept.
		kwargs.update(_compileUrlSearchKwargs(expr))
	return kwargs


class Zone(AutoPropertyObject):
	def __init__(self, result):
		super().__init__()
		self.result = result
		rule = result.rule
		self._ruleManager = weakref.ref(rule.ruleManager)
		self.layer = rule.layer
		self.name = rule.name
		self.index = result.index

	def _get_ruleManager(self):
		return self._ruleManager()

	def _get_result(self):
		return self._result and self._result()

	def _set_result(self, result):
		self._result = weakref.ref(result)

	def __bool__(self):
		return bool(self.result)

	def __repr__(self):
		layer = self.layer
		name = self.name
		if not self:
			return f"<Zone {name} (invalidated)>"
		result = self.result
		startOffset = result.startOffset
		endOffset = result.endOffset
		return f"<Zone {layer}/{name} at ({startOffset}, {endOffset})>"

	def containsOffsets(self, startOffset, endOffset):
		result = self.result
		return result and result.startOffset <= startOffset and result.endOffset >= endOffset

	def containsResult(self, result):
		r = self.result
		return r and r.containsResult(result)

	def containsTextInfo(self, info):
		try:
			return self.containsOffsets(info._startOffset, info._endOffset)
		except AttributeError:
			if not isinstance(info, textInfos.offsets.OffsetsTextInfo):
				raise TypeError(f"Not supported {type(info)}")
			raise

	def equals(self, other):
		"""Check if `obj` represents an instance of the same `Zone`.

		This cannot be achieved by implementing the usual `__eq__` method
		because `baseObjects.AutoPropertyObject.__new__` requires it to
		operate on identity as it stores the instance as key in a `WeakKeyDictionnary`
		in order to later invalidate property cache.
		"""
		return (
			isinstance(other, type(self))
			and self.ruleManager is other.ruleManager
			and self.layer == other.layer
			and self.name == other.name
			and self.index == other.index
		)

	def getRule(self):
		return self.ruleManager.getRule(self.name, layer=self.layer)

	def isOffsetAtStart(self, offset):
		result = self.result
		return result and result.startOffset == offset

	def isOffsetAtEnd(self, offset):
		result = self.result
		return result and result.endOffset == offset

	def isTextInfoAtStart(self, info):
		try:
			return self.isOffsetAtStart(info._startOffset)
		except AttributeError:
			if not isinstance(info, textInfos.offsets.OffsetsTextInfo):
				raise TypeError(f"Not supported {type(info)}")
			raise

	def isTextInfoAtEnd(self, info):
		try:
			return self.isOffsetAtEnd(info._endOffset)
		except AttributeError:
			if not isinstance(info, textInfos.offsets.OffsetsTextInfo):
				raise TypeError(f"Not supported {type(info)}")
			raise

	def restrictTextInfo(self, info):
		if not isinstance(info, textInfos.offsets.OffsetsTextInfo):
			raise TypeError(f"Not supported {type(info)}")
		result = self.result
		if not result:
			return False
		start = result.startOffset
		end = result.endOffset
		res = False
		for attr in ("_startOffset", "_endOffset"):
			offset = getattr(info, attr)
			restricted = min(max(offset, start), end)
			if restricted != offset:
				res = True
				setattr(info, attr, restricted)
		return res

	def update(self, result=None):
		if result is not None:
			self.result = result
			return True
		try:
			rule = self.ruleManager._layers.get(self.layer, {}).get(self.name)
			if rule is None:
				# The rule has been renamed or deleted
				self._result = None
				return False
			self.result = rule.getResults()[self.index]
		except IndexError:
			self._result = None
			return False
		except Exception:
			log.exception()
			self._result = None
			return False
		return True
