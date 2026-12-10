# tests/unit/test_nodeSpan.py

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

import pytest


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


@pytest.fixture(scope="module")
def tree():
	"""root[A[a1, a2], B, C[c1, c2]], each leaf being 2 characters long."""
	nodes = {name: FakeNode(name, size=2) for name in ("a1", "a2", "B", "c1", "c2")}
	nodes["A"] = FakeNode("A", children=(nodes["a1"], nodes["a2"]))
	nodes["C"] = FakeNode("C", children=(nodes["c1"], nodes["c2"]))
	nodes["root"] = FakeNode("root", children=(nodes["A"], nodes["B"], nodes["C"])).layout()
	return nodes


@pytest.mark.parametrize(
	("first", "last", "expected"),
	[
		pytest.param("a2", "c1", ["a2", "B", "c1"], id="acrossSiblingsOfDifferentParents"),
		pytest.param("a1", "c2", ["root"], id="wholeChildrenNotSplit-all"),
		pytest.param("a1", "B", ["A", "B"], id="wholeChildrenNotSplit-firstParent"),
		pytest.param("a2", "c2", ["a2", "B", "C"], id="wholeChildrenNotSplit-lastParent"),
		pytest.param("B", "B", ["B"], id="sameNode"),
		pytest.param("c1", "c2", ["C"], id="exactlyCoveredParent"),
		pytest.param("a1", "a2", ["A"], id="nodeStartingAtEndExcluded-parent"),
		pytest.param("a2", "B", ["a2", "B"], id="nodeStartingAtEndExcluded-siblings"),
		pytest.param("root", "root", ["root"], id="rootAlone"),
		pytest.param("root", "a1", ["a1"], id="rootToFirstLeaf"),
	],
)
def test_getNodeSpan(nodeHandler, tree, first, last, expected):
	assert [node.name for node in nodeHandler.NodeField.getNodeSpan(tree[first], tree[last])] == expected
