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

import sys
import types
import unittest
from contextlib import contextmanager
from enum import Enum
from types import SimpleNamespace

from . import ADDON_PACKAGE_DIR  # noqa: F401 (installs the stubs)

_ADDED_MODULES = []


def _installModuleStub(name, attrs=None):
	if name in sys.modules:
		return sys.modules[name]
	mod = types.ModuleType(name)
	if attrs:
		for key, value in attrs.items():
			setattr(mod, key, value)
	sys.modules[name] = mod
	_ADDED_MODULES.append(name)
	return mod


def _installStubs():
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

	fakeConf = FakeConf()
	_installModuleStub("wx", {"CallAfter": lambda fn, *a, **kw: None})
	_installModuleStub(
		"api",
		{"getFocusObject": lambda: None, "getForegroundObject": lambda: SimpleNamespace(name="")},
	)
	_installModuleStub("appModuleHandler", {"post_appSwitch": FakeExtensionPoint(), "runningTable": {}})
	_installModuleStub(
		"baseObject",
		{"AutoPropertyObject": FakeAutoPropertyObject, "ScriptableObject": FakeScriptableObject},
	)
	_installModuleStub("braille")
	_installModuleStub("controlTypes", {"Role": SimpleNamespace(DOCUMENT=1, FRAME=2, INTERNALFRAME=3)})
	_installModuleStub("core")
	_installModuleStub("globalVars")
	_installModuleStub("NVDAState", {"shouldWriteToDisk": lambda: False})
	_installModuleStub("scriptHandler")
	_installModuleStub(
		"speech",
		{"sayAll": SimpleNamespace(SayAllHandler=None), "speakTextInfo": lambda *a, **kw: None},
	)
	_installModuleStub("textInfos", {"POSITION_CARET": "caret"})
	_installModuleStub("ui")
	_installModuleStub("gui", {"mainFrame": SimpleNamespace(prePopup=lambda: None, postPopup=lambda: None)})
	_installModuleStub(
		"gui.configProfiles",
		{"ProfilesDialog": type("ProfilesDialog", (), {"__init__": lambda self: None})},
	)

	configSpecMod = _installModuleStub("config.configSpec", {"latestSchemaVersion": 1})
	profileUpgraderMod = _installModuleStub(
		"config.profileUpgrader",
		{"SCHEMA_VERSION_KEY": "schemaVersion", "upgrade": lambda p, v, f: None},
	)
	configMod = _installModuleStub(
		"config",
		{
			"conf": fakeConf,
			"ProfileTrigger": FakeProfileTrigger,
			"post_configReset": FakeExtensionPoint(),
			"pre_configSave": FakeExtensionPoint(),
			"post_configSave": FakeExtensionPoint(),
			"post_configProfileSwitch": FakeExtensionPoint(),
			"profileUpgrader": profileUpgraderMod,
			"configSpec": configSpecMod,
		},
	)
	configMod.__path__ = []

	_installModuleStub("webAccess.lib")
	_installModuleStub("webAccess.lib.markdown2", {"markdown": lambda s: s})
	_installModuleStub("webAccess.lib.packaging")
	_installModuleStub("webAccess.lib.packaging.version", {"InvalidVersion": Exception, "parse": lambda v: v})
	_installModuleStub("webAccess.webAppLib", {"playWebAccessSound": lambda *a, **kw: None})

	class RuleTypes(Enum):
		MARKER = "marker"
		PAGE_TYPE = "pageType"
		PARENT = "parent"
		ZONE = "zone"

	_installModuleStub("webAccess.ruleHandler", {"ruleTypes": RuleTypes})


def setUpModule():
	_installStubs()
	global profiles, webModuleMod, configMod
	try:
		import config as _configMod
		from webAccess import profiles as _profiles
		from webAccess.webModuleHandler import webModule as _webModuleMod
	except BaseException as e:
		# `tearDownModule` is not called when `setUpModule` fails
		tearDownModule()
		if isinstance(e, ModuleNotFoundError) and e.name == "configobj":
			raise unittest.SkipTest("configobj is not installed")
		raise
	profiles = _profiles
	webModuleMod = _webModuleMod
	configMod = _configMod


def tearDownModule():
	for name in reversed(_ADDED_MODULES):
		sys.modules.pop(name, None)
	_ADDED_MODULES.clear()


class TestProfileDataHelpers(unittest.TestCase):
	def test_mergeProfileData(self):
		base = {"speech": {"synth": "espeak", "espeak": {"rate": 50}}, "braille": {"tether": "focus"}}
		override = {"speech": {"espeak": {"rate": 70, "pitch": 40}}, "keyboard": {"echo": True}}
		merged = webModuleMod._mergeProfileData(base, override)
		self.assertEqual(
			merged,
			{
				"speech": {"synth": "espeak", "espeak": {"rate": 70, "pitch": 40}},
				"braille": {"tether": "focus"},
				"keyboard": {"echo": True},
			},
		)
		# Inputs are not mutated
		self.assertEqual(base["speech"]["espeak"]["rate"], 50)
		self.assertNotIn("keyboard", base)

	def test_diffProfileData(self):
		base = {"speech": {"synth": "espeak", "espeak": {"rate": 50}}, "braille": {"tether": "focus"}}
		data = {"speech": {"synth": "espeak", "espeak": {"rate": 70}}, "braille": {"tether": "focus"}}
		diff = webModuleMod._diffProfileData(data, base)
		self.assertEqual(diff, {"speech": {"espeak": {"rate": 70}}})

	def test_diffProfileData_emptyWhenEqual(self):
		base = {"speech": {"rate": 50}}
		self.assertEqual(webModuleMod._diffProfileData({"speech": {"rate": 50}}, base), {})

	def test_toJsonValue(self):
		class Flag:
			def __str__(self):
				return "enabled"

		raw = {"a": Flag(), "b": [1, True, None, (2, Flag())]}
		self.assertEqual(
			profiles.toJsonValue(raw),
			{"a": "enabled", "b": [1, True, None, [2, "enabled"]]},
		)

	def test_containsOffset(self):
		res = SimpleNamespace(startOffset=10, endOffset=20)
		self.assertFalse(profiles.containsOffset(res, 9))
		self.assertTrue(profiles.containsOffset(res, 10))
		self.assertTrue(profiles.containsOffset(res, 15))
		self.assertTrue(profiles.containsOffset(res, 20))
		self.assertFalse(profiles.containsOffset(res, 21))

	def test_getProfileChoices_embeddedPrecedence(self):
		configMod.conf._nvdaProfiles = ["Shared", "NvdaOnly"]
		try:
			choices = profiles.getProfileChoices(["EmbeddedOnly", "Shared"])
			self.assertEqual(list(choices.keys()), ["EmbeddedOnly", "Shared", "NvdaOnly"])
			self.assertEqual(choices["EmbeddedOnly"], "EmbeddedOnly")
			self.assertEqual(choices["Shared"], "Shared")
			self.assertIn("NvdaOnly", choices["NvdaOnly"])
		finally:
			configMod.conf._nvdaProfiles = []


class _WeakRefObj:
	pass


class TestProfileManagerLogic(unittest.TestCase):
	def setUp(self):
		configMod.conf._nvdaProfiles = [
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
		self.manager = profiles.ProfileManager()

	def tearDown(self):
		self.manager.terminate()
		configMod.conf._nvdaProfiles = []

	def test_intervalAndIsInInterval(self):
		ti = _WeakRefObj()
		ctx = profiles.ProfileContext(focus=None, treeInterceptor=ti, offset=15, webModules=())
		self.manager._setInterval(ctx, [10, 21])
		self.assertFalse(self.manager.isInInterval(ti, 9))
		self.assertTrue(self.manager.isInInterval(ti, 10))
		self.assertTrue(self.manager.isInInterval(ti, 20))
		self.assertFalse(self.manager.isInInterval(ti, 21))
		self.assertFalse(self.manager.isInInterval(_WeakRefObj(), 15))
		self.assertFalse(self.manager.isInInterval(ti, None))

	def test_onWebModulesResetClearsStateAndInterval(self):
		ti = _WeakRefObj()
		self.manager._stateTreeInterceptor = profiles.weakref.ref(ti)
		self.manager._interval = (lambda: ti, 0, 10)
		self.manager._warnedMissing.add(("mod", "missing"))
		requested = []
		self.manager.requestUpdate = lambda: requested.append(True)
		self.manager.onWebModulesReset()
		self.assertIsNone(self.manager._stateTreeInterceptor)
		self.assertIsNone(self.manager._interval)
		self.assertEqual(self.manager._warnedMissing, set())
		self.assertEqual(requested, [True])

	def test_resolvePrecedenceOrder(self):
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

		self.manager._handles.append(profiles.ProfileHandle(root, "pushed"))
		ctx = profiles.ProfileContext(
			focus=None,
			treeInterceptor=_WeakRefObj(),
			offset=15,
			webModules=(root, sub),
		)
		resolved = self.manager._resolve(ctx)
		self.assertEqual(
			resolved,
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


if __name__ == "__main__":
	unittest.main()
