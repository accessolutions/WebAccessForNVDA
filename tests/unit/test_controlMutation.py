# tests/unit/test_controlMutation.py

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

"""Tests for the control mutation tables and `MutatedControl`."""

from types import SimpleNamespace

import pytest

# Control field attributes a mutation may override, as read by NVDA and the add-on overlay
SUPPORTED_ATTRS = {"role", "level", "landmark", "table-layout"}
# Landmark values known to NVDA (`aria.landmarkRoles`)
NVDA_LANDMARKS = {"banner", "complementary", "contentinfo", "form", "main", "navigation", "region", "search"}


@pytest.fixture(scope="module")
def controlMutation(ruleHandler):
	# Imported along with the package, but possibly by an earlier test module
	from webAccess.ruleHandler import controlMutation

	return controlMutation


def makeResult(mutation, label="Label", node=None):
	return SimpleNamespace(
		node=node or SimpleNamespace(controlIdentifier=(1, 42), offset=10, size=5),
		rule=SimpleNamespace(name="R"),
		properties=SimpleNamespace(mutation=mutation),
		label=label,
	)


class TestTables:
	def test_mutationsByRuleTypeMatchTheMutationProperty(self, controlMutation):
		from webAccess.ruleHandler.properties import PropertySpec

		assert set(controlMutation.MUTATIONS_BY_RULE_TYPE) == set(PropertySpec.mutation.ruleTypes)

	@pytest.mark.parametrize("ruleType", ["marker", "zone"])
	def test_mutationsByRuleTypeAreKnownAndUnique(self, controlMutation, ruleType):
		ids = controlMutation.MUTATIONS_BY_RULE_TYPE[ruleType]
		assert len(set(ids)) == len(ids)
		assert set(ids) <= set(controlMutation.MUTATIONS)

	def test_everyMutationOfferedAndLabelled(self, controlMutation):
		offered = set().union(*controlMutation.MUTATIONS_BY_RULE_TYPE.values())
		assert offered == set(controlMutation.MUTATIONS)
		assert set(controlMutation.mutationLabels) == set(controlMutation.MUTATIONS)
		assert all(controlMutation.mutationLabels.values())

	def test_attributesAreValidControlFieldAttributes(self, controlMutation):
		Role = controlMutation.controlTypes.Role
		roles = {Role.BUTTON, Role.HEADING, Role.LINK, Role.SECTION}
		for mutationId, mutation in controlMutation.MUTATIONS.items():
			attrs = mutation.attrs
			assert set(attrs) <= SUPPORTED_ATTRS, mutationId
			assert isinstance(mutation.mutateName, bool), mutationId
			if "role" in attrs:
				assert attrs["role"] in roles, mutationId
			if "landmark" in attrs:
				assert attrs["landmark"] in NVDA_LANDMARKS, mutationId
			if "table-layout" in attrs:
				assert isinstance(attrs["table-layout"], bool), mutationId

	@pytest.mark.parametrize("level", range(1, 7))
	def test_headingLevels(self, controlMutation, level):
		attrs = controlMutation.MUTATIONS[f"heading.{level}"].attrs
		# Text, as in the control field attributes of the virtual buffer
		assert attrs == {"role": controlMutation.controlTypes.Role.HEADING, "level": str(level)}


class TestMutatedControl:
	def test_position(self, controlMutation):
		mutated = controlMutation.MutatedControl(makeResult("button"))
		assert mutated.controlId == (1, 42)
		assert (mutated.start, mutated.end) == (10, 15)

	@pytest.mark.parametrize(
		("mutationId", "expected"),
		[
			pytest.param("button", {"role": "BUTTON"}, id="button"),
			pytest.param("heading.2", {"role": "HEADING", "level": "2"}, id="heading"),
			pytest.param("labelled", {"name": "Label"}, id="labelled"),
			pytest.param("landmark.region", {"landmark": "region", "name": "Label"}, id="regionNamed"),
			pytest.param("landmark.nav.unnamed", {"landmark": "navigation"}, id="navUnnamed"),
			pytest.param("table.layout", {"table-layout": True}, id="layoutTable"),
		],
	)
	def test_attributes(self, controlMutation, mutationId, expected):
		Role = controlMutation.controlTypes.Role
		expected = {key: getattr(Role, value) if key == "role" else value for key, value in expected.items()}
		assert controlMutation.MutatedControl(makeResult(mutationId)).attrs == expected

	def test_cancelledCustomName(self, controlMutation):
		mutated = controlMutation.MutatedControl(makeResult("labelled", label=None))
		assert mutated.attrs == {"name": None}

	def test_applyMergesWithEarlierMutations(self, controlMutation):
		mutated = controlMutation.MutatedControl(makeResult("section"))
		mutated.apply(makeResult("landmark.nav.named", label="Menu"))
		assert mutated.attrs == {
			"role": controlMutation.controlTypes.Role.SECTION,
			"landmark": "navigation",
			"name": "Menu",
		}

	def test_roleChangeDropsLevelOfFormerHeading(self, controlMutation):
		mutated = controlMutation.MutatedControl(makeResult("heading.2"))
		mutated.apply(makeResult("button"))
		assert mutated.attrs == {"role": controlMutation.controlTypes.Role.BUTTON}

	def test_headingLevelOverridesFormerHeading(self, controlMutation):
		mutated = controlMutation.MutatedControl(makeResult("heading.2"))
		mutated.apply(makeResult("heading.4"))
		assert mutated.attrs == {"role": controlMutation.controlTypes.Role.HEADING, "level": "4"}

	def test_labelKeptWhenRoleChanges(self, controlMutation):
		mutated = controlMutation.MutatedControl(makeResult("labelled", label="Close"))
		mutated.apply(makeResult("button"))
		assert mutated.attrs == {"role": controlMutation.controlTypes.Role.BUTTON, "name": "Close"}

	def test_tableMutationsOverrideEachOther(self, controlMutation):
		mutated = controlMutation.MutatedControl(makeResult("table.layout"))
		mutated.apply(makeResult("table.data"))
		assert mutated.attrs == {"table-layout": False}

	def test_mutationTemplatesNotAltered(self, controlMutation):
		mutated = controlMutation.MutatedControl(makeResult("button"))
		mutated.attrs["role"] = "altered"
		assert controlMutation.MUTATIONS["button"].attrs == {"role": controlMutation.controlTypes.Role.BUTTON}

	def test_nonNodeResultRejected(self, controlMutation):
		result = SimpleNamespace(
			rule=SimpleNamespace(name="R"),
			properties=SimpleNamespace(mutation="button"),
		)
		with pytest.raises(TypeError):
			controlMutation.MutatedControl(result)

	@pytest.mark.parametrize(
		("mutationId", "message"),
		[
			pytest.param(None, "No mutation defined for this rule: R", id="none"),
			pytest.param("", "No mutation defined for this rule: R", id="empty"),
			pytest.param("bogus", "Unknown mutation in rule 'R': 'bogus'", id="unknown"),
		],
	)
	def test_invalidMutation(self, controlMutation, mutationId, message):
		with pytest.raises(ValueError, match=message):
			controlMutation.MutatedControl(makeResult(mutationId))


class TestGetMutationId:
	@pytest.mark.parametrize("mutationId", ["button", "heading.6", "table.layout"])
	def test_roundTrip(self, controlMutation, mutationId):
		assert controlMutation.getMutationId(mutationId) == mutationId
		assert controlMutation.getMutationId(controlMutation.MUTATIONS[mutationId]) == mutationId

	def test_none(self, controlMutation):
		assert controlMutation.getMutationId(None) is None

	def test_unknownId(self, controlMutation):
		with pytest.raises(ValueError, match="Unknown mutation: bogus"):
			controlMutation.getMutationId("bogus")

	def test_unregisteredMutation(self, controlMutation):
		with pytest.raises(ValueError):
			controlMutation.getMutationId(controlMutation.Mutation({}, True))

	def test_wrongType(self, controlMutation):
		with pytest.raises(TypeError):
			controlMutation.getMutationId(42)
