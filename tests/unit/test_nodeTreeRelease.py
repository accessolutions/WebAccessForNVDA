# tests/unit/test_nodeTreeRelease.py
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

"""The node trees must be freed by reference counting alone, without being torn down."""


import gc
import unittest
import weakref

from .test_updateThrottle import _loadNodeHandlerModule


class FakeTextInfo:

	def _normalizeControlField(self, attrs):
		field = dict(attrs)
		field.setdefault("role", "section")
		field.setdefault("states", set())
		return field


XML = (
	'<control controlIdentifier_docHandle="1" controlIdentifier_ID="1">'
	'<text>a</text>'
	'<control controlIdentifier_docHandle="1" controlIdentifier_ID="2"><text>b</text></control>'
	'</control>'
)


class TestNodeTreeRelease(unittest.TestCase):

	@classmethod
	def setUpClass(cls):
		cls.nh, cls._cleanup = _loadNodeHandlerModule()

	@classmethod
	def tearDownClass(cls):
		cls._cleanup()

	def test_treeIsFreedWithoutCycleCollection(self):
		gcEnabled = gc.isenabled()
		gc.disable()
		try:
			mgr = self.nh.NodeManager(None)
			mgr.info = FakeTextInfo()
			root = mgr.parseXML(XML)
			leaf = root.children[1].children[0]
			refs = [weakref.ref(root), weakref.ref(leaf)]
			del root, leaf
			self.assertEqual([ref() for ref in refs], [None, None])
		finally:
			if gcEnabled:
				gc.enable()


if __name__ == "__main__":
	unittest.main()
