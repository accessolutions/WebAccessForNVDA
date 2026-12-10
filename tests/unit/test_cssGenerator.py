# tests/unit/test_cssGenerator.py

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

"""Tests for the CSS selectors generation of `cssSelectors`."""

import pytest
from webAccess.cssSelectors import (
	compileSelector,
	escapeIdentifier,
	findMatches,
	generateSelector,
	suggestSelectors,
)

from .support import Elem, Format, Text


@pytest.fixture(scope="module")
def document():
	"""
	<body>
	  <header><ul class="menu"><li class="item"><a>A</a></li><li class="item"><a>B</a></li></ul></header>
	  <main id="main">
	    <ul class="menu"><li class="item"><a>C</a></li><li class="item active"><a>D</a></li></ul>
	    <p>x</p><p>y</p>
	  </main>
	  <div id="123"><span class="md:flex">z</span></div>
	  <section id="dup"></section><section id="dup"><em>w</em></section>
	</body>

	Returns the root node and the element nodes by key.
	"""
	nodes = {}

	def e(key, *args, **kwargs):
		node = Elem(*args, **kwargs)
		nodes[key] = node
		return node

	root = e(
		"body",
		"body",
		e(
			"header",
			"header",
			e(
				"ul1",
				"ul",
				e("li1", "li", e("a1", "a", Text("A")), cls="item"),
				e("li2", "li", e("a2", "a", Text("B")), cls="item"),
				cls="menu",
			),
		),
		e(
			"main",
			"main",
			e(
				"ul2",
				"ul",
				e("li3", "li", e("a3", "a", Text("C")), cls="item"),
				Format(e("li4", "li", e("a4", "a", Text("D")), cls="item active")),
				cls="menu",
			),
			e("p1", "p", Text("x")),
			e("p2", "p", Text("y")),
			id="main",
		),
		e("d123", "div", e("span", "span", Text("z"), cls="md:flex"), id="123"),
		e("dup1", "section", id="dup"),
		e("dup2", "section", e("em", "em", Text("w")), id="dup"),
	)
	return root, nodes


@pytest.fixture(scope="module")
def nodes(document):
	return document[1]


@pytest.fixture(scope="module")
def designated(document):
	"""The keys of the nodes designated by a selector."""
	root, nodes = document
	keyOf = {id(node): key for key, node in nodes.items()}
	return lambda selector: [keyOf[id(node)] for node in findMatches(selector, root)]


class TestEscape:
	@pytest.mark.parametrize(
		("value", "expected"),
		[
			pytest.param("item", "item", id="plain"),
			pytest.param("md:flex", r"md\:flex", id="colon"),
			pytest.param("123", r"\31 23", id="leading-digit"),
			pytest.param("-1a", r"-\31 a", id="hyphen-then-digit"),
			pytest.param("a b", r"a\ b", id="space"),
			pytest.param("é", "é", id="non-ascii"),
			pytest.param("a\nb", r"a\a b", id="newline"),
			pytest.param("a\tb", r"a\9 b", id="tab"),
			pytest.param("a\x7fb", r"a\7f b", id="delete"),
			pytest.param("a\0b", "a�b", id="null"),
		],
	)
	def test_escapeIdentifier(self, value, expected):
		assert escapeIdentifier(value) == expected

	@pytest.mark.parametrize(
		("value", "asClass"),
		[
			("md:flex", True),
			("123", True),
			("a.b", True),
			("x[y]", True),
			("-2", True),
			("_a", True),
			("a#b", True),
			pytest.param("a\nb", False, id="newline"),
			pytest.param("a\r\nb", False, id="crlf"),
			pytest.param("\fa", False, id="form-feed"),
			pytest.param("a\tb", False, id="tab"),
			pytest.param("a\x01b", False, id="control"),
			pytest.param("a\x7f", False, id="delete"),
			pytest.param("\u0663x", True, id="leading-non-ascii-digit"),
			pytest.param("x\u0663", True, id="non-ascii-digit"),
			pytest.param("-_", True, id="hyphen-underscore"),
			pytest.param("--", True, id="double-hyphen"),
			pytest.param("\U0001f600", True, id="astral"),
			pytest.param("a\u00a0b", False, id="no-break-space"),
			pytest.param("a\\b", True, id="backslash"),
			pytest.param("a'\"b", True, id="quotes"),
			pytest.param(
				"-",
				True,
				id="hyphen-only",
				marks=pytest.mark.xfail(
					strict=True,
					reason="An escaped hyphen alone is rejected as identifier",
				),
			),
		],
	)
	def test_roundTrip(self, value, asClass):
		node = Elem("div", cls=value if asClass else None, id=value)
		assert compileSelector("#" + escapeIdentifier(value))(node)
		if asClass:
			assert compileSelector("." + escapeIdentifier(value))(node)


class TestGenerate:
	def test_uniqueEachElement(self, nodes, designated):
		# Whatever the element, the generated selector designates it only
		for key, node in nodes.items():
			assert designated(generateSelector(node)) == [key]

	@pytest.mark.parametrize(
		("key", "expected"),
		[
			pytest.param("main", "#main", id="unique-id"),
			pytest.param("p2", "#main > p:nth-of-type(2)", id="unique-id-ancestor"),
			# The ID is kept as an anchor, intermediate steps being dropped
			pytest.param("li4", "#main li.item.active", id="unique-id-anchor"),
			pytest.param("span", r"#\31 23 > span.md\:flex", id="id-starting-with-digit"),
			# Without ID, leading steps are dropped while still designating the same element
			pytest.param("li2", "header > ul.menu > li.item:nth-of-type(2)", id="shortened"),
			pytest.param("header", "header", id="shortened-to-tag"),
			pytest.param("a3", "#main li.item:nth-of-type(1) > a", id="nth-of-type-when-needed"),
		],
	)
	def test_generate(self, nodes, key, expected):
		assert generateSelector(nodes[key]) == expected

	def test_duplicateIdNotUsed(self, nodes, designated):
		selector = generateSelector(nodes["em"])
		assert "#dup" not in selector
		assert designated(selector) == ["em"]

	@pytest.mark.parametrize(
		("key", "expected"),
		[("a1", ["a1", "a2"]), ("a3", ["a3", "a4"]), ("p1", ["p1", "p2"])],
	)
	def test_similar(self, nodes, designated, key, expected):
		# Similar elements: same tags and classes along the same path
		assert designated(generateSelector(nodes[key], unique=False)) == expected

	def test_relativeToAncestor(self, nodes):
		assert generateSelector(nodes["a4"], ancestor=nodes["ul2"]) == "li.item.active > a"
		selector = generateSelector(nodes["a3"], ancestor=nodes["ul2"])
		matches = [n for n in findMatches(selector, nodes["ul2"]) if n is not nodes["ul2"]]
		assert matches == [nodes["a3"]]

	def test_suggestions(self, nodes):
		suggestions = suggestSelectors(nodes["a3"].children[0])  # From a text node
		assert suggestions[0] == generateSelector(nodes["a3"])
		assert suggestions[1] == generateSelector(nodes["a3"], unique=False)
		assert "#main" in suggestions
		assert len(suggestions) == len(set(suggestions))

	@pytest.mark.parametrize("ancestor", ["a3", "header"], ids=["self", "not-an-ancestor"])
	def test_invalidAncestorRejected(self, nodes, ancestor):
		with pytest.raises(ValueError):
			generateSelector(nodes["a3"], ancestor=nodes[ancestor])

	def test_nonElementsRejected(self, nodes):
		with pytest.raises(ValueError):
			generateSelector(nodes["a3"].children[0])
		with pytest.raises(ValueError):
			generateSelector(nodes["a3"], ancestor=Text("x"))

	def test_root(self, nodes):
		assert generateSelector(nodes["body"]) == "body"
		assert suggestSelectors(nodes["body"]) == ["body"]


def generated(root, node, **kwargs):
	"""The generated selector, checked to designate exactly the expected elements."""
	selector = generateSelector(node, **kwargs)
	return selector, findMatches(selector, root)


class TestGenerateEdgeCases:
	def test_onlyFirstClassesUsed(self):
		target = Elem("li", cls="a b c x")
		root = Elem("ul", Elem("li", cls="a b c y"), target)
		selector, matches = generated(root, target)
		assert selector == "li.a.b.c:nth-of-type(2)"
		assert matches == [target]

	def test_differentClassesNeedNoPosition(self):
		target = Elem("li", cls="b")
		root = Elem("ul", Elem("li", cls="a"), target)
		assert generated(root, target) == ("li.b", [target])

	def test_taglessWithoutSimilarSibling(self):
		target = Elem(None, cls="x")
		root = Elem("div", Elem("p"), target)
		assert generated(root, target) == ("*.x", [target])

	@pytest.mark.xfail(
		strict=True,
		reason="'*:nth-of-type()' for an element without tag also designates elements of other types",
	)
	def test_taglessAmongOtherTypes(self):
		# Elements without tag exist in the virtual buffer (no tag attribute reported)
		target = Elem(None)
		root = Elem("div", Elem("p"), target)
		assert generated(root, target)[1] == [target]

	def test_nthOfTypeCountsSameTagOnly(self):
		target = Elem("p", cls="x")
		root = Elem("div", Elem("h2"), Elem("p", cls="x"), Elem("span"), target)
		assert generated(root, target) == ("p.x:nth-of-type(2)", [target])

	def test_specialCharactersEscaped(self):
		target = Elem("p", id="a b#1")
		root = Elem("body", target)
		assert generated(root, target) == (r"#a\ b\#1", [target])

	def test_uniqueIdOnTheElementItself(self):
		target = Elem("li", id="x", cls="item")
		root = Elem("ul", Elem("li", cls="item"), target)
		assert generated(root, target) == ("#x", [target])

	def test_similarIgnoresIds(self):
		first, second = Elem("li", id="x", cls="i"), Elem("li", id="y", cls="i")
		root = Elem("ul", first, second, Elem("li", cls="j"))
		assert generated(root, first, unique=False) == ("li.i", [first, second])

	@pytest.mark.xfail(strict=True, reason="An escaped hyphen alone is rejected as identifier")
	@pytest.mark.parametrize("attrs", [{"id": "-"}, {"cls": "-"}], ids=["id", "class"])
	def test_hyphenIdentifier(self, attrs):
		target = Elem("p", **attrs)
		root = Elem("body", target, Elem("p"))
		assert suggestSelectors(target)
		assert generated(root, target)[1] == [target]


class TestSuggestions:
	def test_outsideOfAnyElement(self):
		assert suggestSelectors(Text("x")) == []
		assert suggestSelectors(Format(Text("x"))) == []

	@pytest.mark.parametrize("maxAncestors", [0, 1, 2])
	def test_maxAncestors(self, maxAncestors):
		leaf = Elem("i")
		Elem("a", Elem("b", Elem("c", Elem("d", leaf))))
		# The leaf, similar elements (here the same selector, not repeated), then ancestors
		assert suggestSelectors(leaf, maxAncestors=maxAncestors) == ["i", "d", "c"][: maxAncestors + 1]

	def test_duplicateIdsNotUsedAsAnchor(self):
		target = Elem("span")
		Elem("body", Elem("div", target, id="x"), Elem("div", id="x"))
		assert all("#x" not in selector for selector in suggestSelectors(target))
