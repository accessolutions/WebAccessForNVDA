# tests/unit/test_searchMode.py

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

"""Tests for `ruleHandler.searchMode`."""

import pytest
from webAccess.ruleHandler import ruleTypes
from webAccess.ruleHandler.properties import normalizeRuleData
from webAccess.ruleHandler.searchMode import (
	SEARCH_MODE_SHORT_LABELS,
	SearchMode,
	getSearchMode,
	normalizeSelectorData,
)


@pytest.mark.parametrize(
	("data", "expected", "mode"),
	[
		({"tag": "li", "mode": "simple", "css": "li"}, {"tag": "li"}, SearchMode.SIMPLE),
		(
			{"tag": "li", "className": "toto", "mode": "sameNode", "css": "x"},
			{"tag": "li", "className": "toto", "mode": "sameNode"},
			SearchMode.SAME_NODE,
		),
		(
			{
				"tag": "li",
				"id": "x",
				"className": "toto",
				"src": "a.png",
				"text": "Contact",
				"role": 1,
				"mode": "css",
				"css": "  ul > li.toto ",
			},
			{"text": "Contact", "role": 1, "mode": "css", "css": "ul > li.toto"},
			SearchMode.CSS,
		),
		({"mode": "css", "css": " "}, {"mode": "css"}, SearchMode.CSS),
	],
	ids=["simpleIsDefault", "sameNodeKeepsFields", "cssReplacesFields", "emptyCssDropped"],
)
def test_normalizeSelectorData(data, expected, mode):
	normalizeSelectorData(data)
	assert data == expected
	assert getSearchMode(data) is mode


def test_normalizeRuleDataNormalizesAllSelectors():
	data = {
		"name": "R",
		"type": ruleTypes.ZONE,
		"criteria": [
			{"selector": {"tag": "li", "mode": "simple"}},
			{
				"selector": {
					"start": {"tag": "h2", "mode": "css", "css": "h2.title"},
					"end": {"tag": "h2", "mode": "sameNode", "css": "h2"},
				},
			},
		],
	}
	normalizeRuleData(data)
	assert data["criteria"][0]["selector"] == {"tag": "li"}
	assert data["criteria"][1]["selector"]["start"] == {"mode": "css", "css": "h2.title"}
	assert data["criteria"][1]["selector"]["end"] == {"tag": "h2", "mode": "sameNode"}


@pytest.mark.parametrize(
	("data", "expected"),
	[
		({}, SearchMode.SIMPLE),
		({"mode": None}, SearchMode.SIMPLE),
		({"mode": ""}, SearchMode.SIMPLE),
		({"mode": "sameNode"}, SearchMode.SAME_NODE),
		({"mode": "css"}, SearchMode.CSS),
	],
	ids=["missing", "null", "empty", "sameNode", "css"],
)
def test_getSearchMode(data, expected):
	assert getSearchMode(data) is expected


@pytest.mark.parametrize("mode", ["SameNode", "CSS", "unknown"])
def test_unknownModeRejected(mode):
	# Reported by the caller (the selector is invalid), not silently replaced
	with pytest.raises(ValueError):
		getSearchMode({"mode": mode})


def test_serializedAsPlainString():
	data = {"mode": SearchMode.SAME_NODE}
	normalizeSelectorData(data)
	assert type(data["mode"]) is str
	assert data == {"mode": "sameNode"}


def test_labels():
	for mode in SearchMode:
		assert mode.displayString
		assert SEARCH_MODE_SHORT_LABELS[mode]
	assert len({mode.displayString for mode in SearchMode}) == len(SearchMode)
