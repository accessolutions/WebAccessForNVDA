# tests/unit/test_nodeMatching.py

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

"""Tests for `nodeMatching` (the "same node" search mode)."""

from types import SimpleNamespace

import pytest
from webAccess.criteriaExpressions import buildSearchKwargs, parseExpression
from webAccess.nodeMatching import literalHolds, matchesOnSameNode, stepClauseOnPath


def node(text="", **attrs):
	attrs.setdefault("role", 0)
	attrs.setdefault("states", set())
	n = SimpleNamespace(**attrs)
	n._text = text
	return n


def nodeWithPrevText(text, **attrs):
	n = node(**attrs)
	n.previousTextNode = SimpleNamespace(text=text)
	return n


def containsText(n, text):
	texts = text if isinstance(text, list) else [text]
	return any(t in n._text for t in texts)


def match(n, **criteria):
	return matchesOnSameNode(n, criteria, containsText)


_AB_OR_C_NOT_D = buildSearchKwargs("className", parseExpression("(a & b) | (c & !d)", spaceIsAnd=True))


@pytest.mark.parametrize(
	("n", "criteria", "expected"),
	[
		pytest.param(
			node(tag="li", id=None, className="toto active"),
			{"eq_tag": ["li"], "eq_className": ["toto"]},
			True,
			id="allOnTheNode",
		),
		# The class being on an ancestor does not count
		pytest.param(
			node(tag="li", id=None, className=None),
			{"eq_tag": ["li"], "eq_className": ["toto"]},
			False,
			id="attributeMissingOnTheNode",
		),
		pytest.param(
			node(tag="li", className="toto-titi"),
			{"eq_className": ["toto"]},
			False,
			id="classesAreTokens-eq",
		),
		pytest.param(
			node(tag="li", className="toto-titi"),
			{"in_className": ["toto"]},
			True,
			id="classesAreTokens-in",
		),
		pytest.param(
			node(tag="li", className="a b"),
			{"eq_className": ["a"], "eq_className#1": ["b"]},
			True,
			id="severalClassesAnd-match",
		),
		pytest.param(
			node(tag="li", className="a b"),
			{"eq_className": ["a"], "eq_className#1": ["c"]},
			False,
			id="severalClassesAnd-mismatch",
		),
		pytest.param(node(tag="li"), {"eq_tag": ["ul", "li"]}, True, id="alternativesOr"),
		pytest.param(
			node(tag="li", className="toto"),
			{"eq_tag": ["li"], "notEq_className": ["toto"]},
			False,
			id="negative-excluded",
		),
		pytest.param(
			node(tag="li", className="toto"),
			{"eq_tag": ["li"], "notEq_className": ["titi"]},
			True,
			id="negative-notExcluded",
		),
		pytest.param(
			node(tag="li", className="toto"),
			{"notIn_className": ["to"]},
			False,
			id="negative-partial",
		),
		pytest.param(node(tag="li"), {"notEq_src": ["x"]}, True, id="negativeOnMissingProperty"),
		pytest.param(node(tag="li"), {"eq_src": ["x"]}, False, id="positiveOnMissingProperty"),
		pytest.param(
			node("Contact us", tag="li"),
			{"eq_tag": ["li"], "in_text": "Contact"},
			True,
			id="text-match",
		),
		pytest.param(
			node("Contact us", tag="li"),
			{"eq_tag": ["li"], "in_text": "Home"},
			False,
			id="text-mismatch",
		),
		pytest.param(
			nodeWithPrevText("Price:", tag="li"),
			{"in_prevText": "Price"},
			True,
			id="prevText-match",
		),
		pytest.param(
			nodeWithPrevText("Price:", tag="li"),
			{"in_prevText": "Total"},
			False,
			id="prevText-mismatch",
		),
		pytest.param(node(tag="li"), {"in_prevText": "Price"}, False, id="prevText-missing"),
		pytest.param(node(tag="input", states={1, 2}), {"eq_states": [2]}, True, id="states-match"),
		pytest.param(node(tag="input", states={1}), {"eq_states": [2]}, False, id="states-mismatch"),
		pytest.param(node(tag="li"), {}, True, id="noCriteria"),
		# a | !b
		pytest.param(
			node(className="a b"),
			{"any_className#0": [("eq", "a"), ("notEq", "b")]},
			True,
			id="anyMixedPositiveNegative-positive",
		),
		pytest.param(
			node(className="c"),
			{"any_className#0": [("eq", "a"), ("notEq", "b")]},
			True,
			id="anyMixedPositiveNegative-negative",
		),
		pytest.param(
			node(className="b"),
			{"any_className#0": [("eq", "a"), ("notEq", "b")]},
			False,
			id="anyMixedPositiveNegative-none",
		),
		# a | *xy*
		pytest.param(
			node(className="axyz"),
			{"any_className#0": [("eq", "a"), ("in", "xy")]},
			True,
			id="anyExactOrPartial-partial",
		),
		pytest.param(
			node(className="a"),
			{"any_className#0": [("eq", "a"), ("in", "xy")]},
			True,
			id="anyExactOrPartial-exact",
		),
		pytest.param(
			node(className="b"),
			{"any_className#0": [("eq", "a"), ("in", "xy")]},
			False,
			id="anyExactOrPartial-none",
		),
		pytest.param(
			node(),
			{"any_src#0": [("notEq", "x"), ("eq", "y")]},
			True,
			id="anyMissingProperty-negative",
		),
		pytest.param(node(), {"any_src#0": [("eq", "x")]}, False, id="anyMissingProperty-positive"),
		# !*ab* | *cd*
		pytest.param(
			node(className="xaby"),
			{"any_className#0": [("notIn", "ab"), ("in", "cd")]},
			False,
			id="anyNegatedPartial-violated",
		),
		pytest.param(
			node(className="xaby xcdy"),
			{"any_className#0": [("notIn", "ab"), ("in", "cd")]},
			True,
			id="anyNegatedPartial-positiveHolds",
		),
		pytest.param(
			node(className=None),
			{"any_className#0": [("notIn", "ab"), ("in", "cd")]},
			True,
			id="anyNegatedPartial-noClass",
		),
		pytest.param(node(className=None), {"eq_className": ["a"]}, False, id="noClass-positive"),
		pytest.param(node(className=None), {"notEq_className": ["a"]}, True, id="noClass-negative"),
		pytest.param(node(className=None), {"in_className": ["a"]}, False, id="noClass-partial"),
		pytest.param(node(className="   "), {"notIn_className": ["a"]}, True, id="blankClass-negative"),
		pytest.param(node(className=" a\tb "), {"eq_className#1": ["b"]}, True, id="classWhitespaceVariants"),
		pytest.param(node(className="ab"), {"eq_className": ["a"]}, False, id="classExactNotPartial"),
		pytest.param(node(id=""), {"in_id": [""]}, False, id="emptyValueNeverContains"),
		pytest.param(node(tag="li"), {"in_tag#3": ["l"], "eq_tag#4": ["li"]}, True, id="indexedKeys"),
		pytest.param(node(tag="li"), {"in_tag": ["L"]}, False, id="caseSensitive"),
		pytest.param(
			nodeWithPrevText("Prix : 3 €", tag="li"),
			{"in_prevText": "€"},
			True,
			id="prevText-unicode",
		),
		pytest.param(node(role=8), {"any_role#0": [("eq", 8), ("notEq", 9)]}, True, id="anyIntegers"),
		pytest.param(
			node(states={16, 32}),
			{"any_states#0": [("notEq", 16), ("eq", 4)]},
			False,
			id="anyStates",
		),
	],
)
def test_sameNode(n, criteria, expected):
	assert match(n, **criteria) is expected


@pytest.mark.parametrize(
	("className", "expected"),
	[("a b", True), ("c", True), ("c d", False), ("a", False)],
)
def test_fromExpression(className, expected):
	assert match(node(className=className), **_AB_OR_C_NOT_D) is expected


def test_stepClauseOnPathViaSearchNode(nodeHandler):
	def parseTree(xml):
		info = SimpleNamespace(
			_normalizeControlField=lambda attrs: {**attrs, "role": 1, "states": set()},
			_normalizeFormatField=lambda attrs: dict(attrs),
		)
		mgr = nodeHandler.NodeManager(None, initialUpdate=False)
		mgr.info = info
		try:
			return mgr.parseXML(xml)
		finally:
			mgr.info = None

	# A root node without className must not prematurely satisfy `!d` or `!b`
	root = parseTree(
		'<control IAccessible2::attribute_tag="body">'
		'<control IAccessible2::attribute_tag="li" IAccessible2::attribute_id="bad" '
		'IAccessible2::attribute_class="c d"><text>1</text></control>'
		'<control IAccessible2::attribute_tag="li" IAccessible2::attribute_id="goodC" '
		'IAccessible2::attribute_class="c"><text>2</text></control>'
		'<control IAccessible2::attribute_tag="div" IAccessible2::attribute_class="d">'
		'<control IAccessible2::attribute_tag="div" IAccessible2::attribute_class="a">'
		'<control IAccessible2::attribute_tag="li" IAccessible2::attribute_id="goodAB" '
		'IAccessible2::attribute_class="b"><text>3</text></control>'
		"</control></control></control>",
	)
	criteria = {
		"eq_tag#0": ["li"],
		**buildSearchKwargs("className", parseExpression("(a & b) | (c & !d)", spaceIsAnd=True)),
	}
	assert [n.id for n in root.searchNode(**criteria)] == ["goodC", "goodAB"]

	# Purely negated conjunction `!(a & b)` -> `!a | !b`: prunes once both `a` and `b` appear
	root2 = parseTree(
		'<control IAccessible2::attribute_tag="body">'
		'<control IAccessible2::attribute_tag="span" IAccessible2::attribute_id="bothSame" '
		'IAccessible2::attribute_class="a b"><text>1</text></control>'
		'<control IAccessible2::attribute_tag="div" IAccessible2::attribute_class="a">'
		'<control IAccessible2::attribute_tag="span" IAccessible2::attribute_id="splitBoth" '
		'IAccessible2::attribute_class="b"><text>2</text></control>'
		'<control IAccessible2::attribute_tag="span" IAccessible2::attribute_id="onlyOne" '
		'IAccessible2::attribute_class="a"><text>3</text></control>'
		"</control></control>",
	)
	negBoth = {
		"eq_tag#0": ["span"],
		**buildSearchKwargs("className", parseExpression("!(a & b)", spaceIsAnd=True)),
	}
	assert [n.id for n in root2.searchNode(**negBoth)] == ["onlyOne"]


@pytest.mark.parametrize(
	("n", "test", "value", "expected"),
	[
		pytest.param(node(className="a b"), "eq", "b", True, id="eq-class"),
		pytest.param(node(className="a b"), "notEq", "b", False, id="notEq-class"),
		pytest.param(node(className="xaby"), "in", "ab", True, id="in"),
		pytest.param(node(className="xaby"), "notIn", "ab", False, id="notIn"),
		pytest.param(node(), "eq", "a", False, id="eq-missing"),
		pytest.param(node(), "in", "a", False, id="in-missing"),
		pytest.param(node(), "notEq", "a", True, id="notEq-missing"),
		pytest.param(node(), "notIn", "a", True, id="notIn-missing"),
	],
)
def test_literalHolds(n, test, value, expected):
	assert literalHolds(n, "className", test, value) is expected


@pytest.mark.parametrize(
	"criteria",
	[{"gt_tag": ["li"]}, {"any_tag#0": [("gt", "li")]}],
	ids=["simple", "any"],
)
def test_unexpectedTestRejected(criteria):
	with pytest.raises(ValueError):
		match(node(tag="li"), **criteria)


# `a | !b` (eq, notEq) and `*x* | !*y*` (in, notIn)
_A_OR_NOT_B = (("eq", "a"), ("notEq", "b"))


@pytest.mark.parametrize(
	("n", "literals", "expected"),
	[
		pytest.param(node(className="a"), _A_OR_NOT_B, (True, None), id="positiveHolds"),
		pytest.param(node(className="c"), _A_OR_NOT_B, (True, _A_OR_NOT_B), id="negativeHolds"),
		pytest.param(node(className="b"), _A_OR_NOT_B, (False, (("eq", "a"),)), id="negativeViolated"),
		pytest.param(node(className="a b"), _A_OR_NOT_B, (True, None), id="positiveWins"),
		pytest.param(node(), _A_OR_NOT_B, (True, _A_OR_NOT_B), id="missingProperty"),
		pytest.param(node(), (("eq", "a"),), (False, (("eq", "a"),)), id="missingProperty-positiveOnly"),
		pytest.param(node(className="b"), (("notEq", "b"),), (False, ()), id="onlyNegativeViolated"),
		pytest.param(
			node(className="b"),
			(("notEq", "b"), ("notEq", "c")),
			(True, (("notEq", "c"),)),
			id="oneOfTwoNegativesViolated",
		),
		pytest.param(
			node(className="xyz"),
			(("in", "q"), ("notIn", "y")),
			(False, (("in", "q"),)),
			id="partials",
		),
		pytest.param(node(className="c"), (("eq", "a"),), (False, (("eq", "a"),)), id="positiveNotYet"),
	],
)
def test_stepClauseOnPath(n, literals, expected):
	assert stepClauseOnPath(n, "className", literals) == expected


def test_stepClauseOnPathAcceptsIterables():
	holds, remaining = stepClauseOnPath(node(className="c"), "className", iter(_A_OR_NOT_B))
	assert holds
	assert tuple(remaining) == _A_OR_NOT_B
