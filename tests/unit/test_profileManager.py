# tests/unit/test_profileManager.py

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

"""Tests for `profiles.ProfileManager`: resolution, application, scheduling and embedded profiles.

NVDA's configuration is replaced by a fake mimicking the profile triggers of `config.ConfigManager`.
"""

import logging
import os
import sys
import tempfile
import threading
import weakref
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

pytest.importorskip("configobj")

from webAccess.ruleHandler import ruleTypes

EMBEDDED_DATA = {"speech": {"rate": "40"}}


class FakeAutoPropertyObject:
	pass


class NvdaLikeLogger(logging.LoggerAdapter):
	"""As NVDA's logger, `exception` does not require a message."""

	def exception(self, msg="", *args, **kwargs):
		super().exception(msg, *args, **kwargs)


class FakeExtensionPoint:
	def __init__(self):
		self.handlers = []

	def register(self, handler):
		self.handlers.append(handler)

	def unregister(self, handler):
		self.handlers.remove(handler)


class FakeProfile:
	def __init__(self, name):
		self.name = name
		self.manual = False
		self.triggered = False

	def __repr__(self):
		return f"<FakeProfile {self.name}>"


class FakeConf:
	"""Mimics the profile triggers handling of NVDA's `config.ConfigManager`."""

	def __init__(self, nvdaProfiles=()):
		self.profileTriggersEnabled = True
		self._suspendedTriggers = None
		self._profileCache = {}
		self._dirtyProfiles = set()
		self.profiles = [FakeProfile("(normal configuration)")]
		self.validator = object()
		self._nvdaProfiles = list(nvdaProfiles)
		self.saveConfigurationOnExit = False
		self.switches = 0

	def listProfiles(self):
		return iter(self._nvdaProfiles)

	def __getitem__(self, key):
		if key == "general":
			return {"saveConfigurationOnExit": self.saveConfigurationOnExit}
		raise KeyError(key)

	@contextmanager
	def atomicProfileSwitch(self):
		yield

	def _getProfile(self, name):
		try:
			return self._profileCache[name]
		except KeyError:
			pass
		if name not in self._nvdaProfiles:
			raise KeyError(name)
		profile = self._profileCache[name] = FakeProfile(name)
		return profile

	def _triggerProfileEnter(self, trigger):
		if not self.profileTriggersEnabled:
			return
		if self._suspendedTriggers is not None:
			self._suspendedTriggers[trigger] = "enter"
			return
		try:
			profile = trigger._profile = self._getProfile(trigger.profileName)
		except Exception:
			trigger._profile = None
			raise
		profile.triggered = True
		if len(self.profiles) > 1 and self.profiles[-1].manual:
			self.profiles.insert(-1, profile)
		else:
			self.profiles.append(profile)
		self._handleProfileSwitch()

	def _triggerProfileExit(self, trigger):
		if not self.profileTriggersEnabled:
			return
		if self._suspendedTriggers is not None:
			if trigger in self._suspendedTriggers:
				del self._suspendedTriggers[trigger]
			else:
				self._suspendedTriggers[trigger] = "exit"
			return
		profile = trigger._profile
		if profile is None:
			return
		profile.triggered = False
		try:
			self.profiles.remove(profile)
		except ValueError:
			return
		self._handleProfileSwitch()

	def _handleProfileSwitch(self, *args):
		self.switches += 1


class FakeProfileTrigger:
	_shouldNotifyProfileSwitch = True

	def exit(self):
		sys.modules["config"].conf._triggerProfileExit(self)


class FakeProfilesDialog:
	def __init__(self):
		self.listed = list(sys.modules["config"].conf.listProfiles())


class WebModuleBase:
	"""Stands for `WebModule`, whose `getProfiles` is checked for being overridden."""

	def getProfiles(self, context):
		return ()


class FakeWebModule(WebModuleBase):
	def __init__(self, name, configProfile=None, profilesData=None):
		self.name = name
		self.configProfile = configProfile
		self.profilesData = dict(profilesData or {})
		self.ruleManager = FakeRuleManager()

	def __repr__(self):
		return f"<FakeWebModule {self.name}>"

	def getProfileData(self, key, layers=None):
		return self.profilesData.get(key)


class FakeRuleManager:
	def __init__(self):
		self.isReady = True
		self.results = []
		self.subModulesByPosition = {}
		self.subModules = SimpleNamespace(
			iterPositions=self._iterPositions,
			iterAtPosition=self._iterAtPosition,
			all=lambda: list(self.subModulesByPosition.values()),
		)

	def getAllResults(self):
		return list(self.results)

	getResults = getAllResults

	def _iterPositions(self):
		for position, webModule in self.subModulesByPosition.items():
			yield position
			yield from webModule.ruleManager.subModules.iterPositions()

	def _iterAtPosition(self, offset):
		for (start, end), webModule in self.subModulesByPosition.items():
			if start <= offset < end:
				yield webModule
				yield from webModule.ruleManager.subModules.iterAtPosition(offset)
				return


def makeResult(owner, profile, start=0, end=0, ruleType=ruleTypes.ZONE, name="rule"):
	return SimpleNamespace(
		properties=SimpleNamespace(profile=profile),
		rule=SimpleNamespace(type=ruleType, name=name, ruleManager=SimpleNamespace(webModule=owner)),
		startOffset=start,
		endOffset=end,
	)


class WebAccessObject:
	pass


class WebAccessBmdti:
	def __init__(self, root=None):
		self.webAccess = SimpleNamespace(
			rootWebModule=root,
			loadedRootWebModule=root,
			_loadingRootWebModule=False,
		)
		self.caret = 0

	def makeTextInfo(self, position):
		assert position == "caret"
		return SimpleNamespace(_startOffset=self.caret)


class FakeFocus(WebAccessObject):
	def __init__(self, ti):
		self.webAccess = SimpleNamespace(treeInterceptor=ti)


callAfterQueue = []


def runCallAfter():
	while callAfterQueue:
		func, args, kwargs = callAfterQueue.pop(0)
		func(*args, **kwargs)


@pytest.fixture(scope="module")
def modules(stubs):
	"""The `profiles` module, loaded with NVDA stubs, and the stubbed `config`."""
	stubs.add(
		"wx",
		{"CallAfter": lambda func, *args, **kwargs: callAfterQueue.append((func, args, kwargs))},
		replace=True,
	)
	api = stubs.add("api", {"getFocusObject": lambda: None}, replace=True)
	appModuleHandler = stubs.add(
		"appModuleHandler",
		{"post_appSwitch": FakeExtensionPoint(), "runningTable": {}},
		replace=True,
	)
	stubs.add(
		"baseObject",
		{"AutoPropertyObject": FakeAutoPropertyObject, "ScriptableObject": FakeAutoPropertyObject},
	)
	core = stubs.add("core", replace=True)
	nvdaState = stubs.add("NVDAState", {"shouldWriteToDisk": lambda: True}, replace=True)
	speech = stubs.add(
		"speech",
		{"sayAll": SimpleNamespace(SayAllHandler=None), "speakTextInfo": lambda *args, **kwargs: None},
		replace=True,
	)
	stubs.add("textInfos", {"POSITION_CARET": "caret"}, replace=True)
	stubs.add("treeInterceptorHandler", {"runningTable": set()}, replace=True)
	stubs.add("gui", package=True, replace=True)
	stubs.add("gui.configProfiles", {"ProfilesDialog": FakeProfilesDialog}, replace=True)
	upgrades = []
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
				{
					"SCHEMA_VERSION_KEY": "schemaVersion",
					"upgrade": lambda profile, validator, writeToDisk: upgrades.append(
						(profile, validator, writeToDisk),
					),
				},
				replace=True,
			),
			"configSpec": stubs.add("config.configSpec", {"latestSchemaVersion": 13}, replace=True),
		},
		package=True,
		replace=True,
	)
	stubs.add(
		"webAccess.overlay",
		{"WebAccessBmdti": WebAccessBmdti, "WebAccessObject": WebAccessObject},
		replace=True,
	)
	stubs.add("webAccess.webModuleHandler.webModule", {"WebModule": WebModuleBase}, replace=True)
	stubs.add("webAccess.utils", {"messageBox": lambda **kwargs: None})
	stubs.add("webAccess.webAppLib", {"playWebAccessSound": lambda *args, **kwargs: None})
	return SimpleNamespace(
		api=api,
		appModuleHandler=appModuleHandler,
		config=config,
		core=core,
		nvdaState=nvdaState,
		speech=speech,
		upgrades=upgrades,
		profiles=stubs.load("webAccess.profiles", "profiles.py"),
	)


@pytest.fixture(scope="module")
def profiles(modules):
	profiles = modules.profiles
	profiles.log = NvdaLikeLogger(profiles.log, {})
	return profiles


@pytest.fixture
def conf(modules, monkeypatch):
	conf = FakeConf(nvdaProfiles=["Root", "Sub", "Zone", "Inner", "PageType", "Pushed", "Code"])
	monkeypatch.setattr(modules.config, "conf", conf)
	monkeypatch.setattr(sys.modules["webAccess"], "webAccessEnabled", True, raising=False)
	monkeypatch.setattr(modules.appModuleHandler, "runningTable", {})
	callAfterQueue.clear()
	modules.upgrades.clear()
	yield conf
	callAfterQueue.clear()


@pytest.fixture
def manager(profiles, conf, monkeypatch):
	profiles._failedProfiles.clear()
	manager = profiles.ProfileManager()
	monkeypatch.setattr(profiles, "profileManager", manager)
	yield manager
	if not manager._terminated:
		manager.terminate()


@pytest.fixture
def page(modules, conf):
	"""A document with a root WebModule, having the focus, the caret at offset 0."""
	root = FakeWebModule("Root")
	ti = WebAccessBmdti(root)
	focus = FakeFocus(ti)
	modules.api.getFocusObject = lambda: focus
	return SimpleNamespace(root=root, ti=ti, focus=focus)


def stack(conf):
	"""The names of the profiles above the normal configuration."""
	return [profile.name for profile in conf.profiles[1:]]


def embeddedName(webModuleName, key):
	return f"WebAccess: {webModuleName} / {key}"


# Module level helpers


def test_getEmbeddedProfileName(profiles):
	assert profiles.getEmbeddedProfileName(FakeWebModule("Mod"), "quiet") == "WebAccess: Mod / quiet"


def test_buildEmbeddedProfile(profiles, modules, conf):
	data = {"speech": {"rate": "40"}}
	profile = profiles.buildEmbeddedProfile('WebAccess: A/B:C*"', data)
	assert profile.name == 'WebAccess: A/B:C*"'
	assert (profile.manual, profile.triggered) == (False, False)
	assert profile["speech"]["rate"] == "40"
	assert profile["schemaVersion"] == 13
	assert modules.upgrades == [(profile, conf.validator, None)]
	directory, fileName = os.path.split(profile.filename)
	assert directory == tempfile.gettempdir()
	assert fileName == "nvda-WebAccess_ A_B_C__.ini"
	# The source data is not shared
	profile["speech"]["rate"] = "60"
	assert data == {"speech": {"rate": "40"}}


def test_buildEmbeddedProfileKeepsSchemaVersion(profiles, conf):
	profile = profiles.buildEmbeddedProfile("p", {"schemaVersion": "2"})
	assert profile["schemaVersion"] == "2"


def test_toJsonValueOfConfigObj(profiles, conf):
	profile = profiles.buildEmbeddedProfile("p", {"speech": {"rate": 40, "flags": (1, None)}, "on": True})
	assert profiles.toJsonValue(profile) == {
		"speech": {"rate": 40, "flags": [1, None]},
		"on": True,
		"schemaVersion": 13,
	}


def test_contextPageTypesAndResultsAtCaret(profiles):
	root = FakeWebModule("Root")
	inside = makeResult(root, None, 5, 10)
	root.ruleManager.results = [
		makeResult(root, None, ruleType=ruleTypes.PAGE_TYPE, name="home"),
		inside,
		makeResult(root, None, 11, 20),
		makeResult(root, None, ruleType=ruleTypes.PAGE_TYPE, name="home"),
		makeResult(root, None, ruleType=ruleTypes.PAGE_TYPE, name="list"),
	]
	context = profiles.ProfileContext(focus=None, treeInterceptor=None, offset=10, webModules=(root,))
	assert context.getPageTypes() == ["home", "list"]
	assert context.getResultsAtCaret() == (inside,)
	context.offset = None
	assert context.getResultsAtCaret() == ()


def test_handleWebModuleNameOutlivesWebModule(profiles):
	webModule = FakeWebModule(None)
	handle = profiles.ProfileHandle(webModule, "ref")
	# Not known yet from the constructor of the WebModule
	assert handle.webModuleName is None
	webModule.name = "Mod"
	assert handle.webModuleName == "Mod"
	del webModule
	assert handle.webModule is None
	assert handle.webModuleName == "Mod"


def test_moduleFunctionsWithoutManager(profiles, monkeypatch):
	monkeypatch.setattr(profiles, "profileManager", None)
	webModule = FakeWebModule("Mod")
	handle = profiles.pushProfile(webModule, "ref")
	assert handle.webModule is webModule
	handle.release()
	profiles.releaseProfiles(webModule)
	profiles.requestUpdate()
	profiles.update()
	profiles.onTimeout()
	profiles.onFocusChanging()
	profiles.onWebModulesReset()
	profiles.onCaretMoved(None, None)
	assert profiles.popDirtyEmbeddedProfileData(webModule, "ref") is None
	assert profiles.editEmbeddedProfile(webModule, "ref") is False
	with profiles.updatingBeforeSpeech(None):
		pass
	assert not callAfterQueue


def test_triggerEnterFailureLoggedOnce(profiles, conf, caplog):
	profiles._failedProfiles.clear()
	trigger = profiles.WebModuleProfileTrigger("Unknown")
	assert trigger.spec == "webAccess:Unknown"
	trigger.enter()
	profiles.WebModuleProfileTrigger("Unknown").enter()
	assert caplog.text.count("Error entering trigger webAccess:Unknown") == 1
	assert stack(conf) == []


def test_initializeAndTerminate(profiles, modules, conf, monkeypatch):
	monkeypatch.setattr(profiles, "profileManager", None)
	profiles.initialize()
	manager = profiles.profileManager
	assert manager is not None
	config = modules.config
	extensionPoints = (
		config.post_configReset,
		config.pre_configSave,
		config.post_configSave,
		config.post_configProfileSwitch,
		modules.appModuleHandler.post_appSwitch,
	)
	assert all(len(point.handlers) == 1 for point in extensionPoints)
	assert FakeProfilesDialog.__init__ is not manager._profilesDialogInit
	profiles.terminate()
	assert profiles.profileManager is None
	assert all(not point.handlers for point in extensionPoints)
	assert FakeProfilesDialog.__init__ is manager._profilesDialogInit
	# Terminated: no more updates
	manager.requestUpdate()
	assert not callAfterQueue


# Scheduling


def test_requestUpdateIsCoalesced(manager, monkeypatch):
	updates = []
	monkeypatch.setattr(manager, "_update", lambda: updates.append(1))
	manager.requestUpdate()
	manager.requestUpdate()
	assert len(callAfterQueue) == 1
	callAfterQueue.clear()
	manager._updatePending = False
	manager.requestUpdate()
	assert len(callAfterQueue) == 1


def test_pendingUpdateIsClearedWhenRun(manager):
	manager.requestUpdate()
	runCallAfter()
	manager.requestUpdate()
	assert len(callAfterQueue) == 1


def test_updateFromOtherThreadIsDeferred(manager, page, conf):
	page.root.configProfile = "Root"
	thread = threading.Thread(target=manager.update)
	thread.start()
	thread.join()
	assert stack(conf) == []
	assert len(callAfterQueue) == 1
	runCallAfter()
	assert stack(conf) == ["Root"]


@pytest.mark.xfail(
	strict=True,
	reason="requestUpdate drops requests from other threads while the main thread resolves profiles",
)
def test_requestFromOtherThreadDuringResolutionIsNotLost(manager, page):
	class Mod(FakeWebModule):
		def getProfiles(self, context):
			# Eg. the scheduler thread reporting a RuleManager update meanwhile
			thread = threading.Thread(target=manager.requestUpdate)
			thread.start()
			thread.join()
			return ()

	root = Mod("Root")
	page.ti.webAccess.rootWebModule = root
	manager.update()
	assert any(func == manager._update for func, args, kwargs in callAfterQueue)


def test_onTimeoutChecksCaretOnlyWithFiniteInterval(profiles, manager):
	ti = WebAccessBmdti()
	manager.onTimeout()
	manager._interval = (weakref.ref(ti), float("-inf"), float("inf"))
	manager.onTimeout()
	assert not callAfterQueue
	manager._interval = (weakref.ref(ti), 0, 10)
	manager.onTimeout()
	assert [func for func, args, kwargs in callAfterQueue] == [manager._checkCaret]


def test_checkCaret(manager, monkeypatch, modules):
	updates = []
	monkeypatch.setattr(manager, "update", lambda: updates.append(1))
	ti = WebAccessBmdti()
	manager._interval = (weakref.ref(ti), 0, 10)
	ti.caret = 5
	manager._checkCaret()
	assert updates == []
	ti.caret = 10
	manager._checkCaret()
	assert updates == [1]
	# Not during say all, as switching profiles might cancel speech
	sayAll = SimpleNamespace(isRunning=lambda: True)
	monkeypatch.setattr(modules.speech, "sayAll", SimpleNamespace(SayAllHandler=sayAll))
	manager._checkCaret()
	assert updates == [1]


def test_checkCaretOfDeadTreeInterceptor(manager):
	ti = WebAccessBmdti()
	manager._interval = (weakref.ref(ti), 0, 10)
	del ti
	manager._checkCaret()
	assert [func for func, args, kwargs in callAfterQueue] == [manager._update]


def test_onCaretMovedWithinInterval(manager, monkeypatch):
	updates = []
	monkeypatch.setattr(manager, "update", lambda **kwargs: updates.append(kwargs))
	ti = WebAccessBmdti()
	manager._interval = (weakref.ref(ti), 10, 21)
	for offset in (10, 15, 20):
		manager.onCaretMoved(ti, SimpleNamespace(_startOffset=offset))
	assert updates == []
	manager.onCaretMoved(ti, SimpleNamespace(_startOffset=21))
	manager.onCaretMoved(WebAccessBmdti(), SimpleNamespace(_startOffset=15))
	assert [update["offset"] for update in updates] == [21, 15]


def test_updatingBeforeSpeech(manager, modules, monkeypatch, caplog):
	spoken = []
	moved = []

	def speakTextInfo(info, *args, **kwargs):
		spoken.append(info)

	monkeypatch.setattr(modules.speech, "speakTextInfo", speakTextInfo)
	monkeypatch.setattr(manager, "onCaretMoved", lambda ti, info: moved.append(info))
	info = SimpleNamespace(_startOffset=3)
	with manager.updatingBeforeSpeech("ti"):
		modules.speech.speakTextInfo(info)
	assert moved == [info]
	assert spoken == [info]
	assert modules.speech.speakTextInfo is speakTextInfo


def test_updatingBeforeSpeechStillSpeaksOnError(manager, modules, monkeypatch, caplog):
	spoken = []
	monkeypatch.setattr(modules.speech, "speakTextInfo", lambda info: spoken.append(info))

	def fail(ti, info):
		raise RuntimeError("boom")

	monkeypatch.setattr(manager, "onCaretMoved", fail)
	with manager.updatingBeforeSpeech("ti"):
		modules.speech.speakTextInfo("info")
	assert spoken == ["info"]
	assert "boom" in caplog.text


def test_onFocusChanging(manager, modules, conf, monkeypatch):
	updates = []
	monkeypatch.setattr(manager, "update", lambda: updates.append(1))
	focus = object()
	modules.api.getFocusObject = lambda: focus
	manager.onFocusChanging()
	manager.onFocusChanging()
	assert updates == [1]
	# While NVDA's GUI has focus, the focus is not remembered
	conf._suspendedTriggers = {}
	other = object()
	modules.api.getFocusObject = lambda: other
	manager.onFocusChanging()
	manager.onFocusChanging()
	assert updates == [1, 1, 1]


# Resolution and application


def test_rootWebModuleProfile(manager, page, conf):
	page.root.configProfile = "Root"
	manager.update()
	assert stack(conf) == ["Root"]
	assert conf.profiles[-1].triggered


def test_fullPrecedence(manager, page, conf):
	root = page.root
	root.configProfile = "Root"
	sub = FakeWebModule("SubMod", configProfile="Sub")
	root.ruleManager.subModulesByPosition[(0, 100)] = sub
	root.ruleManager.results = [
		makeResult(sub, "Inner", 5, 10),
		makeResult(root, "Zone", 0, 50),
		makeResult(root, "PageType", ruleType=ruleTypes.PAGE_TYPE),
	]
	manager.pushProfile(root, "Pushed")
	page.ti.caret = 7
	manager.update()
	assert stack(conf) == ["Root", "Sub", "PageType", "Zone", "Inner", "Pushed"]


def test_sameSpanResultsOrderedByWebModuleDepth(manager, page, conf):
	sub = FakeWebModule("SubMod")
	page.root.ruleManager.subModulesByPosition[(0, 100)] = sub
	page.root.ruleManager.results = [makeResult(sub, "Inner", 0, 10), makeResult(page.root, "Zone", 0, 10)]
	manager.update()
	assert stack(conf) == ["Zone", "Inner"]


def test_resultsOfInactiveWebModulesIgnored(manager, page, conf):
	other = FakeWebModule("Elsewhere")
	page.root.ruleManager.subModulesByPosition[(50, 60)] = other
	page.root.ruleManager.results = [makeResult(other, "Zone", 0, 10)]
	manager.update()
	assert stack(conf) == []
	assert manager.isInInterval(page.ti, 5)


def test_duplicateReferenceTakesHighestPriority(manager, page, conf):
	page.root.configProfile = "Zone"
	page.root.ruleManager.results = [makeResult(page.root, "PageType", ruleType=ruleTypes.PAGE_TYPE)]
	manager.pushProfile(page.root, "Zone")
	assert stack(conf) == ["PageType", "Zone"]


@pytest.mark.parametrize(
	("caret", "expected", "interval"),
	[
		pytest.param(5, [], (float("-inf"), 10), id="before"),
		pytest.param(10, ["Zone"], (10, 21), id="start"),
		pytest.param(20, ["Zone"], (10, 21), id="inclusiveEnd"),
		pytest.param(21, ["Zone"], (21, 31), id="adjacentResult"),
		pytest.param(31, [], (31, float("inf")), id="after"),
	],
)
def test_intervalOfResults(manager, page, conf, caret, expected, interval):
	page.root.ruleManager.results = [
		makeResult(page.root, "Zone", 10, 20),
		makeResult(page.root, "Zone", 21, 30),
		# Results without profile do not split the interval
		makeResult(page.root, None, 14, 16),
	]
	page.ti.caret = caret
	manager.update()
	assert stack(conf) == expected
	assert manager._interval[1:] == interval


def test_intervalOfSubModules(manager, page):
	page.root.ruleManager.subModulesByPosition[(10, 20)] = FakeWebModule("SubMod")
	page.ti.caret = 19
	manager.update()
	assert manager._interval[1:] == (10, 20)


def test_updateAtGivenPosition(manager, page, conf):
	page.root.ruleManager.results = [makeResult(page.root, "Zone", 10, 20)]
	page.ti.caret = 0
	manager.update(treeInterceptor=page.ti, offset=15)
	assert stack(conf) == ["Zone"]
	# The given offset is ignored for another tree interceptor
	manager.update(treeInterceptor=WebAccessBmdti(), offset=15)
	assert stack(conf) == []


def test_caretMovesApplyProfiles(manager, page, conf):
	page.root.ruleManager.results = [makeResult(page.root, "Zone", 10, 20)]
	manager.update()
	manager.onCaretMoved(page.ti, SimpleNamespace(_startOffset=12))
	assert stack(conf) == ["Zone"]
	manager.onCaretMoved(page.ti, SimpleNamespace(_startOffset=30))
	assert stack(conf) == []


def test_getProfilesOverride(manager, page, conf, caplog):
	class Mod(FakeWebModule):
		def getProfiles(self, context):
			return ["Code"] if context.offset > 10 else []

	class Broken(FakeWebModule):
		def getProfiles(self, context):
			raise RuntimeError("buggy")

	root = Mod("Root", configProfile="Root")
	root.ruleManager.subModulesByPosition[(0, 100)] = Broken("Broken", configProfile="Sub")
	page.ti.webAccess.rootWebModule = root
	page.ti.caret = 20
	manager.update()
	assert stack(conf) == ["Root", "Sub", "Code"]
	assert "Error in getProfiles of WebModule 'Broken'" in caplog.text
	# Might depend on anything: Resolved again upon each caret movement
	assert manager._interval is None
	manager.onCaretMoved(page.ti, SimpleNamespace(_startOffset=5))
	assert stack(conf) == ["Root", "Sub"]


def test_missingProfileWarnedOnce(manager, page, conf, caplog):
	page.root.configProfile = "Missing"
	manager.update()
	manager.update()
	assert stack(conf) == []
	assert caplog.text.count("Profile not found: 'Missing'") == 1
	manager.onWebModulesReset()
	runCallAfter()
	assert caplog.text.count("Profile not found: 'Missing'") == 2


def test_keepStateWhileRuleManagerUpdates(manager, page, conf):
	page.root.ruleManager.results = [makeResult(page.root, "Zone", 0, 10)]
	manager.update()
	assert stack(conf) == ["Zone"]
	page.root.ruleManager.isReady = False
	page.root.ruleManager.results = []
	manager.update()
	assert stack(conf) == ["Zone"]
	page.root.ruleManager.isReady = True
	manager.update()
	assert stack(conf) == []


def test_ruleManagerNotReadyOnNewDocument(manager, page, conf, modules):
	page.root.configProfile = "Root"
	page.root.ruleManager.isReady = False
	manager.update()
	# No state to keep for this document
	assert stack(conf) == ["Root"]


def test_brokenResultKeepsState(manager, page, conf, caplog):
	page.root.ruleManager.results = [makeResult(page.root, "Zone", 0, 10)]
	manager.update()

	class Deleted:
		@property
		def properties(self):
			raise RuntimeError("deleted node")

	page.root.ruleManager.results = [Deleted()]
	manager.update()
	assert stack(conf) == ["Zone"]
	# On another document, the broken Result is skipped
	ti = WebAccessBmdti(page.root)
	page.focus.webAccess.treeInterceptor = ti
	manager.update()
	assert stack(conf) == []
	assert "deleted node" in caplog.text


def test_resolutionErrorKeepsStateOfSameDocument(manager, page, conf, caplog):
	page.root.configProfile = "Root"
	manager.update()

	def fail():
		raise RuntimeError("positions")

	page.root.ruleManager.subModules.iterPositions = fail
	manager.update()
	assert stack(conf) == ["Root"]
	page.focus.webAccess.treeInterceptor = WebAccessBmdti(page.root)
	manager.update()
	assert stack(conf) == []
	assert caplog.text.count("RuntimeError: positions") == 2


@pytest.mark.parametrize("cause", ["notWebAccessObject", "disabled"])
def test_noContextRemovesProfiles(manager, page, conf, modules, monkeypatch, cause):
	page.root.configProfile = "Root"
	manager.update()
	assert stack(conf) == ["Root"]
	if cause == "disabled":
		monkeypatch.setattr(sys.modules["webAccess"], "webAccessEnabled", False)
	else:
		modules.api.getFocusObject = object
	manager.update()
	assert stack(conf) == []


def test_documentWithoutWebModule(manager, page, conf):
	page.root.configProfile = "Root"
	manager.update()
	page.ti.webAccess.rootWebModule = None
	manager.update()
	assert stack(conf) == []
	# Nothing can change until a reset
	assert manager.isInInterval(page.ti, 0)
	assert manager.isInInterval(page.ti, 10**9)


def test_rootWebModuleBeingLoadedRetries(manager, page, conf):
	page.root.configProfile = "Root"
	manager.update()
	page.ti.webAccess.rootWebModule = None
	page.ti.webAccess._loadingRootWebModule = True
	manager.update()
	assert stack(conf) == ["Root"]
	assert [func for func, args, kwargs in callAfterQueue] == [manager._update]


def test_suspendedTriggersKeepProfiles(manager, page, conf):
	page.root.configProfile = "Root"
	manager.update()
	conf._suspendedTriggers = {}
	page.root.configProfile = None
	manager.update()
	assert stack(conf) == ["Root"]
	assert conf._suspendedTriggers == {}


def test_pushAndReleaseProfile(manager, page, conf):
	handle = manager.pushProfile(page.root, "Pushed")
	assert stack(conf) == ["Pushed"]
	handle.release()
	assert stack(conf) == []
	# Releasing twice is harmless
	handle.release()
	with manager.pushProfile(page.root, "Pushed"):
		assert stack(conf) == ["Pushed"]
	assert stack(conf) == []


def test_pushedProfileAppliesToOtherInstances(manager, page, conf):
	other = FakeWebModule("Root")
	manager.pushProfile(other, "Pushed")
	assert stack(conf) == ["Pushed"]
	del other
	manager.update()
	assert stack(conf) == []
	assert manager._handles == []


def test_releaseProfilesOfWebModule(manager, page, conf):
	manager.pushProfile(page.root, "Pushed")
	manager.pushProfile(page.root, "Code")
	other = FakeWebModule("Root")
	manager.pushProfile(other, "Zone")
	manager.releaseProfiles(page.root)
	runCallAfter()
	assert stack(conf) == ["Zone"]


def test_applyKeepsCommonProfiles(manager, page, conf):
	page.root.configProfile = "Root"
	page.root.ruleManager.results = [makeResult(page.root, "Zone", 0, 10)]
	manager.update()
	rootTrigger = manager._applied[0]
	switches = conf.switches
	page.ti.caret = 20
	manager.update()
	assert stack(conf) == ["Root"]
	assert manager._applied == [rootTrigger]
	assert conf.switches == switches + 1


def test_applyBelowManualProfile(manager, page, conf):
	manual = FakeProfile("Manual")
	manual.manual = True
	conf.profiles.append(manual)
	page.root.configProfile = "Root"
	manager.update()
	assert stack(conf) == ["Root", "Manual"]


def test_reapplyAboveApplicationProfile(manager, page, conf, modules):
	page.root.configProfile = "Root"
	manager.update()
	appProfile = FakeProfile("App")
	conf.profiles.append(appProfile)
	modules.appModuleHandler.runningTable[1] = SimpleNamespace(
		_configProfileTrigger=SimpleNamespace(_profile=appProfile),
	)
	manager.update()
	assert stack(conf) == ["App", "Root"]


def test_triggersDisabled(manager, page, conf):
	page.root.configProfile = "Root"
	conf.profileTriggersEnabled = False
	manager.update()
	assert stack(conf) == []
	assert manager._applied == []


def test_triggersReEnabled(manager, conf):
	conf.profileTriggersEnabled = False
	manager.onConfigProfileSwitch()
	assert not callAfterQueue
	conf.profileTriggersEnabled = True
	manager.onConfigProfileSwitch()
	manager._updatePending = False
	manager.onConfigProfileSwitch()
	assert len(callAfterQueue) == 1


def test_failingProfileNotApplied(manager, page, conf, monkeypatch):
	page.root.configProfile = "Root"
	page.root.ruleManager.results = [makeResult(page.root, "Zone", 0, 10)]
	monkeypatch.setattr(conf, "_nvdaProfiles", ["Root", "Zone"])
	getProfile = conf._getProfile

	def flakyGetProfile(name):
		if name == "Root":
			raise OSError("unreadable")
		return getProfile(name)

	monkeypatch.setattr(conf, "_getProfile", flakyGetProfile)
	manager.update()
	assert stack(conf) == ["Zone"]
	assert [trigger.profileName for trigger in manager._applied] == ["Zone"]


def test_onConfigReset(profiles, manager, page, conf):
	ours = profiles.WebModuleProfileTrigger("Root")
	theirs = object()
	conf._suspendedTriggers = {ours: "enter", theirs: "enter"}
	manager._applied.append(ours)
	profiles._failedProfiles.add("Root")
	manager.onConfigReset()
	assert conf._suspendedTriggers == {theirs: "enter"}
	assert manager._applied == []
	assert not profiles._failedProfiles
	assert len(callAfterQueue) == 1


def test_onWebModulesReset(manager, page):
	manager._interval = (weakref.ref(page.ti), float("-inf"), float("inf"))
	manager.onWebModulesReset()
	assert manager._interval is None
	assert len(callAfterQueue) == 1


# Embedded profiles


@pytest.fixture
def embedded(manager, page, conf):
	page.root.profilesData["quiet"] = dict(EMBEDDED_DATA)
	page.root.configProfile = "quiet"
	manager.update()
	name = embeddedName("Root", "quiet")
	return SimpleNamespace(name=name, profile=conf._profileCache[name])


def test_embeddedProfileApplied(embedded, manager, conf):
	assert stack(conf) == [embedded.name]
	assert embedded.profile["speech"]["rate"] == "40"
	assert embedded.name in manager._embedded


def test_embeddedPrecedesNvdaProfileOfSameName(manager, page, conf):
	page.root.profilesData["Root"] = {}
	page.root.configProfile = "Root"
	manager.update()
	assert stack(conf) == [embeddedName("Root", "Root")]


def test_unchangedEmbeddedProfileReused(embedded, manager, conf):
	manager.update()
	assert conf._profileCache[embedded.name] is embedded.profile
	assert conf.profiles[-1] is embedded.profile


def test_changedEmbeddedProfileRebuiltAndReentered(embedded, manager, page, conf):
	page.root.profilesData["quiet"] = {"speech": {"rate": "80"}}
	manager.update()
	rebuilt = conf._profileCache[embedded.name]
	assert rebuilt is not embedded.profile
	assert conf.profiles[1:] == [rebuilt]
	assert conf.profiles[-1] is rebuilt


def test_dirtyEmbeddedProfileNotRebuilt(embedded, manager, page, conf):
	conf._dirtyProfiles.add(embedded.name)
	page.root.profilesData["quiet"] = {"speech": {"rate": "80"}}
	manager.update()
	assert conf._profileCache[embedded.name] is embedded.profile


def test_invalidEmbeddedProfile(manager, page, conf, modules, monkeypatch, caplog):
	def fail(profile, validator, writeToDisk):
		raise ValueError("bad schema")

	monkeypatch.setattr(modules.config.profileUpgrader, "upgrade", fail)
	page.root.profilesData["broken"] = {"x": "y"}
	page.root.configProfile = "broken"
	manager.update()
	manager.update()
	assert stack(conf) == []
	assert caplog.text.count("Invalid embedded profile 'broken'") == 1


def test_unusedEmbeddedProfileReleased(embedded, manager, page, conf):
	page.root.configProfile = None
	manager.update()
	assert stack(conf) == []
	assert embedded.name not in conf._profileCache
	assert embedded.name not in manager._embedded


def test_dirtyEmbeddedProfileNotReleased(embedded, manager, page, conf):
	conf._dirtyProfiles.add(embedded.name)
	page.root.configProfile = None
	manager.update()
	assert conf._profileCache[embedded.name] is embedded.profile


def test_popDirtyEmbeddedProfileData(embedded, manager, page, conf):
	assert manager.popDirtyEmbeddedProfileData(page.root, "quiet") is None
	embedded.profile["speech"]["rate"] = "90"
	conf._dirtyProfiles.add(embedded.name)
	assert manager.popDirtyEmbeddedProfileData(page.root, "quiet") == {
		"speech": {"rate": "90"},
		"schemaVersion": 13,
	}
	assert embedded.name not in conf._dirtyProfiles
	assert manager.popDirtyEmbeddedProfileData(page.root, "quiet") is None


def test_profilesDialogListsActiveEmbeddedProfiles(embedded, conf):
	dialog = FakeProfilesDialog()
	assert embedded.name in dialog.listed
	assert embedded.name not in list(conf.listProfiles())


@pytest.fixture
def webModuleHandler(monkeypatch):
	"""Stubs of the functions of `webModuleHandler` used to persist embedded profiles."""
	pkg = sys.modules["webAccess.webModuleHandler"]
	state = SimpleNamespace(webModule=None, editable=None, saveResult=True, saved=[], catalogRefreshed=0)

	def getEditableWebModule(webModule, prompt=True):
		assert prompt is False
		return state.editable

	def save(webModule, prompt=True, reload=True):
		state.saved.append(webModule)
		return state.saveResult

	def getCatalog(refresh=False):
		state.catalogRefreshed += refresh

	for name, func in {
		"getWebModule": lambda name: state.webModule,
		"getEditableWebModule": getEditableWebModule,
		"save": save,
		"getCatalog": getCatalog,
	}.items():
		monkeypatch.setattr(pkg, name, func, raising=False)
	return state


class EditableWebModule(FakeWebModule):
	def __init__(self, name, profilesData, layerCount=1):
		super().__init__(name, profilesData=profilesData)
		self.layers = [None] * layerCount

	def setProfileData(self, key, data):
		self.profilesData[key] = data
		self.layers.append(None)


@pytest.fixture
def dirtyEmbedded(embedded, manager, page, conf, webModuleHandler, monkeypatch):
	synced = []
	monkeypatch.setattr(manager, "_syncRunningWebModules", lambda name, source: synced.append((name, source)))
	embedded.profile["speech"]["rate"] = "90"
	conf._dirtyProfiles.add(embedded.name)
	webModuleHandler.webModule = EditableWebModule("Root", page.root.profilesData)
	webModuleHandler.editable = EditableWebModule("Root", dict(page.root.profilesData))
	embedded.synced = synced
	return embedded


def test_saveEmbeddedProfile(dirtyEmbedded, manager, conf, webModuleHandler):
	manager.onPreConfigSave()
	editable = webModuleHandler.editable
	assert editable.profilesData["quiet"] == {"speech": {"rate": "90"}, "schemaVersion": 13}
	assert webModuleHandler.saved == [editable]
	# A layer has been created: the catalog is refreshed
	assert webModuleHandler.catalogRefreshed == 1
	assert dirtyEmbedded.synced == [("Root", editable)]
	assert dirtyEmbedded.name not in conf._dirtyProfiles
	assert manager._embedded[dirtyEmbedded.name].source == editable.profilesData["quiet"]
	manager.onPostConfigSave()
	assert dirtyEmbedded.name not in conf._dirtyProfiles


def test_saveEmbeddedProfileWithoutWritingToDisk(dirtyEmbedded, manager, conf, modules, monkeypatch):
	monkeypatch.setattr(modules.nvdaState, "shouldWriteToDisk", lambda: False)
	manager.onPreConfigSave()
	assert dirtyEmbedded.name in conf._dirtyProfiles


@pytest.mark.parametrize("failure", ["notEditable", "saveFailed", "error"])
def test_unsavedEmbeddedProfileKeptDirty(dirtyEmbedded, manager, page, conf, webModuleHandler, failure):
	if failure == "notEditable":
		webModuleHandler.editable = None
	elif failure == "saveFailed":
		webModuleHandler.saveResult = False
	else:
		webModuleHandler.webModule = SimpleNamespace(getProfileData=None)
	manager.onPreConfigSave()
	# Not written by NVDA to a file
	assert dirtyEmbedded.name not in conf._dirtyProfiles
	assert not dirtyEmbedded.synced
	# Neither released nor rebuilt meanwhile
	page.root.configProfile = None
	manager.update()
	assert conf._profileCache[dirtyEmbedded.name] is dirtyEmbedded.profile
	manager.onPostConfigSave()
	assert dirtyEmbedded.name in conf._dirtyProfiles
	assert manager.popDirtyEmbeddedProfileData(page.root, "quiet")["speech"] == {"rate": "90"}


def test_embeddedProfileNoLongerDefinedIsDiscarded(dirtyEmbedded, manager, conf, webModuleHandler, caplog):
	webModuleHandler.webModule = FakeWebModule("Root")
	manager.saveEmbeddedProfiles()
	assert "discarded" in caplog.text
	assert webModuleHandler.saved == []
	manager.onPostConfigSave()
	assert dirtyEmbedded.name not in conf._dirtyProfiles


def test_saveOnlyGivenEmbeddedProfiles(dirtyEmbedded, manager, conf, webModuleHandler):
	manager.saveEmbeddedProfiles(("other",))
	assert webModuleHandler.saved == []
	assert dirtyEmbedded.name in conf._dirtyProfiles


class Layer:
	def __init__(self, name, data, dirty=False):
		self.name = name
		self.data = data
		self.dirty = dirty
		self.storeRef = f"ref-{name}"


class RunningWebModule:
	def __init__(self, name, layers=(), subModules=()):
		self.name = name
		self.layers = list(layers)
		self.loaded = []
		self.ruleManager = SimpleNamespace(subModules=SimpleNamespace(all=lambda: list(subModules)))

	def getLayer(self, name):
		return next((layer for layer in self.layers if layer.name == name), None)

	def load(self, name, data=None, storeRef=None):
		self.loaded.append((name, data, storeRef))


def test_syncRunningWebModules(manager, modules, monkeypatch):
	source = RunningWebModule(
		"Root",
		[
			Layer("addon", {}),
			Layer("user", {"Profiles": {"quiet": {"speech": {"rate": "90"}}}}),
		],
	)
	userLayer = Layer("user", {"Profiles": {"quiet": {}}, "Rules": {}}, dirty=True)
	addonLayer = Layer("addon", {"Profiles": {"old": {}}})
	nested = RunningWebModule("Root", [Layer("addon", {}), Layer("user", {}, dirty=True)])
	running = RunningWebModule("Root", [addonLayer], subModules=[RunningWebModule("Other"), nested])
	catalogOnly = RunningWebModule("Root", [userLayer])
	ti = WebAccessBmdti(running)
	ti.webAccess.loadedRootWebModule = running
	monkeypatch.setattr(sys.modules["treeInterceptorHandler"], "runningTable", {ti, object()})
	monkeypatch.setattr(
		sys.modules["webAccess.webModuleHandler"],
		"_webModules",
		[catalogOnly, running],
		raising=False,
	)
	manager._syncRunningWebModules("Root", source)
	# Missing layers are loaded
	assert running.loaded == [("user", source.layers[1].data, "ref-user")]
	assert running.loaded[0][1] is not source.layers[1].data
	# Existing layers get the profiles of the source, other data untouched
	assert "Profiles" not in addonLayer.data
	assert userLayer.data == {"Profiles": {"quiet": {"speech": {"rate": "90"}}}, "Rules": {}}
	assert not userLayer.dirty
	assert nested.layers[1].data["Profiles"] == {"quiet": {"speech": {"rate": "90"}}}


def test_terminateRemovesEmbeddedProfiles(embedded, manager, conf, modules):
	other = FakeProfile("Other")
	conf.profiles.append(other)
	manager.terminate()
	assert conf.profiles[1:] == [other]
	assert embedded.name not in conf._profileCache
	assert manager._embedded == {}


def test_terminateSavesEmbeddedProfilesOnExit(dirtyEmbedded, manager, conf, webModuleHandler):
	conf.saveConfigurationOnExit = True
	manager.terminate()
	assert webModuleHandler.saved == [webModuleHandler.editable]


def test_terminateDuringShutdownKeepsStack(embedded, manager, conf, modules, monkeypatch):
	monkeypatch.setattr(modules.core, "_hasShutdownBeenTriggered", True, raising=False)
	manager.terminate()
	assert stack(conf) == [embedded.name]
	assert embedded.name not in conf._profileCache
