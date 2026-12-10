# tests/unit/test_gesturesWhileUpdating.py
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

"""Tests for `RuleManager.getScript` while an update is pending."""


from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from .test_alternatives import _DummyObj, _loadRuleHandlerModule


class TestRuleGestureNotReady(unittest.TestCase):

	@classmethod
	def setUpClass(cls):
		cls.rh, cls._cleanup = _loadRuleHandlerModule()

	@classmethod
	def tearDownClass(cls):
		cls._cleanup()

	def setUp(self):
		self.webModule = _DummyObj(name="TestModule", layers=[])
		self.mgr = mgr = self.rh.RuleManager(self.webModule)
		self.rule = rule = self.rh.Rule(mgr, {
			"name": "R",
			"type": "marker",
			"gestures": {"kb:a": ("normal", "moveto")},
			"criteria": [{"selector": {}}],
		})
		mgr.getActiveRules = lambda: [rule]
		self.gesture = SimpleNamespace(normalizedIdentifiers=["kb:a"])
		self.unbound = SimpleNamespace(normalizedIdentifiers=["kb:z"])

	def test_ruleGestureDeferredUntilReady(self):
		mgr = self.mgr
		self.assertFalse(mgr.isReady)
		script = mgr.getScript(self.gesture)
		self.assertIsNotNone(script)
		self.assertNotEqual(script, self.rule.script_notFound)
		resolved = Mock()

		def catchUp(catchUp=False):
			self.assertTrue(catchUp)
			mgr.getScript = lambda gesture: resolved
			return True

		with patch.object(mgr, "checkReady", side_effect=catchUp, create=True):
			script(self.gesture)
		resolved.assert_called_once_with(self.gesture)

	def test_stillNotReady(self):
		script = self.mgr.getScript(self.gesture)
		with patch.object(self.mgr, "checkReady", return_value=False, create=True):
			script(self.gesture)

	def test_unboundGestureNotReady(self):
		self.assertIsNone(self.mgr.getScript(self.unbound))


if __name__ == "__main__":
	unittest.main()
