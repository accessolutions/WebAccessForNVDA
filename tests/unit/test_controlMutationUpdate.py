# tests/unit/test_controlMutationUpdate.py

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

"""Tests for the control mutations applied by `RuleManager.update`."""

import pytest

from .support import DummyObj


@pytest.mark.parametrize(
	("ruleType", "mutation", "mutated", "errorCount"),
	[
		("marker", "bogus", False, 1),
		("marker", "button", True, 0),
		("zone", "button", False, 1),
		("zone", "section", True, 0),
	],
	ids=[
		"unknownMutationSkipped",
		"knownMutationApplied",
		"mutationUnsupportedByRuleTypeSkipped",
		"mutationSupportedByRuleTypeApplied",
	],
)
def test_controlMutationUpdate(ruleHandler, monkeypatch, ruleType, mutation, mutated, errorCount):
	webModule = DummyObj(name="TestModule", layers=[])
	mgr = ruleHandler.RuleManager(webModule)
	rule = ruleHandler.Rule(
		mgr,
		{
			"name": "R",
			"type": ruleType,
			"properties": {"mutation": mutation},
			"criteria": [{"selector": {}}],
		},
	)
	node = DummyObj(offset=10, size=5, controlIdentifier=(1, 1))
	result = rule.createResult(rule.criteria[0], node, None, 0)
	mgr.getActiveRules = lambda: [rule]
	nodeManager = DummyObj(isReady=True, identifier=1, treeInterceptor=None)
	errors = []
	monkeypatch.setattr(rule, "getResults", lambda: [result])
	monkeypatch.setattr(mgr.subModules, "update", lambda: None)
	monkeypatch.setattr(mgr, "reportRuleError", lambda rule, msg, **kw: errors.append(msg))
	monkeypatch.setattr(
		ruleHandler,
		"webAppScheduler",
		DummyObj(scheduler=DummyObj(send=lambda **kw: None)),
	)
	assert mgr.update(nodeManager)
	assert mgr._ready
	assert mgr.hasMutatedControls is mutated
	assert len(errors) == errorCount
