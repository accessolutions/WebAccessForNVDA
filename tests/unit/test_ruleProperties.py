# tests/unit/test_ruleProperties.py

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

"""Tests for the rule properties model (inheritance from Rule to Criteria)."""

import pytest
from webAccess.ruleHandler import ruleTypes
from webAccess.ruleHandler.properties import PropertySpec, suggestOverrideValue

from .support import makeRuleAndCriteria


class TestInheritance:
	def test_inheritsFromRule(self):
		_rule, crit = makeRuleAndCriteria(ruleData={"autoAction": "moveto", "sayName": True})
		assert crit.autoAction == "moveto"
		assert crit.sayName is True

	def test_ruleDumpOmitsDefaults(self):
		rule, _crit = makeRuleAndCriteria(ruleData={"sayName": False, "skip": True})
		assert rule.dump() == {"skip": True}

	@pytest.mark.parametrize(
		("ruleData", "critData"),
		[
			({"autoAction": "moveto", "formMode": True}, {"autoAction": None, "formMode": False}),
			({"autoAction": "moveto"}, {"autoAction": "moveto", "sayName": False}),
		],
		ids=["falsyOverrides", "overridesEqualToRule"],
	)
	def test_criteriaDumpKeepsOverrides(self, ruleData, critData):
		rule, crit = makeRuleAndCriteria(ruleData=ruleData, critData=critData)
		assert crit.dump() == critData
		# Overrides still apply once the Rule level value changes
		rule.autoAction = "speak"
		assert crit.autoAction == critData["autoAction"]

	def test_overrideIntrospection(self):
		rule, crit = makeRuleAndCriteria(
			ruleData={"autoAction": "moveto"},
			critData={"sayName": True},
		)
		assert not rule.isOverride
		assert crit.isOverride
		assert crit.isOverridden("sayName")
		assert not crit.isOverridden("autoAction")
		assert crit.getInheritedValue("autoAction") == "moveto"
		assert crit.getInheritedValue("sayName") is False

	def test_unsupportedPropertyRejected(self):
		with pytest.raises(ValueError):
			makeRuleAndCriteria(ruleType=ruleTypes.PAGE_TITLE_1, ruleData={"skip": True})

	def test_unsupportedPropertyAtDefaultTolerated(self):
		rule, _crit = makeRuleAndCriteria(ruleType=ruleTypes.PAGE_TITLE_1, ruleData={"skip": False})
		assert rule.dump() == {}

	@pytest.mark.parametrize(
		("data", "error"),
		[
			pytest.param({"unknown": True}, "Unexpected property", id="unknown"),
			pytest.param({"skip": 1}, "only supports", id="int-for-bool"),
			pytest.param({"skip": None}, "only supports", id="null-for-bool"),
			pytest.param({"customName": 3}, "only supports", id="int-for-text"),
			pytest.param({"autoAction": True}, "only supports", id="bool-for-choice"),
		],
	)
	def test_invalidValuesRejected(self, data, error):
		with pytest.raises(ValueError, match=error):
			makeRuleAndCriteria(ruleData=data)

	@pytest.mark.parametrize("name", ["customName", "customValue"])
	def test_nullTextToleratedAsEmpty(self, name):
		rule, crit = makeRuleAndCriteria(ruleData={name: None}, critData={name: None})
		assert getattr(rule, name) == ""
		assert rule.dump() == {}
		# At Criteria level, an empty text still overrides the inherited value
		assert crit.dump() == {name: ""}

	def test_nullChoiceKept(self):
		_rule, crit = makeRuleAndCriteria(ruleData={"autoAction": "moveto"}, critData={"autoAction": None})
		assert crit.autoAction is None
		assert crit.dump() == {"autoAction": None}

	def test_loadDoesNotModifyData(self):
		data = {"customName": None, "skip": True}
		makeRuleAndCriteria(ruleData=data)
		assert data == {"customName": None, "skip": True}

	def test_resetOverride(self):
		rule, crit = makeRuleAndCriteria(ruleData={"skip": True}, critData={"skip": False})
		del crit.skip
		assert crit.skip is True
		assert not crit.isOverridden("skip")
		assert crit.dump() == {}
		# Resetting a property that is not set is a no-op
		del crit.skip
		del rule.sayName
		assert rule.dump() == {"skip": True}

	def test_unknownAttribute(self):
		rule, _crit = makeRuleAndCriteria()
		# `hasattr` only swallows `AttributeError`
		assert not hasattr(rule, "unknown")
		assert getattr(rule, "unknown", "fallback") == "fallback"

	def test_dumpFollowsSpecOrder(self):
		rule, _crit = makeRuleAndCriteria(ruleData={"customName": "x", "skip": True, "autoAction": "moveto"})
		assert list(rule.dump()) == ["autoAction", "skip", "customName"]


class TestPropertySpec:
	@pytest.mark.parametrize(
		("ruleType", "expected"),
		[
			(ruleTypes.MARKER, "Custom message"),
			(ruleTypes.ZONE, "Custom message"),
			(ruleTypes.PAGE_TITLE_1, "Custom page title"),
			(ruleTypes.PAGE_TITLE_2, "Custom page title"),
		],
	)
	def test_displayNameByRuleType(self, ruleType, expected):
		assert PropertySpec.customValue.getDisplayName(ruleType) == expected

	def test_displayName(self):
		assert PropertySpec.skip.getDisplayName(ruleTypes.MARKER) == "Skip with Page Down"

	def test_everySupportedPropertyHasADisplayName(self):
		for ruleType in ruleTypes.ruleTypeLabels:
			for spec in PropertySpec.forRuleType(ruleType):
				assert spec.getDisplayName(ruleType), (ruleType, spec.name)

	def test_unknownRuleTypeSupportsNothing(self):
		assert PropertySpec.forRuleType("unknown") == ()


ACTIONS = (None, "moveto", "sayall", "speak")

_BOOL_CASES = [
	pytest.param(name, inherited, None, not inherited, id=f"{name}-{inherited}")
	for name in ("multiple", "formMode", "skip", "sayName")
	for inherited in (True, False)
]
_TEXT_CASES = [
	pytest.param(name, inherited, None, "", id=f"{name}-{inherited or 'empty'}")
	for name in ("customName", "customValue", "subModule")
	for inherited in ("Foo", "")
]


@pytest.mark.parametrize(
	("name", "inherited", "choices", "expected"),
	[
		*_BOOL_CASES,
		pytest.param("autoAction", "moveto", ACTIONS, None, id="choiceCancelsInherited"),
		pytest.param("mutation", "heading.2", (None, "heading.2"), None, id="choiceCancelsInheritedMutation"),
		pytest.param("autoAction", None, ACTIONS, "moveto", id="choiceDefaultsToFirstActualChoice"),
		pytest.param("autoAction", None, (None,), None, id="choiceWithoutActualChoice"),
		pytest.param("autoAction", None, None, None, id="choiceWithoutChoices"),
		*_TEXT_CASES,
	],
)
def test_suggestOverrideValue(name, inherited, choices, expected):
	"""The initial value of a new override must differ from the inherited one."""
	value = suggestOverrideValue(name, inherited, choices)
	assert value == expected
	assert type(value) is type(expected)
