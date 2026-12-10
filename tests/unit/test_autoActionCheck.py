# tests/unit/test_autoActionCheck.py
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

"""Tests for the scheduling of `RuleManager.checkAutoAction`."""


import threading
import unittest
from unittest.mock import Mock

from .test_alternatives import _DummyObj, _loadRuleHandlerModule


class TestAutoActionCheck(unittest.TestCase):

	@classmethod
	def setUpClass(cls):
		cls.rh, cls._cleanup = _loadRuleHandlerModule()

	@classmethod
	def tearDownClass(cls):
		cls._cleanup()

	def test_cancelledCallDoesNothing(self):
		func = Mock()
		call = self.rh._CancellableCall(func)
		call()
		func.assert_called_once_with()
		call.cancel()
		call()
		func.assert_called_once_with()

	def _makeReadyManager(self):
		self.webModule = _DummyObj(name="TestModule", layers=[])
		mgr = self.rh.RuleManager(self.webModule)
		mgr.isReady = True
		mgr.getResults = Mock(return_value=[])
		return mgr

	def test_checkRunsWhenIdle(self):
		mgr = self._makeReadyManager()
		mgr.checkAutoAction()
		mgr.getResults.assert_called_once_with()

	def test_checkSkippedDuringUpdate(self):
		mgr = self._makeReadyManager()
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
		# The lock has been released
		mgr.checkAutoAction()
		mgr.getResults.assert_called_once_with()


if __name__ == "__main__":
	unittest.main()
