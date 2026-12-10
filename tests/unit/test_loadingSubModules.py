# tests/unit/test_loadingSubModules.py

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
from unittest.mock import Mock

import pytest

from .support import DummyObj


@pytest.fixture
def children(ruleHandler, monkeypatch):
	"""The child web modules loaded through the patched `webModuleHandler.getWebModule`."""
	children = []

	def getWebModule(name):
		child = Mock()
		child.ruleManager.getAllResults.return_value = []
		child.ruleManager._mutatedControlsById = {}
		child.ruleManager._mutatedControlsByOffset = []
		children.append(child)
		return child

	handler = sys.modules["webAccess.webModuleHandler"]
	monkeypatch.setattr(handler, "getCatalog", lambda: [("ref1", {"name": "Child"})], raising=False)
	monkeypatch.setattr(handler, "getWebModule", getWebModule, raising=False)
	monkeypatch.setattr(ruleHandler.wx, "CallAfter", lambda func: func(), raising=False)
	return children


@pytest.fixture
def errors():
	return []


@pytest.fixture
def subModules(ruleHandler, children, errors):
	webModule = DummyObj(name="Parent", layers=[])
	mgr = ruleHandler.RuleManager(webModule)
	mgr.reportRuleError = lambda rule, msg, **kw: errors.append(msg)
	subModules = mgr.subModules
	subModules._keepAlive = (webModule, mgr)
	return subModules


def _makeResult(subModule, index=0):
	return SimpleNamespace(
		properties=SimpleNamespace(subModule=subModule),
		rule=SimpleNamespace(name="R"),
		index=index,
		startOffset=index * 10,
		endOffset=index * 10 + 10,
		zone=Mock(),
	)


def test_canLoad(subModules, errors):
	assert subModules.canLoad(_makeResult("Child"))
	assert errors == []
	assert not subModules.canLoad(_makeResult("Parent"))
	assert not subModules.canLoad(_makeResult("Missing"))
	assert len(errors) == 2


def test_unusedSubModuleTerminated(subModules, children):
	subModules._results[:] = [_makeResult("Child")]
	subModules.update()
	subModules._results[:] = [_makeResult("Child")]
	subModules.update()
	assert len(children) == 1
	child = children[0]
	child.terminate.assert_not_called()
	subModules._results.clear()
	subModules.update()
	child.terminate.assert_called_once_with()
	assert subModules.isEmpty
