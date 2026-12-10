# tests/unit/test_alternatives.py

# This file is part of Web Access for NVDA.
# Copyright (C) 2015-2026 Accessolutions (https://accessolutions.fr)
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

"""Tests for `ruleHandler.alternatives`."""

import importlib.util
import os
import sys
import types
import unittest
import weakref
from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import patch

from webAccess.ruleHandler import ruleTypes
from webAccess.ruleHandler.alternatives import AlternativesMode, mergeResults
from webAccess.ruleHandler.properties import normalizeRuleData

from . import ADDON_PACKAGE_DIR


def _loadRuleHandlerModule():
	"""Load `ruleHandler.__init__` in isolation with minimal NVDA stubs."""
	added = []
	saved = {}

	def stub(name, attrs=None):
		if name in sys.modules:
			return sys.modules[name]
		mod = types.ModuleType(name)
		if attrs:
			for k, v in attrs.items():
				setattr(mod, k, v)
		sys.modules[name] = mod
		added.append(name)
		return mod

	class FakeAutoPropertyObject:
		def __getattr__(self, name):
			if not name.startswith("_"):
				getter = object.__getattribute__(self, "__class__") and getattr(self, f"_get_{name}", None)
				if callable(getter):
					return getter()
			raise AttributeError(f"'{type(self).__name__}' object has no attribute '{name}'")

	class FakeScriptableObject(FakeAutoPropertyObject):
		def bindGesture(self, gestureIdentifier, scriptName):
			if not hasattr(self, "_gestureMap"):
				self._gestureMap = {}
			self._gestureMap[normalizeGestureIdentifier(gestureIdentifier)] = getattr(
				self,
				f"script_{scriptName}",
			)

		def bindGestures(self, gestures):
			for k, v in gestures.items():
				self.bindGesture(k, v)

		def getScript(self, gesture):
			gestureMap = getattr(self, "_gestureMap", {})
			for identifier in gesture.normalizedIdentifiers:
				if identifier in gestureMap:
					return gestureMap[identifier]
			return None

	class FakeOffsets:
		def __init__(self, startOffset=0, endOffset=0):
			self.startOffset = startOffset
			self.endOffset = endOffset

	class FakeEnum:
		def __getattr__(self, name):
			return name

	def normalizeGestureIdentifier(identifier):
		source, main = identifier.lower().split(":", 1)
		return f"{source}:{'+'.join(sorted(main.split('+')))}"

	stub("wx")
	stub("api")
	stub(
		"baseObject",
		{"AutoPropertyObject": FakeAutoPropertyObject, "ScriptableObject": FakeScriptableObject},
	)
	stub("browseMode")
	stub(
		"controlTypes",
		{
			"OutputReason": SimpleNamespace(CARET="caret"),
			"Role": FakeEnum(),
			"State": FakeEnum(),
		},
	)
	stub("inputCore", {"normalizeGestureIdentifier": normalizeGestureIdentifier})
	stub("mouseHandler")
	stub("queueHandler")
	stub("scriptHandler")
	stub("speech")
	tiOffsets = stub("textInfos.offsets", {"Offsets": FakeOffsets, "OffsetsTextInfo": FakeOffsets})
	ti = stub("textInfos", {"offsets": tiOffsets})
	ti.__path__ = []
	stub("ui")
	stub("core", {"callLater": lambda *a, **kw: None})
	stub("garbageHandler", {"TrackedObject": object})
	stub("winUser")
	stub("config", {"conf": {}})
	stub(
		"webAccess.nodeHandler",
		{"REASON_FOCUS": "focus", "REASON_SHORTCUT": "shortcut", "NodeField": object},
	)
	stub("webAccess.utils", {"logException": lambda f: f})
	stub(
		"webAccess.webAppLib",
		{"html": None, "logTimeStart": lambda: 0, "playWebAccessSound": lambda *a, **kw: None},
	)
	stub("webAccess.webAppScheduler")

	saved["webAccess.ruleHandler"] = sys.modules["webAccess.ruleHandler"]
	spec = importlib.util.spec_from_file_location(
		"webAccess.ruleHandler",
		os.path.join(ADDON_PACKAGE_DIR, "ruleHandler", "__init__.py"),
		submodule_search_locations=[os.path.join(ADDON_PACKAGE_DIR, "ruleHandler")],
	)
	mod = importlib.util.module_from_spec(spec)
	sys.modules["webAccess.ruleHandler"] = mod
	try:
		spec.loader.exec_module(mod)
	except Exception:
		sys.modules["webAccess.ruleHandler"] = saved["webAccess.ruleHandler"]
		for name in reversed(added):
			sys.modules.pop(name, None)
		raise

	def cleanup():
		sys.modules["webAccess.ruleHandler"] = saved["webAccess.ruleHandler"]
		for name in reversed(added):
			sys.modules.pop(name, None)

	return mod, cleanup


@dataclass(eq=False)
class Node:
	offset: int


@dataclass(eq=False)
class SingleResult:
	alternative: int
	node: Node

	@property
	def startOffset(self):
		return self.node.offset


@dataclass(eq=False)
class DualResult(SingleResult):
	endNode: Node


class TestMergeResults(unittest.TestCase):
	def test_sortedByPosition(self):
		n1, n2, n3 = Node(10), Node(20), Node(30)
		merged = mergeResults(
			[
				SingleResult(0, n3),
				SingleResult(1, n1),
				SingleResult(2, n2),
			],
		)
		self.assertEqual([r.node for r in merged], [n1, n2, n3])

	def test_firstAlternativeWinsOnSameNode(self):
		n1, n2 = Node(10), Node(20)
		merged = mergeResults(
			[
				SingleResult(0, n2),
				SingleResult(1, n1),
				SingleResult(1, n2),
			],
		)
		self.assertEqual([(r.alternative, r.node) for r in merged], [(1, n1), (0, n2)])

	def test_samePositionKeepsAlternativeOrder(self):
		# Distinct nodes at the same offset (eg. nested elements)
		outer, inner = Node(10), Node(10)
		merged = mergeResults([SingleResult(0, inner), SingleResult(1, outer)])
		self.assertEqual([r.alternative for r in merged], [0, 1])

	def test_freeZonesIdentifiedByBothNodes(self):
		start, end1, end2 = Node(10), Node(20), Node(30)
		merged = mergeResults(
			[
				DualResult(0, start, end1),
				DualResult(1, start, end2),
				DualResult(1, start, end1),
			],
		)
		self.assertEqual([(r.alternative, r.endNode) for r in merged], [(0, end1), (1, end2)])

	def test_empty(self):
		self.assertEqual(mergeResults([]), [])


class TestAlternativesMode(unittest.TestCase):
	def test_serializedValues(self):
		self.assertEqual(AlternativesMode("first"), AlternativesMode.FIRST)
		self.assertEqual(AlternativesMode("all"), AlternativesMode.ALL)

	def test_displayStrings(self):
		for mode in AlternativesMode:
			self.assertTrue(mode.displayString)

	def test_normalizeDropsDefault(self):
		data = {"name": "R", "type": ruleTypes.MARKER, "criteria": [{}], "alternativesMode": "first"}
		normalizeRuleData(data)
		self.assertNotIn("alternativesMode", data)

	def test_normalizeKeepsAll(self):
		data = {"name": "R", "type": ruleTypes.MARKER, "criteria": [{}], "alternativesMode": "all"}
		normalizeRuleData(data)
		self.assertEqual(data["alternativesMode"], "all")


class _DummyObj:
	"""Weakref-compatible lightweight object for test stubs."""

	def __init__(self, **kwargs):
		self.__dict__.update(kwargs)


class TestRuleAndZoneIntegration(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.rh, cls._cleanup = _loadRuleHandlerModule()

	@classmethod
	def tearDownClass(cls):
		cls._cleanup()

	def _makeDummyRuleManager(self):
		return _DummyObj(
			webModule=_DummyObj(name="TestModule"),
			reportRuleError=lambda *a, **kw: None,
		)

	def test_ruleRoundTripAlternativesMode(self):
		mgr = self._makeDummyRuleManager()
		ruleFirst = self.rh.Rule(mgr, {"name": "R1", "type": "marker", "criteria": [{"selector": {}}]})
		self.assertIs(ruleFirst.alternativesMode, AlternativesMode.FIRST)
		self.assertNotIn("alternativesMode", ruleFirst.dump())

		ruleAll = self.rh.Rule(
			mgr,
			{
				"name": "R2",
				"type": "marker",
				"alternativesMode": "all",
				"criteria": [{"selector": {}}, {"selector": {}}],
			},
		)
		self.assertIs(ruleAll.alternativesMode, AlternativesMode.ALL)
		self.assertEqual(ruleAll.dump()["alternativesMode"], "all")

	def test_zoneIndexSyncedAfterMerge(self):
		mgr = self._makeDummyRuleManager()
		rule = self.rh.Rule(
			mgr,
			{
				"name": "Zones",
				"type": "zone",
				"alternativesMode": "all",
				"criteria": [{"selector": {}}, {"selector": {}}],
			},
		)
		nodeEarly = _DummyObj(offset=100, size=10)
		nodeLate = _DummyObj(offset=200, size=10)
		with (
			patch.object(
				rule.criteria[0],
				"iterResults",
				return_value=[
					rule.createResult(rule.criteria[0], nodeLate, None, 0),
				],
			),
			patch.object(
				rule.criteria[1],
				"iterResults",
				return_value=[
					rule.createResult(rule.criteria[1], nodeEarly, None, 0),
				],
			),
		):
			results = rule.getResults()
		self.assertEqual([r.node for r in results], [nodeEarly, nodeLate])
		self.assertEqual([r.index for r in results], [0, 1])
		self.assertEqual([r.zone.index for r in results], [0, 1])

	def test_getPageTypesDeduplicates(self):
		webMod = _DummyObj(name="TestModule", layers=[])
		mgr = self.rh.RuleManager(webMod)
		nodeManager = _DummyObj(isReady=True, identifier=1)
		mgr._nodeManager = weakref.ref(nodeManager)
		mgr.nodeManagerIdentifier = 1
		mgr._ready = True
		r1 = SimpleNamespace(rule=SimpleNamespace(type=ruleTypes.PAGE_TYPE, name="Home"))
		r2 = SimpleNamespace(rule=SimpleNamespace(type=ruleTypes.PAGE_TYPE, name="Home"))
		r3 = SimpleNamespace(rule=SimpleNamespace(type=ruleTypes.PAGE_TYPE, name="Search"))
		mgr._results = [r1, r2, r3]
		self.assertEqual(mgr.getPageTypes(), ["Home", "Search"])

	def test_localGestureNotFoundLocallyFallback(self):
		webMod = _DummyObj(name="TestModule", layers=[])
		mgr = self.rh.RuleManager(webMod)
		nodeManager = _DummyObj(isReady=True, identifier=1, treeInterceptor=None)
		mgr._nodeManager = weakref.ref(nodeManager)
		mgr.nodeManagerIdentifier = 1
		mgr._ready = True

		rule = self.rh.Rule(
			mgr,
			{
				"name": "LocalRule",
				"type": "marker",
				"gestures": {"kb:b+control+shift": ("normal", "moveto")},
				"criteria": [
					{
						"selector": {},
						"gestures": {"kb:a": ("local", "moveto"), "kb:control+shift+b": None},
					},
				],
			},
		)
		node = _DummyObj(offset=10, size=5)
		result = rule.createResult(rule.criteria[0], node, self.rh.textInfos.offsets.Offsets(10, 15), 0)
		rule._results = [result]
		mgr._results = [result]
		mgr.getActiveRules = lambda: [rule]

		gLocal = SimpleNamespace(normalizedIdentifiers=["kb:a"])
		self.assertEqual(mgr.getScript(gLocal), rule.script_notFoundLocally)

		gDisabled = SimpleNamespace(normalizedIdentifiers=["kb:b+control+shift"])
		self.assertIsNone(mgr.getScript(gDisabled))

		gUnbound = SimpleNamespace(normalizedIdentifiers=["kb:control+shift+z"])
		self.assertIsNone(mgr.getScript(gUnbound))

	def test_ruleLevelDisabledGestureRoundTripAndOverride(self):
		webMod = _DummyObj(name="TestModule", layers=[])
		mgr = self.rh.RuleManager(webMod)
		nodeManager = _DummyObj(isReady=True, identifier=1, treeInterceptor=None)
		mgr._nodeManager = weakref.ref(nodeManager)
		mgr.nodeManagerIdentifier = 1
		mgr._ready = True
		rule = self.rh.Rule(
			mgr,
			{
				"name": "DisabledRule",
				"type": "marker",
				"gestures": {"kb:control+e+shift": None},
				"criteria": [
					{"selector": {}, "gestures": {"kb:control+shift+e": ("normal", "speak")}},
					{"selector": {}},
				],
			},
		)
		self.assertEqual(rule.disabledGestures, {"kb:control+e+shift"})
		self.assertEqual(rule.gestures, {})
		self.assertEqual(rule.dump()["gestures"], {"kb:control+e+shift": None})
		self.assertEqual(
			rule.criteria[0].getEffectiveGestures(),
			{"kb:control+e+shift": (self.rh.GestureScope.NORMAL, "speak")},
		)
		self.assertEqual(rule.criteria[1].getEffectiveGestures(), {})

	def test_scriptUnavailableRespectsSayName(self):
		mgr = self._makeDummyRuleManager()
		ruleSilent = self.rh.Rule(
			mgr,
			{
				"name": "TestRule",
				"type": "marker",
				"criteria": [{"selector": {}, "gestures": {"kb:a": ("normal", "unavailable")}}],
			},
		)
		ruleNamed = self.rh.Rule(
			mgr,
			{
				"name": "TestRule",
				"type": "marker",
				"properties": {"sayName": True},
				"criteria": [{"selector": {}, "gestures": {"kb:a": ("normal", "unavailable")}}],
			},
		)
		node = _DummyObj(offset=10, size=5)
		rSilent = ruleSilent.createResult(ruleSilent.criteria[0], node, None, 0)
		rNamed = ruleNamed.createResult(ruleNamed.criteria[0], node, None, 0)
		with patch.object(self.rh.ui, "message", create=True) as mockMessage:
			rSilent.script_unavailable(None)
			rNamed.script_unavailable(None)
		self.assertEqual(
			[call.args[0] for call in mockMessage.call_args_list],
			["Not available here", "TestRule: Not available here"],
		)

	def test_customActionsDoNotLeakToOtherWebModules(self):
		class WithAction:
			name = "WithAction"

			def action_foo(self, result, gesture, script=None):
				"""Foo action"""
				self.calls.append(result)

		class WithoutAction:
			name = "WithoutAction"

		def makeResult(webModule):
			mgr = _DummyObj(webModule=webModule, reportRuleError=lambda *a, **kw: None)
			rule = self.rh.Rule(mgr, {"name": "R", "type": "marker", "criteria": [{"selector": {}}]})
			node = _DummyObj(offset=10, size=5)
			return rule.createResult(rule.criteria[0], node, None, 0), (mgr, rule, node)

		withAction = WithAction()
		withAction.calls = []
		withoutAction = WithoutAction()
		resultWith, _keepAliveWith = makeResult(withAction)
		resultWithout, _keepAliveWithout = makeResult(withoutAction)

		self.assertIsInstance(resultWith, self.rh.SingleNodeResult)
		self.assertIsNotNone(getattr(type(resultWith), "script_foo", None))
		# Unbound dispatcher attributes are readable (eg. by `scriptHandler`)
		self.assertIsInstance(type(resultWith).script_foo.__doc__, str)
		self.assertEqual(resultWith.script_foo.__doc__, "Foo action")
		self.assertIsNone(getattr(type(resultWithout), "script_foo", None))
		self.assertIsNone(getattr(resultWithout, "script_foo", None))

		resultWith.script_foo(None)
		self.assertEqual(withAction.calls, [resultWith])


if __name__ == "__main__":
	unittest.main()
