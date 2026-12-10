# tests/unit/test_selectorIndex.py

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

"""Tests for positive and negative `index` criterion in `ruleHandler.Selector`."""

import unittest
import weakref

from webAccess.nodeMatching import matchesOnSameNode

from . import ADDON_PACKAGE_DIR  # noqa: F401 (installs the stubs)
from .test_alternatives import _DummyObj, _loadRuleHandlerModule
from .test_cssSelectors import Elem, Text


class SearchableElem(Elem):
	"""`Elem` exposing `offset`, `size`, and `searchNode` backed by `matchesOnSameNode`."""

	def __init__(self, tag, *children, offset=0, size=1, **kwargs):
		super().__init__(tag, *children, **kwargs)
		self.offset = offset
		self.size = size
		self.role = 0
		self.states = set()
		self.searchLimits = []

	def searchNode(
		self,
		exclude=None,
		relativePath=None,
		limit=None,
		sameNode=False,
		matcher=None,
		**criteria,
	):
		self.searchLimits.append(limit)
		results = []

		def visit(node):
			nonlocal limit
			if (
				hasattr(node, "control")
				and (matcher is None or matcher(node))
				and matchesOnSameNode(node, criteria, lambda n, t: False)
			):
				results.append(node)
				if limit is not None:
					limit -= 1
					if limit <= 0:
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


def _buildTree():
	"""
	<body>
	  <section id="s1" class="card">
	    <button id="b1" class="btn action">A</button>
	    <button id="b2" class="btn action">B</button>
	  </section>
	  <section id="s2" class="card">
	    <button id="b3" class="btn">C</button>
	  </section>
	  <section id="s3" class="card">
	    <button id="b4" class="btn action">D</button>
	    <button id="b5" class="btn action">E</button>
	  </section>
	</body>
	"""
	nodes = {}

	def e(tag, *children, id=None, **kwargs):
		node = SearchableElem(tag, *children, id=id, **kwargs)
		if id:
			nodes[id] = node
		return node

	root = e(
		"body",
		e(
			"section",
			e("button", Text("A"), id="b1", cls="btn action", offset=10, size=5),
			e("button", Text("B"), id="b2", cls="btn action", offset=20, size=5),
			id="s1",
			cls="card",
			offset=10,
			size=20,
		),
		e(
			"section",
			e("button", Text("C"), id="b3", cls="btn", offset=40, size=5),
			id="s2",
			cls="card",
			offset=40,
			size=10,
		),
		e(
			"section",
			e("button", Text("D"), id="b4", cls="btn action", offset=60, size=5),
			e("button", Text("E"), id="b5", cls="btn action", offset=70, size=5),
			id="s3",
			cls="card",
			offset=60,
			size=20,
		),
		id="body",
		offset=0,
		size=100,
	)
	return root, nodes


class TestSelectorIndex(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.rh, cls._cleanup = _loadRuleHandlerModule()

	@classmethod
	def tearDownClass(cls):
		cls._cleanup()

	def _makeManager(self, mainNode):
		webMod = _DummyObj(name="TestModule", layers=[])
		mgr = self.rh.RuleManager(webMod)
		webMod.createRule = lambda data: self.rh.Rule(mgr, data)
		nodeMgr = _DummyObj(isReady=True, identifier=1, mainNode=mainNode, treeInterceptor=None)
		mgr._nodeManager = weakref.ref(nodeMgr)
		mgr._keepAlive = (webMod, nodeMgr)
		mgr.nodeManagerIdentifier = 1
		mgr._ready = True
		return mgr

	def test_negativeIndexFromEndAndRoundTrip(self):
		root, _nodes = _buildTree()
		mgr = self._makeManager(root)

		ruleLast = self.rh.Rule(
			mgr,
			{
				"name": "LastAction",
				"type": "marker",
				"criteria": [{"selector": {"mode": "css", "css": "button.action", "index": -1}}],
			},
		)
		self.assertEqual(ruleLast.dump()["criteria"][0]["selector"]["index"], -1)
		results = ruleLast.getResults()
		self.assertEqual([r.node.id for r in results], ["b5"])
		# Negative index must scan without an early-stop positive limit
		self.assertEqual(root.searchLimits[-1], None)

		ruleSecondToLast = self.rh.Rule(
			mgr,
			{
				"name": "PrevAction",
				"type": "marker",
				"criteria": [
					{"selector": {"mode": "sameNode", "tag": "button", "className": "action", "index": -2}},
				],
			},
		)
		self.assertEqual([r.node.id for r in ruleSecondToLast.getResults()], ["b4"])

		ruleOutOfRange = self.rh.Rule(
			mgr,
			{
				"name": "TooFar",
				"type": "marker",
				"criteria": [{"selector": {"mode": "css", "css": "button.action", "index": -10}}],
			},
		)
		self.assertEqual(ruleOutOfRange.getResults(), [])

	def test_positiveIndexKeepsEarlyStopLimit(self):
		root, _nodes = _buildTree()
		mgr = self._makeManager(root)
		rule = self.rh.Rule(
			mgr,
			{
				"name": "SecondAction",
				"type": "marker",
				"criteria": [{"selector": {"mode": "css", "css": "button.action", "index": 2}}],
			},
		)
		self.assertEqual([r.node.id for r in rule.getResults()], ["b2"])
		self.assertEqual(root.searchLimits[-1], 2)

	def test_negativeIndexWithMultiplePropertyStillSelectsSingleOccurrence(self):
		"""Even when `multiple=True` (eg. during F5 `testCriteria`), a negative `index`
		selects only the designated occurrence from the end."""
		root, _nodes = _buildTree()
		mgr = self._makeManager(root)
		rule = self.rh.Rule(
			mgr,
			{
				"name": "LastWithMultiple",
				"type": "marker",
				"properties": {"multiple": True},
				"criteria": [{"selector": {"mode": "css", "css": "button.action", "index": -1}}],
			},
		)
		self.assertEqual([r.node.id for r in rule.getResults()], ["b5"])

	def test_negativeIndexPerParentWhenMultipleContext(self):
		"""When `contextParent` points to a `multiple=True` rule, `index: -1` selects
		the last matching element within each matching parent container, in document order."""
		root, nodes = _buildTree()
		mgr = self._makeManager(root)
		cardsRule = mgr.loadRule(
			"user",
			"Cards",
			{
				"name": "Cards",
				"type": "parent",
				"properties": {"multiple": True},
				"criteria": [{"selector": {"mode": "css", "css": "section.card"}}],
			},
		)
		# Deliberately reverse `_results` to ensure `rootNodes` set is sorted by offset
		cardsRule._results = [
			cardsRule.createResult(cardsRule.criteria[0], nodes["s3"], None, 2),
			cardsRule.createResult(cardsRule.criteria[0], nodes["s2"], None, 1),
			cardsRule.createResult(cardsRule.criteria[0], nodes["s1"], None, 0),
		]

		lastBtnPerCard = mgr.loadRule(
			"user",
			"CardLastAction",
			{
				"name": "CardLastAction",
				"type": "marker",
				"criteria": [
					{
						"selector": {
							"contextParent": "Cards",
							"mode": "css",
							"css": "button.action",
							"index": -1,
						},
					},
				],
			},
		)
		results = lastBtnPerCard.getResults()
		# s1 -> b2, s2 -> no button.action (skipped), s3 -> b5
		self.assertEqual([r.node.id for r in results], ["b2", "b5"])
		self.assertEqual(
			[(r.context.startOffset, r.context.endOffset) for r in results],
			[(10, 30), (60, 80)],
		)

	def test_negatedContextParentKeepsMultipleContext(self):
		"""A negated or unmatched term in `contextParent` must not disable the
		per-parent evaluation enabled by a `multiple=True` parent rule."""
		root, nodes = _buildTree()
		mgr = self._makeManager(root)
		cardsRule = mgr.loadRule(
			"user",
			"Cards",
			{
				"name": "Cards",
				"type": "parent",
				"properties": {"multiple": True},
				"criteria": [{"selector": {"mode": "css", "css": "section.card"}}],
			},
		)
		cardsRule._results = [
			cardsRule.createResult(cardsRule.criteria[0], nodes[id], None, index)
			for index, id in enumerate(("s1", "s2", "s3"))
		]
		firstRule = mgr.loadRule(
			"user",
			"First",
			{
				"name": "First",
				"type": "marker",
				"criteria": [{"selector": {"mode": "css", "css": "#b1"}}],
			},
		)
		firstRule._results = [firstRule.createResult(firstRule.criteria[0], nodes["b1"], None, 0)]
		missingRule = mgr.loadRule(
			"user",
			"Missing",
			{
				"name": "Missing",
				"type": "parent",
				"criteria": [{"selector": {"mode": "css", "css": "aside"}}],
			},
		)
		missingRule._results = []

		rule = mgr.loadRule(
			"user",
			"FirstBtn",
			{
				"name": "FirstBtn",
				"type": "marker",
				"criteria": [
					{
						"selector": {
							"contextParent": "Cards & !First & !Missing",
							"mode": "css",
							"css": "button",
							"index": 1,
						},
					},
				],
			},
		)
		self.assertEqual([r.node.id for r in rule.getResults()], ["b2", "b3", "b4"])

		altRule = mgr.loadRule(
			"user",
			"FirstBtnAlt",
			{
				"name": "FirstBtnAlt",
				"type": "marker",
				"criteria": [
					{
						"selector": {
							"contextParent": "Missing | Cards",
							"mode": "css",
							"css": "button",
							"index": 1,
						},
					},
				],
			},
		)
		self.assertEqual([r.node.id for r in altRule.getResults()], ["b1", "b3", "b4"])

	def test_negativeIndexInFreeZoneBounds(self):
		"""Free zones can use negative indices on `start` / `end` selectors (eg. spanning
		from the first section to the last button)."""
		root, _nodes = _buildTree()
		mgr = self._makeManager(root)
		zoneRule = self.rh.Rule(
			mgr,
			{
				"name": "ActionsSpan",
				"type": "zone",
				"criteria": [
					{
						"selector": {
							"start": {"mode": "css", "css": "button.action", "index": 1},
							"end": {"mode": "css", "css": "button.action", "index": -1},
						},
					},
				],
			},
		)
		results = zoneRule.getResults()
		self.assertEqual(len(results), 1)
		self.assertEqual((results[0].node.id, results[0].endNode.id), ("b1", "b5"))

	def test_contextPageTitleDoesNotDependOnEvaluationOrder(self):
		"""`contextPageTitle` sees the page title even if the page title rule
		has not yet been gathered into the manager results (eg. during an update)."""
		root, _nodes = _buildTree()
		mgr = self._makeManager(root)
		mgr.loadRule(
			"user",
			"Title",
			{
				"name": "Title",
				"type": "pageTitle1",
				"properties": {"customValue": "My page"},
				"criteria": [{"selector": {"mode": "css", "css": "#s1"}}],
			},
		)
		rule = mgr.loadRule(
			"user",
			"OnMyPage",
			{
				"name": "OnMyPage",
				"type": "marker",
				"criteria": [
					{
						"selector": {
							"contextPageTitle": "My page",
							"mode": "css",
							"css": "#b3",
						},
					},
				],
			},
		)
		self.assertEqual(mgr._results, [])
		self.assertEqual([r.node.id for r in rule.getResults()], ["b3"])

	def test_zeroIndexReportsErrorAndMatchesNothing(self):
		root, _nodes = _buildTree()
		mgr = self._makeManager(root)
		errors = []
		mgr.reportRuleError = lambda rule, msg, **kw: errors.append((rule.name, msg))
		rule = self.rh.Rule(
			mgr,
			{
				"name": "ZeroIdx",
				"type": "marker",
				"criteria": [{"selector": {"mode": "css", "css": "button.action", "index": 0}}],
			},
		)
		self.assertEqual(rule.getResults(), [])
		self.assertEqual(errors, [("ZeroIdx", "Invalid index: 0")])


if __name__ == "__main__":
	unittest.main()
