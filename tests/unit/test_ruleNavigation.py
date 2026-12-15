# tests/unit/test_ruleNavigation.py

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

"""Tests for `ruleHandler` quick navigation, Results at a position and Zones."""

import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from webAccess.nodeMatching import matchesOnSameNode

from .support import DummyObj, Elem, Text


class FakeNode(Elem):
	"""An element of a fake document, searchable as `NodeField.searchNode` (same node only)."""

	def __init__(self, tag, *children, offset=0, size=1, **kwargs):
		super().__init__(tag, *children, **kwargs)
		self.offset = offset
		self.size = size
		self.role = 0
		self.states = set()
		self.controlIdentifier = (1, offset, tag, self.id)

	def iterSubtree(self):
		yield self
		for child in self.children:
			if isinstance(child, FakeNode):
				yield from child.iterSubtree()

	def __contains__(self, node):
		return any(candidate is node for candidate in self.iterSubtree())

	def searchNode(
		self,
		exclude=None,
		relativePath=None,
		limit=None,
		sameNode=False,
		matcher=None,
		**criteria,
	):
		results = []
		for node in self.iterSubtree():
			if exclude and any(node in excluded for excluded in exclude):
				continue
			if (matcher is None or matcher(node)) and matchesOnSameNode(node, criteria, lambda n, t: False):
				results.append(node)
				if limit is not None and len(results) >= limit:
					break
		return results

	def getText(self):
		return "".join(
			child.text if isinstance(child, Text) else child.getText()
			for child in self.children
			if isinstance(child, (Text, FakeNode))
		)


def e(tag, *children, id=None, offset=0, size=1, cls=None):
	children = tuple(Text(child) if isinstance(child, str) else child for child in children)
	return FakeNode(tag, *children, id=id, cls=cls, offset=offset, size=size)


def buildDocument(title="Home", subtitle=None, withB2=True, b1Text="One"):
	"""
	body (0-100)
	  h1#title (0-10)
	  h2#subtitle (10-20), optional
	  section#main (20-60): button#b1 (20-25), button#b2 (30-35)
	  section#side (60-90): button#b3 (60-65)
	"""
	main = [e("button", b1Text, id="b1", offset=20, size=5)]
	if withB2:
		main.append(e("button", "Two", id="b2", offset=30, size=5))
	children = [e("h1", title, id="title", offset=0, size=10)]
	if subtitle:
		children.append(e("h2", subtitle, id="subtitle", offset=10, size=10))
	children.append(e("section", *main, id="main", offset=20, size=40))
	children.append(
		e("section", e("button", "Three", id="b3", offset=60, size=5), id="side", offset=60, size=30),
	)
	return e("body", *children, id="body", offset=0, size=100)


def ruleData(name, css, ruleType="marker", criteriaProperties=None, gestures=None, **properties):
	criteria = {"selector": {"mode": "css", "css": css}}
	if criteriaProperties:
		criteria["properties"] = criteriaProperties
	data = {"name": name, "type": ruleType, "criteria": [criteria]}
	if gestures:
		data["gestures"] = gestures
	if properties:
		data["properties"] = properties
	return data


def runShortDeferrals(env):
	"""A `core.callLater` running at once the short deferrals (eg. after a sound), with their delay.

	The longer ones (eg. the check of auto actions) are only recorded.
	"""
	env.delays = []

	def callLater(delay, func, *args, **kwargs):
		if delay < 1000:
			env.delays.append(delay)
			func(*args, **kwargs)
		else:
			env.callLater.append(func)

	return callLater


@pytest.fixture
def env(ruleHandler, monkeypatch):
	"""Patches the NVDA stubs used by `ruleHandler` and records what is reported."""
	rh = ruleHandler
	calls = SimpleNamespace(messages=[], spoken=[], sounds=[], queued=[], callLater=[], cancelSpeech=0)
	monkeypatch.setattr(rh.ui, "message", calls.messages.append, raising=False)
	monkeypatch.setattr(rh.speech, "speakMessage", calls.spoken.append, raising=False)

	def cancelSpeech():
		calls.cancelSpeech += 1

	monkeypatch.setattr(rh.speech, "cancelSpeech", cancelSpeech, raising=False)
	monkeypatch.setattr(rh, "playWebAccessSound", calls.sounds.append)
	monkeypatch.setattr(
		rh.wx,
		"CallAfter",
		lambda func, *args, **kwargs: func(*args, **kwargs),
		raising=False,
	)
	monkeypatch.setattr(rh.core, "callLater", lambda delay, func: calls.callLater.append(func))
	monkeypatch.setattr(rh.queueHandler, "eventQueue", "eventQueue", raising=False)
	monkeypatch.setattr(
		rh.queueHandler,
		"queueFunction",
		lambda queue, func, *args: calls.queued.append((func, args)),
		raising=False,
	)
	monkeypatch.setattr(rh.textInfos, "POSITION_CARET", "caret", raising=False)
	monkeypatch.setattr(rh.webAppScheduler, "scheduler", DummyObj(send=lambda **kwargs: None), raising=False)
	handler = sys.modules["webAccess.webModuleHandler"]
	monkeypatch.setattr(handler, "getCatalog", list, raising=False)
	monkeypatch.setattr(handler, "getWebModule", lambda name: None, raising=False)
	return calls


class Page:
	"""A RuleManager updated against a fake document, as by the scheduler."""

	def __init__(self, ruleHandler, root, layers, webModule=None, caret=0):
		self.rh = ruleHandler
		base = ruleHandler.textInfos.offsets.OffsetsTextInfo
		page = self

		class FakeInfo(base):
			def __init__(self, start, end=None):
				self._startOffset = start
				self._endOffset = start if end is None else end

			@property
			def text(self):
				return page.textAt(self._startOffset, self._endOffset)

			def copy(self):
				return FakeInfo(self._startOffset, self._endOffset)

			def collapse(self, end=False):
				if end:
					self._startOffset = self._endOffset
				else:
					self._endOffset = self._startOffset

			def expand(self, unit):
				if self._startOffset == self._endOffset:
					self._endOffset += 1

		self.FakeInfo = FakeInfo
		self.root = root
		self.caret = caret
		self.ti = DummyObj(
			isReady=True,
			passThrough=False,
			webAccess=DummyObj(getWindowTitle=lambda: "Window title", webModule=None),
			makeTextInfo=self.makeTextInfo,
			rootNVDAObject=Mock(),
		)
		self.ti.selection = FakeInfo(caret)
		self.webModule = webModule or DummyObj(name="TestModule", layers=[])
		self.mgr = ruleHandler.RuleManager(self.webModule)
		self.webModule.createRule = lambda data: ruleHandler.Rule(self.mgr, data)
		self.webModule.ruleManager = self.mgr
		for layer, rules in layers.items():
			self.mgr.load(layer, None, rules)
		self.nodeManager = DummyObj(
			isReady=True,
			updating=False,
			identifier=0,
			mainNode=root,
			treeInterceptor=self.ti,
			getControlIdToPosition=dict,
		)
		self.update()

	def textAt(self, start, end):
		return "".join(
			node.getText()
			for node in self.root.iterSubtree()
			if node.offset >= start
			and node.offset + node.size <= end
			and any(isinstance(child, Text) for child in node.children)
		)

	def makeTextInfo(self, position):
		if position == "caret":
			return self.FakeInfo(self.caret)
		return self.FakeInfo(position.startOffset, position.endOffset)

	def update(self, root=None):
		if root is not None:
			self.root = root
			self.nodeManager.mainNode = root
		self.nodeManager.identifier += 1
		return self.mgr.update(self.nodeManager)


def names(results):
	return [(result.name, result.node.id) for result in results]


def buildNavDocument(withMain=True):
	"""
	body (0-100)
	  section#main (0-40): button#b1 (5-10), button#b2 (20-25), p#note (30-35)
	  section#ads (40-70): button#b3 (45-50)
	  section#side (70-100): button#b4 (75-80)
	"""
	sections = []
	if withMain:
		sections.append(
			e(
				"section",
				e("button", "One", id="b1", offset=5, size=5),
				e("button", "Two", id="b2", offset=20, size=5),
				e("p", "Note", id="note", offset=30, size=5),
				id="main",
				offset=0,
				size=40,
			),
		)
	sections.append(
		e("section", e("button", "Three", id="b3", offset=45, size=5), id="ads", offset=40, size=30),
	)
	sections.append(
		e("section", e("button", "Four", id="b4", offset=75, size=5), id="side", offset=70, size=30),
	)
	return e("body", *sections, id="body", offset=0, size=100)


NAV_RULES = {
	"Main": ruleData("Main", "#main", ruleType="zone"),
	"Ads": ruleData("Ads", "#ads", ruleType="zone", skip=True),
	"Side": ruleData("Side", "#side", ruleType="zone"),
	"Button": ruleData("Button", "button", multiple=True),
	"Note": ruleData("Note", "#note", skip=True),
}


@pytest.fixture
def nav(ruleHandler, env, monkeypatch):
	env.moves = []

	def script_moveto(self, gesture, fromQuickNav=False, fromSpeak=False):
		env.moves.append(self.node.id)

	monkeypatch.setattr(ruleHandler.Result, "script_moveto", script_moveto)
	monkeypatch.setattr(ruleHandler.textInfos, "UNIT_CHARACTER", "character", raising=False)
	monkeypatch.setattr(ruleHandler.core, "callLater", runShortDeferrals(env))
	monkeypatch.setattr(ruleHandler.wx, "Bell", lambda: env.sounds.append("bell"), raising=False)
	return env


def navPage(ruleHandler, rules=NAV_RULES, root=None, caret=0):
	return Page(ruleHandler, root or buildNavDocument(), {"user": dict(rules)}, caret=caret)


def setZone(page, name):
	(result,) = page.mgr.getResultsByName(name)
	page.mgr.zone = result.zone
	return result.zone


def quickNav(page, caret, **kwargs):
	return page.mgr.quickNav(position=page.FakeInfo(caret), **kwargs)


# Quick navigation


@pytest.mark.parametrize(
	("caret", "previous", "expected"),
	[
		(0, False, "b1"),
		(5, False, "b2"),
		(4, False, "b1"),
		(20, False, "side"),
		(41, False, "b3"),
		(45, False, "side"),
		(70, True, "b2"),
		(6, True, "b1"),
		(5, True, "main"),
		(47, True, "b3"),
	],
	ids=[
		"nextFromStart",
		"nextFromResultStart",
		"nextFromBeforeResult",
		"nextSkipsSkippedResults",
		"nextInsideSkippedZone",
		"nextFromSkippedZoneLastResult",
		"previousSkipsSkippedResults",
		"previousFromInsideResult",
		"previousToZone",
		"previousInsideSkippedZone",
	],
)
def test_quickNavRelative(ruleHandler, nav, caret, previous, expected):
	page = navPage(ruleHandler)
	assert quickNav(page, caret, previous=previous, types=ruleHandler.ruleTypes.ACTION_TYPES) is True
	assert nav.moves == [expected]
	assert nav.sounds == []
	# No delay without sound
	assert nav.delays == []


@pytest.mark.parametrize(
	("caret", "previous", "expected"),
	[(80, False, "main"), (0, True, "b4")],
	ids=["nextWraps", "previousWraps"],
)
def test_quickNavCycles(ruleHandler, nav, caret, previous, expected):
	page = navPage(ruleHandler)
	assert quickNav(page, caret, previous=previous) is True
	assert nav.moves == [expected]
	assert nav.sounds == ["loop"]
	# Moved after the sound, without blocking
	assert nav.delays == [ruleHandler.QUICK_NAV_SOUND_DELAY]


@pytest.mark.parametrize(
	("kwargs", "message"),
	[
		({}, "No next marker"),
		({"previous": True}, "No previous marker"),
		({"name": "Button"}, "No next result"),
		({"name": "Button", "previous": True}, "No previous result"),
	],
	ids=["next", "previous", "nextByName", "previousByName"],
)
def test_quickNavWithoutCycle(ruleHandler, nav, kwargs, message):
	page = navPage(ruleHandler)
	caret = 0 if kwargs.get("previous") else 99
	assert quickNav(page, caret, cycle=False, **kwargs) is False
	assert nav.moves == []
	assert nav.messages == [message]
	assert nav.sounds == ["keyError"]


def test_quickNavByNameIgnoresSkip(ruleHandler, nav):
	page = navPage(ruleHandler)
	assert quickNav(page, 0, name="Note") is True
	assert nav.moves == ["note"]


def test_quickNavQuiet(ruleHandler, nav):
	page = navPage(ruleHandler)
	assert quickNav(page, 99, cycle=False, quiet=True) is False
	assert nav.messages == []


def test_quickNavNoResult(ruleHandler, nav, monkeypatch):
	page = navPage(ruleHandler, rules={}, root=e("body", id="body", offset=0, size=0))
	monkeypatch.setattr(ruleHandler, "html", DummyObj(getCaretInfo=lambda: page.FakeInfo(0)))
	assert quickNav(page, 0) is False
	assert nav.messages == ["No marker"]
	page.mgr.quickNavToNextLevel1()
	assert nav.messages[-1] == "No zone"
	assert nav.moves == []


def test_quickNavNotReady(ruleHandler, nav):
	page = navPage(ruleHandler)
	page.nodeManager.isReady = False
	assert quickNav(page, 0) is None
	assert nav.messages == ["Not ready"]


def test_quickNavWithoutCaret(ruleHandler, nav, monkeypatch):
	page = navPage(ruleHandler)
	monkeypatch.setattr(ruleHandler, "html", DummyObj(getCaretInfo=lambda: None))
	assert page.mgr.quickNav() is None
	assert nav.messages == ["Not ready"]


def test_quickNavFromCurrentCaret(ruleHandler, nav, monkeypatch):
	page = navPage(ruleHandler)
	monkeypatch.setattr(ruleHandler, "html", DummyObj(getCaretInfo=lambda: page.FakeInfo(20)))
	page.mgr.quickNavToNextLevel2()
	page.mgr.quickNavToPreviousLevel2()
	assert nav.moves == ["side", "b1"]


def test_quickNavLevel1Zones(ruleHandler, nav, monkeypatch):
	page = navPage(ruleHandler)
	monkeypatch.setattr(ruleHandler, "html", DummyObj(getCaretInfo=lambda: page.FakeInfo(5)))
	page.mgr.quickNavToNextLevel1()
	page.mgr.quickNavToPreviousLevel1()
	# Skipped zones are not skipped by zone navigation
	assert nav.moves == ["ads", "main"]


@pytest.mark.parametrize(
	("previous", "message"),
	[(False, "No next zone"), (True, "No previous zone")],
	ids=["next", "previous"],
)
def test_quickNavNoOtherZone(ruleHandler, nav, previous, message):
	page = navPage(ruleHandler, rules={"Main": NAV_RULES["Main"]})
	setZone(page, "Main")
	assert quickNav(page, 5, previous=previous, types=(ruleHandler.ruleTypes.ZONE,), cycle=False) is False
	assert nav.messages == [message]


@pytest.mark.parametrize(
	("caret", "previous", "expected"),
	[(5, False, "b2"), (20, False, "note"), (30, True, "b2"), (20, True, "b1")],
	ids=["next", "nextSkippedInZone", "previous", "previousFirst"],
)
def test_quickNavLevel3InZone(ruleHandler, nav, monkeypatch, caret, previous, expected):
	page = navPage(ruleHandler)
	setZone(page, "Main")
	monkeypatch.setattr(ruleHandler, "html", DummyObj(getCaretInfo=lambda: page.FakeInfo(caret)))
	if previous:
		page.mgr.quickNavToPreviousLevel3()
	else:
		page.mgr.quickNavToNextLevel3()
	assert nav.moves == [expected]


@pytest.mark.parametrize(
	("caret", "previous", "message"),
	[(30, False, "No next marker"), (5, True, "No previous marker")],
	ids=["next", "previous"],
)
def test_quickNavLevel3AtZoneBorder(ruleHandler, nav, monkeypatch, caret, previous, message):
	page = navPage(ruleHandler)
	setZone(page, "Main")
	monkeypatch.setattr(ruleHandler, "html", DummyObj(getCaretInfo=lambda: page.FakeInfo(caret)))
	if previous:
		page.mgr.quickNavToPreviousLevel3()
	else:
		page.mgr.quickNavToNextLevel3()
	assert nav.moves == []
	assert nav.messages == [f"{message} in this zone. Press escape to cancel zone restriction."]


def test_quickNavPreviousDoesNotReturnCurrentZone(ruleHandler, nav):
	page = navPage(ruleHandler)
	setZone(page, "Main")
	assert quickNav(page, 5, previous=True) is True
	# Wraps to the end rather than moving to the start of the current zone
	assert nav.moves == ["b4"]
	assert nav.sounds == ["loop"]


def test_quickNavSame(ruleHandler, nav, monkeypatch):
	page = navPage(ruleHandler)
	monkeypatch.setattr(ruleHandler, "html", DummyObj(getCaretInfo=lambda: page.FakeInfo(5)))
	page.mgr.quickNavToNextSame()
	assert nav.sounds == ["bell"]
	page.mgr.lastMoveto = "Button"
	page.mgr.quickNavToNextSame()
	page.mgr.quickNavToPreviousSame()
	assert nav.moves == ["b2"]
	assert nav.messages == ["No previous result"]


def navigateThrough(ruleHandler, page, nav, monkeypatch, steps):
	"""Quick navigate from the start, the caret following each move as in NVDA."""

	def script_moveto(self, gesture, fromQuickNav=False, fromSpeak=False):
		nav.moves.append(self.node.id)
		self.moveto()

	monkeypatch.setattr(ruleHandler.Result, "script_moveto", script_moveto)
	monkeypatch.setattr(ruleHandler, "html", DummyObj(getCaretInfo=lambda: page.ti.selection.copy()))
	for previous in steps:
		assert page.mgr.quickNav(previous=previous, cycle=False) is True


@pytest.mark.parametrize(
	("steps", "expected"),
	[
		((False, False, False), ["main", "b1", "b2"]),
		((False, False, True), ["main", "b1", "main"]),
		((False, False, False, True, True), ["main", "b1", "b2", "b1", "main"]),
	],
	ids=["next", "nextThenPrevious", "backAndForth"],
)
def test_quickNavResultsAtSameOffset(ruleHandler, nav, monkeypatch, steps, expected):
	# The zone and its first marker both start at offset 20
	rules = {
		"Main": ruleData("Main", "#main", ruleType="zone"),
		"Button": ruleData("Button", "#main button", multiple=True),
	}
	page = Page(ruleHandler, buildDocument(), {"user": rules}, caret=0)
	navigateThrough(ruleHandler, page, nav, monkeypatch, steps)
	assert nav.moves == expected


# Results at a position


def atOffset(page, offset):
	return [(result.name, result.node.id) for result in page.mgr.iterResultsAtTextInfo(page.FakeInfo(offset))]


@pytest.mark.parametrize(
	("offset", "expected"),
	[
		(4, [("Main", "main")]),
		(5, [("Button", "b1"), ("Main", "main")]),
		(10, [("Button", "b1"), ("Main", "main")]),
		(40, [("Ads", "ads"), ("Main", "main")]),
		(100, [("Side", "side")]),
	],
	ids=["zoneOnly", "markerStart", "markerEnd", "zonesBorder", "documentEnd"],
)
def test_iterResultsAtTextInfo(ruleHandler, nav, offset, expected):
	page = navPage(ruleHandler)
	assert atOffset(page, offset) == expected


def test_resultsAtCaret(ruleHandler, nav):
	page = navPage(ruleHandler, caret=21)
	assert page.mgr.getResultAtCaret().node.id == "b2"
	page.mgr._nodeManager = None
	assert page.mgr.getResultAtCaret() is None


def test_resultsAtTextInfoNotReady(ruleHandler, nav):
	page = navPage(ruleHandler)
	page.nodeManager.identifier += 1
	assert atOffset(page, 5) == []


def test_resultsAtTextInfoUnsupported(ruleHandler, nav):
	page = navPage(ruleHandler)
	with pytest.raises(TypeError):
		list(page.mgr.iterResultsAtTextInfo(object()))


def test_resultsAtObject(ruleHandler, nav):
	page = navPage(ruleHandler)
	obj = DummyObj(treeInterceptor=DummyObj(makeTextInfo=lambda obj: page.FakeInfo(45)))
	assert [result.name for result in page.mgr.iterResultsAtObject(obj)] == ["Button", "Ads"]
	assert list(page.mgr.iterResultsAtObject(DummyObj())) == []


# Zones


def test_zoneMethods(ruleHandler, nav):
	page = navPage(ruleHandler)
	zone = setZone(page, "Main")
	assert repr(zone) == "<Zone user/Main at (0, 40)>"
	assert zone.getRule() is page.mgr.getRule("Main", layer="user")
	assert zone.containsOffsets(0, 40)
	assert not zone.containsOffsets(0, 41)
	assert zone.containsResult(page.mgr.getResultsByName("Note")[0])
	assert not zone.containsResult(page.mgr.getResultsByName("Ads")[0])
	assert zone.isTextInfoAtStart(page.FakeInfo(0))
	assert not zone.isTextInfoAtStart(page.FakeInfo(1))
	assert zone.isTextInfoAtEnd(page.FakeInfo(30, 40))
	assert zone.containsTextInfo(page.FakeInfo(39))
	with pytest.raises(TypeError):
		zone.containsTextInfo(object())
	with pytest.raises(TypeError):
		zone.isTextInfoAtStart(object())
	with pytest.raises(TypeError):
		zone.restrictTextInfo(object())


def test_zoneEquals(ruleHandler, nav):
	page = navPage(ruleHandler)
	zone = setZone(page, "Main")
	page.update()
	(newResult,) = page.mgr.getResultsByName("Main")
	assert newResult.zone is not zone
	assert zone.equals(newResult.zone)
	assert not zone.equals(page.mgr.getResultsByName("Side")[0].zone)
	assert not zone.equals(newResult)


def test_zoneFollowsUpdates(ruleHandler, nav):
	page = navPage(ruleHandler, caret=5)
	zone = setZone(page, "Main")
	page.update(buildNavDocument())
	assert page.mgr.zone is zone
	assert zone.result is page.mgr.getResultsByName("Main")[0]
	assert repr(zone) == "<Zone user/Main at (0, 40)>"


def test_zoneDroppedWhenNoLongerMatched(ruleHandler, nav):
	page = navPage(ruleHandler, caret=5)
	zone = setZone(page, "Main")
	page.update(buildNavDocument(withMain=False))
	assert page.mgr.zone is None
	assert not zone
	assert repr(zone) == "<Zone Main (invalidated)>"
	assert not zone.containsOffsets(0, 1)
	assert not zone.restrictTextInfo(page.FakeInfo(5))


def test_zoneDroppedWhenCaretLeft(ruleHandler, nav):
	page = navPage(ruleHandler, caret=5)
	setZone(page, "Main")
	page.caret = 75
	page.update()
	assert page.mgr.zone is None


def test_zoneFallsBackToEnclosingZoneWhenCaretLeft(ruleHandler, nav):
	rules = {**NAV_RULES, "Body": ruleData("Body", "body", ruleType="zone")}
	page = navPage(ruleHandler, rules=rules, caret=5)
	setZone(page, "Main")
	page.caret = 75
	page.update()
	assert page.mgr.zone.name == "Body"


def test_zoneDroppedWhenRuleRemoved(ruleHandler, nav):
	page = navPage(ruleHandler, caret=5)
	zone = setZone(page, "Main")
	page.mgr.removeRule(page.mgr.getRule("Main", layer="user"))
	assert zone.update() is False
	assert not zone
	page.update()
	assert page.mgr.zone is None


def test_zoneOfIndexBeyondResults(ruleHandler, nav):
	data = ruleData("Sections", "section", ruleType="zone", multiple=True)
	page = navPage(ruleHandler, rules={"Sections": data}, caret=75)
	zone = page.mgr.getResultsByName("Sections")[2].zone
	page.mgr.zone = zone
	assert zone.index == 2
	page.update(buildNavDocument(withMain=False))
	assert page.mgr.zone is None


# Moving to the next / previous Result of the same rule


NEXT = SimpleNamespace(normalizedIdentifiers=["kb:control+m"])
PREVIOUS = SimpleNamespace(normalizedIdentifiers=["kb:control+m+shift"])


def siblingGestures(scope="normal"):
	return {
		"kb:control+m": [scope, "movetoNext"],
		"kb:control+shift+m": [scope, "movetoPrevious"],
	}


@pytest.fixture
def sibling(ruleHandler, env, monkeypatch):
	"""Stubs needed to run the actual `Result.script_moveto`."""
	monkeypatch.setattr(ruleHandler.textInfos, "UNIT_CHARACTER", "character", raising=False)
	monkeypatch.setattr(ruleHandler.textInfos, "UNIT_LINE", "line", raising=False)
	monkeypatch.setattr(ruleHandler.core, "callLater", runShortDeferrals(env))
	monkeypatch.setattr(ruleHandler.browseMode, "reportPassThrough", SimpleNamespace(), raising=False)
	monkeypatch.setattr(ruleHandler.speech, "speakTextInfo", lambda info, **kwargs: None, raising=False)
	return env


def siblingPage(ruleHandler, monkeypatch, rules, caret=0):
	page = navPage(ruleHandler, rules=rules, caret=caret)
	monkeypatch.setattr(ruleHandler, "html", DummyObj(getCaretInfo=lambda: page.ti.selection.copy()))
	return page


def press(page, env, *gestures):
	"""Press each gesture, dispatched as by NVDA, and return the element at the caret after each.

	Also return the indexes of the presses wrapping around.
	"""
	moves = []
	loops = []
	for index, gesture in enumerate(gestures):
		del env.sounds[:]
		script = page.mgr.getScript(gesture)
		assert script is not None
		script(gesture)
		offset = page.ti.selection._startOffset
		moves.append(
			next(node.id for node in page.root.iterSubtree() if node.offset == offset and node.id != "body"),
		)
		if env.sounds == ["loop"]:
			loops.append(index)
		else:
			assert env.sounds == []
	return moves, loops


def test_navigationActionsListedAfterMoveto(ruleHandler):
	assert list(ruleHandler.builtinActions)[:3] == ["moveto", *ruleHandler.NAVIGATION_ACTIONS]


@pytest.mark.parametrize(
	("gesture", "expected", "loops"),
	[
		(NEXT, ["b1", "b2", "b3", "b4", "b1"], [4]),
		(PREVIOUS, ["b4", "b3", "b2", "b1", "b4"], [0, 4]),
	],
	ids=["next", "previous"],
)
def test_movetoSiblingCycles(ruleHandler, sibling, monkeypatch, gesture, expected, loops):
	# Includes the result in the skipped zone
	rules = {
		**NAV_RULES,
		"Button": ruleData("Button", "button", gestures=siblingGestures(), multiple=True),
	}
	page = siblingPage(ruleHandler, monkeypatch, rules)
	assert press(page, sibling, *([gesture] * 5)) == (expected, loops)
	assert sibling.messages == []


def test_movetoSiblingFromCaret(ruleHandler, sibling, monkeypatch):
	rules = {"Button": ruleData("Button", "button", gestures=siblingGestures(), multiple=True)}
	page = siblingPage(ruleHandler, monkeypatch, rules, caret=30)
	assert press(page, sibling, NEXT, PREVIOUS, PREVIOUS) == (["b3", "b2", "b1"], [])


def test_movetoSiblingOnlySameRule(ruleHandler, sibling, monkeypatch):
	rules = {
		"Button": ruleData("Button", "#b1, #b4", gestures=siblingGestures(), multiple=True),
		"Other": ruleData("Other", "#b2, #b3", gestures=siblingGestures(), multiple=True),
	}
	page = siblingPage(ruleHandler, monkeypatch, rules)
	# Dispatched to the first Result binding the gesture, then staying on its rule
	assert press(page, sibling, NEXT, NEXT, NEXT) == (["b1", "b4", "b1"], [2])


def test_movetoSiblingSkipsAlternativesNotBindingTheGesture(ruleHandler, sibling, monkeypatch):
	data = {
		"name": "Button",
		"type": "marker",
		"alternativesMode": "all",
		"gestures": siblingGestures(),
		"properties": {"multiple": True},
		"criteria": [
			{"selector": {"mode": "css", "css": "#b2"}, "gestures": {"kb:control+m": None}},
			{
				"selector": {"mode": "css", "css": "#b3"},
				"gestures": {"kb:control+m": ["normal", "unavailable"]},
			},
			{"selector": {"mode": "css", "css": "button"}},
		],
	}
	page = siblingPage(ruleHandler, monkeypatch, {"Button": data})
	assert press(page, sibling, NEXT, NEXT, NEXT) == (["b1", "b4", "b1"], [2])
	# The other gesture is still bound on every alternative
	assert press(page, sibling, PREVIOUS) == (["b4"], [0])


def test_movetoSiblingInLocalScope(ruleHandler, sibling, monkeypatch):
	rules = {
		"Sections": ruleData("Sections", "section", ruleType="zone", multiple=True),
		"Button": {
			"name": "Button",
			"type": "marker",
			"gestures": siblingGestures("local"),
			"properties": {"multiple": True},
			"criteria": [{"selector": {"mode": "css", "css": "button", "contextParent": "Sections"}}],
		},
	}
	page = siblingPage(ruleHandler, monkeypatch, rules, caret=5)
	# Only among the Results of the same context
	assert press(page, sibling, NEXT, NEXT, PREVIOUS) == (["b2", "b1", "b2"], [1, 2])


def test_movetoSiblingWithoutGesture(ruleHandler, sibling, monkeypatch):
	page = siblingPage(ruleHandler, monkeypatch, NAV_RULES)
	(note,) = page.mgr.getResultsByName("Note")
	# Any Result of the rule, bound or not
	note.script_movetoNext(None)
	assert page.ti.selection._startOffset == note.startOffset


def test_movetoSiblingSingleResult(ruleHandler, sibling, monkeypatch):
	rules = {"Note": ruleData("Note", "#note", gestures=siblingGestures())}
	page = siblingPage(ruleHandler, monkeypatch, rules)
	assert press(page, sibling, NEXT, NEXT) == (["note", "note"], [1])


def test_movetoSiblingZones(ruleHandler, sibling, monkeypatch):
	data = ruleData("Sections", "section", ruleType="zone", gestures=siblingGestures(), multiple=True)
	page = siblingPage(ruleHandler, monkeypatch, {"Sections": data})
	# The caret is at the start of the first zone
	assert press(page, sibling, NEXT) == (["ads"], [])
	assert page.mgr.zone.result.node.id == "ads"
	# Moving inside the zone: Previous does not return the current zone
	page.ti.selection = page.FakeInfo(45)
	assert press(page, sibling, PREVIOUS, PREVIOUS) == (["main", "side"], [1])
