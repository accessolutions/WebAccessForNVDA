# tests/unit/test_autoActionCheck.py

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

"""Tests for the scheduling of `RuleManager.checkAutoAction`."""

import threading
from unittest.mock import Mock

from .support import makeReadyRuleManager


def test_cancelledCallDoesNothing(ruleHandler):
	func = Mock()
	call = ruleHandler._CancellableCall(func)
	call()
	func.assert_called_once_with()
	call.cancel()
	call()
	func.assert_called_once_with()


def test_checkSkippedDuringUpdate(ruleHandler):
	mgr = makeReadyRuleManager(ruleHandler)
	mgr.getResults = Mock(return_value=[])
	locked = threading.Event()
	release = threading.Event()

	def hold():
		with mgr.lock:
			locked.set()
			release.wait()

	thread = threading.Thread(target=hold)
	thread.start()
	try:
		locked.wait()
		mgr.checkAutoAction()
	finally:
		release.set()
		thread.join()
	mgr.getResults.assert_not_called()
	# Once the lock is released, the check runs
	mgr.checkAutoAction()
	mgr.getResults.assert_called_once_with()
