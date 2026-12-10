# tests/unit/test_controlMutationUpdate.py
# -*- coding: utf-8 -*-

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


import unittest
from unittest.mock import patch

from .test_alternatives import _DummyObj, _loadRuleHandlerModule


class TestControlMutationUpdate(unittest.TestCase):

	@classmethod
	def setUpClass(cls):
		cls.rh, cls._cleanup = _loadRuleHandlerModule()

	@classmethod
	def tearDownClass(cls):
		cls._cleanup()

	def _update(self, mutation):
		webModule = _DummyObj(name="TestModule", layers=[])
		mgr = self.rh.RuleManager(webModule)
		rule = self.rh.Rule(mgr, {
			"name": "R",
			"type": "marker",
			"properties": {"mutation": mutation},
			"criteria": [{"selector": {}}],
		})
		node = _DummyObj(offset=10, size=5, controlIdentifier=(1, 1))
		result = rule.createResult(rule.criteria[0], node, None, 0)
		mgr.getActiveRules = lambda: [rule]
		nodeManager = _DummyObj(isReady=True, identifier=1, treeInterceptor=None)
		errors = []
		with (
			patch.object(rule, "getResults", return_value=[result]),
			patch.object(mgr.subModules, "update", lambda: None),
			patch.object(self.rh.threading, "Timer"),
			patch.object(mgr, "reportRuleError", lambda rule, msg, **kw: errors.append(msg)),
			patch.object(self.rh, "webAppScheduler", _DummyObj(scheduler=_DummyObj(send=lambda **kw: None))),
		):
			updated = mgr.update(nodeManager)
		return mgr, updated, errors

	def test_unknownMutationSkipped(self):
		mgr, updated, errors = self._update("bogus")
		self.assertTrue(updated)
		self.assertTrue(mgr._ready)
		self.assertFalse(mgr.hasMutatedControls)
		self.assertEqual(len(errors), 1)

	def test_knownMutationApplied(self):
		mgr, updated, errors = self._update("button")
		self.assertTrue(updated)
		self.assertTrue(mgr.hasMutatedControls)
		self.assertEqual(errors, [])


if __name__ == "__main__":
	unittest.main()
