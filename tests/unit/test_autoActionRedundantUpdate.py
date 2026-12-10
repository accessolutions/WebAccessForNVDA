# tests/unit/test_autoActionRedundantUpdate.py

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

from unittest.mock import Mock

from .support import DummyObj


def test_keepsPendingAutoActionCheck(ruleHandler):
	webModule = DummyObj(name="TestModule", layers=[])
	mgr = ruleHandler.RuleManager(webModule)
	nodeManager = DummyObj(isReady=True, identifier=1)
	mgr.nodeManagerIdentifier = 1
	timer = Mock()
	mgr.timerCheckAutoAction = timer
	assert not mgr.update(nodeManager)
	timer.cancel.assert_not_called()
	assert mgr.timerCheckAutoAction is timer
	assert mgr._ready
