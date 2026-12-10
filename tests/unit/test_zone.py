# tests/unit/test_zone.py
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

"""Tests for `ruleHandler.Zone` restricting text infos to its borders."""


import unittest
from . import ADDON_PACKAGE_DIR  # noqa: F401 (installs the stubs)
from .test_alternatives import _DummyObj, _loadRuleHandlerModule


class TestZoneRestrictTextInfo(unittest.TestCase):

	@classmethod
	def setUpClass(cls):
		cls.rh, cls._cleanup = _loadRuleHandlerModule()

	@classmethod
	def tearDownClass(cls):
		cls._cleanup()

	def setUp(self):
		ruleManager = _DummyObj()
		rule = _DummyObj(ruleManager=ruleManager, layer="user", name="Zone")
		self.result = _DummyObj(rule=rule, index=0, startOffset=10, endOffset=20)
		self._keepAlive = ruleManager
		self.zone = self.rh.Zone(self.result)

	def makeInfo(self, start, end):
		info = self.rh.textInfos.offsets.OffsetsTextInfo()
		info._startOffset = start
		info._endOffset = end
		return info

	def assertRestricted(self, start, end, expected, changed=True):
		info = self.makeInfo(start, end)
		self.assertEqual(self.zone.restrictTextInfo(info), changed)
		self.assertEqual((info._startOffset, info._endOffset), expected)

	def test_collapsedBeforeStartStaysCollapsed(self):
		self.assertRestricted(5, 5, (10, 10))

	def test_collapsedAfterEndStaysCollapsed(self):
		self.assertRestricted(25, 25, (20, 20))

	def test_rangeOverlappingBordersIsClamped(self):
		self.assertRestricted(5, 15, (10, 15))
		self.assertRestricted(15, 25, (15, 20))

	def test_rangeWithinZoneIsUnchanged(self):
		self.assertRestricted(12, 18, (12, 18), changed=False)
		self.assertRestricted(20, 20, (20, 20), changed=False)


if __name__ == "__main__":
	unittest.main()
