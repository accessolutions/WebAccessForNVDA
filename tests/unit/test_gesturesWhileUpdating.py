# tests/unit/test_gesturesWhileUpdating.py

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

"""Tests for `RuleManager.getScript` while an update is pending."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from .support import DummyObj

GESTURE = SimpleNamespace(normalizedIdentifiers=["kb:a"])


@pytest.fixture
def mgr(ruleHandler):
	webModule = DummyObj(name="TestModule", layers=[])
	mgr = ruleHandler.RuleManager(webModule)
	rule = ruleHandler.Rule(
		mgr,
		{
			"name": "R",
			"type": "marker",
			"gestures": {"kb:a": ("normal", "moveto")},
			"criteria": [{"selector": {}}],
		},
	)
	mgr.getActiveRules = lambda: [rule]
	mgr._keepAlive = (webModule, rule)
	return mgr


def test_ruleGestureDeferredUntilReady(mgr, monkeypatch):
	rule = mgr.getActiveRules()[0]
	assert not mgr.isReady
	script = mgr.getScript(GESTURE)
	assert script is not None
	assert script != rule.script_notFound
	resolved = Mock()

	def catchUp(catchUp=False):
		assert catchUp
		mgr.getScript = lambda gesture: resolved
		return True

	monkeypatch.setattr(mgr, "checkReady", catchUp)
	script(GESTURE)
	resolved.assert_called_once_with(GESTURE)


def test_stillNotReady(mgr, monkeypatch):
	script = mgr.getScript(GESTURE)
	checkReady = Mock(return_value=False)
	getScript = Mock()
	monkeypatch.setattr(mgr, "checkReady", checkReady)
	monkeypatch.setattr(mgr, "getScript", getScript)
	script(GESTURE)
	checkReady.assert_called_once_with(catchUp=True)
	getScript.assert_not_called()


def test_unboundGestureNotReady(mgr):
	assert mgr.getScript(SimpleNamespace(normalizedIdentifiers=["kb:z"])) is None
