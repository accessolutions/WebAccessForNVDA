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
from webAccess.nodeMatching import matchesOnSameNode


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
