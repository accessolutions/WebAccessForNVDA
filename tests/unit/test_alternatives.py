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

from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from webAccess.ruleHandler import ruleTypes
from webAccess.ruleHandler.alternatives import AlternativesMode, mergeResults
from webAccess.ruleHandler.properties import normalizeRuleData

from .support import DummyObj, makeReadyRuleManager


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


def test_mergeResults_sortedByPosition():
	n1, n2, n3 = Node(10), Node(20), Node(30)
	merged = mergeResults([SingleResult(0, n3), SingleResult(1, n1), SingleResult(2, n2)])
	assert [r.node for r in merged] == [n1, n2, n3]


def test_mergeResults_firstAlternativeWinsOnSameNode():
	n1, n2 = Node(10), Node(20)
	merged = mergeResults([SingleResult(0, n2), SingleResult(1, n1), SingleResult(1, n2)])
	assert [(r.alternative, r.node) for r in merged] == [(1, n1), (0, n2)]


def test_mergeResults_samePositionKeepsAlternativeOrder():
	# Distinct nodes at the same offset (eg. nested elements)
	outer, inner = Node(10), Node(10)
	merged = mergeResults([SingleResult(0, inner), SingleResult(1, outer)])
	assert [r.alternative for r in merged] == [0, 1]


def test_mergeResults_freeZonesIdentifiedByBothNodes():
	start, end1, end2 = Node(10), Node(20), Node(30)
	merged = mergeResults(
		[
			DualResult(0, start, end1),
			DualResult(1, start, end2),
			DualResult(1, start, end1),
		],
	)
	assert [(r.alternative, r.endNode) for r in merged] == [(0, end1), (1, end2)]


@pytest.mark.parametrize(
	("value", "expected"),
	[("first", None), ("all", "all")],
	ids=["dropsDefault", "keepsAll"],
)
def test_normalizeAlternativesMode(value, expected):
	data = {"name": "R", "type": ruleTypes.MARKER, "criteria": [{}], "alternativesMode": value}
	normalizeRuleData(data)
	assert data.get("alternativesMode") == expected


def test_alternativesModeLabels():
	labels = {mode.displayString for mode in AlternativesMode}
	assert len(labels) == len(AlternativesMode)
	assert all(labels)
	assert AlternativesMode("all") is AlternativesMode.ALL


def test_mergeResults_empty():
	assert mergeResults([]) == []
	assert mergeResults(iter(())) == []


def _makeDummyRuleManager(webModule=None):
	return DummyObj(
		webModule=webModule or DummyObj(name="TestModule"),
		reportRuleError=lambda *a, **kw: None,
	)


def test_ruleRoundTripAlternativesMode(ruleHandler):
	mgr = _makeDummyRuleManager()
	ruleFirst = ruleHandler.Rule(mgr, {"name": "R1", "type": "marker", "criteria": [{"selector": {}}]})
	assert ruleFirst.alternativesMode is AlternativesMode.FIRST
	assert "alternativesMode" not in ruleFirst.dump()

	ruleAll = ruleHandler.Rule(
		mgr,
		{
			"name": "R2",
			"type": "marker",
			"alternativesMode": "all",
			"criteria": [{"selector": {}}, {"selector": {}}],
		},
	)
	assert ruleAll.alternativesMode is AlternativesMode.ALL
	assert ruleAll.dump()["alternativesMode"] == "all"


def test_zoneIndexSyncedAfterMerge(ruleHandler, monkeypatch):
	mgr = _makeDummyRuleManager()
	rule = ruleHandler.Rule(
		mgr,
		{
			"name": "Zones",
			"type": "zone",
			"alternativesMode": "all",
			"criteria": [{"selector": {}}, {"selector": {}}],
		},
	)
	nodeEarly = DummyObj(offset=100, size=10)
	nodeLate = DummyObj(offset=200, size=10)
	resultLate = rule.createResult(rule.criteria[0], nodeLate, None, 0)
	resultEarly = rule.createResult(rule.criteria[1], nodeEarly, None, 0)
	monkeypatch.setattr(rule.criteria[0], "iterResults", lambda *a, **kw: [resultLate])
	monkeypatch.setattr(rule.criteria[1], "iterResults", lambda *a, **kw: [resultEarly])
	results = rule.getResults()
	assert [r.node for r in results] == [nodeEarly, nodeLate]
	assert [r.index for r in results] == [0, 1]
	assert [r.zone.index for r in results] == [0, 1]


def test_getPageTypesDeduplicates(ruleHandler):
	mgr = makeReadyRuleManager(ruleHandler)

	def pageType(name):
		return SimpleNamespace(rule=SimpleNamespace(type=ruleTypes.PAGE_TYPE, name=name))

	mgr._results = [pageType("Home"), pageType("Home"), pageType("Search")]
	assert mgr.getPageTypes() == ["Home", "Search"]


def test_localGestureNotFoundLocallyFallback(ruleHandler):
	mgr = makeReadyRuleManager(ruleHandler)
	rule = ruleHandler.Rule(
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
	node = DummyObj(offset=10, size=5)
	result = rule.createResult(rule.criteria[0], node, ruleHandler.textInfos.offsets.Offsets(10, 15), 0)
	rule._results = [result]
	mgr._results = [result]
	mgr.getActiveRules = lambda: [rule]

	assert mgr.getScript(SimpleNamespace(normalizedIdentifiers=["kb:a"])) == rule.script_notFoundLocally
	assert mgr.getScript(SimpleNamespace(normalizedIdentifiers=["kb:b+control+shift"])) is None
	assert mgr.getScript(SimpleNamespace(normalizedIdentifiers=["kb:control+shift+z"])) is None


def test_ruleLevelDisabledGestureRoundTripAndOverride(ruleHandler):
	mgr = makeReadyRuleManager(ruleHandler)
	rule = ruleHandler.Rule(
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
	assert rule.disabledGestures == {"kb:control+e+shift"}
	assert rule.gestures == {}
	assert rule.dump()["gestures"] == {"kb:control+e+shift": None}
	assert rule.criteria[0].getEffectiveGestures() == {
		"kb:control+e+shift": (ruleHandler.GestureScope.NORMAL, "speak"),
	}
	assert rule.criteria[1].getEffectiveGestures() == {}


def test_scriptUnavailableRespectsSayName(ruleHandler, monkeypatch):
	mgr = _makeDummyRuleManager()
	criteria = [{"selector": {}, "gestures": {"kb:a": ("normal", "unavailable")}}]
	ruleSilent = ruleHandler.Rule(mgr, {"name": "TestRule", "type": "marker", "criteria": criteria})
	ruleNamed = ruleHandler.Rule(
		mgr,
		{"name": "TestRule", "type": "marker", "properties": {"sayName": True}, "criteria": criteria},
	)
	node = DummyObj(offset=10, size=5)
	rSilent = ruleSilent.createResult(ruleSilent.criteria[0], node, None, 0)
	rNamed = ruleNamed.createResult(ruleNamed.criteria[0], node, None, 0)
	message = Mock()
	monkeypatch.setattr(ruleHandler.ui, "message", message, raising=False)
	rSilent.script_unavailable(None)
	rNamed.script_unavailable(None)
	assert [call.args[0] for call in message.call_args_list] == [
		"Not available here",
		"TestRule: Not available here",
	]


def test_customActionsDoNotLeakToOtherWebModules(ruleHandler):
	class WithAction:
		name = "WithAction"

		def __init__(self):
			self.calls = []

		def action_foo(self, result, gesture, script=None):
			"""Foo action"""
			self.calls.append(result)

	class WithoutAction:
		name = "WithoutAction"

	def makeResult(webModule):
		mgr = _makeDummyRuleManager(webModule)
		rule = ruleHandler.Rule(mgr, {"name": "R", "type": "marker", "criteria": [{"selector": {}}]})
		node = DummyObj(offset=10, size=5)
		return rule.createResult(rule.criteria[0], node, None, 0), (mgr, rule, node)

	withAction = WithAction()
	withoutAction = WithoutAction()
	resultWith, _keepAliveWith = makeResult(withAction)
	resultWithout, _keepAliveWithout = makeResult(withoutAction)

	assert isinstance(resultWith, ruleHandler.SingleNodeResult)
	assert getattr(type(resultWith), "script_foo", None) is not None
	# Unbound dispatcher attributes are readable (eg. by `scriptHandler`)
	assert isinstance(type(resultWith).script_foo.__doc__, str)
	assert resultWith.script_foo.__doc__ == "Foo action"
	assert getattr(type(resultWithout), "script_foo", None) is None
	assert getattr(resultWithout, "script_foo", None) is None

	resultWith.script_foo(None)
	assert withAction.calls == [resultWith]
