# tests/unit/test_references.py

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

"""Tests for `ruleHandler.references`."""

import pytest
from webAccess.criteriaExpressions import ExpressionSyntaxError
from webAccess.ruleHandler.references import (
	ContextNotSupported,
	ContextTerm,
	Reference,
	buildDependencyGraph,
	evaluateContext,
	findCaseInsensitiveHomonyms,
	findCyclePath,
	findCyclePathIfSaved,
	findCycles,
	findDanglingReferences,
	findSubModuleDependents,
	formatContextExpression,
	getDependents,
	getRuleNameError,
	iterContextNames,
	iterReferences,
	parseContextExpression,
	renameInContextExpression,
	renameReferences,
)


def rule(*selectors):
	"""Serialized rule data with one alternative per selector."""
	return {"name": "R", "type": "marker", "criteria": [{"selector": s} for s in selectors]}


class TestParse:
	@pytest.mark.parametrize(
		("expr", "expected"),
		[
			pytest.param(None, (), id="none"),
			pytest.param("", (), id="empty"),
			# Standard precedence: "&" binds tighter than "|"
			pytest.param(
				"(A | B) & !C",
				(ContextTerm(("A", "B")), ContextTerm(("C",), negated=True)),
				id="terms",
			),
			pytest.param(
				"  (A|B)  &  !( C | D) ",
				(
					ContextTerm(("A", "B")),
					ContextTerm(("C",), negated=True),
					ContextTerm(("D",), negated=True),
				),
				id="negated-group",
			),
			# A | (B & C) == (A | B) & (A | C)
			pytest.param(
				"A | B & C",
				(ContextTerm(("A", "B")), ContextTerm(("A", "C"))),
				id="distributed",
			),
			pytest.param("Main menu", (ContextTerm(("Main menu",)),), id="name-with-spaces"),
			pytest.param("Menu*", (ContextTerm(("Menu*",)),), id="names-are-not-partial"),
			pytest.param(r"Menu \(main\)", (ContextTerm(("Menu (main)",)),), id="escaped-name"),
		],
	)
	def test_parse(self, expr, expected):
		assert parseContextExpression(expr) == expected

	@pytest.mark.parametrize("expr", ["A | !B", "!(A & B)", "!A | !B"])
	def test_notSupported(self, expr):
		with pytest.raises(ContextNotSupported):
			parseContextExpression(expr)

	def test_syntaxError(self):
		with pytest.raises(ExpressionSyntaxError):
			parseContextExpression("(A | B")

	def test_format(self):
		assert formatContextExpression(parseContextExpression("(A|B)&!C")) == "(A | B) & !C"

	def test_iterNames(self):
		assert list(iterContextNames("A | B & !C & A")) == ["A", "B", "C", "A"]
		assert list(iterContextNames("(A")) == []

	@pytest.mark.parametrize(
		("expr", "expected"),
		[
			("Home", True),
			("Search", False),
			("Home & !Popup", False),
			("(Home | Search) & !Missing", True),
			("!(Home & Popup)", False),
			("Search | !Popup", False),
			pytest.param("", True, id="empty"),
		],
	)
	def test_evaluate(self, expr, expected):
		assert evaluateContext(expr, {"Home", "Popup"}.__contains__) == expected


@pytest.mark.parametrize(
	("expr", "old", "new", "expected"),
	[
		pytest.param(
			"Menu | Main menu & !SubMenu",
			"Menu",
			"Nav",
			"Nav | Main menu & !SubMenu",
			id="whole-tokens-only",
		),
		pytest.param("A|B", "C", "D", "A|B", id="unchanged-keeps-formatting"),
		pytest.param(None, "C", "D", None, id="none"),
		pytest.param("!A", "A", "B", "!B", id="negated"),
		pytest.param("A & (B", "A", "Z", "A & (B", id="invalid-unchanged"),
		pytest.param("", "A", "Z", "", id="empty"),
		pytest.param("A | A & !A", "A", "Z", "Z | Z & !Z", id="every-occurrence"),
		pytest.param(r"Menu \(main\) | B", "Menu (main)", "Nav", "Nav | B", id="escaped-old-name"),
		pytest.param("A | B", "A", "Nav (main)", r"Nav \(main\) | B", id="new-name-escaped"),
		pytest.param("A*", "A*", "B", "B", id="wildcard-is-literal"),
		pytest.param("A", "A", "B*", r"B\*", id="new-name-wildcard-escaped"),
		pytest.param("Écran", "Écran", "Menü", "Menü", id="unicode"),
	],
)
def test_renameInContextExpression(expr, old, new, expected):
	assert renameInContextExpression(expr, old, new) == expected


class TestReferences:
	def test_iterReferences(self):
		data = rule(
			{"contextParent": "P", "contextPageType": "T1 | T2"},
			{"start": {"contextParent": "S"}, "end": {"contextPageType": "!E"}},
		)
		assert list(iterReferences(data)) == [
			Reference(0, None, "contextPageType", "T1"),
			Reference(0, None, "contextPageType", "T2"),
			Reference(0, None, "contextParent", "P"),
			Reference(1, "start", "contextParent", "S"),
			Reference(1, "end", "contextPageType", "E"),
		]

	def test_contextPageTitleIsNotAReference(self):
		assert list(iterReferences(rule({"contextPageTitle": "A"}))) == []

	def test_renameReferences(self):
		data = rule(
			{"contextParent": "A | B"},
			{"start": {"contextParent": "A"}, "end": {"contextPageType": "!A"}},
		)
		assert renameReferences(data, "A", "Z")
		assert data["criteria"][0]["selector"]["contextParent"] == "Z | B"
		assert data["criteria"][1]["selector"]["start"]["contextParent"] == "Z"
		assert data["criteria"][1]["selector"]["end"]["contextPageType"] == "!Z"
		assert not renameReferences(data, "A", "Z")

	def test_graphAndDependents(self):
		rules = {
			"A": rule({"contextParent": "B"}),
			"B": rule({"contextPageType": "T"}),
			"C": rule({"contextParent": "B"}, {"contextParent": "!B"}),
			"T": rule({}),
		}
		assert buildDependencyGraph(rules) == {"A": {"B"}, "B": {"T"}, "C": {"B"}, "T": set()}
		dependents = getDependents(rules, "B")
		assert sorted(dependents) == ["A", "C"]
		assert len(dependents["C"]) == 2
		assert getDependents(rules, "A") == {}

	def test_dangling(self):
		rules = {"A": rule({"contextParent": "B | X"}), "B": rule({})}
		dangling = findDanglingReferences(rules, rules)
		assert list(dangling) == ["A"]
		assert [ref.name for ref in dangling["A"]] == ["X"]

	def test_danglingWithOtherLayers(self):
		rules = {"A": rule({"contextParent": "Base"})}
		assert findDanglingReferences(rules, {"A", "Base"}) == {}


class TestCycles:
	@pytest.mark.parametrize(
		("graph", "expected"),
		[
			pytest.param({"A": {"B"}, "B": {"C"}, "C": set()}, [], id="none"),
			pytest.param(
				{"A": {"B", "C"}, "B": {"D"}, "C": {"D"}, "D": set()},
				[],
				id="diamond-is-not-a-cycle",
			),
			pytest.param({"A": {"A"}, "B": set()}, [["A"]], id="self-reference"),
			pytest.param(
				{"A": {"B"}, "B": {"A"}, "C": {"D"}, "D": {"E"}, "E": {"C"}, "F": {"A"}},
				[["A", "B"], ["C", "D", "E"]],
				id="two-and-three",
			),
			pytest.param({"A": {"Missing"}}, [], id="missing-targets"),
		],
	)
	def test_findCycles(self, graph, expected):
		assert findCycles(graph) == expected

	def test_deepGraphDoesNotRecurse(self):
		graph = {f"R{i}": {f"R{i + 1}"} for i in range(5000)}
		graph["R5000"] = {"R0"}
		assert len(findCycles(graph)) == 1

	def test_cyclePath(self):
		graph = {"A": {"B"}, "B": {"C"}, "C": {"A"}, "D": {"A"}}
		assert findCyclePath(graph, "A") == ["A", "B", "C", "A"]
		assert findCyclePath(graph, "D") is None
		assert findCyclePath({"A": {"A"}}, "A") == ["A", "A"]

	def test_cyclePathShortest(self):
		graph = {"A": {"B", "C"}, "B": {"D"}, "D": {"A"}, "C": {"A"}}
		assert findCyclePath(graph, "A") == ["A", "C", "A"]


class TestCyclePathIfSaved:
	@pytest.fixture
	def rules(self):
		return {
			"A": rule({"contextParent": "B"}),
			"B": rule({}),
		}

	def test_newCycle(self, rules):
		assert findCyclePathIfSaved(rules, "B", rule({"contextPageType": "A"})) == ["B", "A", "B"]

	def test_selfReference(self, rules):
		assert findCyclePathIfSaved(rules, "C", rule({"contextParent": "C"})) == ["C", "C"]

	def test_noCycle(self, rules):
		assert findCyclePathIfSaved(rules, "C", rule({"contextParent": "A"})) is None

	def test_renamedRuleNoLongerReferred(self, rules):
		# "B" renamed "Z": "A" still refers to "B", hence no cycle
		assert findCyclePathIfSaved(rules, "Z", rule({"contextParent": "A"}), oldName="B") is None
		assert findCyclePathIfSaved(rules, "B", rule({"contextParent": "A"}), oldName="B") == ["B", "A", "B"]


def test_subModuleDependents():
	rules = {
		"Z1": {"name": "Z1", "type": "zone", "properties": {"subModule": "Sub"}, "criteria": [{}]},
		"Z2": {"name": "Z2", "type": "zone", "criteria": [{}, {"properties": {"subModule": "Sub"}}]},
		"Z3": {"name": "Z3", "type": "zone", "properties": {"subModule": "Other"}, "criteria": [{}]},
		"Z4": {
			"name": "Z4",
			"type": "zone",
			"properties": {"subModule": "Sub"},
			"criteria": [{"properties": {"subModule": ""}}],
		},
	}
	assert findSubModuleDependents(rules, "Sub") == ["Z1", "Z2", "Z4"]
	assert findSubModuleDependents(rules, "Missing") == []


class TestNames:
	@pytest.mark.parametrize("name", ["Menu", "Main menu", "Price (€)", "A!", "QandA?"])
	def test_valid(self, name):
		assert getRuleNameError(name) is None

	@pytest.mark.parametrize(
		"name",
		[
			pytest.param("", id="empty"),
			pytest.param(" ", id="blank"),
			pytest.param(" Menu", id="leading-space"),
			pytest.param("Menu ", id="trailing-space"),
			"A & B",
			"A|B",
			"!A",
		],
	)
	def test_invalid(self, name):
		assert getRuleNameError(name) is not None

	def test_caseInsensitiveHomonyms(self):
		assert findCaseInsensitiveHomonyms("Menu", ["menu", "MENU", "Menu", "Other"]) == ["MENU", "menu"]
		assert findCaseInsensitiveHomonyms("Menu", ["Menu"]) == []
