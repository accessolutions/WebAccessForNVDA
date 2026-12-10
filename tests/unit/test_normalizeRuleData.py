# tests/unit/test_normalizeRuleData.py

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

"""Tests for `ruleHandler.properties.normalizeRuleData`, used when saving a Rule."""

import pytest
from webAccess.ruleHandler import ruleTypes
from webAccess.ruleHandler.properties import normalizeRuleData

from .support import makeRuleAndCriteria


def makeData(ruleType=ruleTypes.MARKER, ruleProps=None, *critProps, **extra):
	data = {
		"name": "R",
		"type": ruleType,
		"criteria": [
			{"selector": {"tag": "div"}, **({"properties": props} if props is not None else {})}
			for props in (critProps or (None,))
		],
		**extra,
	}
	if ruleProps is not None:
		data["properties"] = ruleProps
	return data


RULE_PROPS = {
	"autoAction": "moveto",
	"multiple": True,
	"formMode": True,
	"skip": True,
	"sayName": True,
	"customName": "Foo",
	"customValue": "Bar",
	"mutation": "heading.2",
	"profile": "someProfile",
}
CANCELLING_OVERRIDES = {
	"autoAction": None,
	"multiple": False,
	"formMode": False,
	"skip": False,
	"sayName": False,
	"customName": "",
	"customValue": "",
	"mutation": None,
	"profile": None,
}


class TestFalsyOverridesAreKept:
	"""Regression tests: Overrides cancelling a Rule level value used to be dropped on save."""

	@pytest.mark.parametrize(
		("ruleType", "ruleProps", "overrides"),
		[
			(ruleTypes.MARKER, RULE_PROPS, CANCELLING_OVERRIDES),
			(ruleTypes.ZONE, {"subModule": "Foo"}, {"subModule": ""}),
		],
		ids=["marker", "zoneSubModule"],
	)
	def test_overridesKept(self, ruleType, ruleProps, overrides):
		data = makeData(ruleType, dict(ruleProps), dict(overrides))
		normalizeRuleData(data)
		assert data["properties"] == ruleProps
		assert data["criteria"][0]["properties"] == overrides

	def test_effectiveValuesAfterReload(self):
		data = makeData(ruleTypes.MARKER, dict(RULE_PROPS), dict(CANCELLING_OVERRIDES))
		normalizeRuleData(data)
		_rule, crit = makeRuleAndCriteria(
			ruleTypes.MARKER,
			data["properties"],
			data["criteria"][0]["properties"],
		)
		assert {name: getattr(crit, name) for name in CANCELLING_OVERRIDES} == CANCELLING_OVERRIDES

	def test_otherAlternativesStillInherit(self):
		data = makeData(ruleTypes.MARKER, {"autoAction": "moveto"}, {"autoAction": None}, None)
		normalizeRuleData(data)
		assert data["criteria"][0]["properties"] == {"autoAction": None}
		assert "properties" not in data["criteria"][1]


class TestRedundantValuesAreDropped:
	def test_ruleDefaultsDropped(self):
		data = makeData(ruleTypes.MARKER, {"autoAction": None, "sayName": False, "customName": ""})
		normalizeRuleData(data)
		assert "properties" not in data

	def test_overrideEqualToRuleKept(self):
		# An explicit override keeps applying when the Rule level value changes
		data = makeData(ruleTypes.MARKER, {"sayName": True}, {"sayName": True, "skip": True})
		normalizeRuleData(data)
		assert data["criteria"][0]["properties"] == {"sayName": True, "skip": True}

	def test_overrideEqualToDefaultKept(self):
		data = makeData(ruleTypes.MARKER, None, {"autoAction": None, "sayName": False})
		normalizeRuleData(data)
		assert data["criteria"][0]["properties"] == {"autoAction": None, "sayName": False}

	def test_ruleDefaultDroppedOverrideKept(self):
		data = makeData(ruleTypes.MARKER, {"sayName": False}, {"sayName": False})
		normalizeRuleData(data)
		assert "properties" not in data
		assert data["criteria"][0]["properties"] == {"sayName": False}


class TestUnsupportedAreDropped:
	def test_unsupportedPropertiesDropped(self):
		data = makeData(
			ruleTypes.PAGE_TITLE_1,
			{"customValue": "Title", "sayName": True},
			{"customValue": "", "skip": True},
		)
		normalizeRuleData(data)
		assert data["properties"] == {"customValue": "Title"}
		assert data["criteria"][0]["properties"] == {"customValue": ""}

	def test_gesturesDroppedForNonActionTypes(self):
		gestures = {"kb:a": ["normal", "moveto"]}
		data = makeData(ruleTypes.PAGE_TYPE, None, None, gestures=dict(gestures))
		data["criteria"][0]["gestures"] = dict(gestures)
		normalizeRuleData(data)
		assert "gestures" not in data
		assert "gestures" not in data["criteria"][0]

	def test_emptyGesturesDropped(self):
		data = makeData(ruleTypes.MARKER, None, None, gestures={})
		data["criteria"][0]["gestures"] = {}
		normalizeRuleData(data)
		assert "gestures" not in data
		assert "gestures" not in data["criteria"][0]


BINDING = ["normal", "moveto"]


@pytest.mark.parametrize("value", [BINDING, None], ids=["binding", "disabled"])
@pytest.mark.parametrize("level", ["rule", "criteria"])
def test_gesturesKeptForActionTypes(level, value):
	ruleGestures = {"kb:a": value if level == "rule" else BINDING}
	critGestures = {"kb:a": value} if level == "criteria" else None
	data = makeData(ruleTypes.MARKER, None, None, gestures=dict(ruleGestures))
	if critGestures is not None:
		data["criteria"][0]["gestures"] = dict(critGestures)
	normalizeRuleData(data)
	assert data["gestures"] == ruleGestures
	assert data["criteria"][0].get("gestures") == critGestures


def test_nullTextPropertyLoadsAsEmpty():
	_rule, crit = makeRuleAndCriteria(
		ruleTypes.MARKER,
		{"customName": "Foo"},
		{"customName": None},
	)
	assert crit.customName == ""
