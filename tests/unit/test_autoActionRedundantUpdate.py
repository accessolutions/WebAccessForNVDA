# tests/unit/test_autoActionRedundantUpdate.py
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

"""Tests for `RuleManager.update`."""


import unittest
from unittest.mock import Mock

from .test_alternatives import _DummyObj, _loadRuleHandlerModule


class TestRedundantUpdate(unittest.TestCase):

	@classmethod
	def setUpClass(cls):
		cls.rh, cls._cleanup = _loadRuleHandlerModule()

	@classmethod
	def tearDownClass(cls):
		cls._cleanup()

	def test_keepsPendingAutoActionCheck(self):
		webModule = _DummyObj(name="TestModule", layers=[])
		mgr = self.rh.RuleManager(webModule)
		nodeManager = _DummyObj(isReady=True, identifier=1)
		mgr.nodeManagerIdentifier = 1
		timer = Mock()
		mgr.timerCheckAutoAction = timer
		self.assertFalse(mgr.update(nodeManager))
		timer.cancel.assert_not_called()
		self.assertIs(mgr.timerCheckAutoAction, timer)
		self.assertTrue(mgr._ready)


if __name__ == "__main__":
	unittest.main()
