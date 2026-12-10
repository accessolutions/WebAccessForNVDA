# tests/unit/test_gestureBindings.py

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

"""Tests for `ruleHandler.gestureBindings`."""

import pytest
from webAccess.ruleHandler.gestureBindings import (
	UNAVAILABLE_ACTION,
	getActionLabel,
	getEffectiveGestures,
	joinGestures,
	splitGestures,
)

from .support import normalizeGestureIdentifier

RULE = {
	"kb:control+a": ("normal", "moveto"),
	"kb:control+b": ("normal", "speak"),
}


@pytest.mark.parametrize(
	("rule", "crit", "disabled", "normalize", "expected"),
	[
		(RULE, {}, (), None, RULE),
		(
			RULE,
			{"kb:control+c": ("normal", "sayall")},
			(),
			None,
			{**RULE, "kb:control+c": ("normal", "sayall")},
		),
		(
			RULE,
			{"kb:control+a": ("normal", "speak")},
			(),
			None,
			{"kb:control+a": ("normal", "speak"), "kb:control+b": ("normal", "speak")},
		),
		(RULE, {}, {"kb:control+a"}, None, {"kb:control+b": ("normal", "speak")}),
		(RULE, {}, {"kb:control+z"}, None, RULE),
		(
			{"kb:Control+A": ("normal", "moveto")},
			{"kb:a+control": ("normal", "speak")},
			(),
			normalizeGestureIdentifier,
			{"kb:a+control": ("normal", "speak")},
		),
		(RULE, {}, {"kb:A+Control"}, normalizeGestureIdentifier, {"kb:b+control": ("normal", "speak")}),
	],
	ids=[
		"inheritsRuleBindings",
		"addsBinding",
		"replacesBinding",
		"disablesBinding",
		"disablingUnknownGestureIsHarmless",
		"normalizesBeforeMerging",
		"normalizesDisabled",
	],
)
def test_getEffectiveGestures(rule, crit, disabled, normalize, expected):
	kwargs = {"normalize": normalize} if normalize else {}
	assert getEffectiveGestures(rule, crit, disabled, **kwargs) == expected


class TestSerialization:
	def test_split(self):
		bindings, disabled = splitGestures(
			{
				"kb:control+a": ["normal", "moveto"],
				"kb:control+b": None,
			},
		)
		assert bindings == {"kb:control+a": ["normal", "moveto"]}
		assert disabled == {"kb:control+b"}

	def test_roundTrip(self):
		data = {
			"kb:control+a": ["normal", "moveto"],
			"kb:control+b": None,
			"kb:control+c": ["local", "speak"],
		}
		assert joinGestures(*splitGestures(data)) == data

	def test_joinSorted(self):
		assert list(joinGestures({"kb:b": ("normal", "x")}, {"kb:a"})) == ["kb:a", "kb:b"]


@pytest.mark.parametrize(
	("action", "expected"),
	[
		("moveto", "Move to"),
		(UNAVAILABLE_ACTION, "Announce as unavailable"),
		("custom", "*custom"),
	],
	ids=["known", "unavailable", "unknown"],
)
def test_actionLabel(action, expected):
	assert getActionLabel({"moveto": "Move to"}, action) == expected
