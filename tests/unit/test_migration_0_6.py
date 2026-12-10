# tests/unit/test_migration_0_6.py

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

"""Tests for the conversion of WebModules from format 0.6 (same-name rules) to alternatives."""

import pytest


@pytest.fixture(scope="module")
def converter(stubs):
	# Standalone module (also runnable as a script): Loaded by path to avoid importing
	# the `dataRecovery` package, which depends on NVDA.
	return stubs.load("from_0_6_to_0_9", "webModuleHandler/dataRecovery/from_0_6_to_0_9.py")


@pytest.fixture
def convert(converter):
	"""Convert a 0.6 WebModule with the given rules (`None` for none) and extra top-level keys."""

	def convert(rules, **extra):
		data = {"formatVersion": "0.6", "WebModule": {"name": "Test"}, **extra}
		if rules is not None:
			data["Rules"] = rules
		converter.convert(data)
		assert data["formatVersion"] == "0.9-dev"
		return data

	return convert


class TestConvertAlternatives:
	def test_cancellingAlternativeKept(self, convert):
		rules = convert(
			[
				{"name": "R", "type": "marker", "text": "a", "autoAction": "moveto", "customName": "Foo"},
				{"name": "R", "type": "marker", "text": "b", "autoAction": "moveto", "customName": "Foo"},
				{"name": "R", "type": "marker", "text": "c"},
			],
		)["Rules"]
		rule = rules["R"]
		assert rule["properties"]["autoAction"] == "moveto"
		assert rule["properties"]["customName"] == "Foo"
		assert len(rule["criteria"]) == 3
		overrides = [crit.get("properties", {}) for crit in rule["criteria"]]
		# Exactly one alternative cancels the popular values
		cancelling = [props for props in overrides if props]
		assert len(cancelling) == 1
		assert cancelling[0]["autoAction"] is None
		assert cancelling[0]["customName"] == ""

	def test_ruleLevelDefaultsDropped(self, convert):
		rules = convert(
			[
				{"name": "R", "type": "marker", "text": "a"},
				{"name": "R", "type": "marker", "text": "b"},
			],
		)["Rules"]
		rule = rules["R"]
		assert "autoAction" not in rule.get("properties", {})
		assert "customName" not in rule.get("properties", {})
		for crit in rule["criteria"]:
			assert "autoAction" not in crit.get("properties", {})
			assert "customName" not in crit.get("properties", {})


def test_homonymsOfDifferentTypes_keyAndNameConsistent(convert):
	rules = convert(
		[
			{"name": "Home", "type": "pageType", "text": "a"},
			{"name": "Home", "type": "marker", "text": "b"},
		],
	)["Rules"]
	assert sorted(rules) == ["Home", "Home (*marker)"]
	for key, rule in rules.items():
		assert rule["name"] == key


class TestConvertRobustness:
	def test_reportNotSharedBetweenConversions(self, convert):
		first = convert([{"type": "marker", "text": "nameless"}])
		assert "nameless" in first["WebModule"]["comment"]
		second = convert([{"name": "R", "type": "marker", "text": "a"}])
		assert "comment" not in second["WebModule"]

	def test_invalidRulesSkipped(self, convert):
		data = convert(
			[
				{"type": "marker", "text": "nameless"},
				{"name": "R", "type": "unknown", "text": "a"},
				{"name": "S", "type": "marker", "text": "b"},
			],
		)
		assert list(data["Rules"]) == ["S"]
		comment = data["WebModule"]["comment"]
		assert "without name or type" in comment
		assert "unknown type" in comment

	def test_unknownKeysKept(self, convert):
		data = convert([], FieldLabels={"a": "b"}, log=[])
		assert data["FieldLabels"] == {"a": "b"}

	def test_missingRules(self, convert):
		assert convert(None)["Rules"] == {}

	def test_droppedGesturesReported(self, convert):
		data = convert(
			[
				{"name": "R", "type": "marker", "text": "a", "gestures": {"kb:a": "moveto"}},
				{"name": "R", "type": "marker", "text": "b", "gestures": {"kb:a": "moveto"}},
				{"name": "R", "type": "marker", "text": "c", "gestures": {"kb:a": "speak"}},
			],
		)
		assert data["Rules"]["R"]["gestures"] == {"kb:a": "moveto"}
		assert "kb:a bound to speak" in data["WebModule"]["comment"]
