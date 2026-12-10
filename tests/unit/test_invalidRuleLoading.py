# tests/unit/test_invalidRuleLoading.py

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

"""Tests for loading a layer containing invalid rules."""

import logging

import pytest

from .support import DummyObj

BAD = {
	"name": "Bad",
	"type": "marker",
	"unexpected": True,
	"criteria": [{"selector": {}}],
}


@pytest.fixture
def mgr(ruleHandler, caplog):
	"""A RuleManager with a layer loaded from data containing an invalid rule."""
	webModule = DummyObj(name="TestModule", layers=[])
	mgr = ruleHandler.RuleManager(webModule)
	webModule.createRule = lambda data: ruleHandler.Rule(mgr, data)
	mgr._keepAlive = webModule
	data = {
		"First": {"name": "First", "type": "marker", "criteria": [{"selector": {}}]},
		"Bad": dict(BAD),
		"Last": {"name": "Last", "type": "marker", "criteria": [{"selector": {}}]},
	}
	with caplog.at_level(logging.ERROR):
		mgr.load("user", None, data)
	assert any(record.levelno == logging.ERROR for record in caplog.records)
	return mgr


def test_otherRulesLoaded(mgr):
	assert set(mgr._layers["user"]) == {"First", "Last"}


def test_invalidRulePreservedWhenDumped(mgr):
	dump = mgr.dump("user")
	assert set(dump) == {"First", "Bad", "Last"}
	assert dump["Bad"] == BAD


def test_invalidRuleReplacedByValidOne(mgr):
	mgr.loadRule("user", "Bad", {"name": "Bad", "type": "marker", "criteria": [{"selector": {}}]})
	assert "unexpected" not in mgr.dump("user")["Bad"]
	mgr.unload("user")
	assert "user" not in mgr._invalidRules
