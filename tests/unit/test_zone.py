# tests/unit/test_zone.py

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

"""Tests for `ruleHandler.Zone` restricting text infos to its borders."""

import pytest

from .support import DummyObj


@pytest.mark.parametrize(
	("start", "end", "expected", "changed"),
	[
		(5, 5, (10, 10), True),
		(25, 25, (20, 20), True),
		(5, 15, (10, 15), True),
		(15, 25, (15, 20), True),
		(12, 18, (12, 18), False),
		(20, 20, (20, 20), False),
	],
	ids=[
		"collapsedBeforeStartStaysCollapsed",
		"collapsedAfterEndStaysCollapsed",
		"rangeOverlappingStartIsClamped",
		"rangeOverlappingEndIsClamped",
		"rangeWithinZoneIsUnchanged",
		"collapsedAtEndIsUnchanged",
	],
)
def test_restrictTextInfo(ruleHandler, start, end, expected, changed):
	ruleManager = DummyObj()
	rule = DummyObj(ruleManager=ruleManager, layer="user", name="Zone")
	result = DummyObj(rule=rule, index=0, startOffset=10, endOffset=20)
	zone = ruleHandler.Zone(result)
	info = ruleHandler.textInfos.offsets.OffsetsTextInfo()
	info._startOffset = start
	info._endOffset = end
	assert zone.restrictTextInfo(info) is changed
	assert (info._startOffset, info._endOffset) == expected
