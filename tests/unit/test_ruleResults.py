# tests/unit/test_ruleResults.py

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

"""Tests for `ruleHandler` Results: label, value, scripts, gestures, custom actions, selectors and serialization."""

import json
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


def gesture(identifier):
	return SimpleNamespace(normalizedIdentifiers=[identifier])


@pytest.fixture
def scriptEnv(ruleHandler, env, monkeypatch):
	rh = ruleHandler
	env.spokenInfos = []
	monkeypatch.setattr(rh.browseMode, "reportPassThrough", SimpleNamespace(last=None), raising=False)
	monkeypatch.setattr(rh.textInfos, "UNIT_LINE", "line", raising=False)
	monkeypatch.setattr(
		rh.speech,
		"speakTextInfo",
		lambda info, **kwargs: env.spokenInfos.append((info._startOffset, info._endOffset)),
		raising=False,
	)
	monkeypatch.setattr(rh.api, "getFocusObject", lambda: None, raising=False)
	monkeypatch.setattr(rh.api, "processPendingEvents", lambda: None, raising=False)
	monkeypatch.setattr(rh.core, "callLater", runShortDeferrals(env))
	monkeypatch.setattr(rh.scriptHandler, "getLastScriptRepeatCount", lambda: 0, raising=False)
	return env


def zonedPage(ruleHandler, markerData=None, **zoneProperties):
	return Page(
		ruleHandler,
		buildDocument(),
		{
			"user": {
				"Main": ruleData("Main", "#main", ruleType="zone", **zoneProperties),
				"B": markerData or ruleData("B", "#b1", sayName=True),
				"Out": ruleData("Out", "#b3"),
			},
		},
	)


# Label and value, Rule and alternative properties


@pytest.mark.parametrize(
	("ruleProps", "critProps", "label"),
	[
		({}, None, "R"),
		({"customName": "Rule name"}, None, "Rule name"),
		({"customName": "Rule name"}, {"customName": "Alt name"}, "Alt name"),
		({"customName": "Rule name"}, {"customName": ""}, "R"),
	],
	ids=["ruleName", "ruleCustomName", "alternativeOverrides", "alternativeCancels"],
)
def test_label(ruleHandler, env, ruleProps, critProps, label):
	page = Page(
		ruleHandler,
		buildDocument(),
		{"user": {"R": ruleData("R", "#b1", criteriaProperties=critProps, **ruleProps)}},
	)
	(result,) = page.mgr.getResults()
	assert result.label == label
	assert result.name == "R"


@pytest.mark.parametrize(
	("ruleProps", "critProps", "value"),
	[
		({}, None, "One"),
		({"customValue": "Custom"}, None, "Custom"),
		({"customValue": "Custom"}, {"customValue": "Alt"}, "Alt"),
		({"customValue": "Custom"}, {"customValue": ""}, "One"),
	],
	ids=["text", "ruleCustomValue", "alternativeOverrides", "alternativeCancels"],
)
def test_value(ruleHandler, env, ruleProps, critProps, value):
	page = Page(
		ruleHandler,
		buildDocument(),
		{"user": {"R": ruleData("R", "#b1", criteriaProperties=critProps, **ruleProps)}},
	)
	(result,) = page.mgr.getResults()
	assert result.value == value


def test_resultOrderingAndRepr(ruleHandler, env):
	page = Page(ruleHandler, buildDocument(), {"user": {"R": ruleData("R", "button", multiple=True)}})
	results = page.mgr.getResults()
	assert results[0] < results[1]
	assert not results[1] < results[0]
	assert repr(results[0]) == "<SingleNodeResult of 'R' at (20, 25)>"
	with pytest.raises(TypeError):
		results[0] < 1  # noqa: B015


# Scripts


@pytest.mark.parametrize(
	("sayName", "expected"),
	[(False, "One"), (True, "Custom - One")],
	ids=["valueOnly", "withName"],
)
def test_speak(ruleHandler, scriptEnv, sayName, expected):
	page = Page(
		ruleHandler,
		buildDocument(),
		{"user": {"R": ruleData("R", "#b1", sayName=sayName, customName="Custom")}},
	)
	(result,) = page.mgr.getResults()
	result.script_speak(gesture("kb:a"))
	assert scriptEnv.messages == [expected]


def test_speakTwiceMovesTo(ruleHandler, scriptEnv, monkeypatch):
	page = Page(ruleHandler, buildDocument(), {"user": {"R": ruleData("R", "#b1", customName="Custom")}})
	(result,) = page.mgr.getResults()
	monkeypatch.setattr(ruleHandler.scriptHandler, "getLastScriptRepeatCount", lambda: 1)
	result.script_speak(gesture("kb:a"))
	assert scriptEnv.messages == []
	assert scriptEnv.spoken == ["Move to Custom"]
	assert page.ti.selection._startOffset == 20


@pytest.mark.parametrize(
	("sayName", "expected"),
	[(False, "Not available here"), (True, "R: Not available here")],
	ids=["anonymous", "withName"],
)
def test_unavailable(ruleHandler, env, sayName, expected):
	page = Page(
		ruleHandler,
		buildDocument(),
		{"user": {"R": ruleData("R", "#b1", sayName=sayName, gestures={"kb:a": ["normal", "unavailable"]})}},
	)
	script = page.mgr.getScript(gesture("kb:a"))
	script(gesture("kb:a"))
	assert env.messages == [expected]


def test_movetoMarkerInZone(ruleHandler, scriptEnv):
	page = zonedPage(ruleHandler)
	(result,) = page.mgr.getResultsByName("B")
	result.script_moveto(None)
	assert scriptEnv.spoken == ["B"]
	assert page.mgr.lastMoveto == "B"
	assert (page.ti.selection._startOffset, page.ti.selection._endOffset) == (20, 20)
	assert page.ti.passThrough is False
	assert page.mgr.zone.name == "Main"
	assert scriptEnv.spokenInfos == [(20, 21)]


def test_movetoZoneSetsZone(ruleHandler, scriptEnv):
	page = zonedPage(ruleHandler, formMode=True)
	(zoneResult,) = page.mgr.getResultsByName("Main")
	zoneResult.script_moveto(None)
	assert page.mgr.zone is zoneResult.zone
	page.ti.rootNVDAObject.setFocus.assert_called_once_with()
	assert page.ti.passThrough is True
	assert ruleHandler.browseMode.reportPassThrough.last is True
	assert scriptEnv.spokenInfos == []


def test_movetoOutOfZoneClearsZone(ruleHandler, scriptEnv):
	page = zonedPage(ruleHandler)
	(zoneResult,) = page.mgr.getResultsByName("Main")
	page.mgr.zone = zoneResult.zone
	(result,) = page.mgr.getResultsByName("Out")
	result.script_moveto(None)
	assert page.mgr.zone is None
	assert page.ti.selection._startOffset == 60


def test_movetoNotReady(ruleHandler, scriptEnv):
	page = zonedPage(ruleHandler)
	(result,) = page.mgr.getResultsByName("B")
	page.nodeManager.identifier += 1
	result.script_moveto(None)
	assert scriptEnv.messages == ["Not ready"]
	assert page.mgr.lastMoveto is None


def test_activate(ruleHandler, scriptEnv):
	page = zonedPage(ruleHandler, markerData=ruleData("B", "#b1", formMode=True))
	activated = []
	page.ti._activatePosition = lambda info: activated.append((info._startOffset, info._endOffset))
	(result,) = page.mgr.getResultsByName("B")
	result.script_activate(None)
	assert activated == [(20, 25)]
	# The mode is set once the activation produced its events
	assert scriptEnv.delays == [100]
	assert page.ti.passThrough is True


def test_mouseMove(ruleHandler, scriptEnv, monkeypatch):
	page = zonedPage(ruleHandler)
	moves = []
	monkeypatch.setattr(
		ruleHandler.winUser,
		"setCursorPos",
		lambda x, y: moves.append(("cursor", x, y)),
		raising=False,
	)
	monkeypatch.setattr(
		ruleHandler.mouseHandler,
		"executeMouseMoveEvent",
		lambda x, y: moves.append(("event", x, y)),
		raising=False,
	)
	monkeypatch.setattr(
		page.FakeInfo,
		"NVDAObjectAtStart",
		DummyObj(location=(10, 20, 31, 41)),
		raising=False,
	)
	(result,) = page.mgr.getResultsByName("B")
	result.script_mouseMove(None)
	assert moves == [("cursor", 25, 40), ("event", 25, 40)]
	assert (page.ti.selection._startOffset, page.ti.selection._endOffset) == (20, 25)


def test_mouseMoveWithoutLocation(ruleHandler, scriptEnv, monkeypatch):
	page = zonedPage(ruleHandler)
	monkeypatch.setattr(page.FakeInfo, "NVDAObjectAtStart", DummyObj(location=None), raising=False)
	(result,) = page.mgr.getResultsByName("B")
	result.mouseMove()
	assert scriptEnv.messages == ["Unable to determine mouse target location"]


# Gestures


def test_ruleGestureBoundOnResults(ruleHandler, env):
	page = Page(
		ruleHandler,
		buildDocument(),
		{"user": {"R": ruleData("R", "#b1", gestures={"kb:a": ["normal", "speak"]})}},
	)
	script = page.mgr.getScript(gesture("kb:a"))
	assert script.__self__ is page.mgr.getResults()[0]
	assert script.__func__ is ruleHandler.Result.script_speak
	assert page.mgr.getScript(gesture("kb:z")) is None


def test_alternativeDisablesRuleGesture(ruleHandler, env):
	data = ruleData("R", "#b1", gestures={"kb:a": ["normal", "speak"]})
	data["criteria"][0]["gestures"] = {"kb:a": None}
	page = Page(ruleHandler, buildDocument(), {"user": {"R": data}})
	(result,) = page.mgr.getResults()
	assert result.getScript(gesture("kb:a")) is None
	# Matched: not reported as not found, the gesture reaches the page
	assert page.mgr.getScript(gesture("kb:a")) is None


def test_alternativeReplacesRuleGesture(ruleHandler, env):
	data = ruleData("R", "#b1", gestures={"kb:control+a": ["normal", "speak"]})
	data["criteria"][0]["gestures"] = {"kb:a+control": ["normal", "moveto"]}
	page = Page(ruleHandler, buildDocument(), {"user": {"R": data}})
	script = page.mgr.getScript(gesture("kb:a+control"))
	assert script.__func__ is ruleHandler.Result.script_moveto


def test_notFound(ruleHandler, env):
	page = Page(
		ruleHandler,
		buildDocument(),
		{
			"user": {
				"R": ruleData("R", "#missing", customName="Custom", gestures={"kb:a": ["normal", "moveto"]}),
			},
		},
	)
	script = page.mgr.getScript(gesture("kb:a"))
	assert script.__func__ is ruleHandler.Rule.script_notFound
	script(gesture("kb:a"))
	assert env.spoken == ["Custom not found"]


def test_notFoundIgnoresOverriddenRule(ruleHandler, env):
	page = Page(
		ruleHandler,
		buildDocument(),
		{
			"addon": {"R": ruleData("R", "#missing", gestures={"kb:a": ["normal", "moveto"]})},
			"user": {"R": ruleData("R", "#b1")},
		},
	)
	assert page.mgr.getScript(gesture("kb:a")) is None


def localPage(ruleHandler, caret):
	def local(name, parent):
		data = ruleData(name, "button", gestures={"kb:a": ["local", "speak"]})
		data["criteria"][0]["selector"]["contextParent"] = parent
		return data

	page = Page(
		ruleHandler,
		buildDocument(),
		{
			"user": {
				"Body": ruleData("Body", "body", ruleType="zone"),
				"Main": ruleData("Main", "#main", ruleType="zone"),
				"Outer": local("Outer", "Body"),
				"Inner": local("Inner", "Main"),
			},
		},
	)
	page.ti.selection = page.FakeInfo(caret)
	return page


def test_localGestureNarrowestContextWins(ruleHandler, env):
	page = localPage(ruleHandler, caret=24)
	script = page.mgr.getScript(gesture("kb:a"))
	assert script.__self__.name == "Inner"
	assert script.__self__.context.startOffset == 20


def test_localGestureOutsideNarrowContext(ruleHandler, env):
	page = localPage(ruleHandler, caret=60)
	script = page.mgr.getScript(gesture("kb:a"))
	assert script.__self__.name == "Outer"


@pytest.mark.parametrize(
	("caret", "found"),
	[(19, False), (20, True), (59, True), (60, False)],
	ids=["beforeStart", "atStart", "lastChar", "atEnd"],
)
def test_localGestureContextBoundaries(ruleHandler, env, caret, found):
	page = localPage(ruleHandler, caret=caret)
	(result,) = [result for result in page.mgr.getResultsByName("Inner") if result.node.id == "b1"]
	script = result.getSpecialScript(gesture("kb:a"), ruleHandler.GestureScope.LOCAL, caret=page.ti.selection)
	assert (script is not None) is found


def test_localGestureRequiresCaret(ruleHandler, env):
	page = localPage(ruleHandler, caret=0)
	result = page.mgr.getResultsByName("Inner")[0]
	with pytest.raises(ValueError, match="caret"):
		result.getSpecialScript(gesture("kb:a"), ruleHandler.GestureScope.LOCAL)


def test_notFoundLocally(ruleHandler, env):
	data = ruleData("Inner", "button", gestures={"kb:a": ["local", "speak"]})
	data["criteria"][0]["selector"]["contextParent"] = "Main"
	page = Page(
		ruleHandler,
		buildDocument(),
		{"user": {"Main": ruleData("Main", "#main", ruleType="zone"), "Inner": data}},
	)
	page.ti.selection = page.FakeInfo(65)
	script = page.mgr.getScript(gesture("kb:a"))
	assert script.__func__ is ruleHandler.Rule.script_notFoundLocally
	script(gesture("kb:a"))
	assert env.spoken == ["Inner not found locally"]


def test_globalGesture(ruleHandler, env):
	page = Page(
		ruleHandler,
		buildDocument(),
		{"user": {"R": ruleData("R", "#b1", gestures={"kb:g": ["global", "speak"]})}},
	)
	page.ti.webAccess.webModule = page.webModule
	script = page.mgr.getScript(gesture("kb:g"))
	assert script.__self__ is page.mgr.getResults()[0]


def test_gestureWithoutDocument(ruleHandler, env):
	page = Page(
		ruleHandler,
		buildDocument(),
		{"user": {"R": ruleData("R", "#b1", gestures={"kb:g": ["local", "speak"]})}},
	)
	page.mgr._nodeManager = None
	assert page.mgr.getLocalScript(gesture("kb:g")) is None
	assert page.mgr.getGlobalScript(gesture("kb:g")) is None


# Custom actions


def test_customActionOverridesStandardAction(ruleHandler, env):
	calls = []

	class CustomModule:
		name = "Custom"
		layers = ()

		def action_moveto(self, result, gesture, script=None):
			calls.append((result, gesture, script))

		def action_extra(self, result, gesture):
			calls.append((result, gesture))

	page = Page(ruleHandler, buildDocument(), {"user": {"R": ruleData("R", "#b1")}}, webModule=CustomModule())
	(result,) = page.mgr.getResults()
	result.script_moveto("gesture")
	assert calls[0][:2] == (result, "gesture")
	assert calls[0][2].__func__ is ruleHandler.Result.script_moveto
	result.script_extra("gesture")
	assert calls[1] == (result, "gesture")

	other = Page(ruleHandler, buildDocument(), {"user": {"R": ruleData("R", "#b1")}})
	(otherResult,) = other.mgr.getResults()
	assert not hasattr(otherResult, "script_extra")
	assert type(otherResult) is ruleHandler.SingleNodeResult


def test_customActionBoundToGesture(ruleHandler, env):
	calls = []

	class CustomModule:
		name = "Custom"
		layers = ()

		def action_extra(self, result, gesture):
			"""Extra action"""
			calls.append(gesture)

	page = Page(
		ruleHandler,
		buildDocument(),
		{"user": {"R": ruleData("R", "#b1", gestures={"kb:a": ["normal", "extra"]})}},
		webModule=CustomModule(),
	)
	script = page.mgr.getScript(gesture("kb:a"))
	assert script.__doc__ == "Extra action"
	script("g")
	assert calls == ["g"]


def test_unknownActionDoesNotPreventResult(ruleHandler, env, caplog):
	page = Page(
		ruleHandler,
		buildDocument(),
		{"user": {"R": ruleData("R", "#b1", gestures={"kb:a": ["normal", "gone"]})}},
	)
	assert names(page.mgr.getResults()) == [("R", "b1")]
	assert "Could not bind" in caplog.text


# Selectors, alternatives and dual node results


@pytest.mark.parametrize(
	("index", "multiple", "expected"),
	[
		(None, False, ["b1"]),
		(None, True, ["b1", "b2", "b3"]),
		(2, False, ["b2"]),
		(3, False, ["b3"]),
		(4, False, []),
		(-1, False, ["b3"]),
		(-3, False, ["b1"]),
		(-4, False, []),
	],
	ids=["first", "multiple", "second", "last", "beyond", "fromEnd", "firstFromEnd", "beforeFirst"],
)
def test_selectorIndex(ruleHandler, env, index, multiple, expected):
	data = ruleData("R", "button", multiple=multiple)
	if index is not None:
		data["criteria"][0]["selector"]["index"] = index
	page = Page(ruleHandler, buildDocument(), {"user": {"R": data}})
	assert [result.node.id for result in page.mgr.getResults()] == expected


def test_selectorIndexZeroReported(ruleHandler, env, caplog):
	data = ruleData("R", "button")
	data["criteria"][0]["selector"]["index"] = 0
	page = Page(ruleHandler, buildDocument(), {"user": {"R": data}})
	assert page.mgr.getResults() == ()
	assert "Invalid index: 0" in caplog.text


def test_invalidCssReported(ruleHandler, env, caplog):
	page = Page(ruleHandler, buildDocument(), {"user": {"R": ruleData("R", "button[")}})
	assert page.mgr.getResults() == ()
	assert "Invalid CSS selector" in caplog.text


def test_contextParentRestrictsSearch(ruleHandler, env):
	data = ruleData("R", "button", multiple=True)
	data["criteria"][0]["selector"]["contextParent"] = "Side"
	page = Page(
		ruleHandler,
		buildDocument(),
		{"user": {"Side": ruleData("Side", "#side", ruleType="zone"), "R": data}},
	)
	(result,) = page.mgr.getResultsByName("R")
	assert result.node.id == "b3"
	assert (result.context.startOffset, result.context.endOffset) == (60, 90)


def test_negatedContextParentExcludesSubtree(ruleHandler, env):
	data = ruleData("R", "button", multiple=True)
	data["criteria"][0]["selector"]["contextParent"] = "!Main"
	page = Page(
		ruleHandler,
		buildDocument(),
		{"user": {"Main": ruleData("Main", "#main", ruleType="zone"), "R": data}},
	)
	assert [result.node.id for result in page.mgr.getResultsByName("R")] == ["b3"]


def test_missingContextParentReportedOnce(ruleHandler, env, caplog):
	data = ruleData("R", "button")
	data["criteria"][0]["selector"]["contextParent"] = "Missing"
	page = Page(ruleHandler, buildDocument(), {"user": {"R": data}})
	page.update()
	assert page.mgr.getResults() == ()
	assert caplog.text.count("Rule not found: 'Missing'") == 1


def test_firstMatchingAlternative(ruleHandler, env):
	data = ruleData("R", "#missing")
	data["criteria"].append({"selector": {"mode": "css", "css": "#b3"}})
	data["criteria"].append({"selector": {"mode": "css", "css": "#b1"}})
	page = Page(ruleHandler, buildDocument(), {"user": {"R": data}})
	assert names(page.mgr.getResults()) == [("R", "b3")]


def test_allAlternativesMergedAndIndexed(ruleHandler, env):
	data = ruleData("R", "#side", ruleType="zone")
	data["criteria"].append({"selector": {"mode": "css", "css": "#main"}})
	data["criteria"].append({"selector": {"mode": "css", "css": "#side"}})
	data["alternativesMode"] = "all"
	page = Page(ruleHandler, buildDocument(), {"user": {"R": data}})
	results = page.mgr.getResults()
	assert names(results) == [("R", "main"), ("R", "side")]
	assert [result.index for result in results] == [0, 1]
	assert [result.zone.index for result in results] == [0, 1]
	# Each Result keeps the properties of its alternative
	assert results[0].criteria is page.mgr.getRule("R", layer="user").criteria[1]


def dualData(start, end, **properties):
	return {
		"name": "D",
		"type": "zone",
		"criteria": [
			{"selector": {"start": {"mode": "css", "css": start}, "end": {"mode": "css", "css": end}}},
		],
		**({"properties": properties} if properties else {}),
	}


def test_dualNodeResult(ruleHandler, env):
	page = Page(ruleHandler, buildDocument(), {"user": {"D": dualData("#b2", "#b3")}})
	(result,) = page.mgr.getResults()
	assert isinstance(result, ruleHandler.DualNodeResult)
	assert (result.startOffset, result.endOffset) == (30, 65)
	assert result.endNode.id == "b3"
	assert page.mgr.getRule("D", layer="user").dump() == dualData("#b2", "#b3")


@pytest.mark.parametrize(
	("start", "end", "properties"),
	[("#b3", "#b1", {}), ("button", "#b3", {"multiple": True}), ("#b1", "#missing", {})],
	ids=["endBeforeStart", "countMismatch", "noEnd"],
)
def test_dualNodeResultNotMatched(ruleHandler, env, start, end, properties):
	page = Page(ruleHandler, buildDocument(), {"user": {"D": dualData(start, end, **properties)}})
	assert page.mgr.getResults() == ()


# Load and dump


def test_ruleDumpRoundTrip(ruleHandler, env):
	data = {
		"name": "R",
		"type": "zone",
		"comment": "A comment",
		"gestures": {"kb:a": ["normal", "moveto"], "kb:b": None},
		"criteria": [
			{
				"name": "First",
				"comment": "Alt comment",
				"selector": {"mode": "css", "css": "#b1", "contextPageType": "Home", "index": 2},
				"gestures": {"kb:a": None, "kb:c": ["local", "speak"]},
				"properties": {"sayName": False},
			},
			{"selector": {"tag": "button", "text": "One"}},
		],
		"alternativesMode": "all",
		"properties": {"sayName": True, "customName": "Custom", "subModule": "Child"},
	}
	page = Page(ruleHandler, buildDocument(), {"user": {"R": data}})
	rule = page.mgr.getRule("R", layer="user")
	# As written in a JSON file
	assert json.loads(json.dumps(page.mgr.dump("user"))) == {"R": data}
	assert json.loads(json.dumps(ruleHandler.Rule(page.mgr, rule.dump()).dump())) == data


def test_selectorDumpOmitsBlankValues(ruleHandler, env):
	data = ruleData("R", "#b1")
	data["criteria"][0]["selector"].update(text="  ", tag="", id=None, className="a")
	rule = ruleHandler.Rule(Page(ruleHandler, buildDocument(), {}).mgr, data)
	assert rule.dump()["criteria"][0]["selector"] == {"mode": "css", "css": "#b1", "className": "a"}


@pytest.mark.parametrize(
	"data",
	[
		{"name": "R", "type": "marker", "bogus": 1},
		{"name": "R", "type": "marker", "criteria": [{"selector": {}, "bogus": 1}]},
		{"name": "R", "type": "marker", "criteria": [{"selector": {"bogus": 1, "other": 2}}]},
		{"name": "R", "type": "marker", "alternativesMode": "bogus"},
		{"name": "R", "type": "marker", "gestures": {"kb:a": ["bogus", "moveto"]}},
	],
	ids=["rule", "criteria", "selector", "alternativesMode", "gestureScope"],
)
def test_unexpectedDataRejected(ruleHandler, env, data):
	mgr = Page(ruleHandler, buildDocument(), {}).mgr
	with pytest.raises(ValueError):
		ruleHandler.Rule(mgr, data)


@pytest.mark.parametrize(
	("data", "expected"),
	[
		({"text": "<Label", "id": "a"}, {"in_prevText": "Label"}),
		({"text": "Label"}, {"in_text": "Label"}),
		({"relativePath": "1/2"}, {"relativePath": "1/2"}),
		(
			{"url": "=http://a !b c|d"},
			{"eq_url#0": ("http://a",), "notIn_url#1": ("b",), "in_url#2": ("c", "d")},
		),
		({"text": "", "mode": "css", "css": "a", "contextParent": "X"}, {}),
	],
	ids=["prevText", "text", "relativePath", "url", "ignored"],
)
def test_getSimpleSearchKwargs(ruleHandler, data, expected):
	kwargs = ruleHandler.getSimpleSearchKwargs(data)
	for key, value in expected.items():
		assert kwargs[key] == value
	if not expected:
		assert kwargs == {}


def test_getSimpleSearchKwargsUnsupported(ruleHandler):
	assert ruleHandler.getSimpleSearchKwargs({"bogus": "x"}) == {}
	with pytest.raises(ValueError, match="Unsupported criteria"):
		ruleHandler.getSimpleSearchKwargs({"bogus": "x"}, raiseOnUnsupported=True)
