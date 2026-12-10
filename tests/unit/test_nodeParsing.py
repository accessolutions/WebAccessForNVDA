# tests/unit/test_nodeParsing.py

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

import pytest

from .support import FakeTextInfo


@pytest.fixture
def parse(nodeHandler):
	def parse(xml):
		mgr = nodeHandler.NodeManager(None)
		mgr.info = FakeTextInfo()
		return mgr.parseXML(xml)

	return parse


def test_textSplitByEntitiesAndNewlines(parse):
	root = parse(
		'<control controlIdentifier_docHandle="1" controlIdentifier_ID="1">'
		"<text>Tom &amp; Jerry\nline2</text></control>",
	)
	textNode = root.children[0]
	assert textNode.text == "Tom & Jerry\nline2"
	assert textNode.size == len("Tom & Jerry\nline2")
	assert root.size == textNode.size


def test_surrogatePairsAreRecombined(parse):
	# U+1F600 as sent by the VBuf: one `unich` per UTF-16 code unit
	root = parse(
		'<control controlIdentifier_docHandle="1" controlIdentifier_ID="1">'
		'<text>a<unich value="55357"/><unich value="56832"/>b</text>'
		"<text>c</text></control>",
	)
	first, second = root.children
	assert first.text == "a\U0001f600b"
	# Offsets remain in UTF-16 code units, as in the VBuf
	assert first.size == 4
	assert second.offset == 4
	first.text.encode("utf-8")


def test_loneSurrogateIsReplaced(parse):
	root = parse(
		'<control controlIdentifier_docHandle="1" controlIdentifier_ID="1">'
		'<text>a<unich value="55357"/></text></control>',
	)
	assert root.children[0].text == "a\ufffd"
	assert root.children[0].size == 2


def test_emptyTextFieldHasNoText(parse):
	root = parse(
		'<control controlIdentifier_docHandle="1" controlIdentifier_ID="1"><text></text></control>',
	)
	assert not hasattr(root.children[0], "text")
