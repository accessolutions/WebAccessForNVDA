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

import json
from types import SimpleNamespace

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


class TestConvertDetails:
	def test_existingCommentKept(self, convert):
		data = convert(
			[{"type": "marker", "text": "nameless"}],
			WebModule={"name": "Test", "comment": "Mine"},
		)
		comment = data["WebModule"]["comment"]
		assert comment.startswith("Mine\n\nMigration report from 0.6 to 0.8:\n")
		assert "nameless" in comment

	def test_alreadyConvertedLeftAsIs(self, converter):
		data = {"formatVersion": "0.6", "WebModule": {"name": "Test"}, "Rules": {"R": {"criteria": []}}}
		converter.convert(data)
		assert data == {
			"formatVersion": "0.6",
			"WebModule": {"name": "Test"},
			"Rules": {"R": {"criteria": []}},
		}

	def test_noAlternatives(self, converter):
		assert converter.process_alternatives([], []) == {}

	def test_unknownRuleKeyDroppedAndReported(self, convert):
		data = convert([{"name": "R", "type": "marker", "text": "a", "bogus": 1}])
		rule = data["Rules"]["R"]
		assert all("bogus" not in alternative for alternative in rule["criteria"])
		assert "bogus" in data["WebModule"]["comment"]

	def test_unknownPropertyKeptForTheLoader(self, converter):
		data = {"Rules": {"R": {"properties": {"bogus": 1}, "criteria": [{"properties": {"other": None}}]}}}
		converter.recoverFrom_0_8_to_0_9(data)
		assert data["Rules"]["R"] == {
			"properties": {"bogus": 1},
			"criteria": [{"properties": {"other": None}}],
		}

	def test_abandonedKeysDropped(self, convert):
		rule = convert(
			[
				{
					"name": "R",
					"type": "marker",
					"text": "a",
					"class": "x",
					"createWidget": 1,
					"user": "u",
					"priority": 2,
				},
			],
		)["Rules"]["R"]
		assert rule["criteria"] == [{"text": "a"}]

	def test_homonymsAmongOtherRules(self, convert):
		rules = convert(
			[
				{"name": "B", "type": "zone", "text": "c"},
				{"name": "A", "type": "marker", "text": "a"},
				{"name": "B", "type": "marker", "text": "b"},
			],
		)
		assert list(rules["Rules"]) == ["A", "B", "B (*zone)"]
		assert "Duplicate rule name and type: B zone" in rules["WebModule"]["comment"]
		assert "Missing" not in rules["WebModule"]["comment"]

	def test_alternativesOrderedByPriority(self, convert):
		rule = convert(
			[
				{"name": "R", "type": "marker", "text": "c", "priority": 3},
				{"name": "R", "type": "marker", "text": "a", "priority": 1},
				{"name": "R", "type": "marker", "text": "b"},
			],
		)["Rules"]["R"]
		assert [crit["text"] for crit in rule["criteria"]] == ["b", "a", "c"]

	@pytest.mark.parametrize(
		("ruleType", "expected"),
		[
			pytest.param("pageType", {}, id="pageType"),
			pytest.param("parent", {}, id="parent"),
			pytest.param("pageTitle1", {"customValue": "T"}, id="pageTitle"),
			pytest.param(
				"zone",
				{"autoAction": "moveto", "customValue": "T", "sayName": True},
				id="zone",
			),
		],
	)
	def test_propertiesFilteredByType(self, convert, ruleType, expected):
		rule = convert(
			[
				{
					"name": "R",
					"type": ruleType,
					"text": "a",
					"autoAction": "moveto",
					"customValue": "T",
				},
			],
		)["Rules"]["R"]
		# Before format 0.8, the rule name was spoken by default
		assert rule.get("properties", {}) == expected
		assert rule["criteria"] == [{"text": "a"}]

	def test_sayNameDisabledKept(self, convert):
		rule = convert(
			[
				{"name": "R", "type": "marker", "text": "a", "sayName": False},
				{"name": "R", "type": "marker", "text": "b", "sayName": False},
				{"name": "R", "type": "marker", "text": "c"},
			],
		)["Rules"]["R"]
		assert "sayName" not in rule.get("properties", {})
		assert [crit.get("properties") for crit in rule["criteria"]] == [None, None, {"sayName": True}]

	def test_contextAndCommentStayOnAlternatives(self, convert):
		rule = convert(
			[
				{"name": "R", "type": "marker", "text": "a", "comment": "x", "contextPageType": "Home"},
				{"name": "R", "type": "marker", "text": "b"},
			],
		)["Rules"]["R"]
		assert "comment" not in rule
		assert rule["criteria"] == [{"text": "a", "comment": "x", "contextPageType": "Home"}, {"text": "b"}]

	def test_unicodeNames(self, convert):
		rules = convert([{"name": "Écran ✓", "type": "marker", "text": "日本"}])["Rules"]
		assert rules["Écran ✓"]["name"] == "Écran ✓"
		assert rules["Écran ✓"]["criteria"] == [{"text": "日本"}]


class TestScript:
	def write(self, path, encoding="utf-8"):
		path.write_text(
			json.dumps(
				{
					"formatVersion": "0.6",
					"WebModule": {"name": "T"},
					"Rules": [{"name": "R", "type": "marker", "text": "a"}],
				},
			),
			encoding=encoding,
		)
		return path

	def read(self, path):
		return json.loads(path.read_text(encoding="utf-8"))

	def test_processFile(self, converter, tmp_path, capsys):
		path = self.write(tmp_path / "a.json", encoding="utf-8-sig")
		converter.process_file(str(path))
		data = self.read(path)
		assert data["formatVersion"] == "0.9-dev"
		assert list(data["Rules"]) == ["R"]
		assert "a.json" in capsys.readouterr().out

	def test_mainOnDirectory(self, converter, tmp_path, monkeypatch, capsys):
		first, second = self.write(tmp_path / "a.json"), self.write(tmp_path / "b.json")
		other = tmp_path / "c.txt"
		other.write_text("x", encoding="utf-8")
		monkeypatch.setattr(converter, "args", SimpleNamespace(path=str(tmp_path)), raising=False)
		converter.main()
		assert self.read(first)["formatVersion"] == self.read(second)["formatVersion"] == "0.9-dev"
		assert other.read_text(encoding="utf-8") == "x"

	def test_mainOnFile(self, converter, tmp_path, monkeypatch, capsys):
		path = self.write(tmp_path / "a.json")
		monkeypatch.setattr(converter, "args", SimpleNamespace(path=str(path)), raising=False)
		converter.main()
		assert self.read(path)["formatVersion"] == "0.9-dev"

	@pytest.mark.parametrize("name", ["missing.json", "c.txt"])
	def test_mainOnInvalidPath(self, converter, tmp_path, monkeypatch, name):
		(tmp_path / "c.txt").write_text("x", encoding="utf-8")
		monkeypatch.setattr(converter, "args", SimpleNamespace(path=str(tmp_path / name)), raising=False)
		with pytest.raises(ValueError):
			converter.main()
