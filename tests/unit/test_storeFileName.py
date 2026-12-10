# tests/unit/test_storeFileName.py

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

import pytest
from webAccess.store import isValidFileName


@pytest.mark.parametrize(
	"name",
	[
		"Gmail",
		"example.com",
		"My web module",
		"Été",
		"a-b_c (2)",
		# Not reserved names
		"CONSOLE",
		"COM10",
		"LPT0",
		"auxiliary",
	],
)
def test_valid(name):
	assert isValidFileName(name)


@pytest.mark.parametrize(
	"name",
	[
		pytest.param("", id="empty"),
		# Path components
		*("a/b", "a\\b", "..\\x", "../x", "..", ".", "c:x", "a:b"),
		# Forbidden characters
		*("a*b", "a?b", 'a"b', "a<b", "a>b", "a|b"),
		pytest.param("a\nb", id="newline"),
		pytest.param("a\tb", id="tab"),
		pytest.param("a\x00b", id="nul"),
		# Trailing dot or space
		*("abc.", "abc ", "abc. "),
		# Reserved names
		*("CON", "con", "Nul", "COM1", "lpt9", "aux.txt", "PRN .x"),
	],
)
def test_invalid(name):
	assert not isValidFileName(name)
