# tests/unit/test_invalidRuleLoading.py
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

"""Tests for loading a layer containing invalid rules."""


import unittest

from .test_alternatives import _DummyObj, _loadRuleHandlerModule


class TestInvalidRuleLoading(unittest.TestCase):

	@classmethod
	def setUpClass(cls):
		cls.rh, cls._cleanup = _loadRuleHandlerModule()

	@classmethod
	def tearDownClass(cls):
		cls._cleanup()

	def setUp(self):
		self.webModule = _DummyObj(name="TestModule", layers=[])
		self.mgr = mgr = self.rh.RuleManager(self.webModule)
		self.webModule.createRule = lambda data: self.rh.Rule(mgr, data)
		self.bad = {
			"name": "Bad",
			"type": "marker",
			"unexpected": True,
			"criteria": [{"selector": {}}],
		}
		self.data = {
			"First": {"name": "First", "type": "marker", "criteria": [{"selector": {}}]},
			"Bad": self.bad,
			"Last": {"name": "Last", "type": "marker", "criteria": [{"selector": {}}]},
		}

	def test_otherRulesLoaded(self):
		with self.assertLogs(level="ERROR"):
			self.mgr.load("user", None, self.data)
		self.assertEqual(set(self.mgr._layers["user"]), {"First", "Last"})

	def test_invalidRulePreservedWhenDumped(self):
		with self.assertLogs(level="ERROR"):
			self.mgr.load("user", None, self.data)
		dump = self.mgr.dump("user")
		self.assertEqual(set(dump), {"First", "Bad", "Last"})
		self.assertEqual(dump["Bad"], self.bad)

	def test_invalidRuleReplacedByValidOne(self):
		with self.assertLogs(level="ERROR"):
			self.mgr.load("user", None, self.data)
		self.mgr.loadRule("user", "Bad", {"name": "Bad", "type": "marker", "criteria": [{"selector": {}}]})
		self.assertNotIn("unexpected", self.mgr.dump("user")["Bad"])
		self.mgr.unload("user")
		self.assertNotIn("user", self.mgr._invalidRules)


if __name__ == "__main__":
	unittest.main()
