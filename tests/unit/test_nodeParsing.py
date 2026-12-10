# tests/unit/test_nodeParsing.py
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

"""Tests for `NodeManager.parseXML`."""


import unittest

from .test_updateThrottle import _loadNodeHandlerModule


class FakeTextInfo:

	def _normalizeControlField(self, attrs):
		field = dict(attrs)
		field.setdefault("role", "section")
		field.setdefault("states", set())
		return field


class TestParseXML(unittest.TestCase):

	@classmethod
	def setUpClass(cls):
		cls.nh, cls._cleanup = _loadNodeHandlerModule()

	@classmethod
	def tearDownClass(cls):
		cls._cleanup()

	def parse(self, xml):
		mgr = self.nh.NodeManager(None)
		mgr.info = FakeTextInfo()
		root = mgr.parseXML(xml)
		return root

	def test_textSplitByEntitiesAndNewlines(self):
		root = self.parse(
			'<control controlIdentifier_docHandle="1" controlIdentifier_ID="1">'
			'<text>Tom &amp; Jerry\nline2</text></control>'
		)
		textNode = root.children[0]
		self.assertEqual(textNode.text, "Tom & Jerry\nline2")
		self.assertEqual(textNode.size, len("Tom & Jerry\nline2"))
		self.assertEqual(root.size, textNode.size)

	def test_surrogatePairsAreRecombined(self):
		# U+1F600 as sent by the VBuf: one `unich` per UTF-16 code unit
		root = self.parse(
			'<control controlIdentifier_docHandle="1" controlIdentifier_ID="1">'
			'<text>a<unich value="55357"/><unich value="56832"/>b</text>'
			'<text>c</text></control>'
		)
		first, second = root.children
		self.assertEqual(first.text, "a\U0001F600b")
		# Offsets remain in UTF-16 code units, as in the VBuf
		self.assertEqual(first.size, 4)
		self.assertEqual(second.offset, 4)
		first.text.encode("utf-8")

	def test_loneSurrogateIsReplaced(self):
		root = self.parse(
			'<control controlIdentifier_docHandle="1" controlIdentifier_ID="1">'
			'<text>a<unich value="55357"/></text></control>'
		)
		self.assertEqual(root.children[0].text, "a�")
		self.assertEqual(root.children[0].size, 2)

	def test_emptyTextFieldHasNoText(self):
		root = self.parse(
			'<control controlIdentifier_docHandle="1" controlIdentifier_ID="1">'
			'<text></text></control>'
		)
		self.assertFalse(hasattr(root.children[0], "text"))


if __name__ == "__main__":
	unittest.main()
