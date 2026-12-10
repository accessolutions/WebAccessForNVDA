# tests/unit/test_ruleManager.py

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

"""Tests for `ruleHandler.RuleManager`: layers, loading, updates, page title and types, auto actions."""

import logging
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


# Layers, loading and dumping


def test_invalidRuleSkippedAndPreservedOnDump(ruleHandler, env, caplog):
	valid = ruleData("Valid", "#b1")
	invalid = {"name": "Invalid", "type": "marker", "bogus": True}
	page = Page(ruleHandler, buildDocument(), {"user": {"Valid": valid, "Invalid": invalid}})
	assert [rule.name for rule in page.mgr.getRules()] == ["Valid"]
	assert "Failed to load rule 'Invalid'" in caplog.text
	assert page.mgr.dump("user") == {"Invalid": invalid, "Valid": valid}
	assert names(page.mgr.getResults()) == [("Valid", "b1")]


def test_loadRuleReplacesInvalidData(ruleHandler, env):
	page = Page(ruleHandler, buildDocument(), {"user": {"R": {"name": "R", "type": "marker", "bogus": 1}}})
	page.mgr.loadRule("user", "R", ruleData("R", "#b1"))
	assert page.mgr.dump("user") == {"R": ruleData("R", "#b1")}


def test_ruleStoredUnderAnotherKeyIsRenamed(ruleHandler, env, caplog):
	page = Page(ruleHandler, buildDocument(), {"user": {"Home (*marker)": ruleData("Home", "#b1")}})
	assert page.mgr.getRule("Home (*marker)", layer="user").name == "Home (*marker)"
	assert "renamed accordingly" in caplog.text


@pytest.fixture
def layered(ruleHandler, env):
	return Page(
		ruleHandler,
		buildDocument(),
		{
			"addon": {"A": ruleData("A", "#b1"), "B": ruleData("B", "#b3")},
			"user": {"A": ruleData("A", "#b2")},
		},
	)


def test_higherLayerOverridesHomonym(layered):
	mgr = layered.mgr
	userA = mgr.getRule("A", layer="user")
	addonA = mgr.getRule("A", layer="addon")
	assert mgr.resolveRule("A") is userA
	assert mgr.resolveRule("Missing") is None
	assert set(mgr.getActiveRules()) == {userA, mgr.getRule("B", layer="addon")}
	assert addonA in mgr.getRules()
	assert mgr.getRule("A", layer=False) is userA
	# The overridden rule is not evaluated
	assert sorted(names(mgr.getResults())) == [("A", "b2"), ("B", "b3")]


def test_getRuleWithoutLayer(layered):
	mgr = layered.mgr
	mgr.loadRule("user", "UserOnly", ruleData("UserOnly", "#b3"))
	# The rule of the first layer other than "user" is preferred, as before
	assert mgr.getRule("A") is mgr.getRule("A", layer="addon")
	assert mgr.getRule("B") is mgr.getRule("B", layer="addon")
	# Otherwise, the rule of the topmost layer defining it
	assert mgr.getRule("UserOnly") is mgr.getRule("UserOnly", layer="user")
	mgr.load("top", None, {"TopOnly": ruleData("TopOnly", "#b3")})
	assert mgr.getRule("TopOnly").layer == "top"
	with pytest.raises(LookupError):
		mgr.getRule("Missing")
	mgr.unload("top")
	with pytest.raises(LookupError):
		mgr.getRule("TopOnly")


def test_unloadLayerUpdatesReferenceCycles(ruleHandler, env):
	def refRule(name, parent):
		return {
			"name": name,
			"type": "marker",
			"criteria": [{"selector": {"mode": "css", "css": "button", "contextParent": parent}}],
		}

	# A refers to the B of "scratchpad", which refers to A: B of "addon" does not
	page = Page(
		ruleHandler,
		buildDocument(),
		{
			"addon": {"A": refRule("A", "B"), "B": ruleData("B", "#b1")},
			"scratchpad": {"B": refRule("B", "A")},
		},
	)
	mgr = page.mgr
	assert mgr.getRule("A", layer="addon").inReferenceCycle is True
	assert mgr.getRule("B", layer="scratchpad").inReferenceCycle is True
	mgr.unload("scratchpad")
	assert mgr.getRule("A", layer="addon").inReferenceCycle is False
	assert mgr.getRule("B", layer="addon").inReferenceCycle is False


def test_layerInsertedAtIndexTakesPrecedenceAccordingly(layered):
	mgr = layered.mgr
	mgr.load("low", 0, {"A": ruleData("A", "#b3")})
	assert list(mgr._layers) == ["low", "addon", "user"]
	assert mgr.resolveRule("A").layer == "user"
	mgr.load("top", None, {"A": ruleData("A", "#b3")})
	assert mgr.resolveRule("A").layer == "top"


def test_getRulesOfLayer(layered):
	assert [rule.name for rule in layered.mgr.getRules("addon")] == ["A", "B"]
	assert [rule.layer for rule in layered.mgr.getRules() if rule.name == "A"] == ["user", "addon"]


def test_removeRuleKeepsHomonymOfOtherLayer(layered):
	mgr = layered.mgr
	mgr.removeRule(mgr.getRule("A", layer="user"))
	assert mgr.resolveRule("A").layer == "addon"
	assert ("A", "b2") not in names(mgr.getResults())
	mgr.removeRule(mgr.getRule("A", layer="addon"))
	assert mgr.resolveRule("A") is None
	assert "A" not in mgr._rules


def test_unloadLayerDropsItsResultsOnly(layered):
	mgr = layered.mgr
	mgr.unload("user")
	assert names(mgr.getResults()) == [("B", "b3")]
	assert mgr.resolveRule("A").layer == "addon"
	assert "user" not in mgr._layers


def test_getResultsByName(layered):
	assert names(layered.mgr.getResultsByName("A")) == [("A", "b2")]
	assert layered.mgr.getResultsByName("Missing") == []


@pytest.mark.parametrize(
	("layer", "expected"),
	[(False, [("A", "b2")]), ("user", [("A", "b2")]), ("addon", [])],
	ids=["anyLayer", "layerOfTheRule", "layerBelowTheRule"],
)
def test_getResultsByNameOfLayer(layered, layer, expected):
	assert names(layered.mgr.getResultsByName("A", layer=layer)) == expected


def test_getActionsIncludesCustomActions(ruleHandler, env):
	class CustomModule:
		name = "Custom"
		layers = ()

		def action_foo(self, result, gesture):
			"""Foo action"""

		def action_bar(self, result, gesture):
			pass

	page = Page(ruleHandler, buildDocument(), {"user": {}}, webModule=CustomModule())
	actions = page.mgr.getActions()
	assert actions["foo"] == "*Foo action"
	assert actions["bar"] == "*bar"
	assert actions["moveto"] == ruleHandler.builtinActions["moveto"]


# Updates


def test_resultsSortedByOffsetWidestFirst(ruleHandler, env):
	page = Page(
		ruleHandler,
		buildDocument(),
		{
			"user": {
				"Button": ruleData("Button", "button", multiple=True),
				"Main": ruleData("Main", "#main", ruleType="zone"),
				"Body": ruleData("Body", "body", ruleType="zone"),
			},
		},
	)
	assert names(page.mgr.getResults()) == [
		("Body", "body"),
		("Main", "main"),
		("Button", "b1"),
		("Button", "b2"),
		("Button", "b3"),
	]
	assert names(page.mgr.getAllResults()) == names(page.mgr.getResults())


def test_resultsCachedUntilDocumentChanges(ruleHandler, env):
	page = Page(ruleHandler, buildDocument(), {"user": {"B": ruleData("B", "#b2")}})
	rule = page.mgr.getRule("B", layer="user")
	first = rule.getResults()
	assert names(first) == [("B", "b2")]
	# Same document identifier: no new evaluation
	assert page.mgr.update(page.nodeManager) is False
	assert rule.getResults() is first
	assert page.update(buildDocument(withB2=False)) is True
	assert rule.getResults() == []
	assert page.mgr.getResults() == ()


def test_forcedUpdateReevaluates(ruleHandler, env):
	page = Page(ruleHandler, buildDocument(), {"user": {"B": ruleData("B", "#b2")}})
	rule = page.mgr.getRule("B", layer="user")
	first = rule.getResults()
	assert page.mgr.update(page.nodeManager, force=True) is True
	assert rule.getResults() is not first


def test_updateNotReadyDocument(ruleHandler, env):
	page = Page(ruleHandler, buildDocument(), {"user": {"B": ruleData("B", "#b2")}})
	page.nodeManager.isReady = False
	assert page.update() is False
	assert not page.mgr.isReady
	assert page.mgr.getResults() == []
	assert page.mgr.getPageTypes() == []
	assert page.mgr.getPageTitle() is None


def test_updateSchedulesAutoActionCheck(ruleHandler, env):
	page = Page(ruleHandler, buildDocument(), {"user": {}})
	assert len(env.callLater) == 1
	pending = env.callLater[0]
	page.update()
	assert pending.cancelled
	page.mgr.terminate()
	assert env.callLater[-1].cancelled
	assert page.mgr.update(page.nodeManager) is None


def test_emptyDocument(ruleHandler, env):
	root = e("body", id="body", offset=0, size=0)
	page = Page(
		ruleHandler,
		root,
		{"user": {"B": ruleData("B", "button"), "T": ruleData("T", "h1", ruleType="pageType")}},
	)
	assert page.mgr.isReady
	assert page.mgr.getResults() == ()
	assert page.mgr.getPageTypes() == []
	assert page.mgr.getPageTitle() == "Window title"
	page.mgr.checkAutoAction()
	assert env.queued == []


def test_ruleEvaluationErrorReportedOnce(ruleHandler, env, caplog, monkeypatch):
	page = Page(
		ruleHandler,
		buildDocument(),
		{"user": {"B": ruleData("B", "#b2"), "C": ruleData("C", "#b3")}},
	)
	rule = page.mgr.getRule("B", layer="user")

	def fail():
		raise RuntimeError("boom")

	monkeypatch.setattr(rule, "_getResults", fail)
	caplog.clear()
	page.update()
	page.update()
	assert caplog.text.count("Error while evaluating") == 1
	# The other rules are still evaluated
	assert names(page.mgr.getResults()) == [("C", "b3")]


def test_checkReadyCatchesUpPendingUpdate(ruleHandler, env):
	page = Page(ruleHandler, buildDocument(), {"user": {"B": ruleData("B", "#b2")}})
	page.nodeManager.identifier += 1
	assert not page.mgr.isReady
	assert not page.mgr.checkReady()
	assert env.messages == ["Not ready"]
	assert page.mgr.checkReady(catchUp=True)
	assert names(page.mgr.getResults()) == [("B", "b2")]


def test_checkReadyDoesNotCatchUpWhileAnalyzing(ruleHandler, env):
	page = Page(ruleHandler, buildDocument(), {"user": {}})
	page.nodeManager.identifier += 1
	page.nodeManager.updating = True
	assert not page.mgr.checkReady(catchUp=True)


def test_webModuleForControlIdWithoutSubModules(ruleHandler, env):
	page = Page(ruleHandler, buildDocument(), {"user": {}})
	assert page.mgr.getWebModuleForControlId((1, 2)) is page.webModule
	page.nodeManager.identifier += 1
	assert page.mgr.getWebModuleForControlId((1, 2)) is None


# Page title and page types


@pytest.mark.parametrize(
	("rules", "expected"),
	[
		({}, "Window title"),
		({"T1": ruleData("T1", "#title", ruleType="pageTitle1")}, "Home"),
		(
			{
				"T1": ruleData("T1", "#title", ruleType="pageTitle1"),
				"T2": ruleData("T2", "#subtitle", ruleType="pageTitle2"),
			},
			"Home - Details",
		),
		({"T2": ruleData("T2", "#subtitle", ruleType="pageTitle2")}, "Window title - Details"),
		({"T1": ruleData("T1", "#title", ruleType="pageTitle1", customValue="Custom")}, "Custom"),
	],
	ids=["windowTitle", "title1", "title1And2", "title2Only", "customValue"],
)
def test_getPageTitle(ruleHandler, env, rules, expected):
	page = Page(ruleHandler, buildDocument(subtitle="Details"), {"user": rules})
	assert page.mgr.getPageTitle() == expected


def test_firstPageTitleResultInDocumentOrder(ruleHandler, env):
	page = Page(
		ruleHandler,
		buildDocument(),
		{
			"user": {
				"Late": ruleData("Late", "#b3", ruleType="pageTitle1"),
				"Early": ruleData("Early", "#b1", ruleType="pageTitle1"),
			},
		},
	)
	assert page.mgr.getPageTitle() == "One"


def test_checkPageTitleNotifiesChanges(ruleHandler, env, monkeypatch):
	sent = []
	monkeypatch.setattr(ruleHandler.webAppScheduler.scheduler, "send", lambda **kw: sent.append(kw))
	page = Page(
		ruleHandler,
		buildDocument(),
		{"user": {"T1": ruleData("T1", "#title", ruleType="pageTitle1")}},
	)
	page.webModule.activePageTitle = None
	assert page.mgr.checkPageTitle() is True
	assert page.webModule.activePageTitle == "Home"
	assert page.mgr.checkPageTitle() is False
	assert [kw.get("name") for kw in sent].count("webModule_pageChanged") == 1


@pytest.mark.parametrize(
	("contextPageTitle", "title", "matched"),
	[
		("Home", "Home", True),
		("Home", "Other", False),
		("!Home", "Home", False),
		("!Home", "Other", True),
		("\\!Home", "!Home", True),
		("  ", "Other", True),
	],
	ids=["equal", "different", "negatedEqual", "negatedDifferent", "escapedBang", "blank"],
)
def test_contextPageTitle(ruleHandler, env, contextPageTitle, title, matched):
	marker = ruleData("M", "#b1")
	marker["criteria"][0]["selector"]["contextPageTitle"] = contextPageTitle
	page = Page(
		ruleHandler,
		buildDocument(title=title),
		{"user": {"M": marker, "T1": ruleData("T1", "#title", ruleType="pageTitle1")}},
	)
	assert bool(page.mgr.getResultsByName("M")) is matched


def test_getPageTypes(ruleHandler, env):
	buttons = ruleData("Buttons", "#b1", ruleType="pageType")
	buttons["criteria"].append({"selector": {"mode": "css", "css": "#b3"}})
	buttons["alternativesMode"] = "all"
	page = Page(
		ruleHandler,
		buildDocument(),
		{
			"user": {
				"Buttons": buttons,
				"Missing": ruleData("Missing", "#missing", ruleType="pageType"),
				"Marker": ruleData("Marker", "#b1"),
			},
		},
	)
	assert len(page.mgr.getResultsByName("Buttons")) == 2
	assert page.mgr.getPageTypes() == ["Buttons"]


@pytest.mark.parametrize(
	("contextPageType", "matched"),
	[("Home", True), ("!Home", False), ("Other", False), ("Home & !Other", True), ("Missing", False)],
	ids=["present", "negatedPresent", "absent", "expression", "missingRule"],
)
def test_contextPageType(ruleHandler, env, contextPageType, matched):
	marker = ruleData("M", "#b1")
	marker["criteria"][0]["selector"]["contextPageType"] = contextPageType
	page = Page(
		ruleHandler,
		buildDocument(),
		{
			"user": {
				"M": marker,
				"Home": ruleData("Home", "#title", ruleType="pageType"),
				"Other": ruleData("Other", "#missing", ruleType="pageType"),
			},
		},
	)
	assert bool(page.mgr.getResultsByName("M")) is matched


# Auto actions


def autoActionPage(ruleHandler, **rules):
	return Page(
		ruleHandler,
		buildDocument(),
		{"user": {name: ruleData(name, css, autoAction=action) for name, (css, action) in rules.items()}},
	)


def test_autoSpeakOncePerText(ruleHandler, env):
	page = autoActionPage(ruleHandler, Alert=("#b1", "speak"))
	page.mgr.checkAutoAction()
	assert len(env.queued) == 1
	assert env.sounds == ["errorMessage"]
	assert env.cancelSpeech == 1
	func, args = env.queued[0]
	func(*args)
	assert env.messages == ["One"]
	page.update()
	page.mgr.checkAutoAction()
	assert len(env.queued) == 1
	page.update(buildDocument(b1Text="Changed"))
	page.mgr.checkAutoAction()
	assert len(env.queued) == 2


def test_autoActionTriggersAgainWhenShownAgain(ruleHandler, env):
	page = autoActionPage(ruleHandler, Alert=("#b2", "speak"))
	page.mgr.checkAutoAction()
	assert len(env.queued) == 1
	page.update(buildDocument(withB2=False))
	page.mgr.checkAutoAction()
	assert page.mgr.triggeredIdentifiers == {}
	page.update(buildDocument())
	page.mgr.checkAutoAction()
	assert len(env.queued) == 2


def test_autoMovetoOnlyFirstNewResult(ruleHandler, env):
	page = autoActionPage(ruleHandler, First=("#b1", "moveto"), Second=("#b3", "moveto"))
	page.mgr.checkAutoAction()
	assert len(env.queued) == 1
	func, _args = env.queued[0]
	assert func.__self__.name == "First"
	assert page.mgr.lastAutoMoveto == ("user", "First")
	# Already triggered: no move on the next update
	page.update()
	page.mgr.checkAutoAction()
	assert len(env.queued) == 1


def test_autoMovetoSameRuleThrottled(ruleHandler, env, monkeypatch):
	page = autoActionPage(ruleHandler, First=("#b1", "moveto"))
	page.mgr.checkAutoAction()
	assert len(env.queued) == 1
	# A new control matched by the same rule within 4 seconds
	page.mgr.triggeredIdentifiers.clear()
	page.mgr.checkAutoAction()
	assert len(env.queued) == 1
	page.mgr.triggeredIdentifiers.clear()
	page.mgr.lastAutoMovetoTime -= 5
	page.mgr.checkAutoAction()
	assert len(env.queued) == 2


def test_unknownAutoActionLogged(ruleHandler, env, caplog):
	page = autoActionPage(ruleHandler, Bogus=("#b1", "bogus"))
	with caplog.at_level(logging.ERROR):
		page.mgr.checkAutoAction()
	assert "Unknown Auto Action 'bogus'" in caplog.text
	assert env.queued == []


def test_autoActionCancelledByAlternative(ruleHandler, env):
	data = ruleData("Alert", "#b1", criteriaProperties={"autoAction": None}, autoAction="speak")
	page = Page(ruleHandler, buildDocument(), {"user": {"Alert": data}})
	page.mgr.checkAutoAction()
	assert env.queued == []


def test_autoActionSkippedWhenNotReady(ruleHandler, env):
	page = autoActionPage(ruleHandler, Alert=("#b1", "speak"))
	page.nodeManager.identifier += 1
	page.mgr.checkAutoAction()
	assert env.queued == []


# Mutated controls


def test_mutatedControls(ruleHandler, env):
	page = Page(
		ruleHandler,
		buildDocument(),
		{
			"user": {
				"Button": ruleData("Button", "#b3", mutation="button"),
				"Labelled": ruleData("Labelled", "#b3", mutation="labelled", customName="Label"),
				"Heading": ruleData("Heading", "#b1", mutation="heading.2"),
			},
		},
	)
	mgr = page.mgr
	assert mgr.hasMutatedControls
	entries = list(mgr.iterMutatedControls())
	assert [entry.node.id for entry in entries] == ["b1", "b3"]
	b3 = mgr.getMutatedControl(entries[1].controlId)
	assert b3.attrs == {"role": "BUTTON", "name": "Label"}
	assert [entry.node.id for entry in mgr.iterMutatedControls("previous")] == ["b3", "b1"]
	assert [entry.node.id for entry in mgr.iterMutatedControls("next", offset=20)] == ["b3"]
	assert [entry.node.id for entry in mgr.iterMutatedControls("previous", offset=60)] == ["b1"]
	assert [entry.node.id for entry in mgr.iterMutatedControls("up", offset=62)] == ["b3"]
	assert list(mgr.iterMutatedControls("up", offset=60)) == []
	with pytest.raises(ValueError):
		list(mgr.iterMutatedControls("sideways", offset=0))
	page.update(buildDocument(withB2=True, b1Text="Changed"))
	assert len(list(mgr.iterMutatedControls())) == 2


# Sub-modules


CHILD_RULES = {
	"ChildButton": ruleData("ChildButton", "button", multiple=True),
	"ChildTitle": ruleData("ChildTitle", "#title"),
}

PARENT_RULES = {
	"Side": ruleData("Side", "#side", ruleType="zone", subModule="Child"),
	"Button": ruleData("Button", "button", multiple=True),
}


@pytest.fixture
def makeSubModulePage(ruleHandler, env, monkeypatch):
	"""A parent WebModule loading the "Child" sub-module on the "Side" zone."""

	def make(parentRules=PARENT_RULES, childRules=CHILD_RULES, caret=62):
		children = []

		def getWebModule(name):
			child = DummyObj(name=name, layers=[], terminate=Mock())
			child.ruleManager = ruleHandler.RuleManager(child)
			child.createRule = lambda data: ruleHandler.Rule(child.ruleManager, data)
			child.ruleManager.load("user", None, dict(childRules))
			children.append(child)
			return child

		handler = sys.modules["webAccess.webModuleHandler"]
		monkeypatch.setattr(handler, "getCatalog", lambda: [("ref", {"name": "Child"})])
		monkeypatch.setattr(handler, "getWebModule", getWebModule)
		page = Page(ruleHandler, buildDocument(), {"user": dict(parentRules)}, caret=caret)
		page.nodeManager.getControlIdToPosition = lambda: {
			node.controlIdentifier: node.offset for node in page.root.iterSubtree()
		}
		page.update()
		page.children = children
		return page

	return make


@pytest.fixture
def subModulePage(makeSubModulePage):
	return makeSubModulePage()


def test_subModuleContentExcludedFromParent(subModulePage):
	mgr = subModulePage.mgr
	assert names(mgr.getResults()) == [("Button", "b1"), ("Button", "b2"), ("Side", "side")]
	assert mgr.getResultsByName("ChildButton") == []
	(child,) = mgr.subModules.all()
	assert names(child.ruleManager.getResults()) == [("ChildButton", "b3")]
	assert names(mgr.getAllResults()) == [
		("Button", "b1"),
		("Button", "b2"),
		("Side", "side"),
		("ChildButton", "b3"),
	]


def test_subModuleReusedAcrossUpdates(subModulePage):
	mgr = subModulePage.mgr
	(child,) = mgr.subModules.all()
	assert child.ruleManager.parentRuleManager is mgr
	assert child.ruleManager.rootRuleManager is mgr
	assert child.ruleManager.nodeManager is subModulePage.nodeManager
	subModulePage.update(buildDocument())
	assert mgr.subModules.all() == (child,)
	assert child.ruleManager.parentZone.result is mgr.getResultsByName("Side")[0]
	assert names(child.ruleManager.getResults()) == [("ChildButton", "b3")]
	child.terminate.assert_not_called()


def test_subModuleTerminatedWhenNoLongerMatched(subModulePage):
	mgr = subModulePage.mgr
	(child,) = mgr.subModules.all()
	root = buildDocument()
	root.children = [node for node in root.children if node.id != "side"]
	subModulePage.update(root)
	assert mgr.subModules.isEmpty
	child.terminate.assert_called_once_with()


def test_subModuleAtPosition(subModulePage):
	mgr = subModulePage.mgr
	(child,) = mgr.subModules.all()
	b1, b3 = (node for node in subModulePage.root.iterSubtree() if node.id in ("b1", "b3"))
	assert mgr.getWebModuleForControlId(b3.controlIdentifier) is child
	assert mgr.getWebModuleForControlId(b1.controlIdentifier) is subModulePage.webModule
	with pytest.raises(KeyError):
		mgr.getWebModuleForControlId((9, 9))
	assert mgr.subModules.atPosition(89) is child
	assert mgr.subModules.atPosition(90) is None
	assert list(mgr.subModules.iterAtPosition(60)) == [child]
	assert list(mgr.subModules.iterPositions()) == [(60, 90)]
	assert list(mgr.subModules.iterAll()) == [child]
	with pytest.raises(RuntimeError):
		child.ruleManager.getWebModuleForControlId(b3.controlIdentifier)
	with pytest.raises(RuntimeError):
		list(child.ruleManager.iterMutatedControls())


def test_subModuleSharesZone(subModulePage):
	mgr = subModulePage.mgr
	(child,) = mgr.subModules.all()
	(side,) = mgr.getResultsByName("Side")
	child.ruleManager.zone = side.zone
	assert mgr.zone is side.zone
	assert child.ruleManager.zone is side.zone


def test_subModuleCannotLoadItself(ruleHandler, env, monkeypatch, caplog):
	handler = sys.modules["webAccess.webModuleHandler"]
	monkeypatch.setattr(handler, "getCatalog", lambda: [("ref", {"name": "TestModule"})])
	page = Page(
		ruleHandler,
		buildDocument(),
		{
			"user": {
				"Side": ruleData("Side", "#side", ruleType="zone", subModule="TestModule"),
				"Button": ruleData("Button", "button", multiple=True),
			},
		},
	)
	assert page.mgr.subModules.isEmpty
	# Its content is searched as if no sub-module was defined
	assert ("Button", "b3") in names(page.mgr.getResults())
	assert "is this WebModule or an enclosing one" in caplog.text


def test_terminateReleasesSubModules(subModulePage):
	mgr = subModulePage.mgr
	(child,) = mgr.subModules.all()
	mgr.terminate()
	child.terminate.assert_called_once_with()
	assert mgr.webModule is None
	assert mgr.getResults() == []


def test_globalGestureAcrossSubModules(ruleHandler, makeSubModulePage):
	childRules = {"ChildButton": ruleData("ChildButton", "#b3", gestures={"kb:g": ["global", "speak"]})}
	parentRules = {**PARENT_RULES, "Top": ruleData("Top", "#b1", gestures={"kb:t": ["global", "speak"]})}
	page = makeSubModulePage(parentRules, childRules)
	(child,) = page.mgr.subModules.all()
	gesture = SimpleNamespace(normalizedIdentifiers=["kb:g"])
	page.ti.webAccess.webModule = page.webModule
	assert page.mgr.getScript(gesture).__self__.rule.ruleManager is child.ruleManager
	# From within the sub-module, the gestures of the parent apply
	page.ti.webAccess.webModule = child
	script = child.ruleManager.getGlobalScript(SimpleNamespace(normalizedIdentifiers=["kb:t"]))
	assert script.__self__.name == "Top"


def test_cancelCheckAutoActionIncludesSubModules(subModulePage):
	mgr = subModulePage.mgr
	(child,) = mgr.subModules.all()
	parentCall = mgr.timerCheckAutoAction
	childCall = child.ruleManager.timerCheckAutoAction
	mgr.cancelCheckAutoAction()
	assert parentCall.cancelled
	assert childCall.cancelled
	assert child.ruleManager.timerCheckAutoAction is None


def test_previousZoneOfSubModuleWithHomonym(ruleHandler, makeSubModulePage, monkeypatch):
	monkeypatch.setattr(ruleHandler.textInfos, "UNIT_CHARACTER", "character", raising=False)
	parentRules = {**PARENT_RULES, "Main": ruleData("Main", "#main", ruleType="zone")}
	childRules = {"Main": ruleData("Main", "#b3", ruleType="zone")}
	page = makeSubModulePage(parentRules, childRules, caret=80)
	(child,) = page.mgr.subModules.all()
	(parentMain,) = page.mgr.getResultsByName("Main")
	page.mgr.zone = parentMain.zone
	result = page.mgr._getIncrementalResult(page.FakeInfo(80), previous=True, types=("zone",))
	assert result.rule.ruleManager is child.ruleManager


@pytest.mark.parametrize(
	("fromChild", "caret", "previous", "expected"),
	[
		(False, 40, False, ("ChildButton", "b3")),
		(False, 95, True, ("ChildButton", "b3")),
		(True, 40, False, ("ChildButton", "b3")),
		(True, 60, True, ("Button", "b2")),
	],
	ids=["nextIntoSubModule", "previousIntoSubModule", "nextFromSubModule", "previousOutOfSubModule"],
)
def test_zoneRestrictionIncludesSubModules(
	ruleHandler,
	makeSubModulePage,
	monkeypatch,
	fromChild,
	caret,
	previous,
	expected,
):
	parentRules = {**PARENT_RULES, "Body": ruleData("Body", "#body", ruleType="zone")}
	page = makeSubModulePage(parentRules)
	(child,) = page.mgr.subModules.all()
	(body,) = page.mgr.getResultsByName("Body")
	page.mgr.zone = body.zone
	mgr = child.ruleManager if fromChild else page.mgr
	result = mgr._getIncrementalResult(
		page.FakeInfo(caret),
		previous=previous,
		types=("marker",),
		respectZone=True,
		honourSkip=False,
	)
	assert (result.name, result.node.id) == expected
