# tests/unit/test_dataRecovery.py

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

"""Tests for `webModuleHandler.dataRecovery`: the migration of WebModule data between formats.

The conversion from format 0.6 (`from_0_6_to_0_9`) is tested in `test_migration_0_6`: here it
only runs as a step of the whole chain.
"""

import copy
import datetime
import json
import logging
import os
import re

import pytest

from .support import ADDON_PACKAGE_DIR

PACKAGE = "webAccess.webModuleHandler.dataRecovery"


def _readFormatVersionStr():
	with open(os.path.join(ADDON_PACKAGE_DIR, "webModuleHandler", "webModule.py"), encoding="utf-8") as f:
		return re.search(r'^\tFORMAT_VERSION_STR = "([^"]+)"', f.read(), re.MULTILINE).group(1)


FORMAT_VERSION_STR = _readFormatVersionStr()


class _NvdaLog(logging.LoggerAdapter):
	"""Mimics NVDA's `log`, which exposes the level constants as attributes."""

	INFO = logging.INFO
	WARNING = logging.WARNING


@pytest.fixture(scope="module")
def recovery(stubs):
	from webAccess.lib.packaging import version

	stubs.add(
		"logHandler",
		{
			"log": _NvdaLog(logging.getLogger("webAccess.tests.dataRecovery"), {}),
			"getCodePath": lambda frame: f"{frame.f_globals['__name__']}.{frame.f_code.co_name}",
		},
		replace=True,
	)

	class WebModule:
		FORMAT_VERSION = version.parse(FORMAT_VERSION_STR)

	stubs.add("webAccess.webModuleHandler.webModule", {"WebModule": WebModule}, replace=True)
	module = stubs.load(PACKAGE, "webModuleHandler/dataRecovery", package=True)
	stubs.load(f"{PACKAGE}.from_0_6_to_0_9", "webModuleHandler/dataRecovery/from_0_6_to_0_9.py")
	return module


@pytest.fixture
def recover(recovery):
	"""Recover a deep copy of the given data and return it."""

	def recover(data):
		data = copy.deepcopy(data)
		recovery.recover(data)
		return data

	return recover


def legacyData(*rules, **extra):
	return {"WebApp": {"name": "Test", "url": "example.test"}, "PlaceMarkers": list(rules), **extra}


class TestRecoverChain:
	def test_currentFormatUntouched(self, recover):
		data = {
			"formatVersion": FORMAT_VERSION_STR,
			"WebModule": {"name": "Test"},
			"Rules": {
				"R": {
					"name": "R",
					"type": "marker",
					"gestures": {"kb:a": ["normal", "moveto"]},
					"criteria": [{"selector": {"className": "a | !b"}}],
				},
			},
		}
		assert recover(data) == data

	@pytest.mark.parametrize(
		"formatVersion",
		["1.0", "0.19-dev", "0.18"],
		ids=["major", "nextDev", "releaseOfCurrentDev"],
	)
	def test_newerFormatRefused(self, recovery, formatVersion):
		data = {"formatVersion": formatVersion, "Rules": {"R": {"type": "globalMarker"}}}
		before = copy.deepcopy(data)
		with pytest.raises(recovery.NewerFormatVersion, match="not supported"):
			recovery.recover(data)
		assert data == before

	@pytest.mark.parametrize("formatVersion", ["garbage", "", "0.x", 0.18, ["0.18"]])
	def test_invalidFormatRefused(self, recovery, formatVersion):
		data = {"formatVersion": formatVersion, "Rules": {"R": {"type": "marker"}}}
		before = copy.deepcopy(data)
		with pytest.raises(recovery.InvalidFormatVersion, match="Invalid format version"):
			recovery.recover(data)
		assert data == before

	def test_newerFormatIsInvalidVersion(self, recovery):
		from webAccess.lib.packaging import version

		assert issubclass(recovery.NewerFormatVersion, version.InvalidVersion)

	def test_emptyLegacyData(self, recover):
		data = recover({})
		assert data["formatVersion"] == FORMAT_VERSION_STR
		assert data["Rules"] == {}

	@pytest.mark.parametrize(
		"formatVersion",
		["0.1", "0.4", "0.6", "0.7-dev", "0.8-dev", "0.9-dev", "0.12-dev", "0.17-dev"],
	)
	def test_withoutRulesReachesCurrentFormat(self, recover, formatVersion):
		data = recover({"formatVersion": formatVersion, "WebModule": {"name": "Test"}})
		assert data["formatVersion"] == FORMAT_VERSION_STR
		assert data["WebModule"] == {"name": "Test"}

	def test_idempotent(self, recover):
		once = recover(
			legacyData(
				{"name": "A", "text": "a", "role": 8, "gestures": {"kb:NVDA+a": "moveto"}},
				{"name": "B", "tag": "LI", "isPageTitle": True},
			),
		)
		assert recover(once) == once

	def test_jsonRoundTripIdempotent(self, recover):
		once = recover(legacyData({"name": "A", "text": "a", "gestures": {"kb:a": "moveto"}}))
		reloaded = json.loads(json.dumps(once))
		assert recover(reloaded) == reloaded

	def test_noSharedStateBetweenCalls(self, recover):
		first = recover(legacyData(FieldLabels={}))
		second = recover(legacyData())
		assert len(first["log"]) == 1
		assert "log" not in second


class TestFromLegacy:
	def test_renamedSections(self, recover):
		data = recover(legacyData({"name": "A", "text": "a"}))
		assert "WebApp" not in data
		assert "PlaceMarkers" not in data
		assert data["WebModule"]["name"] == "Test"
		assert list(data["Rules"]) == ["A"]

	def test_currentSectionsWin(self, recovery):
		data = {"WebModule": {"name": "New"}, "WebApp": {"name": "Old"}, "Rules": [], "PlaceMarkers": [{}]}
		recovery.recoverFromLegacyTo_0_1(data)
		assert data["WebModule"] == {"name": "New"}
		assert data["Rules"] == []
		assert data["formatVersion"] == "0.1"

	@pytest.mark.parametrize(
		("url", "expected"),
		[
			("example.test", ["example.test"]),
			(["a.test", "b.test"], ["a.test", "b.test"]),
		],
		ids=["single", "list"],
	)
	def test_url(self, recover, url, expected):
		data = recover({"WebModule": {"name": "Test", "url": url}})
		assert data["WebModule"]["url"] == expected

	def test_fieldLabelsKeptAndLogged(self, recover):
		data = recover(legacyData({"name": "A", "text": "a"}, FieldLabels={"x": "y"}))
		assert data["FieldLabels"] == {"x": "y"}
		((level, codePath, timestamp, msg),) = data["log"]
		assert level == logging.WARNING
		assert codePath == f"{PACKAGE}.recoverFromLegacyTo_0_1"
		assert "FieldLabels" in msg
		recorded = datetime.datetime.fromisoformat(timestamp)
		assert recorded.tzinfo is None
		now = datetime.datetime.now(datetime.UTC).astimezone().replace(tzinfo=None)
		assert abs(recorded - now) < datetime.timedelta(minutes=1)


class TestFrom_0_1_to_0_2:
	@pytest.mark.parametrize(
		("rule", "expected"),
		[
			({"context": "home"}, {"requiresContext": "home"}),
			({"isContext": True}, {"definesContext": "pageId"}),
			({"isContext": False}, {}),
			({"name": "A"}, {"name": "A"}),
		],
		ids=["context", "isContext", "notContext", "none"],
	)
	def test_contextKeys(self, recovery, rule, expected):
		data = {"Rules": [rule]}
		recovery.recoverFrom_0_1_to_0_2(data)
		assert data == {"Rules": [expected], "formatVersion": "0.2"}


class TestFrom_0_2_to_0_3:
	def test_noActionDropped(self, recovery):
		data = {"Rules": [{"autoAction": "noAction"}, {"autoAction": "moveto"}, {}]}
		recovery.recoverFrom_0_2_to_0_3(data)
		assert data["Rules"] == [{}, {"autoAction": "moveto"}, {}]
		assert data["formatVersion"] == "0.3"


class TestFrom_0_3_to_0_4:
	@pytest.fixture
	def recover_0_3(self, recovery):
		def recover_0_3(*rules):
			data = {"Rules": copy.deepcopy(list(rules))}
			recovery.recoverFrom_0_3_to_0_4(data)
			assert data["formatVersion"] == "0.4"
			return data

		return recover_0_3

	def test_plainRuleIsMarker(self, recover_0_3):
		data = recover_0_3({"name": "A", "text": "a", "skip": True})
		assert data["Rules"] == [{"name": "A", "text": "a", "skip": True, "type": "marker"}]
		assert "log" not in data

	def test_existingTypeKept(self, recover_0_3):
		data = recover_0_3({"name": "A", "type": "zone"})
		assert data["Rules"][0]["type"] == "zone"

	@pytest.mark.parametrize(
		("definesContext", "type"),
		[("pageId", "pageType"), ("pageType", "pageType"), ("parent", "parent")],
	)
	def test_definesContextWithoutMarkerBehaviour(self, recover_0_3, definesContext, type):
		data = recover_0_3({"name": "A", "definesContext": definesContext, "skip": True, "sayName": True})
		assert data["Rules"] == [{"name": "A", "type": type}]

	def test_definesContextSplitsMarker(self, recover_0_3):
		data = recover_0_3(
			{"name": "A", "text": "a", "definesContext": "pageId", "gestures": {"kb:a": "moveto"}},
		)
		context, marker = data["Rules"]
		assert context == {"name": "A", "text": "a", "type": "pageType"}
		assert marker == {"name": "A (marker)", "text": "a", "type": "marker", "gestures": {"kb:a": "moveto"}}
		((level, _codePath, _timestamp, msg),) = data["log"]
		assert level == logging.WARNING
		assert "Splitting" in msg

	def test_pageTitleSplitsMarker(self, recover_0_3):
		data = recover_0_3({"name": "A", "isPageTitle": True, "autoAction": "moveto", "skip": True})
		title, marker = data["Rules"]
		assert title == {"name": "A", "type": "pageTitle1"}
		assert marker == {"name": "A (marker)", "type": "marker", "autoAction": "moveto", "skip": True}

	def test_contextAndTitleSplitThreeWays(self, recover_0_3):
		data = recover_0_3(
			{
				"name": "A",
				"text": "a",
				"definesContext": "parent",
				"isPageTitle": True,
				"gestures": {"kb:a": "moveto"},
			},
		)
		byName = {rule["name"]: rule for rule in data["Rules"]}
		assert byName == {
			"A": {"name": "A", "text": "a", "type": "parent"},
			"A (title)": {"name": "A (title)", "text": "a", "type": "pageTitle1"},
			"A (marker)": {
				"name": "A (marker)",
				"text": "a",
				"type": "marker",
				"gestures": {"kb:a": "moveto"},
			},
		}

	def test_contextAndTitleFollowedByPlainRule(self, recover_0_3):
		data = recover_0_3(
			{"name": "A", "definesContext": "pageId", "isPageTitle": True, "skip": True},
			{"name": "B", "skip": True},
		)
		byName = {rule["name"]: rule for rule in data["Rules"]}
		assert byName["A"]["type"] == "pageType"
		assert byName["A (title)"]["type"] == "pageTitle1"
		assert byName["B"] == {"name": "B", "skip": True, "type": "marker"}

	def test_splitRulesDoNotShareGestures(self, recover_0_3):
		data = recover_0_3(
			{
				"name": "A",
				"definesContext": "pageId",
				"isPageTitle": True,
				"gestures": {"kb:NVDA+a": "moveto"},
			},
		)
		holders = [rule for rule in data["Rules"] if "gestures" in rule]
		assert [rule["name"] for rule in holders] == ["A (marker)"]
		assert holders[0]["gestures"] == {"kb:nvda+a": "moveto"}

	def test_requiresContextCopiedToPageType(self, recover_0_3):
		data = recover_0_3({"name": "A", "requiresContext": "home", "skip": True})
		assert data["Rules"] == [{"name": "A", "contextPageType": "home", "type": "marker", "skip": True}]
		((level, _codePath, _timestamp, msg),) = data["log"]
		assert level == logging.WARNING
		assert "requiresContext" in msg

	def test_nvdaKeyLowered(self, recover_0_3):
		data = recover_0_3({"name": "A", "gestures": {"kb:NVDA+shift+a": "moveto", "kb:b": "sayAll"}})
		assert data["Rules"][0]["gestures"] == {"kb:nvda+shift+a": "moveto", "kb:b": "sayAll"}


class TestFrom_0_4_to_0_6:
	def test_roleStringified(self, recovery):
		data = {"Rules": [{"role": 8}, {"role": "8|9"}, {}]}
		recovery.recoverFrom_0_4_to_0_5(data)
		assert data == {"Rules": [{"role": "8"}, {"role": "8|9"}, {}], "formatVersion": "0.5"}

	def test_tagLowered(self, recovery):
		data = {"Rules": [{"tag": "DIV"}, {"tag": ""}, {}]}
		recovery.recoverFrom_0_5_to_0_6(data)
		assert data == {"Rules": [{"tag": "div"}, {"tag": ""}, {}], "formatVersion": "0.6"}


class TestFrom_0_7_to_0_8:
	def test_propertiesMovedAndFilteredByType(self, recovery):
		data = {
			"Rules": {
				"M": {
					"type": "marker",
					"multiple": True,
					"autoAction": "moveto",
					"criteria": [{"text": "a", "customName": "x", "multiple": False}],
				},
				"Z": {"type": "zone", "multiple": True, "skip": True},
				"T": {
					"type": "pageTitle1",
					"customValue": "v",
					"skip": True,
					"criteria": [{"customName": "x"}],
				},
				"P": {"type": "pageType", "autoAction": "moveto", "criteria": [{"text": "p"}]},
			},
		}
		recovery.recoverFrom_0_7_to_0_8(data)
		rules = data["Rules"]
		assert rules["M"] == {
			"type": "marker",
			"properties": {"multiple": True, "autoAction": "moveto"},
			"criteria": [{"text": "a", "properties": {"customName": "x", "multiple": False}}],
		}
		assert rules["Z"] == {"type": "zone", "properties": {"skip": True}}
		assert rules["T"] == {"type": "pageTitle1", "properties": {"customValue": "v"}, "criteria": [{}]}
		assert rules["P"] == {"type": "pageType", "criteria": [{"text": "p"}]}
		assert data["formatVersion"] == "0.8-dev"

	def test_withoutRules(self, recovery):
		data = {}
		recovery.recoverFrom_0_7_to_0_8(data)
		assert data == {"formatVersion": "0.8-dev"}


class TestFrom_0_8_to_0_9:
	def test_defaultsDropped(self, recovery):
		data = {
			"Rules": {
				"R": {
					"properties": {"autoAction": None, "multiple": False, "customName": "", "skip": True},
					"criteria": [{"properties": {"skip": True, "customValue": ""}}],
				},
			},
		}
		recovery.recoverFrom_0_8_to_0_9(data)
		assert data["Rules"]["R"] == {"properties": {"skip": True}, "criteria": [{}]}
		assert data["formatVersion"] == "0.9-dev"

	def test_criteriaOverrides(self, recovery):
		data = {
			"Rules": {
				"R": {
					"properties": {"autoAction": "moveto", "multiple": True},
					"criteria": [
						{"properties": {"multiple": False, "autoAction": None, "customName": "x"}},
						{"properties": {"autoAction": "moveto"}},
						{},
					],
				},
			},
		}
		recovery.recoverFrom_0_8_to_0_9(data)
		rule = data["Rules"]["R"]
		assert rule["properties"] == {"autoAction": "moveto", "multiple": True}
		# In format 0.8, an empty value at criteria level meant "not set", not "cancel"
		assert rule["criteria"] == [{"properties": {"multiple": False, "customName": "x"}}, {}, {}]

	def test_unknownPropertyKeptForTheLoader(self, recovery):
		data = {"Rules": {"R": {"properties": {"bogus": 1}, "criteria": [{"properties": {"other": 2}}]}}}
		recovery.recoverFrom_0_8_to_0_9(data)
		assert data["Rules"]["R"] == {"properties": {"bogus": 1}, "criteria": [{"properties": {"other": 2}}]}


class TestFrom_0_10_to_0_11:
	def test_gestureScopes(self, recovery):
		data = {
			"Rules": {
				"G": {
					"type": "globalMarker",
					"gestures": {"kb:a": "moveto"},
					"criteria": [{"gestures": {"kb:b": "sayAll"}}],
				},
				"M": {"type": "marker", "gestures": {"kb:c": "moveto"}, "criteria": [{}]},
				"Untyped": {"gestures": {"kb:d": "moveto"}},
				"NoGestures": {"type": "zone", "gestures": {}},
			},
		}
		recovery.recoverFrom_0_10_to_0_11(data)
		rules = data["Rules"]
		assert rules["G"] == {
			"type": "marker",
			"gestures": {"kb:a": ("global", "moveto")},
			"criteria": [{"gestures": {"kb:b": ("global", "sayAll")}}],
		}
		assert rules["M"] == {"type": "marker", "gestures": {"kb:c": ("normal", "moveto")}, "criteria": [{}]}
		assert rules["Untyped"] == {"gestures": {"kb:d": ("normal", "moveto")}}
		assert rules["NoGestures"] == {"type": "zone", "gestures": {}}
		assert data["formatVersion"] == "0.11-dev"


class TestFrom_0_11_to_0_12:
	def test_selectorExtracted(self, recovery):
		data = {
			"Rules": {
				"R": {
					"criteria": [
						{
							"name": "Alt",
							"comment": "c",
							"gestures": {"kb:a": ("normal", "moveto")},
							"properties": {"skip": True},
							"text": "a",
							"contextPageType": "home",
							"index": 2,
						},
						{"tag": "li"},
					],
				},
				"Empty": {"criteria": []},
				"None": {},
			},
		}
		recovery.recoverFrom_0_11_to_0_12(data)
		rules = data["Rules"]
		assert rules["R"]["criteria"] == [
			{
				"name": "Alt",
				"comment": "c",
				"gestures": {"kb:a": ("normal", "moveto")},
				"properties": {"skip": True},
				"selector": {"text": "a", "contextPageType": "home", "index": 2},
			},
			{"selector": {"tag": "li"}},
		]
		assert rules["Empty"] == {"criteria": []}
		assert rules["None"] == {}
		assert data["formatVersion"] == "0.12-dev"


class TestVersionOnlySteps:
	@pytest.mark.parametrize(
		("step", "expected"),
		[
			("recoverFrom_0_12_to_0_13", "0.13-dev"),
			("recoverFrom_0_13_to_0_14", "0.14-dev"),
			("recoverFrom_0_14_to_0_15", "0.15-dev"),
			("recoverFrom_0_15_to_0_16", "0.16-dev"),
			("recoverFrom_0_16_to_0_17", "0.17-dev"),
		],
	)
	def test_onlyVersionBumped(self, recovery, step, expected):
		rules = {"R": {"type": "marker", "criteria": [{"selector": {"className": "a b"}}]}}
		data = {"Rules": copy.deepcopy(rules)}
		getattr(recovery, step)(data)
		assert data == {"Rules": rules, "formatVersion": expected}

	@pytest.mark.parametrize(
		("formatVersion", "expectedSteps"),
		[
			("0.12-dev", 6),
			("0.13-dev", 5),
			("0.16-dev", 2),
			("0.17-dev", 1),
		],
	)
	def test_stepsRunFromVersion(self, recovery, monkeypatch, formatVersion, expectedSteps):
		ran = []
		for name in dir(recovery):
			if not name.startswith("recoverFrom"):
				continue
			step = getattr(recovery, name)

			def spy(data, step=step, name=name):
				ran.append(name)
				step(data)

			monkeypatch.setattr(recovery, name, spy)
		recovery.recover({"formatVersion": formatVersion, "Rules": {}})
		assert len(ran) == expectedSteps
		assert ran[-1] == "recoverFrom_0_17_to_0_18"


class TestFrom_0_17_to_0_18:
	def test_expressionsRewrittenAndLogged(self, recovery, caplog):
		data = {
			"WebModule": {"name": "Test"},
			"Rules": {"R": {"criteria": [{"selector": {"className": "a b|c", "role": "8|!9", "tag": "li"}}]}},
		}
		with caplog.at_level(logging.WARNING, logger="webAccess.tests.dataRecovery"):
			recovery.recoverFrom_0_17_to_0_18(data)
		assert data["Rules"]["R"]["criteria"][0]["selector"] == {
			"className": "a & (b | c)",
			"role": "8 & !9",
			"tag": "li",
		}
		assert data["formatVersion"] == "0.18-dev"
		messages = [record.getMessage() for record in caplog.records]
		assert len(messages) == 2
		assert all(msg.startswith("WebModule 'Test', rule 'R'") for msg in messages)

	@pytest.mark.parametrize("data", [{}, {"Rules": None}, {"Rules": {}}], ids=["missing", "null", "empty"])
	def test_withoutRules(self, recovery, caplog, data):
		recovery.recoverFrom_0_17_to_0_18(data)
		assert data["formatVersion"] == "0.18-dev"
		assert not caplog.records


class TestEndToEnd:
	def test_legacyToCurrent(self, recover):
		data = recover(
			legacyData(
				{
					"name": "Home",
					"isContext": True,
					"text": "Welcome",
					"tag": "H1",
					"skip": True,
				},
				{
					"name": "Item",
					"context": "Home",
					"tag": "LI",
					"role": 8,
					"autoAction": "noAction",
					"gestures": {"kb:NVDA+i": "moveto"},
				},
			),
		)
		assert data["formatVersion"] == FORMAT_VERSION_STR
		assert data["WebModule"] == {"name": "Test", "url": ["example.test"]}
		rules = data["Rules"]
		assert set(rules) == {"Home", "Item"}
		home = rules["Home"]
		assert home["type"] == "pageType"
		assert [crit["selector"] for crit in home["criteria"]] == [{"text": "Welcome", "tag": "h1"}]
		item = rules["Item"]
		assert item["type"] == "marker"
		assert item["gestures"] == {"kb:nvda+i": ("normal", "moveto")}
		assert "autoAction" not in item.get("properties", {})
		(crit,) = item["criteria"]
		assert crit["selector"] == {"tag": "li", "role": "8", "contextPageType": "Home"}
		assert any("requiresContext" in msg for (_level, _path, _ts, msg) in data["log"])

	def test_0_6_toCurrent(self, recover):
		data = recover(
			{
				"formatVersion": "0.6",
				"WebModule": {"name": "Test"},
				"Rules": [
					{"name": "R", "type": "marker", "className": "a b|c", "gestures": {"kb:a": "moveto"}},
					{"name": "R", "type": "marker", "role": "8|!9"},
				],
			},
		)
		assert data["formatVersion"] == FORMAT_VERSION_STR
		rule = data["Rules"]["R"]
		assert rule["gestures"] == {"kb:a": ("normal", "moveto")}
		selectors = [crit["selector"] for crit in rule["criteria"]]
		assert {"className": "a & (b | c)"} in selectors
		assert {"role": "8 & !9"} in selectors

	def test_0_9_toCurrent(self, recover):
		data = recover(
			{
				"formatVersion": "0.9-dev",
				"WebModule": {"name": "Test"},
				"Rules": {
					"G": {
						"name": "G",
						"type": "globalMarker",
						"gestures": {"kb:g": "moveto"},
						"criteria": [{"text": "g", "properties": {"skip": True}}],
					},
				},
			},
		)
		assert data["Rules"]["G"] == {
			"name": "G",
			"type": "marker",
			"gestures": {"kb:g": ("global", "moveto")},
			"criteria": [{"properties": {"skip": True}, "selector": {"text": "g"}}],
		}
