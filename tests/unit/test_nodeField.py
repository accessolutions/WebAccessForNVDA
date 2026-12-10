# tests/unit/test_nodeField.py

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

"""Tests for `NodeManager` and `NodeField`: offsets, search, navigation, readiness and actions."""

import copy
import sys
import threading
import weakref
from types import SimpleNamespace
from xml.sax.saxutils import escape

import pytest

from .support import DummyObj

_SHORT_ATTRS = {
	"tag": "IAccessible2::attribute_tag",
	"id": "IAccessible2::attribute_id",
	"cls": "IAccessible2::attribute_class",
	"role": "role",
	"name": "name",
}


def ctrl(controlId, *children, **attrs):
	attrsXml = "".join(f' {_SHORT_ATTRS[key]}="{escape(value)}"' for key, value in attrs.items())
	return (
		f'<control controlIdentifier_docHandle="1" controlIdentifier_ID="{controlId}"{attrsXml}>'
		+ "".join(children)
		+ "</control>"
	)


def text(value):
	return f"<text>{escape(value)}</text>"


# body[ul.list.main[li "Apple", li "Banana"], p#intro "Cherry pie"]
# Offsets: Apple 0-5, Banana 5-11, Cherry pie 11-21
DOC = ctrl(
	1,
	ctrl(2, ctrl(3, text("Apple"), tag="li"), ctrl(4, text("Banana"), tag="li"), tag="ul", cls="list main"),
	ctrl(5, text("Cherry pie"), tag="p", id="intro"),
	tag="body",
	role="DOCUMENT",
)


class FakeInfo:
	def __init__(self, ti, start, end):
		self.obj = ti
		self._startOffset = start
		self._endOffset = end
		self.NVDAObjectAtStart = ti.objAtStart

	@property
	def text(self):
		return f"text {self._startOffset}-{self._endOffset}"

	def _normalizeControlField(self, attrs):
		field = dict(attrs)
		field.setdefault("role", "section")
		field.setdefault("states", set())
		return field


class FakeTreeInterceptor:
	VBufHandle = 1

	def __init__(self, xml, docLen=1000):
		self.xml = xml
		self.docLen = docLen
		self.postDocLen = None
		self.isReady = True
		self.caret = 0
		self.selection = None
		self.objAtStart = None
		self.activated = []
		self.calls = 0

	def makeTextInfo(self, position):
		self.calls += 1
		if position == "all":
			end = self.docLen
			if self.postDocLen is not None and self.calls >= 2:
				end = self.postDocLen
			return FakeInfo(self, 0, end)
		if position == "caret":
			return FakeInfo(self, self.caret, self.caret)
		start, end = position
		return FakeInfo(self, start, end)

	def _activatePosition(self, info):
		self.activated.append((info._startOffset, info._endOffset))


@pytest.fixture
def makeManager(nodeHandler, monkeypatch):
	"""Factory of a ready `NodeManager` on a fake tree interceptor serving the given XML."""

	def factory(xml=DOC, **kwargs):
		ti = FakeTreeInterceptor(xml)
		monkeypatch.setattr(nodeHandler.treeInterceptorHandler, "runningTable", {ti})
		monkeypatch.setattr(nodeHandler, "VBuf_getTextInRange", lambda handle, start, end, markup: ti.xml)
		mgr = nodeHandler.NodeManager(ti, initialUpdate=False, **kwargs)
		assert mgr.update(notifyScheduler=False)
		return mgr, ti

	return factory


@pytest.fixture
def doc(makeManager):
	mgr, ti = makeManager()
	body = mgr.mainNode
	ul, p = body.children
	li3, li4 = ul.children
	return SimpleNamespace(
		mgr=mgr,
		ti=ti,
		body=body,
		ul=ul,
		li3=li3,
		li4=li4,
		p=p,
		apple=li3.children[0],
		banana=li4.children[0],
		cherry=p.children[0],
	)


@pytest.fixture
def scheduler(monkeypatch):
	"""A stub of the scheduler of `webAppScheduler`, recording the events sent."""
	events = []
	sched = SimpleNamespace(send=lambda **kwargs: events.append(kwargs), events=events)
	monkeypatch.setitem(sys.modules, "webAccess.webAppScheduler", SimpleNamespace(scheduler=sched))
	return sched


@pytest.fixture
def simpleCriteria(nodeHandler, monkeypatch):
	"""A minimal `ruleHandler.getSimpleSearchKwargs`, for the criteria of relative paths."""

	def getSimpleSearchKwargs(critData, raiseOnUnsupported=False):
		kwargs = {}
		for prop, value in critData.items():
			if prop == "text":
				kwargs["in_text"] = value
			elif prop in ("tag", "id", "role"):
				kwargs[f"eq_{prop}"] = [value]
			else:
				raise ValueError(prop)
		return kwargs

	monkeypatch.setattr(
		sys.modules["webAccess.ruleHandler"],
		"getSimpleSearchKwargs",
		getSimpleSearchKwargs,
		raising=False,
	)
	nodeHandler._compileRelativePathCriteria.cache_clear()
	yield
	nodeHandler._compileRelativePathCriteria.cache_clear()


def names(nodes):
	result = []
	for node in nodes:
		if hasattr(node, "control"):
			result.append(node.tag)
		else:
			result.append(node.text)
	return result


# Tree and offsets


def test_offsetsAndSizes(doc):
	spans = {
		name: (getattr(doc, name).offset, len(getattr(doc, name)))
		for name in ("body", "ul", "li3", "li4", "p", "apple", "banana", "cherry")
	}
	assert spans == {
		"body": (0, 21),
		"ul": (0, 11),
		"li3": (0, 5),
		"li4": (5, 6),
		"p": (11, 10),
		"apple": (0, 5),
		"banana": (5, 6),
		"cherry": (11, 10),
	}


def test_controlAttributes(doc):
	assert doc.ul.controlIdentifier == (1, 2)
	assert doc.ul.className == "list main"
	assert doc.p.id == "intro"
	# Format nodes inherit the identifier of their control
	assert doc.banana.controlIdentifier == (1, 4)
	assert [child.index for child in doc.ul.children] == [0, 1]
	assert doc.li4.parent is doc.ul


def test_tagIsLowerCased(makeManager):
	mgr, _ti = makeManager(ctrl(1, text("x"), tag="DIV"))
	assert mgr.mainNode.tag == "div"


def test_htmlAttribFallbacks(nodeHandler):
	mgr = nodeHandler.NodeManager(None)
	attrs = {
		"role": "section",
		"states": set(),
		"IHTMLDOMNode::nodeName": "SPAN",
		"HTMLAttrib::id": "i",
		"HTMLAttrib::className": "c",
		"HTMLAttrib::src": "s.png",
	}
	node = nodeHandler.NodeField("control", attrs, None, 0, mgr)
	assert (node.tag, node.id, node.className, node.src) == ("span", "i", "c", "s.png")


def test_unexpectedNodeTypeIsRejected(nodeHandler):
	mgr = nodeHandler.NodeManager(None)
	with pytest.raises(ValueError):
		nodeHandler.NodeField("comment", {}, None, 0, mgr)


def test_previousTextNode(doc):
	assert doc.body.previousTextNode is None
	assert doc.li4.previousTextNode is doc.apple
	assert doc.p.previousTextNode is doc.banana


@pytest.mark.parametrize(
	("offset", "expected"),
	[
		pytest.param(0, "Apple", id="start"),
		pytest.param(4, "Apple", id="lastCharOfNode"),
		pytest.param(5, "Banana", id="boundaryBelongsToNextNode"),
		pytest.param(20, "Cherry pie", id="lastChar"),
		pytest.param(21, None, id="endOfDocument"),
		pytest.param(-1, None, id="negative"),
	],
)
def test_searchOffset(doc, offset, expected):
	node = doc.mgr.searchOffset(offset)
	assert (node.text if node is not None else None) == expected


def test_searchOffsetCountsUtf16CodeUnits(makeManager):
	# U+1F600 counts for 2 offsets, as in the virtual buffer
	mgr, _ti = makeManager(
		ctrl(1, text("a"), '<text><unich value="55357"/><unich value="56832"/>b</text>', text("c")),
	)
	_first, emoji, last = mgr.mainNode.children
	assert emoji.text == "\U0001f600b"
	assert mgr.searchOffset(3) is emoji
	assert mgr.searchOffset(4) is last
	assert last.offset == 4


def test_firstAndNextTextNode(doc):
	assert doc.ul.firstTextNode() is doc.apple
	assert doc.li3.nextTextNode() is doc.banana
	assert doc.ul.nextTextNode() is doc.cherry
	assert doc.p.nextTextNode() is None


def test_contains(doc):
	assert doc.li3 in doc.ul
	assert doc.apple in doc.body
	assert not (doc.li3 in doc.p)
	assert not (doc.ul in doc.li3)


@pytest.mark.parametrize(
	("first", "second", "expected"),
	[
		pytest.param("ul", "li3", "li3", id="ancestorFirst"),
		pytest.param("li3", "ul", "li3", id="descendantFirst"),
		pytest.param("body", "banana", "banana", id="deepDescendant"),
		pytest.param("ul", "ul", "ul", id="sameNode"),
		pytest.param("li3", "li4", None, id="siblings"),
		pytest.param("ul", "p", None, id="differentBranches"),
	],
)
def test_getDeepest(nodeHandler, doc, first, second, expected):
	result = nodeHandler.NodeField.getDeepest(getattr(doc, first), getattr(doc, second))
	assert result is (getattr(doc, expected) if expected else None)


def test_getDeepestWithEmptyControlAfterSibling(nodeHandler, makeManager):
	mgr, _ti = makeManager(ctrl(1, ctrl(2, text("ab"), tag="li"), ctrl(3, tag="span"), tag="ul"))
	ul = mgr.mainNode
	span = ul.children[1]
	assert (span.offset, span.size) == (2, 0)
	assert nodeHandler.NodeField.getDeepest(ul, span) is span


def test_getControlIdToPosition(doc):
	assert doc.mgr.getControlIdToPosition() == {
		(1, 1): 0,
		(1, 2): 0,
		(1, 3): 0,
		(1, 4): 5,
		(1, 5): 11,
	}


def test_getControlIdToPositionReportsDoubles(nodeHandler, makeManager, monkeypatch):
	warnings = []
	monkeypatch.setattr(nodeHandler.log, "debugWarning", warnings.append, raising=False)
	mgr, _ti = makeManager(ctrl(1, ctrl(7, text("ab")), ctrl(7, text("cd"))))
	# The first occurrence wins
	assert mgr.getControlIdToPosition()[(1, 7)] == 0
	assert len(warnings) == 1


# Text search


def test_searchStringReturnsTextNodes(doc):
	assert doc.body.searchString("an") == [doc.banana]
	assert doc.body.searchString(["Apple", "pie"]) == [doc.apple, doc.cherry]
	assert doc.body.searchString("Durian") == []


def test_searchStringLimitAndExclude(doc):
	assert doc.body.searchString("e", limit=1) == [doc.apple]
	assert doc.body.searchString("e", exclude={doc.ul}) == [doc.cherry]
	assert doc.body.searchString("e", exclude=True) == []
	# A text node always tests itself
	assert doc.apple.searchString("App", exclude=True) == [doc.apple]


def test_managerSearchString(doc):
	assert doc.mgr.searchString("Cherry") == [doc.cherry]


# Criteria search (historical semantics)


def test_searchNodeByTag(doc):
	assert doc.body.searchNode(eq_tag=["li"]) == [doc.li3, doc.li4]


def test_searchNodeDoesNotDescendIntoMatches(doc):
	assert doc.body.searchNode(eq_tag=["ul", "li"]) == [doc.ul]


def test_searchNodeCriterionSatisfiedByAncestor(doc):
	assert doc.body.searchNode(eq_className=["main"], eq_tag=["li"]) == [doc.li3, doc.li4]
	# Each class name is tested separately
	assert doc.body.searchNode(eq_className=["list main"]) == []


def test_searchNodeNegativeCriterionPrunesSubtree(doc):
	assert doc.body.searchNode(notEq_tag=["ul"], eq_tag=["li"]) == []
	assert doc.body.searchNode(notIn_className=["mai"], eq_tag=["li"]) == []
	assert doc.body.searchNode(notEq_tag=["ol"], eq_tag=["li"]) == [doc.li3, doc.li4]


def test_searchNodeInTest(doc):
	assert doc.body.searchNode(in_id=["int"]) == [doc.p]


def test_searchNodeStates(doc):
	doc.li4.states = {"SELECTED", "FOCUSABLE"}
	assert doc.body.searchNode(eq_tag=["li"], eq_states=["SELECTED"]) == [doc.li4]
	assert doc.body.searchNode(eq_tag=["li"], notEq_states=["SELECTED"]) == [doc.li3]


def test_searchNodeMissingProperty(doc):
	# Format nodes have no tag: positive tests fail, negative ones succeed
	assert doc.apple.searchNode(eq_tag=["li"]) == []
	assert doc.apple.searchNode(notEq_tag=["li"]) == [doc.apple]


def test_searchNodeWithTextReturnsTheTextNodes(doc):
	assert doc.body.searchNode(eq_tag=["li"], in_text=["Ban"]) == [doc.banana]


def test_searchNodePrevText(doc):
	assert doc.body.searchNode(eq_tag=["p"], in_prevText="Bana") == [doc.p]
	assert doc.body.searchNode(eq_tag=["p"], in_prevText="Apple") == []


def test_searchNodeLimit(doc):
	assert doc.body.searchNode(eq_tag=["li", "p"], limit=2) == [doc.li3, doc.li4]
	assert doc.body.searchNode(eq_tag=["li", "p"], limit=1) == [doc.li3]


def test_searchNodeExclude(doc):
	assert doc.body.searchNode(eq_tag=["li", "p"], exclude={doc.li3}) == [doc.li4, doc.p]
	assert doc.body.searchNode(eq_tag=["li"], exclude=True) == []


def test_searchNodeRelativePath(doc):
	# A matched node from which the path cannot be walked yields no result
	assert doc.body.searchNode(eq_tag=["li"], relativePath="r") == [doc.li4]
	assert doc.body.searchNode(eq_tag=["li"], relativePath="u") == [doc.ul, doc.ul]
	assert doc.body.searchNode(eq_tag=["li"], relativePath="u", limit=1) == [doc.ul]


def test_searchNodeIgnoresMalformedKeys(doc, caplog):
	assert doc.body.searchNode(eq_tag=["p"], bogus=["x"]) == [doc.p]
	assert "Unexpected argument" in caplog.text


def test_searchNodeSameNode(doc):
	# Nested matches are returned, and all the criteria apply to the element itself
	assert doc.body.searchNode(sameNode=True, notEq_tag=["body"]) == [doc.ul, doc.li3, doc.li4, doc.p]
	assert doc.body.searchNode(sameNode=True, eq_className=["main"], eq_tag=["li"]) == []
	assert doc.body.searchNode(sameNode=True, eq_tag=["li"], in_text=["Ban"]) == [doc.li4]


def test_searchNodeMatcher(doc):
	def matcher(node):
		return node.tag in ("ul", "li")

	assert doc.body.searchNode(matcher=matcher) == [doc.ul, doc.li3, doc.li4]
	assert doc.body.searchNode(matcher=matcher, limit=2) == [doc.ul, doc.li3]
	assert doc.body.searchNode(matcher=matcher, exclude={doc.ul}) == []
	assert doc.body.searchNode(matcher=matcher, relativePath="r") == [doc.p, doc.li4]


def test_managerSearchNodeRootsAndExclude(doc):
	mgr = doc.mgr
	assert mgr.searchNode(eq_tag=["li"]) == [doc.li3, doc.li4]
	assert mgr.searchNode(roots=[doc.li4, doc.p], eq_tag=["li", "p"]) == [doc.li4, doc.p]
	assert mgr.searchNode(roots=[doc.li4, doc.p], exclude=[doc.p], eq_tag=["li", "p"]) == [doc.li4]


@pytest.mark.parametrize(("limit", "expected"), [(1, ["li3"]), (2, ["li3", "li4"]), (3, ["li3", "li4", "p"])])
def test_managerSearchNodeLimitAcrossRoots(doc, limit, expected):
	result = doc.mgr.searchNode(roots=[doc.ul, doc.p], eq_tag=["li", "p"], limit=limit)
	assert result == [getattr(doc, name) for name in expected]


# Relative paths


@pytest.mark.parametrize(
	("start", "path", "expected"),
	[
		pytest.param("li3", "u", "ul", id="up"),
		pytest.param("ul", "d", "li3", id="down"),
		pytest.param("li4", "l", "li3", id="left"),
		pytest.param("li3", "r", "li4", id="right"),
		pytest.param("li3", "ur", "p", id="upThenRight"),
		pytest.param("li3", "a", "li4", id="after"),
		pytest.param("li4", "a", "p", id="afterLeavingParent"),
		pytest.param("p", "b", "li4", id="before"),
		pytest.param("li3", "", "li3", id="empty"),
		pytest.param("body", "u", None, id="upFromRoot"),
		pytest.param("apple", "d", None, id="downFromLeaf"),
		pytest.param("li3", "l", None, id="leftOfFirst"),
		pytest.param("li4", "r", None, id="rightOfLast"),
		pytest.param("body", "r", None, id="rightOfRoot"),
		pytest.param("cherry", "a", None, id="afterLast"),
		pytest.param("li3", "b", None, id="beforeFirst"),
	],
)
def test_walk(doc, start, path, expected):
	result = getattr(doc, start).walk(path)
	assert result is (getattr(doc, expected) if expected else None)


def test_walkInvalidStep(doc, caplog):
	assert doc.li3.walk("ux") is None
	assert "Invalid step" in caplog.text


@pytest.mark.usefixtures("simpleCriteria")
@pytest.mark.parametrize(
	("start", "path", "expected"),
	[
		pytest.param("apple", "U{'tag': 'ul'}", "ul", id="upUntil"),
		pytest.param("apple", "U{'tag': 'ol'}", None, id="upUntilNotFound"),
		pytest.param("body", "D{'tag': 'p'}", "p", id="downSearchesSubtree"),
		pytest.param("li3", "uc{'tag': 'ul'}r", "p", id="checkPasses"),
		pytest.param("li3", "uc{'tag': 'ol'}r", None, id="checkFails"),
		pytest.param("apple", "A{'tag': 'p'}d", "cherry", id="afterUntilThenDown"),
		pytest.param("body", "D{'text': 'Ban'}", "banana", id="downUntilText"),
		pytest.param("p", "B{'tag': 'li'}", "li4", id="beforeUntil"),
	],
)
def test_walkWithCriteria(doc, start, path, expected):
	result = getattr(doc, start).walk(path)
	assert result is (getattr(doc, expected) if expected else None)


@pytest.mark.usefixtures("simpleCriteria")
@pytest.mark.parametrize(
	"path",
	[
		pytest.param("U", id="missingCriteria"),
		pytest.param("U{'tag': 'ul'", id="unclosed"),
		pytest.param("c{1}", id="notAMapping"),
		pytest.param("c{'tag': }", id="syntaxError"),
		pytest.param("c{'color': 'red'}", id="unsupported"),
	],
)
def test_walkMalformedCriteria(doc, caplog, path):
	assert doc.li3.walk(path) is None
	assert "relative path expression" in caplog.text


# NodeManager readiness and update


def test_readyAfterUpdate(doc):
	assert doc.mgr.isReady
	assert doc.li3.isReady()
	assert doc.mgr.identifier is not None
	assert doc.mgr.treeInterceptorSize == 1000


def test_notReadyWithoutTreeInterceptor(nodeHandler):
	mgr = nodeHandler.NodeManager(None)
	assert not mgr.isReady
	assert not mgr.update()
	assert mgr.searchNode(eq_tag=["li"]) == []
	assert mgr.searchString("x") == []
	assert mgr.searchOffset(0) is None
	assert mgr.getCaretNode() is None
	assert mgr.getControlIdToPosition() == {}


def test_treeInterceptorNoLongerRunning(doc, nodeHandler, monkeypatch):
	monkeypatch.setattr(nodeHandler.treeInterceptorHandler, "runningTable", set())
	assert doc.mgr.treeInterceptor is None
	assert not doc.mgr.isReady
	assert not doc.li3.isReady()


def test_treeInterceptorNotReady(doc):
	doc.ti.isReady = False
	assert not doc.mgr.isReady
	assert not doc.mgr.update(force=True)
	doc.ti.isReady = True
	# The readiness of the manager itself has been reset
	assert not doc.mgr.isReady


def test_emptyVirtualBuffer(doc):
	doc.ti.docLen = 0
	assert not doc.mgr.update(force=True)
	assert doc.mgr.treeInterceptorSize == 0
	assert not doc.mgr.isReady


@pytest.mark.parametrize(
	"vbufText",
	[pytest.param("", id="empty"), pytest.param(RuntimeError("COM"), id="error")],
)
def test_unreadableVirtualBuffer(doc, nodeHandler, monkeypatch, vbufText):
	def getText(handle, start, end, markup):
		if isinstance(vbufText, Exception):
			raise vbufText
		return vbufText

	monkeypatch.setattr(nodeHandler, "VBuf_getTextInRange", getText)
	previous = doc.mgr.mainNode
	assert not doc.mgr.update(force=True)
	assert not doc.mgr.isReady
	assert doc.mgr.mainNode is previous


def test_makeTextInfoFailure(doc, monkeypatch):
	def fail(position):
		raise RuntimeError("dead")

	monkeypatch.setattr(doc.ti, "makeTextInfo", fail)
	assert not doc.mgr.update(force=True)
	assert not doc.mgr.isReady


def test_identifierStrictlyIncreases(doc, nodeHandler, monkeypatch):
	monkeypatch.setattr(nodeHandler, "time", SimpleNamespace(time=lambda: 1.0))
	ids = []
	for _ in range(3):
		assert doc.mgr.update(force=True, notifyScheduler=False)
		ids.append(doc.mgr.identifier)
	assert ids[0] < ids[1] < ids[2]


def test_previousTreeKeptAliveUntilNextUpdate(doc):
	first = doc.mgr.mainNode
	assert doc.mgr.update(force=True, notifyScheduler=False)
	second = doc.mgr.mainNode
	assert second is not first
	assert doc.mgr._previousMainNode is first
	assert doc.mgr.update(force=True, notifyScheduler=False)
	assert doc.mgr._previousMainNode is second


def test_updateNotifiesScheduler(doc, scheduler):
	assert doc.mgr.update(force=True)
	assert scheduler.events == [{"eventName": "nodeManagerUpdated", "nodeManager": doc.mgr}]


def test_sizeChangedDuringParseRequestsNewUpdate(doc, scheduler):
	doc.ti.calls = 0
	doc.ti.postDocLen = 1001
	assert not doc.mgr.update(force=True)
	assert doc.mgr.abortedMidParse
	assert not doc.mgr.isReady
	assert scheduler.events == [{"eventName": "updateNodeManager", "treeInterceptor": doc.ti}]
	# The next successful update clears the flag
	doc.ti.postDocLen = None
	assert doc.mgr.update(notifyScheduler=False)
	assert not doc.mgr.abortedMidParse


def test_synchronousUpdateOfRuleManager(doc):
	calls = []
	ruleManager = SimpleNamespace(update=lambda **kwargs: calls.append(kwargs) or "updated")
	assert doc.mgr.update(force=True, ruleManager=ruleManager) == "updated"
	assert calls == [{"nodeManager": doc.mgr, "force": True}]
	# Unchanged document: the RuleManager decides whether to update
	identifier = doc.mgr.identifier
	assert doc.mgr.update(ruleManager=ruleManager) == "updated"
	assert calls[-1] == {"nodeManager": doc.mgr, "force": False}
	assert doc.mgr.identifier == identifier


def test_invalidXmlKeepsPreviousTree(doc, nodeHandler, monkeypatch):
	previous = doc.mgr.mainNode
	monkeypatch.setattr(nodeHandler, "VBuf_getTextInRange", lambda *args: "<bogus/>")
	with pytest.raises(ValueError):
		doc.mgr.update(force=True)
	assert doc.mgr.mainNode is previous
	assert not doc.mgr.updating


def test_terminate(doc):
	doc.mgr.terminate()
	assert not doc.mgr.isReady
	assert doc.mgr.mainNode is None
	assert doc.mgr.treeInterceptor is None
	assert doc.mgr.searchNode(eq_tag=["li"]) == []
	# The XML signature is forgotten: The next update reparses
	assert doc.mgr._lastXMLSignature is None


def test_getCaretNode(doc):
	doc.ti.caret = 6
	assert doc.mgr.getCaretNode() is doc.banana


def test_getCaretNodeFailure(doc, monkeypatch):
	def fail(position):
		raise RuntimeError("dead")

	monkeypatch.setattr(doc.ti, "makeTextInfo", fail)
	assert doc.mgr.getCaretNode() is None


def test_searchOffsetUsesDevNode(doc):
	doc.mgr.devNode = doc.p
	assert doc.mgr.searchOffset(0) is None
	assert doc.mgr.searchOffset(12) is doc.cherry


# Document URL


@pytest.fixture
def urlNode():
	fetched = []

	def fetchUrl():
		fetched.append(1)
		return "https://example.com/"

	node = DummyObj(controlIdentifier=(1, 42), _fetchUrl=fetchUrl)
	return node, fetched


def test_getDocumentUrlOnMainThreadIsCached(nodeHandler, urlNode):
	mgr = nodeHandler.NodeManager(None)
	node, fetched = urlNode
	assert mgr.getDocumentUrl(node) == "https://example.com/"
	assert mgr.getDocumentUrl(node) == "https://example.com/"
	assert len(fetched) == 1


def test_getDocumentUrlFromOtherThreadIsDeferred(nodeHandler, urlNode, monkeypatch, scheduler):
	callAfter = []
	monkeypatch.setitem(sys.modules, "wx", SimpleNamespace(CallAfter=callAfter.append))
	mgr = nodeHandler.NodeManager(None)
	node, fetched = urlNode
	other = DummyObj(controlIdentifier=(1, 43), _fetchUrl=lambda: "https://example.com/frame")
	results = []

	def worker():
		results.append(mgr.getDocumentUrl(node))
		results.append(mgr.getDocumentUrl(other))

	thread = threading.Thread(target=worker)
	thread.start()
	thread.join()
	assert results == [None, None]
	assert not fetched
	# A single deferred call resolves all the pending URLs
	assert callAfter == [mgr._resolvePendingUrls]
	monkeypatch.setattr(type(mgr), "_get_isReady", lambda self: True)
	mgr._resolvePendingUrls()
	assert mgr.getDocumentUrl(node) == "https://example.com/"
	assert mgr.getDocumentUrl(other) == "https://example.com/frame"
	assert len(fetched) == 1
	assert scheduler.events == [{"eventName": "nodeManagerUpdated", "nodeManager": mgr, "force": True}]


def test_terminateForgetsDocumentUrls(nodeHandler, urlNode, monkeypatch, scheduler):
	monkeypatch.setitem(sys.modules, "wx", SimpleNamespace(CallAfter=lambda func: None))
	mgr = nodeHandler.NodeManager(None)
	node, fetched = urlNode
	other = DummyObj(controlIdentifier=(1, 43), _fetchUrl=lambda: fetched.append(2))
	assert mgr.getDocumentUrl(node) == "https://example.com/"
	thread = threading.Thread(target=mgr.getDocumentUrl, args=(other,))
	thread.start()
	thread.join()
	mgr.terminate()
	assert mgr._urls == {}
	# A resolution already queued on the main thread finds nothing left to do
	mgr._resolvePendingUrls()
	assert fetched == [1]
	assert mgr._urls == {}


def test_resolvePendingUrlsSkipsDeadNodes(nodeHandler, urlNode, scheduler):
	mgr = nodeHandler.NodeManager(None)
	node, _fetched = urlNode
	mgr._pendingUrls[node.controlIdentifier] = weakref.ref(DummyObj())
	mgr._resolvePendingUrls()
	assert mgr._urls == {}
	assert not scheduler.events


def test_urlOnlyForDocuments(doc, monkeypatch):
	monkeypatch.setattr(doc.mgr, "getDocumentUrl", lambda node: f"url of {node.tag}")
	assert doc.body.url == "url of body"
	assert doc.ul.url is None


def test_fetchUrlWalksUpToTheDocumentObject(doc, nodeHandler, monkeypatch):
	accessible = SimpleNamespace(accValue=lambda childId: f"https://example.com/{childId}")
	document = SimpleNamespace(role="DOCUMENT", IAccessibleObject=accessible, IAccessibleChildID=0)
	doc.ti.objAtStart = SimpleNamespace(role="PARAGRAPH", parent=document)
	assert doc.body._fetchUrl() == "https://example.com/0"


def test_fetchUrlWithoutDocumentObject(doc):
	class Orphan:
		role = "PARAGRAPH"

		@property
		def parent(self):
			raise RuntimeError("COM")

	doc.ti.objAtStart = Orphan()
	assert doc.body._fetchUrl() is None


# Actions


def test_getTextInfo(doc):
	info = doc.li4.getTextInfo()
	assert (info._startOffset, info._endOffset) == (5, 11)
	assert doc.li4.getTreeInterceptorText() == "text 5-11"


def test_getTextInfoWhenNotReady(doc):
	doc.ti.isReady = False
	assert doc.li4.getTextInfo() is None
	assert doc.li4.getTreeInterceptorText() == ""
	assert doc.li4.getNVDAObject() is None


def test_moveto(makeManager):
	moves = []
	mgr, ti = makeManager(callbackNodeMoveto=lambda node, reason: moves.append((node, reason)))
	p = mgr.mainNode.children[1]
	assert p.moveto(reason=2)
	assert (ti.selection._startOffset, ti.selection._endOffset) == (11, 11)
	assert moves == [(p, 2)]


def test_movetoWhenNotReady(doc, nodeHandler, monkeypatch):
	sounds = []
	monkeypatch.setattr(nodeHandler, "playWebAccessSound", sounds.append)
	doc.ti.isReady = False
	assert not doc.p.moveto()
	assert doc.ti.selection is None
	assert sounds == ["keyError"]


def test_activate(doc):
	doc.li4.activate()
	assert doc.ti.activated == [(5, 11)]


def test_sayAll(doc, nodeHandler, monkeypatch):
	reads = []
	cursor = SimpleNamespace(CARET=0)
	sayAll = SimpleNamespace(SayAllHandler=SimpleNamespace(readText=reads.append), CURSOR=cursor)
	monkeypatch.setattr(nodeHandler, "speech", SimpleNamespace(sayAll=sayAll), raising=False)
	assert doc.p.sayAll()
	assert reads == [cursor.CARET]


def test_getNVDAObjectAtStart(doc):
	obj = object()
	doc.ti.objAtStart = obj
	assert doc.li4.getNVDAObject() is obj


def test_getNVDAObjectFallsBackToEvent(doc, nodeHandler, monkeypatch):
	calls = []
	monkeypatch.setattr(nodeHandler.winUser, "OBJID_CLIENT", -4, raising=False)
	monkeypatch.setattr(
		nodeHandler.NVDAObjects.IAccessible,
		"getNVDAObjectFromEvent",
		lambda *args: calls.append(args) or "obj",
		raising=False,
	)
	assert doc.li4.getNVDAObject() == "obj"
	assert calls == [(1, -4, 4)]


def test_getNVDAObjectFallbackFailure(doc, nodeHandler, monkeypatch):
	def fail(*args):
		raise RuntimeError("COM")

	monkeypatch.setattr(nodeHandler.winUser, "OBJID_CLIENT", -4, raising=False)
	monkeypatch.setattr(nodeHandler.NVDAObjects.IAccessible, "getNVDAObjectFromEvent", fail, raising=False)
	assert doc.li4.getNVDAObject() is None
	doc.li4.controlIdentifier = (0, 0)
	assert doc.li4.getNVDAObject() is None


def test_mouseMove(doc, nodeHandler, monkeypatch):
	moves = []
	monkeypatch.setattr(
		nodeHandler.winUser,
		"setCursorPos",
		lambda x, y: moves.append(("cursor", x, y)),
		raising=False,
	)
	monkeypatch.setattr(
		nodeHandler.mouseHandler,
		"executeMouseMoveEvent",
		lambda x, y: moves.append(("event", x, y)),
		raising=False,
	)
	doc.ti.objAtStart = SimpleNamespace(location=(10, 20, 31, 41))
	doc.li4.mouseMove()
	assert moves == [("cursor", 25, 40), ("event", 25, 40)]


def test_mouseMoveWithoutLocation(doc, nodeHandler, monkeypatch):
	messages = []
	monkeypatch.setattr(nodeHandler.ui, "message", messages.append, raising=False)
	doc.ti.objAtStart = None
	assert doc.li4.mouseMove() is False
	assert len(messages) == 1


def test_innerText(doc):
	assert doc.ul.innerText.split() == ["Apple", "Banana"]


def test_invalidCharacterIsReplaced(makeManager):
	mgr, _ti = makeManager(ctrl(1, '<text>a<unich value="bogus"/>b</text>'))
	assert mgr.mainNode.children[0].text == "a�b"
	assert mgr.mainNode.size == 3


def test_deepCopySnapshot(doc):
	snapshot = copy.deepcopy(doc.body)
	ul = snapshot.children[0]
	li4 = ul.children[1]
	assert ul is not doc.ul
	assert ul.parent is snapshot
	assert li4.parent is ul
	assert li4.previousTextNode is ul.children[0].children[0]
	assert li4.walk("l") is ul.children[0]
	assert doc.li4.parent is doc.ul
