# tests/unit/test_webModule.py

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

"""Tests for `WebModule` and `WebModuleDataLayer`: data layers, layered properties, load and dump."""

import logging
import sys
from copy import deepcopy
from types import SimpleNamespace

import pytest

ADDON_REF = ("addons", "someAddon", "Test.json")
SCRATCHPAD_REF = ("scratchpad", "Test.json")
USER_REF = ("userConfig", "Test.json")

RULE = {
	"name": "Home",
	"type": "marker",
	"comment": "Main heading",
	"gestures": {"kb:control+h": ("normal", "moveto")},
	"criteria": [{"selector": {"role": "1"}}],
	"properties": {"autoAction": "moveto"},
}

INVALID_RULE = {"name": "Bad", "type": "marker", "unexpected": True, "criteria": [{"selector": {}}]}


@pytest.fixture(scope="module")
def webModuleMod(stubs, ruleHandler):
	"""The `webModule` module, with `dataRecovery` loaded for `WebModule.load`."""
	stubs.add("NVDAState", {"shouldWriteToDisk": lambda: True})
	stubs.add(
		"logHandler",
		{"log": sys.modules["logHandler"].log, "getCodePath": lambda frame: "test"},
		replace=True,
	)
	mod = stubs.load("webAccess.webModuleHandler.webModule", "webModuleHandler/webModule.py")
	stubs.load(
		"webAccess.webModuleHandler.dataRecovery",
		"webModuleHandler/dataRecovery",
		package=True,
	)
	return mod


@pytest.fixture
def dataRecovery(webModuleMod):
	return sys.modules["webAccess.webModuleHandler.dataRecovery"]


@pytest.fixture
def conf(webModuleMod, monkeypatch):
	"""The add-on configuration, writable by default."""
	section = {"disableUserConfig": False, "devMode": False, "writeInAddons": False}
	monkeypatch.setitem(webModuleMod.config.conf, "webAccess", section)
	monkeypatch.setattr(webModuleMod.NVDAState, "shouldWriteToDisk", lambda: True)
	return section


@pytest.fixture
def WebModule(webModuleMod, conf):
	return webModuleMod.WebModule


def makeData(name="Test", rules=None, profiles=None, formatVersion=None, **attrs):
	data = {
		"formatVersion": formatVersion or "0.18-dev",
		"WebModule": {"name": name, **attrs},
	}
	if rules is not None:
		data["Rules"] = rules
	if profiles is not None:
		data["Profiles"] = profiles
	return data


def layerNames(webModule):
	return [layer.name for layer in webModule.layers]


class TestVersions:
	def test_formatVersionIsTheLastDataRecoveryStep(self, webModuleMod, dataRecovery):
		data = {"formatVersion": "0.12-dev", "WebModule": {"name": "Test"}}
		dataRecovery.recover(data)
		assert data["formatVersion"] == webModuleMod.WebModule.FORMAT_VERSION_STR

	def test_apiVersionBounds(self, webModuleMod):
		WebModule = webModuleMod.WebModule
		assert WebModule.MIN_API_VERSION <= WebModule.API_VERSION

	def test_invalidApiVersionIsAnInvalidVersion(self, webModuleMod):
		from webAccess.lib.packaging import version

		with pytest.raises(version.InvalidVersion):
			raise webModuleMod.InvalidApiVersion("0.1")
		assert issubclass(webModuleMod.InvalidApiVersion, ValueError)


class TestReadOnly:
	@pytest.mark.parametrize(
		("storeRef", "settings", "expected"),
		[
			pytest.param(None, {}, False, id="unsaved"),
			pytest.param(USER_REF, {}, False, id="userConfig"),
			pytest.param(USER_REF, {"disableUserConfig": True}, True, id="userConfigDisabled"),
			pytest.param(SCRATCHPAD_REF, {}, True, id="scratchpadWithoutDevMode"),
			pytest.param(SCRATCHPAD_REF, {"devMode": True}, False, id="scratchpadInDevMode"),
			pytest.param(ADDON_REF, {"devMode": True}, True, id="addonInDevMode"),
			pytest.param(ADDON_REF, {"writeInAddons": True}, True, id="addonWriteWithoutDevMode"),
			pytest.param(
				ADDON_REF,
				{"devMode": True, "writeInAddons": True},
				False,
				id="addonWriteInDevMode",
			),
			pytest.param(("otherStore", "x"), {}, False, id="unknownStore"),
		],
	)
	def test_readOnlyDependsOnStoreAndSettings(self, webModuleMod, conf, storeRef, settings, expected):
		conf.update(settings)
		layer = webModuleMod.WebModuleDataLayer("layer", makeData(), storeRef)
		assert layer.readOnly is expected

	def test_readOnlyWhenNotWritingToDisk(self, webModuleMod, conf, monkeypatch):
		monkeypatch.setattr(webModuleMod.NVDAState, "shouldWriteToDisk", lambda: False)
		layer = webModuleMod.WebModuleDataLayer("user", makeData(), USER_REF)
		assert layer.readOnly is True

	def test_malformedStoreRefIsReadOnly(self, webModuleMod, conf, caplog):
		layer = webModuleMod.WebModuleDataLayer("layer", makeData(), "notATuple")
		with caplog.at_level(logging.ERROR):
			assert layer.readOnly is True
		assert "Unhandled storeRef format" in caplog.text

	def test_explicitReadOnlyOverridesStore(self, webModuleMod, conf):
		layer = webModuleMod.WebModuleDataLayer("user", makeData(), USER_REF, readOnly=True)
		assert layer.readOnly is True
		assert layer.dirty is False

	@pytest.mark.parametrize(
		"source",
		[
			pytest.param({"data": makeData(), "storeRef": USER_REF}, id="data"),
			pytest.param({"storeRef": USER_REF}, id="store"),
			pytest.param({}, id="new"),
		],
	)
	@pytest.mark.parametrize("readOnly", [True, False])
	def test_loadPassesReadOnlyToTheLayer(self, WebModule, webModuleMod, conf, monkeypatch, source, readOnly):
		monkeypatch.setattr(
			sys.modules["webAccess.webModuleHandler"],
			"store",
			SimpleNamespace(getData=lambda ref: webModuleMod.WebModuleDataLayer(None, makeData(), ref)),
			raising=False,
		)
		# The opposite of the requested value, would the store decide
		conf["disableUserConfig"] = not readOnly
		webModule = WebModule()
		webModule.load("user", readOnly=readOnly, **deepcopy(source))
		assert webModule.getLayer("user").readOnly is readOnly

	def test_onlyTheTopLayerIsWritable(self, WebModule, conf):
		webModule = WebModule()
		assert webModule.isReadOnly()
		webModule.load("addon", data=makeData(), storeRef=ADDON_REF)
		webModule.load("user", data=makeData(), storeRef=USER_REF)
		assert webModule.getWritableLayer().name == "user"
		assert not webModule.isReadOnly()
		conf["disableUserConfig"] = True
		# The add-on layer below is never returned in place of a read-only top layer
		assert webModule.isReadOnly()
		with pytest.raises(LookupError):
			webModule.getWritableLayer()
		with pytest.raises(LookupError):
			webModule.name = "Renamed"


class TestLayeredProperties:
	@pytest.fixture
	def webModule(self, WebModule):
		webModule = WebModule()
		webModule.load(
			"addon",
			data=makeData(name="Addon", url=["example.com"], windowTitle="Addon window", help="# Addon"),
			storeRef=ADDON_REF,
		)
		return webModule

	def test_singleLayer(self, webModule):
		assert webModule.name == "Addon"
		assert webModule.url == ["example.com"]
		assert webModule.windowTitle == "Addon window"
		assert webModule.help == "# Addon"
		assert webModule.configProfile is None
		assert repr(webModule) == "WebModule Addon"

	def test_noLayer(self, WebModule):
		webModule = WebModule()
		assert webModule.name is None
		assert repr(webModule) == "WebModule <noName>"
		with pytest.raises(LookupError):
			webModule._getLayeredProperty("name", raiseIfMissing=True)

	def test_higherLayersTakePrecedence(self, webModule):
		webModule.load(
			"scratchpad",
			data=makeData(name="Scratchpad", url=["scratchpad.example.com"]),
			storeRef=SCRATCHPAD_REF,
		)
		webModule.load("user", data=makeData(name="User", help="# User"), storeRef=USER_REF)
		assert layerNames(webModule) == ["addon", "scratchpad", "user"]
		assert webModule.name == "User"
		assert webModule.help == "# User"
		# Missing from higher layers: Found below
		assert webModule.url == ["scratchpad.example.com"]
		assert webModule.windowTitle == "Addon window"

	def test_newLayerCopiesTheMatchingData(self, webModule):
		webModule.load("user")
		layer = webModule.getLayer("user")
		assert layer.storeRef is None
		assert layer.data["WebModule"] == {
			"name": "Addon",
			"url": ["example.com"],
			"windowTitle": "Addon window",
			"overrides": {"url": ["example.com"], "windowTitle": "Addon window"},
		}
		assert webModule.url == ["example.com"]

	def test_newFirstLayerHasNoOverrides(self, WebModule):
		webModule = WebModule()
		webModule.load("scratchpad")
		assert webModule.getLayer("scratchpad").data == {"WebModule": {"name": None}}
		webModule.name = "New"
		webModule.url = ["example.com"]
		data = webModule.getLayer("scratchpad").data["WebModule"]
		assert data == {"name": "New", "url": ["example.com"]}

	def test_lowerLayerUpdateTakesPrecedenceOverStaleCopy(self, webModule):
		webModule.load("user")
		# Eg. the add-on is updated with a new URL while the user layer holds a copy of the old one
		webModule.load(
			"addon",
			data=makeData(name="Addon", url=["new.example.com"], windowTitle="Addon window"),
			storeRef=ADDON_REF,
		)
		assert layerNames(webModule) == ["addon", "user"]
		assert webModule.url == ["new.example.com"]

	def test_userValueKeptUntilLowerLayerUpdate(self, webModule):
		webModule.load("user")
		layer = webModule.getLayer("user")
		layer.dirty = False
		webModule.url = ["user.example.com"]
		assert layer.dirty
		assert layer.data["WebModule"]["overrides"]["url"] == ["example.com"]
		assert webModule.url == ["user.example.com"]
		webModule.load(
			"addon",
			data=makeData(name="Addon", url=["new.example.com"]),
			storeRef=ADDON_REF,
		)
		assert webModule.url == ["new.example.com"]

	def test_settingSameValueKeepsLayerClean(self, webModule):
		webModule.load("user")
		layer = webModule.getLayer("user")
		layer.dirty = False
		webModule.url = ["example.com"]
		webModule.windowTitle = "Addon window"
		assert not layer.dirty

	def test_overrideDroppedWhenLowerLayerLacksProperty(self, webModule):
		webModule.load("user")
		layer = webModule.getLayer("user")
		layer.data["WebModule"].setdefault("overrides", {})["help"] = "stale"
		webModule.load("addon", data=makeData(name="Addon"), storeRef=ADDON_REF)
		layer.dirty = False
		webModule.help = "# User"
		assert "help" not in layer.data["WebModule"]["overrides"]
		assert layer.dirty
		assert webModule.help == "# User"

	def test_setterWritesTopLayerOnly(self, webModule):
		webModule.load("user")
		webModule.configProfile = "Profile"
		webModule.name = "Renamed"
		assert webModule.getLayer("addon").data["WebModule"]["name"] == "Addon"
		assert "profile" not in webModule.getLayer("addon").data["WebModule"]
		assert webModule.getLayer("user").data["WebModule"]["profile"] == "Profile"
		assert webModule.name == "Renamed"
		assert webModule.configProfile == "Profile"


class TestLoadAndDump:
	def test_roundTripKeepsEveryField(self, WebModule):
		data = makeData(
			name="Test",
			url=["example.com"],
			windowTitle="Window",
			help="Help",
			profile="Profile",
			futureField={"kept": True},
			rules={"Home": deepcopy(RULE)},
			profiles={"Profile": {"speech": {"rate": 50}}},
		)
		data["FutureSection"] = [1, 2]
		webModule = WebModule()
		webModule.load("user", data=deepcopy(data), storeRef=USER_REF)
		dumped = deepcopy(webModule.dump("user").data)
		assert dumped == data

		reloaded = WebModule()
		reloaded.load("user", data=deepcopy(dumped), storeRef=USER_REF)
		assert reloaded.dump("user").data == dumped
		assert reloaded.equals(webModule)

	def test_dumpUpdatesFormatVersionAndRules(self, WebModule):
		webModule = WebModule()
		webModule.load("user", data=makeData(), storeRef=USER_REF)
		webModule.ruleManager.loadRule("user", "Home", deepcopy(RULE))
		layer = webModule.dump("user")
		assert layer is webModule.getLayer("user")
		assert layer.data["formatVersion"] == WebModule.FORMAT_VERSION_STR
		assert layer.data["Rules"] == {"Home": RULE}

	def test_dumpMissingLayer(self, WebModule):
		webModule = WebModule()
		with pytest.raises(LookupError):
			webModule.dump("user")

	def test_invalidRuleKeptAcrossDump(self, WebModule, caplog):
		webModule = WebModule()
		with caplog.at_level(logging.ERROR):
			webModule.load(
				"user",
				data=makeData(rules={"Home": deepcopy(RULE), "Bad": deepcopy(INVALID_RULE)}),
				storeRef=USER_REF,
			)
		assert "Failed to load rule 'Bad'" in caplog.text
		assert [rule.name for rule in webModule.ruleManager.getRules()] == ["Home"]
		assert webModule.dump("user").data["Rules"] == {"Home": RULE, "Bad": INVALID_RULE}

	def test_olderFormatRecovered(self, WebModule):
		webModule = WebModule()
		webModule.load("user", data=makeData(formatVersion="0.16-dev"), storeRef=USER_REF)
		assert webModule.getLayer("user").data["formatVersion"] == WebModule.FORMAT_VERSION_STR

	def test_newerFormatRefused(self, WebModule, dataRecovery):
		webModule = WebModule()
		with pytest.raises(dataRecovery.NewerFormatVersion):
			webModule.load("user", data=makeData(formatVersion="99.0"), storeRef=USER_REF)
		assert webModule.layers == []

	def test_newerFormatKeepsTheLoadedLayer(self, WebModule, dataRecovery):
		webModule = WebModule()
		webModule.load("user", data=makeData(rules={"Home": deepcopy(RULE)}), storeRef=USER_REF)
		layer = webModule.getLayer("user")
		with pytest.raises(dataRecovery.NewerFormatVersion):
			webModule.load("user", data=makeData(formatVersion="99.0"), storeRef=USER_REF)
		assert webModule.layers == [layer]
		assert [rule.name for rule in webModule.ruleManager.getRules()] == ["Home"]

	def test_loadFromStore(self, WebModule, webModuleMod, monkeypatch):
		data = makeData(name="Stored", formatVersion="0.17-dev", rules={"Home": deepcopy(RULE)})
		requested = []

		def getData(ref):
			requested.append(ref)
			return webModuleMod.WebModuleDataLayer(None, data, ref)

		monkeypatch.setattr(
			sys.modules["webAccess.webModuleHandler"],
			"store",
			SimpleNamespace(getData=getData),
			raising=False,
		)
		webModule = WebModule()
		webModule.load("addon", storeRef=ADDON_REF)
		assert requested == [ADDON_REF]
		layer = webModule.getLayer("addon")
		assert layer.name == "addon"
		assert layer.storeRef == ADDON_REF
		assert data["formatVersion"] == WebModule.FORMAT_VERSION_STR
		assert webModule.name == "Stored"
		assert [rule.name for rule in webModule.ruleManager.getRules()] == ["Home"]

	def test_reloadKeepsLayerPosition(self, WebModule):
		webModule = WebModule()
		webModule.load("addon", data=makeData(rules={"Home": deepcopy(RULE)}), storeRef=ADDON_REF)
		userRule = {**deepcopy(RULE), "comment": "User"}
		webModule.load("user", data=makeData(rules={"Home": userRule}), storeRef=USER_REF)
		webModule.load("addon", data=makeData(rules={"Home": deepcopy(RULE)}), storeRef=ADDON_REF)
		assert layerNames(webModule) == ["addon", "user"]
		assert webModule.ruleManager.resolveRule("Home").layer == "user"

	def test_loadAtIndex(self, WebModule):
		webModule = WebModule()
		webModule.load("user", data=makeData(name="User"), storeRef=USER_REF)
		webModule.load("addon", index=0, data=makeData(name="Addon"), storeRef=ADDON_REF)
		assert layerNames(webModule) == ["addon", "user"]
		assert webModule.name == "User"

	def test_unload(self, WebModule):
		webModule = WebModule()
		webModule.load("addon", data=makeData(rules={"Home": deepcopy(RULE)}), storeRef=ADDON_REF)
		webModule.load("user", data=makeData(), storeRef=USER_REF)
		webModule.unload("addon")
		assert layerNames(webModule) == ["user"]
		assert webModule.ruleManager.getRules() == ()
		with pytest.raises(LookupError):
			webModule.unload("addon")

	def test_getLayer(self, WebModule):
		webModule = WebModule()
		webModule.load("user", data=makeData(), storeRef=USER_REF)
		assert webModule.getLayer("user").storeRef == USER_REF
		assert webModule.getLayer("addon") is None
		with pytest.raises(LookupError):
			webModule.getLayer("addon", raiseIfMissing=True)


class TestEquals:
	def makeWebModule(self, cls, name="Test", refs=(ADDON_REF, USER_REF)):
		webModule = cls()
		for layerName, ref in zip(("addon", "user"), refs, strict=False):
			webModule.load(layerName, data=makeData(name=name), storeRef=ref)
		return webModule

	def test_sameLayers(self, WebModule):
		assert self.makeWebModule(WebModule).equals(self.makeWebModule(WebModule))

	@pytest.mark.parametrize(
		"other",
		[
			pytest.param({"name": "Other"}, id="name"),
			pytest.param({"refs": (ADDON_REF,)}, id="layerCount"),
			pytest.param({"refs": (SCRATCHPAD_REF, USER_REF)}, id="storeRef"),
		],
	)
	def test_differentLayers(self, WebModule, other):
		assert not self.makeWebModule(WebModule).equals(self.makeWebModule(WebModule, **other))

	def test_differentType(self, WebModule):
		class Custom(WebModule):
			pass

		assert not self.makeWebModule(WebModule).equals(self.makeWebModule(Custom))


class TestProfileData:
	@pytest.fixture
	def webModule(self, WebModule):
		webModule = WebModule()
		webModule.load(
			"addon",
			data=makeData(profiles={"A": {"speech": {"rate": 50, "pitch": 40}}, "B": {"x": 1}}),
			storeRef=ADDON_REF,
		)
		webModule.load("user", data=makeData(profiles={"C": {}, "A": {"speech": {"rate": 70}}}))
		return webModule

	def test_keysAcrossLayers(self, webModule):
		assert webModule.getProfileKeys() == ["A", "B", "C"]

	def test_dataMergedAcrossLayers(self, webModule):
		assert webModule.getProfileData("A") == {"speech": {"rate": 70, "pitch": 40}}
		assert webModule.getProfileData("A", layers=webModule.layers[:1]) == {
			"speech": {"rate": 50, "pitch": 40},
		}
		assert webModule.getProfileData("missing") is None

	def test_setStoresOnlyTheDifferences(self, webModule):
		layer = webModule.getLayer("user")
		layer.dirty = False
		webModule.setProfileData("A", {"speech": {"rate": 50, "pitch": 30}})
		assert layer.data["Profiles"]["A"] == {"speech": {"pitch": 30}}
		assert layer.dirty
		assert webModule.getProfileData("A") == {"speech": {"rate": 50, "pitch": 30}}
		layer.dirty = False
		webModule.setProfileData("A", {"speech": {"rate": 50, "pitch": 30}})
		assert not layer.dirty

	def test_setNewProfileOnLayerWithoutProfiles(self, WebModule):
		webModule = WebModule()
		webModule.load("user", data=makeData())
		webModule.setProfileData("New", {"speech": {"rate": 10}})
		assert webModule.getLayer("user").data["Profiles"] == {"New": {"speech": {"rate": 10}}}

	def test_delete(self, webModule):
		layer = webModule.getLayer("user")
		layer.dirty = False
		webModule.deleteProfileData("C")
		assert layer.dirty
		assert webModule.getProfileKeys() == ["A", "B"]
		# Defined in a lower layer only
		with pytest.raises(LookupError):
			webModule.deleteProfileData("B")


class TestNvdaInteractions:
	@pytest.fixture
	def calls(self, webModuleMod, monkeypatch):
		calls = []

		def record(name, result=None):
			def func(*args, **kwargs):
				calls.append((name, *args))
				return result

			return func

		for module, name, result in (
			(webModuleMod.ui, "message", None),
			(webModuleMod.ui, "browseableMessage", None),
			(webModuleMod.speech, "speakSpelling", None),
			(webModuleMod.speech, "speakMessage", None),
			(webModuleMod.speech, "cancelSpeech", None),
			(webModuleMod.api, "copyToClip", True),
		):
			monkeypatch.setattr(module, name, record(name, result), raising=False)
		monkeypatch.setattr(
			webModuleMod,
			"playWebAccessSound",
			record("playWebAccessSound"),
		)
		monkeypatch.setattr(
			webModuleMod.api,
			"getForegroundObject",
			lambda: SimpleNamespace(name="Foreground"),
			raising=False,
		)
		return calls

	@pytest.fixture
	def webModule(self, WebModule):
		webModule = WebModule()
		webModule.load("user", data=makeData(name="Test", help="# Help\n\nSome *help*."))
		return webModule

	def test_pageTitlePrecedence(self, webModule, monkeypatch, calls):
		assert webModule.pageTitle == "Foreground"
		monkeypatch.setattr(webModule.ruleManager, "getPageTitle", lambda: "From rules")
		assert webModule.pageTitle == "From rules"
		webModule.activePageTitle = "Active"
		assert webModule.pageTitle == "Active"

	def test_pageTitleErrorLogged(self, webModule, monkeypatch, calls, caplog):
		def fail():
			raise RuntimeError("boom")

		monkeypatch.setattr(webModule.ruleManager, "getPageTitle", fail)
		monkeypatch.setattr(
			sys.modules["api"],
			"getForegroundObject",
			lambda: SimpleNamespace(name=None),
		)
		with caplog.at_level(logging.ERROR):
			assert webModule.pageTitle == ""
		assert "Error while retrieving page title" in caplog.text

	def test_contextualHelp(self, webModule, calls):
		webModule.script_contextualHelp(None)
		((name, html, title, isHtml),) = calls
		assert name == "browseableMessage"
		assert "<h1>Help</h1>" in html
		assert "<em>help</em>" in html
		assert title == "Contextual Help"
		assert isHtml is True

	def test_contextualHelpMissing(self, WebModule, calls):
		webModule = WebModule()
		webModule.load("user", data=makeData())
		webModule.script_contextualHelp(None)
		assert calls == [("message", "No contextual help available.")]

	@pytest.mark.parametrize(
		("repeatCount", "expected"),
		[
			pytest.param(0, ("message", "Active"), id="speak"),
			pytest.param(1, ("speakSpelling", "Active"), id="spell"),
			pytest.param(2, ("message", "Active copied to clipboard"), id="copy"),
		],
	)
	def test_title(self, webModule, webModuleMod, monkeypatch, calls, repeatCount, expected):
		monkeypatch.setattr(
			webModuleMod.scriptHandler,
			"getLastScriptRepeatCount",
			lambda: repeatCount,
			raising=False,
		)
		webModule.activePageTitle = "Active"
		webModule.script_title(None)
		assert calls[-1] == expected

	def test_sayWebModuleName(self, webModule, calls):
		webModule.script_sayWebModuleName(None)
		assert calls == [("message", "Current web module is: Test")]

	def test_pageChanged(self, webModule, calls):
		webModule.event_webModule_pageChanged("New page", None)
		assert calls == [
			("cancelSpeech",),
			("playWebAccessSound", "pageChanged"),
			("speakMessage", "New page"),
		]

	@pytest.mark.parametrize(
		("role", "propagated"),
		[("DOCUMENT", False), ("FRAME", False), ("INTERNALFRAME", False), ("BUTTON", True)],
	)
	def test_gainFocusIgnoresDocuments(self, webModule, webModuleMod, role, propagated):
		nextHandler = []
		obj = SimpleNamespace(role=getattr(webModuleMod.controlTypes.Role, role))
		webModule.event_webModule_gainFocus(obj, lambda: nextHandler.append(True))
		assert bool(nextHandler) is propagated

	def test_loseFocus(self, webModule, calls):
		nextHandler = []
		webModule.event_webModule_loseFocus(None, lambda: nextHandler.append(True))
		assert calls == [("playWebAccessSound", "webAppLoseFocus")]
		assert nextHandler == [True]

	def test_terminateReleasesProfiles(self, webModule, monkeypatch):
		calls = []
		fakeProfiles = SimpleNamespace(
			releaseProfiles=lambda webModule: calls.append(("release", webModule)),
			requestUpdate=lambda: calls.append(("update",)),
			pushProfile=lambda webModule, ref: ("handle", webModule, ref),
		)
		monkeypatch.setitem(sys.modules, "webAccess.profiles", fakeProfiles)
		monkeypatch.setattr(sys.modules["webAccess"], "profiles", fakeProfiles, raising=False)
		assert webModule.pushProfile("P") == ("handle", webModule, "P")
		webModule.requestProfileUpdate()
		ruleManager = webModule.ruleManager
		webModule.terminate()
		assert calls == [("update",), ("release", webModule), ("update",)]
		assert ruleManager.webModule is None
