# tests/unit/test_cssSelectors.py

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

"""Tests for `cssSelectors`."""

import pytest
from webAccess.cssSelectors import CssSyntaxError, Nth, compileSelector, parseNth

from .support import Elem, Format, Text, walkElements


@pytest.fixture(scope="module")
def tree():
	"""
	<body id="body">
	  <nav id="nav">
	    <ul id="menu" class="menu">
	      <li id="li1" class="item first"><a id="a1" class="active" href="/home">Home</a></li>
	      <li id="li2" class="item toto"><a id="a2" href="/news" lang="en-US">News</a></li>
	      <li id="li3" class="item"><span id="s3">Contact</span></li>
	      (formatting node wrapping li4)
	      <li id="li4" class="item toto last"></li>
	    </ul>
	  </nav>
	  <div id="main" class="toto">
	    <h2 id="h2">Title</h2>
	    <p id="p1">Text</p>
	    <p id="p2"></p>
	    <li id="li5"></li>
	  </div>
	</body>
	"""
	return Elem(
		"body",
		Elem(
			"nav",
			Elem(
				"ul",
				Elem(
					"li",
					Elem("a", Text("Home"), id="a1", cls="active", href="/home"),
					id="li1",
					cls="item first",
				),
				Elem(
					"li",
					Elem("a", Text("News"), id="a2", href="/news", lang="en-US"),
					id="li2",
					cls="item toto",
				),
				Elem("li", Elem("span", Text("Contact"), id="s3"), id="li3", cls="item"),
				Format(Elem("li", id="li4", cls="item toto last")),
				id="menu",
				cls="menu",
			),
			id="nav",
		),
		Elem(
			"div",
			Elem("h2", Text("Title"), id="h2"),
			Elem("p", Text("Text"), id="p1"),
			Elem("p", Text(""), id="p2"),
			Elem("li", id="li5"),
			id="main",
			cls="toto",
		),
		id="body",
	)


def select(tree, selector):
	compiled = compileSelector(selector)
	return [node.id for node in walkElements(tree) if compiled(node)]


def selectorCases(*cases):
	return pytest.mark.parametrize(("selector", "expected"), cases, ids=[selector for selector, _ in cases])


@selectorCases(
	# Type
	("li", ["li1", "li2", "li3", "li4", "li5"]),
	("LI", ["li1", "li2", "li3", "li4", "li5"]),
	# Universal
	(
		"*",
		[
			"body",
			"nav",
			"menu",
			"li1",
			"a1",
			"li2",
			"a2",
			"li3",
			"s3",
			"li4",
			"main",
			"h2",
			"p1",
			"p2",
			"li5",
		],
	),
	# ID
	("#main", ["main"]),
	("div#main", ["main"]),
	("p#main", []),
	# Class
	(".toto", ["li2", "li4", "main"]),
	("li.toto", ["li2", "li4"]),
	(".item.toto", ["li2", "li4"]),
	(".TOTO", []),
	# Attributes
	("[href]", ["a1", "a2"]),
	("[href='/news']", ["a2"]),
	('[href="/news"]', ["a2"]),
	("[href^='/h']", ["a1"]),
	("[href$=ws]", ["a2"]),
	("[href*=e]", ["a1", "a2"]),
	("[class~=item]", ["li1", "li2", "li3", "li4"]),
	("[class~=ite]", []),
	("[lang|=en]", ["a2"]),
	("[lang|=en-US]", ["a2"]),
	("[href='/NEWS' i]", ["a2"]),
	("[href='/NEWS']", []),
	("[id=li1]", ["li1"]),
	("[href^='']", []),
)
def test_simpleSelectors(tree, selector, expected):
	assert select(tree, selector) == expected


@selectorCases(
	# Descendant
	("nav a", ["a1", "a2"]),
	("#main li", ["li5"]),
	("body li", ["li1", "li2", "li3", "li4", "li5"]),
	# Child
	("ul > li", ["li1", "li2", "li3", "li4"]),
	("nav > li", []),
	("li > a.active", ["a1"]),
	# Child through a formatting node
	("ul > li.last", ["li4"]),
	# Siblings
	("h2 + p", ["p1"]),
	("h2 ~ p", ["p1", "p2"]),
	("li.first + li", ["li2"]),
	("li.first ~ li", ["li2", "li3", "li4"]),
	# Mixed
	("nav ul > li.toto > a", ["a2"]),
	("body > div > h2 + p", ["p1"]),
	# Spaces around combinators
	("ul>li.toto", ["li2", "li4"]),
	("  ul  >  li.toto  ", ["li2", "li4"]),
	# List
	("h2, p#p1", ["h2", "p1"]),
)
def test_combinators(tree, selector, expected):
	assert select(tree, selector) == expected


@selectorCases(
	# Structural
	("li:first-child", ["li1"]),
	("li:last-child", ["li4", "li5"]),
	("a:only-child", ["a1", "a2"]),
	("p:first-of-type", ["p1"]),
	("p:last-of-type", ["p2"]),
	("h2:only-of-type", ["h2"]),
	("body:root", ["body"]),
	("li:empty", ["li4", "li5"]),
	("p:empty", ["p2"]),
	# Nth
	("ul > li:nth-child(2)", ["li2"]),
	("ul > li:nth-child(odd)", ["li1", "li3"]),
	("ul > li:nth-child(even)", ["li2", "li4"]),
	("ul > li:nth-child(2n+1)", ["li1", "li3"]),
	("ul > li:nth-child(-n+2)", ["li1", "li2"]),
	("ul > li:nth-last-child(1)", ["li4"]),
	("p:nth-of-type(2)", ["p2"]),
	("p:nth-last-of-type(2)", ["p1"]),
	# Logical
	("ul > li:not(.toto)", ["li1", "li3"]),
	("li:not(.toto, .first)", ["li3", "li5"]),
	(":is(h2, p):not(:empty)", ["h2", "p1"]),
	("li:where(.first)", ["li1"]),
	# Relational
	("li:has(> a.active)", ["li1"]),
	("li:has(a)", ["li1", "li2"]),
	("ul:has(> li.toto)", ["menu"]),
	("h2:has(+ p)", ["h2"]),
	("h2:has(~ li)", ["h2"]),
	("div:has(> h2 + p)", ["main"]),
	("li:has(span, a.active)", ["li1", "li3"]),
)
def test_pseudoClasses(tree, selector, expected):
	assert select(tree, selector) == expected


@pytest.mark.parametrize(
	("text", "expected"),
	[
		("odd", Nth(2, 1)),
		("even", Nth(2, 0)),
		("3", Nth(0, 3)),
		("n", Nth(1, 0)),
		("-n+3", Nth(-1, 3)),
		("2n + 1", Nth(2, 1)),
		("+3n-2", Nth(3, -2)),
	],
)
def test_parseNth(text, expected):
	assert parseNth(text) == expected


@pytest.mark.parametrize("selector", [r"#\31 23", r"#\00003123", r"div#\31 23.a", r"[id='\31 23']"])
def test_hexEscapes(selector):
	# As generated by browsers for IDs starting with a digit
	assert compileSelector(selector)(Elem("div", id="123", cls="a b"))


@pytest.mark.parametrize(
	"selector",
	[
		pytest.param("", id="empty"),
		pytest.param(" ", id="blank"),
		"ul >",
		"> li",
		"ul,",
		"li:hover",
		"p::before",
		"[href",
		"[href=]",
		"[href=='x']",
		"li:nth-child(foo)",
		"li:not(",
		"li:not(.a",
		"svg|a",
		"#",
		".",
		"li $",
		"'x'",
		"[href='x]",
	],
)
def test_errors(selector):
	with pytest.raises(CssSyntaxError):
		compileSelector(selector)


def test_errorPosition():
	with pytest.raises(CssSyntaxError) as excinfo:
		compileSelector("ul > li:hover")
	assert excinfo.value.position == 7


def test_textAndFormattingNodesNeverMatch():
	assert not compileSelector("*")(Text("x"))
	assert not compileSelector("*")(Format())


@pytest.mark.parametrize("whitespace", ["\t", "\n"], ids=["tab", "newline"])
def test_attributeFlagWhitespace(whitespace):
	assert compileSelector(f"[type=submit i{whitespace}]")(Elem("button", type="SUBMIT"))
