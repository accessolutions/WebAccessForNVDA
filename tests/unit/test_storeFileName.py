# tests/unit/test_storeFileName.py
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

"""Tests for the validation of WebModule names used as file names."""


import sys
import types
import unittest

from . import ADDON_PACKAGE_DIR  # noqa: F401 (installs the stubs)

sys.modules.setdefault("api", types.ModuleType("api"))

from webAccess.store import isValidFileName  # noqa: E402


class TestIsValidFileName(unittest.TestCase):

	def test_valid(self):
		for name in ("Gmail", "example.com", "My web module", "Été", "a-b_c (2)"):
			with self.subTest(name=name):
				self.assertTrue(isValidFileName(name))

	def test_empty(self):
		self.assertFalse(isValidFileName(""))

	def test_pathComponents(self):
		for name in ("a/b", "a\\b", "..\\x", "../x", "..", ".", "c:x", "a:b"):
			with self.subTest(name=name):
				self.assertFalse(isValidFileName(name))

	def test_forbiddenCharacters(self):
		for name in ("a*b", "a?b", 'a"b', "a<b", "a>b", "a|b", "a\nb", "a\tb", "a\x00b"):
			with self.subTest(name=name):
				self.assertFalse(isValidFileName(name))

	def test_trailingDotOrSpace(self):
		for name in ("abc.", "abc ", "abc. "):
			with self.subTest(name=name):
				self.assertFalse(isValidFileName(name))

	def test_reservedNames(self):
		for name in ("CON", "con", "Nul", "COM1", "lpt9", "aux.txt", "PRN .x"):
			with self.subTest(name=name):
				self.assertFalse(isValidFileName(name))
		for name in ("CONSOLE", "COM10", "LPT0", "auxiliary"):
			with self.subTest(name=name):
				self.assertTrue(isValidFileName(name))


if __name__ == "__main__":
	unittest.main()
