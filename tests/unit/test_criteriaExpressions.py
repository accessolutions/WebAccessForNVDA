# tests/unit/test_criteriaExpressions.py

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

"""Tests for `criteriaExpressions`."""

from itertools import chain, combinations

import pytest
from webAccess.criteriaExpressions import (
	And,
	ExpressionSyntaxError,
	ExpressionTooComplex,
	Not,
	Or,
	Value,
	buildSearchKwargs,
	escapeValue,
	evaluate,
	formatExpression,
	getCompiledSearchKwargs,
	iterValues,
	mapValues,
	migrateLegacyContextExpression,
	migrateLegacyExpression,
	migrateLegacyRelativePath,
	migrateLegacyRules,
	parseExpression,
	parseLegacyContextExpression,
	parseLegacyExpression,
	toCnf,
)

LEGACY_UNIVERSE = ["a", "b", "c", "d", "xe"]


def holds(values):
	"""A predicate for a node whose property has the given values (eg. classes)."""

	def predicate(value):
		if value.partial:
			return any(value.text in candidate for candidate in values)
		return value.text in values

	return predicate


def check(node, values):
	return evaluate(node, holds(values))


def subsets(universe):
	universe = list(universe)
	return chain.from_iterable(combinations(universe, r) for r in range(len(universe) + 1))


def assertSameSelection(legacyText, spaceIsAnd=False):
	"""The migrated expression selects exactly what the legacy one did."""
	legacy = parseLegacyExpression(legacyText, spaceIsAnd)
	migrated = migrateLegacyExpression(legacyText, spaceIsAnd)
	current = parseExpression(migrated if migrated is not None else legacyText, spaceIsAnd=spaceIsAnd)
	for values in subsets(LEGACY_UNIVERSE):
		assert check(current, set(values)) == check(legacy, set(values)), (
			f"{legacyText!r} -> {migrated!r} on {values}"
		)
	return migrated


class TestParse:
	def test_empty(self):
		assert parseExpression(None) is None
		assert parseExpression("  ") is None

	@pytest.mark.parametrize(
		("text", "kwargs", "expected"),
		[
			pytest.param(
				"a & b | !c & d",
				{},
				Or((And((Value("a"), Value("b"))), And((Not(Value("c")), Value("d"))))),
				id="precedence-not-and-or",
			),
			pytest.param(
				"(a & b) & (a & c)",
				{},
				And((And((Value("a"), Value("b"))), And((Value("a"), Value("c"))))),
				id="parentheses",
			),
			pytest.param(
				"a & (b | (c & !(d | e)))",
				{},
				And((Value("a"), Or((Value("b"), And((Value("c"), Not(Or((Value("d"), Value("e")))))))))),
				id="nested-parentheses",
			),
			pytest.param(
				" check box | link ",
				{},
				Or((Value("check box"), Value("link"))),
				id="spaces-in-values",
			),
			pytest.param(
				"a b | c",
				{"spaceIsAnd": True},
				Or((And((Value("a"), Value("b"))), Value("c"))),
				id="spaceIsAnd",
			),
			pytest.param(
				"a (b | c) !d",
				{"spaceIsAnd": True},
				And((Value("a"), Or((Value("b"), Value("c"))), Not(Value("d")))),
				id="spaceIsAnd-parentheses-not",
			),
			pytest.param("*foo*", {}, Value("foo", True), id="partial-both-ends"),
			pytest.param("foo*", {}, Value("foo", True), id="partial-trailing"),
			pytest.param("foo*", {"partial": False}, Value("foo*"), id="partial-disabled"),
			pytest.param(r"image\(1\).png", {}, Value("image(1).png"), id="escaped-parentheses"),
			pytest.param(r"a\&b", {}, Value("a&b"), id="escaped-operator"),
			pytest.param(r"\*foo", {}, Value("*foo", partial=False), id="escaped-leading-wildcard"),
			pytest.param(r"foo\*", {}, Value("foo*", partial=False), id="escaped-trailing-wildcard"),
			pytest.param(r"\*", {}, Value("*", partial=False), id="escaped-wildcard-only"),
			pytest.param(r"*\*", {}, Value("*", partial=True), id="partial-escaped-wildcard"),
			pytest.param(r"a\ ", {}, Value("a "), id="escaped-trailing-space-kept"),
			pytest.param(
				"\ta\n&\r\nb",
				{},
				And((Value("a"), Value("b"))),
				id="whitespace-variants-around-operators",
			),
			pytest.param("a\tb", {"spaceIsAnd": True}, And((Value("a"), Value("b"))), id="spaceIsAnd-tab"),
			pytest.param("日本 | *語*", {}, Or((Value("日本"), Value("語", True))), id="unicode"),
			pytest.param("!!a", {}, Not(Not(Value("a"))), id="double-negation"),
			pytest.param("* foo *", {}, Value("foo", True), id="partial-spaces-inside-stars"),
		],
	)
	def test_parse(self, text, kwargs, expected):
		assert parseExpression(text, **kwargs) == expected

	@pytest.mark.parametrize(
		"text",
		["(", "a)", "(a", "a &", "& a", "a | | b", "!", "a !b", "()", "a\\", "(a))", "*", "a & **", "a | )"],
	)
	def test_errors(self, text):
		with pytest.raises(ExpressionSyntaxError):
			parseExpression(text)

	def test_errorPosition(self):
		with pytest.raises(ExpressionSyntaxError) as excinfo:
			parseExpression("a & (b | c")
		assert excinfo.value.position == 4


class TestFormat:
	@pytest.mark.parametrize(
		("text", "expected"),
		[
			("a&b|c", "a & b | c"),
			("a&(b|c)", "a & (b | c)"),
			("(a|b)&c", "(a | b) & c"),
			("!(a|b)", "!(a | b)"),
			("!a&!b", "!a & !b"),
			("((a))", "a"),
		],
	)
	def test_minimalParentheses(self, text, expected):
		assert formatExpression(parseExpression(text)) == expected

	def test_roundTripKeepsValuesAsWritten(self):
		assert formatExpression(parseExpression(r"x\(1\) | *foo")) == r"x\(1\) | *foo"
		for literal in ("*:flex", "**:flex", "foo*", "*", "*a*b*"):
			escaped = escapeValue(literal, escapeWildcards=True)
			assert parseExpression(escaped) == Value(literal, partial=False), literal
			assert parseExpression(formatExpression(Value(literal))) == Value(literal, partial=False), literal

	def test_emptyExpression(self):
		assert formatExpression(None) == ""
		assert mapValues(None, lambda value: value) is None
		assert list(iterValues(None)) == []
		assert escapeValue("") == ""

	@pytest.mark.parametrize(
		("value", "expected"),
		[
			pytest.param(Value("foo", True), "*foo*", id="partial"),
			pytest.param(Value("a(b)", True), r"*a\(b\)*", id="partial-special-chars"),
			pytest.param(Value("a*b"), "a*b", id="inner-wildcard-not-escaped"),
			pytest.param(Value("*a*"), r"\*a\*", id="exact-wildcards-escaped"),
		],
	)
	def test_formatWithoutRaw(self, value, expected):
		assert value.format() == expected
		assert parseExpression(expected) == value

	def test_mapValues(self):
		node = mapValues(parseExpression("a | !b"), lambda v: Value(v.text.upper()))
		assert formatExpression(node) == "A | !B"
		assert [v.text for v in iterValues(node)] == ["A", "B"]


def test_evaluate():
	node = parseExpression("(a & b) | (c & !d)")
	assert check(node, {"a", "b"})
	assert check(node, {"c"})
	assert not check(node, {"c", "d"})
	assert not check(node, {"a"})
	assert evaluate(None, holds(set()))


class TestCnf:
	@pytest.mark.parametrize(
		"text",
		[
			"a",
			"!a",
			"a & b",
			"a | b",
			"a & (b | c)",
			"(a & b) | (c & d)",
			"!(a & b)",
			"!(a | (b & !c))",
			"a | !a",
			"(a | b) & (a | c) & !d",
		],
	)
	def test_equivalence(self, text):
		node = parseExpression(text)
		cnf = toCnf(node)
		for values in subsets(["a", "b", "c", "d"]):
			expected = check(node, set(values))
			actual = all(
				any(
					(value.text not in values) if negated else (value.text in values)
					for negated, value in clause
				)
				for clause in cnf
			)
			assert actual == expected, values

	def test_tautologyAndSubsumedClausesDropped(self):
		assert toCnf(parseExpression("a | !a")) == []
		assert toCnf(parseExpression("(a & b) | a")) == [[(False, Value("a"))]]
		assert toCnf(parseExpression("(a | b) & a")) == [[(False, Value("a"))]]

	def test_tooManyConjuncts(self):
		text = " & ".join(f"a{i}" for i in range(65))
		with pytest.raises(ExpressionTooComplex):
			toCnf(parseExpression(text))
		assert len(toCnf(parseExpression(text), maxClauses=65)) == 65

	def test_tooComplex(self):
		text = " | ".join(f"(a{i} & b{i})" for i in range(8))  # 2^8 clauses
		with pytest.raises(ExpressionTooComplex):
			toCnf(parseExpression(text))


class TestSearchKwargs:
	def test_kinds(self):
		kwargs = buildSearchKwargs("className", parseExpression("(a | b) & !c & (d | *e*) & (f | !g)"))
		assert kwargs == {
			"eq_className#0": ["a", "b"],
			"notEq_className#1": ["c"],
			"any_className#2": [("eq", "d"), ("in", "e")],
			"any_className#3": [("eq", "f"), ("notEq", "g")],
		}

	def test_negatedPartial(self):
		assert buildSearchKwargs("src", parseExpression("!*.gif*")) == {"notIn_src#0": [".gif"]}

	def test_convert(self):
		assert buildSearchKwargs("role", parseExpression("8 | 9", partial=False), convert=int) == {
			"eq_role#0": [8, 9],
		}
		with pytest.raises(ValueError):
			buildSearchKwargs("role", parseExpression("*8*", partial=False), convert=int)


class TestCompiledSearchKwargs:
	def test_integerFields(self):
		assert getCompiledSearchKwargs("role", "8 | !9") == (("any_role#0", (("eq", 8), ("notEq", 9))),)
		# No partial match on integer fields: `*` is part of the value
		with pytest.raises(ValueError):
			getCompiledSearchKwargs("states", "*16*")

	def test_classNameSpacesAreAnd(self):
		assert getCompiledSearchKwargs("className", "a b") == (
			("eq_className#0", ("a",)),
			("eq_className#1", ("b",)),
		)
		assert getCompiledSearchKwargs("id", "a b") == (("eq_id#0", ("a b",)),)

	def test_syntaxErrorRaisedEachTime(self):
		for _ in range(2):
			with pytest.raises(ExpressionSyntaxError):
				getCompiledSearchKwargs("tag", "a &")


class TestLegacy:
	@pytest.mark.parametrize("text", ["a", "a | b", "!a", "a & b", "a & !b", "*e*", "a & b & !c", " a |b "])
	def test_unchanged(self, text):
		assert assertSameSelection(text) is None

	@pytest.mark.parametrize(
		("text", "expected"),
		[
			("a | !b", "a & !b"),
			("!a | !b", "!a & !b"),
			("a | *e*", "a & *e*"),
			("a & b | c", "a & (b | c)"),
			("a | b & c", "(a | b) & c"),
			("a | b | *e* | !c", "(a | b) & *e* & !c"),
		],
	)
	def test_rewritten(self, text, expected):
		assert assertSameSelection(text) == expected

	def test_className(self):
		assert assertSameSelection("a b", spaceIsAnd=True) is None
		assert assertSameSelection("a b|c", spaceIsAnd=True) == "a & (b | c)"

	def test_specialCharsEscaped(self):
		assert migrateLegacyExpression("image(1).png") == r"image\(1\).png"
		assert parseExpression(r"image\(1\).png") == Value("image(1).png")

	def test_context(self):
		assert migrateLegacyContextExpression("A | B") is None
		assert migrateLegacyContextExpression("A & !B") is None
		assert migrateLegacyContextExpression("!A | B") == "!(A | B)"
		assert migrateLegacyContextExpression("A | B & C") == "(A | B) & C"
		legacy = parseLegacyContextExpression("!A | B & C")
		assert legacy == And((Not(Or((Value("A"), Value("B")))), Value("C")))

	@pytest.mark.parametrize("text", ["*", "! *", "**"])
	def test_integerFieldWildcardOnlyCleared(self, text):
		# Ignored by the legacy interpretation (no constraint), the field must be cleared
		assert parseLegacyExpression(text, partial=False) is None
		assert migrateLegacyExpression(text, partial=False) == ""

	def test_contextNamesAreNotPartial(self):
		assert migrateLegacyContextExpression("Menu*") is None

	def test_operatorOnlyCleared(self):
		for text in ("|", "!", "*", "&", "! | *"):
			assert migrateLegacyExpression(text) == "", text
		assert migrateLegacyContextExpression("|") == ""
		rules = {"R": {"criteria": [{"selector": {"tag": "li", "className": "|", "contextParent": "!"}}]}}
		messages = migrateLegacyRules(rules)
		assert rules["R"]["criteria"][0]["selector"] == {"tag": "li"}
		assert len(messages) == 2


class TestMigrateRules:
	def test_rules(self):
		rules = {
			"R": {
				"name": "R",
				"type": "marker",
				"criteria": [
					{
						"selector": {
							"tag": "li",
							"className": "a b|c",
							"role": "8|!9",
							"url": "a|!b",
							"text": "x | !y",
						},
					},
					{
						"selector": {
							"start": {"id": "x|!y", "states": 16},
							"end": {"relativePath": "u{'className': 'a|!b'}d"},
						},
					},
				],
			},
		}
		messages = migrateLegacyRules(rules)
		crit0 = rules["R"]["criteria"][0]["selector"]
		assert crit0["tag"] == "li"
		assert crit0["className"] == "a & (b | c)"
		assert crit0["role"] == "8 & !9"
		# Not concerned: URL (own syntax) and text (a single string)
		assert crit0["url"] == "a|!b"
		assert crit0["text"] == "x | !y"
		# Wildcards in integer fields (role/states) are stripped under partial=False
		intRules = {"R": {"criteria": [{"selector": {"states": "*32*"}}]}}
		assert len(migrateLegacyRules(intRules)) == 1
		assert intRules["R"]["criteria"][0]["selector"]["states"] == "32"
		start = rules["R"]["criteria"][1]["selector"]["start"]
		assert start["id"] == "x & !y"
		assert start["states"] == 16
		end = rules["R"]["criteria"][1]["selector"]["end"]
		assert end["relativePath"] == "u{'className': 'a & !b'}d"
		assert len(messages) == 4
		assert "alternative #2 (end), relativePath" in messages[-1]

	def test_contexts(self):
		rules = {
			"R": {
				"criteria": [
					{
						"selector": {
							"contextParent": "!A | B",
							"contextPageType": "Home | Search & Results",
						},
					},
					{"selector": {"contextParent": "A | B & !C"}},
				],
			},
		}
		messages = migrateLegacyRules(rules)
		assert rules["R"]["criteria"][0]["selector"]["contextParent"] == "!(A | B)"
		assert rules["R"]["criteria"][0]["selector"]["contextPageType"] == "(Home | Search) & Results"
		assert rules["R"]["criteria"][1]["selector"]["contextParent"] == "(A | B) & !C"
		assert len(messages) == 3

	def test_nothingToMigrate(self):
		rules = {"R": {"criteria": [{"selector": {"className": "a b", "tag": "li|ul"}}]}}
		assert migrateLegacyRules(rules) == []
		assert rules["R"]["criteria"][0]["selector"] == {"className": "a b", "tag": "li|ul"}

	@pytest.mark.parametrize(
		"path",
		[
			pytest.param("u{'tag': 'li'}d", id="nothing-to-migrate"),
			pytest.param("u{bad}d", id="not-a-literal"),
			pytest.param("u{1, 2}d", id="not-a-dict"),
			pytest.param("u{'className': 'a|b'", id="unterminated"),
			pytest.param("u{'id': " + "(" * 200 + "}d", id="deeply-nested"),
		],
	)
	def test_relativePathUnchanged(self, path):
		assert migrateLegacyRelativePath(path) == path

	def test_relativePathSeveralCriteria(self):
		path = "u{'className': 'a|!b'}d{bad}d{'id': 'x|!y'}"
		assert migrateLegacyRelativePath(path) == "u{'className': 'a & !b'}d{bad}d{'id': 'x & !y'}"

	def test_unchangedRelativePathAndContextNotReported(self):
		selector = {"relativePath": "u{'tag': 'li'}d", "contextParent": "A | B", "contextPageType": 3}
		rules = {"R": {"criteria": [{"selector": dict(selector)}]}}
		assert migrateLegacyRules(rules) == []
		assert rules["R"]["criteria"][0]["selector"] == selector

	@pytest.mark.parametrize(
		"rule",
		[{}, {"criteria": None}, {"criteria": [{}]}, {"criteria": [{"selector": None}]}],
		ids=["no-criteria", "null-criteria", "no-selector", "null-selector"],
	)
	def test_missingParts(self, rule):
		assert migrateLegacyRules({"R": rule}) == []


@pytest.mark.parametrize(
	"text",
	["(" * 1000 + "a" + ")" * 1000, "!" * 1000 + "a", "!(" * 500 + "a" + ")" * 500],
	ids=["parentheses", "negations", "both"],
)
def test_tooDeeplyNestedIsASyntaxError(text):
	with pytest.raises(ExpressionSyntaxError, match="Too deeply nested"):
		parseExpression(text)


def test_reasonablyNestedIsAccepted():
	assert parseExpression("(" * 49 + "!a" + ")" * 49) == Not(Value("a"))
