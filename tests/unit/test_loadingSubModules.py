# tests/unit/test_loadingSubModules.py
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

"""Tests for `SubModules`."""


import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from .test_alternatives import _DummyObj, _loadRuleHandlerModule


class TestSubModules(unittest.TestCase):

	@classmethod
	def setUpClass(cls):
		cls.rh, cls._cleanup = _loadRuleHandlerModule()

	@classmethod
	def tearDownClass(cls):
		cls._cleanup()

	def setUp(self):
		self.webModule = _DummyObj(name="Parent", layers=[])
		self.mgr = self.rh.RuleManager(self.webModule)
		self.errors = []
		self.mgr.reportRuleError = lambda rule, msg, **kw: self.errors.append(msg)
		self.children = []
		handler = sys.modules["webAccess.webModuleHandler"]
		patches = (
			patch.object(handler, "getCatalog", create=True, return_value=[
				("ref1", {"name": "Child"}),
			]),
			patch.object(handler, "getWebModule", create=True, side_effect=self._getWebModule),
			patch.object(self.rh.wx, "CallAfter", create=True, side_effect=lambda func: func()),
		)
		for p in patches:
			p.start()
			self.addCleanup(p.stop)

	def _getWebModule(self, name):
		child = Mock()
		child.ruleManager.getAllResults.return_value = []
		child.ruleManager._mutatedControlsById = {}
		child.ruleManager._mutatedControlsByOffset = []
		self.children.append(child)
		return child

	def _makeResult(self, subModule, index=0):
		return SimpleNamespace(
			properties=SimpleNamespace(subModule=subModule),
			rule=SimpleNamespace(name="R"),
			index=index,
			startOffset=index * 10,
			endOffset=index * 10 + 10,
			zone=Mock(),
		)

	def test_canLoad(self):
		subModules = self.mgr.subModules
		self.assertTrue(subModules.canLoad(self._makeResult("Child")))
		self.assertEqual(self.errors, [])
		self.assertFalse(subModules.canLoad(self._makeResult("Parent")))
		self.assertFalse(subModules.canLoad(self._makeResult("Missing")))
		self.assertEqual(len(self.errors), 2)

	def test_unusedSubModuleTerminated(self):
		subModules = self.mgr.subModules
		subModules._results[:] = [self._makeResult("Child")]
		subModules.update()
		subModules._results[:] = [self._makeResult("Child")]
		subModules.update()
		self.assertEqual(len(self.children), 1)
		child = self.children[0]
		child.terminate.assert_not_called()
		subModules._results.clear()
		subModules.update()
		child.terminate.assert_called_once_with()
		self.assertTrue(subModules.isEmpty)


if __name__ == "__main__":
	unittest.main()
