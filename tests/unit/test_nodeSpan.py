# tests/unit/test_nodeSpan.py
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

"""Tests for `NodeField.getNodeSpan`."""


import unittest

from .test_updateThrottle import _loadNodeHandlerModule


class FakeNode:

	def __init__(self, name, size=0, children=()):
		self.name = name
		self.children = list(children)
		self.parent = None
		for child in self.children:
			child.parent = self
		self.size = size or sum(child.size for child in self.children)

	def layout(self, offset=0):
		self.offset = offset
		for child in self.children:
			child.layout(offset)
			offset += child.size
		return self

	def __repr__(self):
		return self.name


class TestGetNodeSpan(unittest.TestCase):

	@classmethod
	def setUpClass(cls):
		nh, cleanup = _loadNodeHandlerModule()
		cls.getNodeSpan = staticmethod(nh.NodeField.getNodeSpan)
		cleanup()

	def setUp(self):
		# root[A[a1, a2], B, C[c1, c2]], each leaf being 2 characters long
		self.n = {name: FakeNode(name, size=2) for name in ("a1", "a2", "B", "c1", "c2")}
		n = self.n
		n["A"] = FakeNode("A", children=(n["a1"], n["a2"]))
		n["C"] = FakeNode("C", children=(n["c1"], n["c2"]))
		n["root"] = FakeNode("root", children=(n["A"], n["B"], n["C"])).layout()

	def span(self, first, last):
		return [node.name for node in self.getNodeSpan(self.n[first], self.n[last])]

	def test_acrossSiblingsOfDifferentParents(self):
		self.assertEqual(self.span("a2", "c1"), ["a2", "B", "c1"])

	def test_wholeChildrenAreNotSplit(self):
		self.assertEqual(self.span("a1", "c2"), ["root"])
		self.assertEqual(self.span("a1", "B"), ["A", "B"])
		self.assertEqual(self.span("a2", "c2"), ["a2", "B", "C"])

	def test_sameNode(self):
		self.assertEqual(self.span("B", "B"), ["B"])

	def test_exactlyCoveredParent(self):
		self.assertEqual(self.span("c1", "c2"), ["C"])

	def test_nodeStartingAtEndIsExcluded(self):
		self.assertEqual(self.span("a1", "a2"), ["A"])
		self.assertEqual(self.span("a2", "B"), ["a2", "B"])

	def test_root(self):
		self.assertEqual(self.span("root", "root"), ["root"])
		self.assertEqual(self.span("root", "a1"), ["a1"])


if __name__ == "__main__":
	unittest.main()
