# tests/unit/test_profiles.py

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

"""Tests for `profiles` and layered embedded profile helpers."""

from contextlib import contextmanager
from types import SimpleNamespace

import pytest

pytest.importorskip("configobj")


class FakeAutoPropertyObject:
	pass


class FakeScriptableObject(FakeAutoPropertyObject):
	pass


class FakeProfileTrigger:
	_shouldNotifyProfileSwitch = True


class FakeExtensionPoint:
	def register(self, cb):
		pass

	def unregister(self, cb):
		pass


class FakeConf:
	def __init__(self):
		self.profileTriggersEnabled = True
		self._suspendedTriggers = None
		self._profileCache = {}
		self._dirtyProfiles = set()
		self.profiles = []
		self.validator = None
		self._nvdaProfiles = []

	def listProfiles(self):
		return iter(self._nvdaProfiles)

	def __getitem__(self, key):
		if key == "general":
			return {"saveConfigurationOnExit": False}
		raise KeyError(key)

	@contextmanager
	def atomicProfileSwitch(self):
		yield


@pytest.fixture(scope="module")
def modules(stubs):
	"""The `profiles` and `webModule` modules, loaded with NVDA stubs, and the stubbed `config`."""
	stubs.add("wx", {"CallAfter": lambda fn, *a, **kw: None})
	stubs.add(
		"api",
		{"getFocusObject": lambda: None, "getForegroundObject": lambda: SimpleNamespace(name="")},
	)
	stubs.add("appModuleHandler", {"post_appSwitch": FakeExtensionPoint(), "runningTable": {}})
	stubs.add(
		"baseObject",
		{"AutoPropertyObject": FakeAutoPropertyObject, "ScriptableObject": FakeScriptableObject},
	)
	stubs.add("braille")
	stubs.add("controlTypes", {"Role": SimpleNamespace(DOCUMENT=1, FRAME=2, INTERNALFRAME=3)})
	stubs.add("core")
	stubs.add("globalVars")
	stubs.add("NVDAState", {"shouldWriteToDisk": lambda: False})
	stubs.add("scriptHandler")
	stubs.add(
		"speech",
		{"sayAll": SimpleNamespace(SayAllHandler=None), "speakTextInfo": lambda *a, **kw: None},
	)
	stubs.add("textInfos", {"POSITION_CARET": "caret"})
	stubs.add("ui")
	stubs.add("gui", {"mainFrame": SimpleNamespace(prePopup=lambda: None, postPopup=lambda: None)})
	stubs.add(
		"gui.configProfiles",
		{"ProfilesDialog": type("ProfilesDialog", (), {"__init__": lambda self: None})},
	)
	config = stubs.add(
		"config",
		{
			"conf": FakeConf(),
			"ProfileTrigger": FakeProfileTrigger,
			"post_configReset": FakeExtensionPoint(),
			"pre_configSave": FakeExtensionPoint(),
			"post_configSave": FakeExtensionPoint(),
			"post_configProfileSwitch": FakeExtensionPoint(),
			"profileUpgrader": stubs.add(
				"config.profileUpgrader",
				{"SCHEMA_VERSION_KEY": "schemaVersion", "upgrade": lambda p, v, f: None},
			),
			"configSpec": stubs.add("config.configSpec", {"latestSchemaVersion": 1}),
		},
		package=True,
	)
	stubs.add("webAccess.lib", package=True)
	stubs.add("webAccess.lib.markdown2", {"markdown": lambda s: s})
	stubs.add("webAccess.lib.packaging", package=True)
	stubs.add("webAccess.lib.packaging.version", {"InvalidVersion": Exception, "parse": lambda v: v})
	stubs.add("webAccess.webAppLib", {"playWebAccessSound": lambda *a, **kw: None})
	return SimpleNamespace(
		config=config,
		profiles=stubs.load("webAccess.profiles", "profiles.py"),
		webModule=stubs.load("webAccess.webModuleHandler.webModule", "webModuleHandler/webModule.py"),
	)


@pytest.fixture(scope="module")
def profiles(modules):
	return modules.profiles


@pytest.fixture(scope="module")
def webModuleMod(modules):
	return modules.webModule


@pytest.fixture
def nvdaProfiles(modules, monkeypatch):
	"""Set the names of the NVDA configuration profiles."""

	def setProfiles(names):
		monkeypatch.setattr(modules.config.conf, "_nvdaProfiles", list(names))

	return setProfiles


def test_mergeProfileData(webModuleMod):
	base = {"speech": {"synth": "espeak", "espeak": {"rate": 50}}, "braille": {"tether": "focus"}}
	override = {"speech": {"espeak": {"rate": 70, "pitch": 40}}, "keyboard": {"echo": True}}
	merged = webModuleMod._mergeProfileData(base, override)
	assert merged == {
		"speech": {"synth": "espeak", "espeak": {"rate": 70, "pitch": 40}},
		"braille": {"tether": "focus"},
		"keyboard": {"echo": True},
	}
	# Inputs are not mutated
	assert base["speech"]["espeak"]["rate"] == 50
	assert "keyboard" not in base


@pytest.mark.parametrize(
	("data", "base", "expected"),
	[
		pytest.param(
			{"speech": {"synth": "espeak", "espeak": {"rate": 70}}, "braille": {"tether": "focus"}},
			{"speech": {"synth": "espeak", "espeak": {"rate": 50}}, "braille": {"tether": "focus"}},
			{"speech": {"espeak": {"rate": 70}}},
			id="changedNestedValue",
		),
		pytest.param({"speech": {"rate": 50}}, {"speech": {"rate": 50}}, {}, id="emptyWhenEqual"),
	],
)
def test_diffProfileData(webModuleMod, data, base, expected):
	assert webModuleMod._diffProfileData(data, base) == expected


def test_toJsonValue(profiles):
	class Flag:
		def __str__(self):
			return "enabled"

	raw = {"a": Flag(), "b": [1, True, None, (2, Flag())]}
	assert profiles.toJsonValue(raw) == {"a": "enabled", "b": [1, True, None, [2, "enabled"]]}


@pytest.mark.parametrize(
	("offset", "expected"),
	[(9, False), (10, True), (15, True), (20, True), (21, False)],
)
def test_containsOffset(profiles, offset, expected):
	res = SimpleNamespace(startOffset=10, endOffset=20)
	assert profiles.containsOffset(res, offset) is expected


def test_getProfileChoices_embeddedPrecedence(profiles, nvdaProfiles):
	nvdaProfiles(["Shared", "NvdaOnly"])
	choices = profiles.getProfileChoices(["EmbeddedOnly", "Shared"])
	assert list(choices.keys()) == ["EmbeddedOnly", "Shared", "NvdaOnly"]
	assert choices["EmbeddedOnly"] == "EmbeddedOnly"
	assert choices["Shared"] == "Shared"
	assert "NvdaOnly" in choices["NvdaOnly"]


class _WeakRefObj:
	pass


class TestProfileManagerLogic:
	@pytest.fixture
	def manager(self, profiles, nvdaProfiles):
		nvdaProfiles(
			[
				"rootMod",
				"subMod",
				"rootPageType",
				"subPageType",
				"outerZone",
				"innerZone",
				"rootCode",
				"subCode",
				"pushed",
			],
		)
		manager = profiles.ProfileManager()
		yield manager
		manager.terminate()

	def test_intervalAndIsInInterval(self, profiles, manager):
		ti = _WeakRefObj()
		ctx = profiles.ProfileContext(focus=None, treeInterceptor=ti, offset=15, webModules=())
		manager._setInterval(ctx, [10, 21])
		assert not manager.isInInterval(ti, 9)
		assert manager.isInInterval(ti, 10)
		assert manager.isInInterval(ti, 20)
		assert not manager.isInInterval(ti, 21)
		assert not manager.isInInterval(_WeakRefObj(), 15)
		assert not manager.isInInterval(ti, None)

	def test_resolvePrecedenceOrder(self, profiles, webModuleMod, manager):
		from webAccess.ruleHandler import ruleTypes

		class DummyWebModule(webModuleMod.WebModule):
			def __init__(self, name, configProfile, codeProfiles=()):
				self.name = name
				self._configProfile = configProfile
				self._codeProfiles = codeProfiles
				self._embeddedData = {}
				self.ruleManager = None

			@property
			def configProfile(self):
				return self._configProfile

			def getProfileData(self, key, layers=None):
				return self._embeddedData.get(key)

			def getProfiles(self, context):
				return self._codeProfiles

		root = DummyWebModule("Root", "rootMod", codeProfiles=("rootCode",))
		sub = DummyWebModule("Sub", "subMod", codeProfiles=("subCode",))

		def makeResult(owner, ruleType, profile, start, end):
			return SimpleNamespace(
				properties=SimpleNamespace(profile=profile),
				rule=SimpleNamespace(type=ruleType, ruleManager=SimpleNamespace(webModule=owner)),
				startOffset=start,
				endOffset=end,
			)

		# Deliberately put subPageType before rootPageType and innerZone before outerZone
		# in getAllResults() to verify _resolve sorts them properly.
		allResults = [
			makeResult(sub, ruleTypes.PAGE_TYPE, "subPageType", 0, 0),
			makeResult(root, ruleTypes.PAGE_TYPE, "rootPageType", 0, 0),
			makeResult(sub, ruleTypes.ZONE, "innerZone", 10, 20),
			makeResult(root, ruleTypes.ZONE, "outerZone", 10, 20),
		]
		root.ruleManager = SimpleNamespace(
			isReady=True,
			subModules=SimpleNamespace(iterPositions=lambda: [(10, 21)]),
			getAllResults=lambda: allResults,
		)
		sub.ruleManager = root.ruleManager

		manager._handles.append(profiles.ProfileHandle(root, "pushed"))
		ctx = profiles.ProfileContext(
			focus=None,
			treeInterceptor=_WeakRefObj(),
			offset=15,
			webModules=(root, sub),
		)
		resolved = manager._resolve(ctx)
		assert resolved == [
			"rootMod",
			"subMod",
			"rootPageType",
			"subPageType",
			"outerZone",
			"innerZone",
			"rootCode",
			"subCode",
			"pushed",
		]
