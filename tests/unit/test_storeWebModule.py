# tests/unit/test_storeWebModule.py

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

"""Tests for the storage of web modules in JSON files: `store.webModule`."""

import json
import logging
import os
from contextlib import contextmanager
from tempfile import NamedTemporaryFile
from types import SimpleNamespace

import pytest
from webAccess.store import DuplicateRefError, MalformedRefError, UnknownRefError


@contextmanager
def faultTolerantFile(name):
	"""Mimics `fileUtils.FaultTolerantFile` of NVDA: write to a temporary file, then replace."""
	if not isinstance(name, str):
		raise TypeError("name must be an unicode string")
	dirpath, filename = os.path.split(name)
	with NamedTemporaryFile(dir=dirpath, prefix=filename, suffix=".tmp", delete=False) as f:
		yield f
		f.flush()
		os.fsync(f)
		f.close()
		os.replace(f.name, name)


class FakeDataLayer:
	"""Mimics `webModuleHandler.webModule.WebModuleDataLayer`."""

	def __init__(self, name, data, storeRef, readOnly=None):
		self.name = name
		self.data = data
		self.storeRef = storeRef
		self.dirty = False


class FakeWebModule:
	"""Mimics `webModuleHandler.webModule.WebModule`, loading its layers from `store`."""

	store = None

	def __init__(self):
		self.layers = []

	@property
	def name(self):
		for layer in reversed(self.layers):
			name = layer.data["WebModule"].get("name")
			if name:
				return name

	def load(self, layerName, data=None, storeRef=None):
		if storeRef is not None:
			layer = self.store.getData(storeRef)
			layer.name = layerName
		else:
			layer = FakeDataLayer(layerName, data, None)
		self.layers.append(layer)

	def getLayer(self, layerName, raiseIfMissing=False):
		for layer in self.layers:
			if layer.name == layerName:
				return layer
		if raiseIfMissing:
			raise LookupError(layerName)
		return None

	def dump(self, layerName):
		return self.getLayer(layerName, raiseIfMissing=True)


@pytest.fixture(scope="module")
def mods(stubs):
	config = stubs.add("config", {"conf": {}}, package=True, replace=True)
	globalVars = stubs.add("globalVars", replace=True)
	NVDAState = stubs.add("NVDAState", replace=True)
	stubs.add("fileUtils", {"FaultTolerantFile": faultTolerantFile}, replace=True)
	stubs.add(
		"webAccess.webModuleHandler",
		{"WebModule": FakeWebModule, "getWebModuleFactory": lambda name: FakeWebModule},
		package=True,
		replace=True,
	)
	stubs.add(
		"webAccess.webModuleHandler.webModule",
		{"WebModuleDataLayer": FakeDataLayer},
		replace=True,
	)
	addons = stubs.load("webAccess.store.addons", "store/addons.py")
	return SimpleNamespace(
		config=config,
		globalVars=globalVars,
		NVDAState=NVDAState,
		addons=addons,
		webModule=stubs.load("webAccess.store.webModule", "store/webModule.py"),
	)


@pytest.fixture
def env(mods, tmp_path, monkeypatch):
	"""A user configuration, a scratchpad and add-ons in `tmp_path`, with editable settings."""
	conf = {
		"webAccess": {"devMode": False, "disableUserConfig": False, "writeInAddons": False},
		"development": {"enableScratchpadDir": True},
	}
	configPath = tmp_path / "config"
	scratchpadPath = configPath / "scratchpad"
	appArgs = SimpleNamespace(configPath=str(configPath), secure=False, launcher=False)
	addons = []
	monkeypatch.setattr(mods.config, "conf", conf, raising=False)
	monkeypatch.setattr(
		mods.config,
		"getScratchpadDir",
		lambda ensureExists=False: str(scratchpadPath),
		raising=False,
	)
	monkeypatch.setattr(mods.globalVars, "appArgs", appArgs, raising=False)
	monkeypatch.setattr(
		mods.NVDAState,
		"shouldWriteToDisk",
		lambda: not (appArgs.secure or appArgs.launcher),
		raising=False,
	)
	monkeypatch.setattr(
		mods.addons.addonHandler,
		"getAvailableAddons",
		lambda: iter(addons),
		raising=False,
	)

	def addAddon(name):
		path = tmp_path / "addons" / name
		addons.append(SimpleNamespace(name=name, path=str(path), isRunning=True, isPendingInstall=False))
		return path / "webModules"

	return SimpleNamespace(
		conf=conf["webAccess"],
		development=conf["development"],
		appArgs=appArgs,
		userDir=configPath / "webModules",
		scratchpadDir=scratchpadPath / "webModules",
		addAddon=addAddon,
	)


def makeData(name, **props):
	return {"formatVersion": "0.18-dev", "WebModule": {"name": name, **props}, "Rules": {}}


def writeModule(dirPath, name, data=None, fileName=None):
	dirPath.mkdir(parents=True, exist_ok=True)
	path = dirPath / f"{fileName or name}.json"
	path.write_text(json.dumps(makeData(name) if data is None else data), encoding="utf-8")
	return path


def readModule(path):
	return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture
def caseInsensitiveFs(tmp_path):
	probe = tmp_path / "Probe"
	probe.touch()
	isCaseInsensitive = (tmp_path / "probe").exists()
	probe.unlink()
	if not isCaseInsensitive:
		pytest.skip("Case-sensitive file system")


# WebModuleJsonFileDataStore


@pytest.fixture
def jsonStore(mods, env):
	return mods.webModule.WebModuleJsonFileDataStore(name="userConfig", basePath=env.appArgs.configPath)


@pytest.mark.parametrize("name", ["Example", "Été à Noël", "日本語", "a-b_c (2)"])
def test_json_createGetRoundTrip(jsonStore, env, name):
	data = makeData(name, url=["https://example.com/é"], windowTitle="Titre ✓")
	layer = FakeDataLayer("user", data, None)
	assert jsonStore.create(layer) == name
	assert layer.storeRef == name
	path = env.userDir / f"{name}.json"
	assert readModule(path) == data
	assert jsonStore.get(name).data == data
	assert [ref for ref, meta in jsonStore.catalog()] == [name]
	assert not [f for f in os.listdir(env.userDir) if f != path.name], "temporary file left"


def test_json_readsFileWithBom(jsonStore, env):
	env.userDir.mkdir(parents=True)
	(env.userDir / "Bom.json").write_text(json.dumps(makeData("Bom")), encoding="utf-8-sig")
	assert jsonStore.get("Bom").data == makeData("Bom")


@pytest.mark.parametrize("name", ["", "a/b", "..\\x", "CON", "a:b", "trailing."])
def test_json_createRejectsInvalidName(jsonStore, env, name):
	with pytest.raises(MalformedRefError):
		jsonStore.create(FakeDataLayer("user", makeData(name), None))
	assert not env.userDir.exists() or not os.listdir(env.userDir)


def test_json_createRefusesOverwriteUnlessForced(jsonStore, env):
	path = writeModule(env.userDir, "Mod", makeData("Mod", url=["old"]))
	with pytest.raises(DuplicateRefError):
		jsonStore.create(FakeDataLayer("user", makeData("Mod", url=["new"]), None))
	assert readModule(path)["WebModule"]["url"] == ["old"]
	jsonStore.create(FakeDataLayer("user", makeData("Mod", url=["new"]), None), force=True)
	assert readModule(path)["WebModule"]["url"] == ["new"]


def test_json_createRefusesNameDifferingOnlyByCase(jsonStore, env, caseInsensitiveFs):
	path = writeModule(env.userDir, "Mod")
	with pytest.raises(DuplicateRefError):
		jsonStore.create(FakeDataLayer("user", makeData("MOD"), None))
	assert readModule(path) == makeData("Mod")


def test_json_newPathWithNullCharacterIsMalformed(jsonStore, env):
	env.userDir.mkdir(parents=True)
	with pytest.raises(MalformedRefError):
		jsonStore.getCheckedPath("a\0b", new=True)


def test_json_getErrors(jsonStore, env):
	env.userDir.mkdir(parents=True)
	(env.userDir / "Dir.json").mkdir()
	with pytest.raises(UnknownRefError):
		jsonStore.get("Missing")
	with pytest.raises(MalformedRefError):
		jsonStore.get("../config/x")
	with pytest.raises(FileExistsError):
		jsonStore.get("Dir")


def test_json_catalogMeta(jsonStore, env):
	writeModule(
		env.userDir,
		"Full",
		makeData("Full", url=["u"], windowTitle="t", overrides={"url": ["v"]}, help="h"),
	)
	writeModule(env.userDir, "Legacy", {"WebApp": {"name": "Legacy", "url": ["l"]}})
	writeModule(env.userDir, "Empty", makeData("Empty", url=[], windowTitle=""))
	assert dict(jsonStore.catalog()) == {
		"Full": {"name": "Full", "url": ["u"], "windowTitle": "t", "overrides": {"url": ["v"]}},
		"Legacy": {"name": "Legacy", "url": ["l"]},
		"Empty": {"name": "Empty"},
	}


def test_json_catalogIgnoresOtherEntries(jsonStore, env):
	writeModule(env.userDir, "Mod")
	(env.userDir / "notes.txt").write_text("x")
	(env.userDir / "Mod.json1234.tmp").write_text("{")
	(env.userDir / "Folder.json").mkdir()
	assert [ref for ref, meta in jsonStore.catalog()] == ["Mod"]


@pytest.mark.parametrize("extension", [".JSON", ".Json"])
def test_json_extensionInAnyCase(jsonStore, env, extension):
	writeModule(env.userDir, "Mod").rename(env.userDir / f"Mod{extension}")
	assert [ref for ref, meta in jsonStore.catalog()] == ["Mod"]
	layer = jsonStore.get("Mod")
	assert layer.data == makeData("Mod")
	layer.data["WebModule"]["url"] = ["new"]
	jsonStore.update(layer)
	(fileName,) = os.listdir(env.userDir)
	assert fileName.lower() == "mod.json"
	assert readModule(env.userDir / fileName)["WebModule"]["url"] == ["new"]
	with pytest.raises(DuplicateRefError):
		jsonStore.create(FakeDataLayer("user", makeData("Mod"), None))
	layer.data["WebModule"]["name"] = "Renamed"
	jsonStore.update(layer)
	assert os.listdir(env.userDir) == ["Renamed.json"]
	jsonStore.delete(jsonStore.get("Renamed"))
	assert os.listdir(env.userDir) == []


def test_json_extensionInAnyCaseDelete(jsonStore, env):
	writeModule(env.userDir, "Keep")
	writeModule(env.userDir, "Mod").rename(env.userDir / "Mod.JSON")
	jsonStore.delete(None, ref="Mod")
	assert os.listdir(env.userDir) == ["Keep.json"]


def test_json_catalogWithoutDirectory(jsonStore):
	assert list(jsonStore.catalog()) == []


CORRUPT_CONTENTS = [
	pytest.param(b"{", id="truncated"),
	pytest.param(b"", id="empty"),
	pytest.param(b"[]", id="notAnObject"),
	pytest.param(b'{"WebModule": []}', id="badWebModule"),
	pytest.param(b"\xff\xfe\x00garbage", id="notUtf8"),
]


@pytest.mark.parametrize("content", CORRUPT_CONTENTS)
def test_json_catalogSkipsCorruptFile(jsonStore, env, caplog, content):
	writeModule(env.userDir, "A")
	(env.userDir / "Bad.json").write_bytes(content)
	writeModule(env.userDir, "Z")
	errors = [("previous", None)]
	assert sorted(ref for ref, meta in jsonStore.catalog(errors=errors)) == ["A", "Z"]
	assert [ref for ref, excInfo in errors] == ["previous", "Bad"]
	with caplog.at_level(logging.ERROR):
		assert sorted(ref for ref, meta in jsonStore.catalog()) == ["A", "Z"]
	assert "ref=Bad" in caplog.text


def test_json_catalogReportsCorruptFileInEmptyErrorsList(jsonStore, env):
	writeModule(env.userDir, "A")
	(env.userDir / "Bad.json").write_bytes(b"{")
	errors = []
	list(jsonStore.catalog(errors=errors))
	assert [ref for ref, excInfo in errors] == ["Bad"]


def test_json_updateInPlace(jsonStore, env):
	path = writeModule(env.userDir, "Mod")
	layer = jsonStore.get("Mod")
	layer.data["WebModule"]["url"] = ["new"]
	jsonStore.update(layer)
	assert readModule(path)["WebModule"]["url"] == ["new"]
	assert layer.storeRef == "Mod"


def test_json_updateRenames(jsonStore, env):
	writeModule(env.userDir, "Old")
	layer = jsonStore.get("Old")
	layer.storeRef = ("userConfig", "Old")
	layer.data["WebModule"]["name"] = "Nouveau é"
	jsonStore.update(layer)
	assert sorted(os.listdir(env.userDir)) == ["Nouveau é.json"]
	assert readModule(env.userDir / "Nouveau é.json")["WebModule"]["name"] == "Nouveau é"
	assert layer.storeRef == ("userConfig", "Nouveau é")


def test_json_updateRenameRefusesOverwriteUnlessForced(jsonStore, env):
	writeModule(env.userDir, "Old")
	other = writeModule(env.userDir, "Other", makeData("Other", url=["kept"]))
	layer = jsonStore.get("Old")
	layer.data["WebModule"]["name"] = "Other"
	with pytest.raises(DuplicateRefError):
		jsonStore.update(layer)
	assert sorted(os.listdir(env.userDir)) == ["Old.json", "Other.json"]
	assert readModule(other)["WebModule"]["url"] == ["kept"]
	assert layer.storeRef == "Old"
	jsonStore.update(layer, force=True)
	assert os.listdir(env.userDir) == ["Other.json"]
	assert "url" not in readModule(other)["WebModule"]


def test_json_updateRenameToInvalidName(jsonStore, env):
	path = writeModule(env.userDir, "Old")
	layer = jsonStore.get("Old")
	layer.data["WebModule"]["name"] = "a/b"
	with pytest.raises(MalformedRefError):
		jsonStore.update(layer)
	assert readModule(path) == makeData("Old")


def test_json_updateChangingOnlyCase(jsonStore, env, caseInsensitiveFs):
	writeModule(env.userDir, "Mod")
	layer = jsonStore.get("Mod")
	layer.data["WebModule"]["name"] = "MOD"
	jsonStore.update(layer)
	assert os.listdir(env.userDir) == ["MOD.json"]
	assert layer.storeRef == "MOD"
	assert [ref for ref, meta in jsonStore.catalog()] == ["MOD"]


def test_json_updateUnknownRef(jsonStore, env):
	env.userDir.mkdir(parents=True)
	with pytest.raises(UnknownRefError):
		jsonStore.update(FakeDataLayer("user", makeData("Gone"), "Gone"))
	assert os.listdir(env.userDir) == []


def test_json_failedWriteKeepsExistingFile(jsonStore, env):
	path = writeModule(env.userDir, "Mod")
	layer = jsonStore.get("Mod")
	layer.data["Rules"] = {"bad": object()}
	with pytest.raises(TypeError):
		jsonStore.update(layer)
	assert readModule(path) == makeData("Mod")
	assert os.listdir(env.userDir) == ["Mod.json"]


def test_json_delete(jsonStore, env):
	writeModule(env.userDir, "Keep")
	writeModule(env.userDir, "Mod")
	jsonStore.delete(jsonStore.get("Mod"))
	assert os.listdir(env.userDir) == ["Keep.json"]
	with pytest.raises(UnknownRefError):
		jsonStore.delete(None, ref="Mod")


@pytest.mark.parametrize(
	("isUserConfig", "settings", "expected"),
	[
		pytest.param(True, {}, True, id="user"),
		pytest.param(True, {"disableUserConfig": True}, False, id="userDisabled"),
		pytest.param(True, {"secure": True}, False, id="userSecure"),
		pytest.param(True, {"launcher": True}, False, id="userLauncher"),
		pytest.param(False, {}, False, id="other"),
		pytest.param(False, {"devMode": True}, True, id="otherDevMode"),
		pytest.param(False, {"devMode": True, "secure": True}, False, id="otherDevModeSecure"),
	],
)
def test_json_supports(mods, env, isUserConfig, settings, expected):
	for key in ("secure", "launcher"):
		setattr(env.appArgs, key, settings.pop(key, False))
	env.conf.update(settings)
	basePath = env.appArgs.configPath if isUserConfig else str(env.scratchpadDir.parent)
	store = mods.webModule.WebModuleJsonFileDataStore(name="x", basePath=basePath)
	for operation in ("create", "delete", "mask", "update"):
		assert store.supports(operation) is expected
	assert not store.supports("get")


# WebModuleStore


@pytest.fixture
def store(mods, env, monkeypatch):
	store = mods.webModule.WebModuleStore()
	monkeypatch.setattr(FakeWebModule, "store", store)
	return store


@pytest.mark.parametrize(
	("secure", "enableScratchpadDir", "hasScratchpad"),
	[(False, True, True), (True, True, False), (False, False, False)],
)
def test_store_scratchpadOnlyWhenEnabled(mods, env, secure, enableScratchpadDir, hasScratchpad):
	env.appArgs.secure = secure
	env.development["enableScratchpadDir"] = enableScratchpadDir
	store = mods.webModule.WebModuleStore()
	assert [s.name for s in store.stores] == (
		["userConfig", "scratchpad", "addons"] if hasScratchpad else ["userConfig", "addons"]
	)
	assert (store.scratchpadStore is not None) is hasScratchpad


def test_store_catalogRefsAndPrecedence(store, env):
	writeModule(env.userDir, "UserOnly")
	writeModule(env.userDir, "Shared")
	writeModule(env.scratchpadDir, "Shared")
	writeModule(env.scratchpadDir, "Scratch")
	writeModule(env.addAddon("addon1"), "Scratch")
	writeModule(env.addAddon("addon2"), "FromAddon")
	assert sorted(ref for ref, meta in store.catalog()) == [
		("addons", "addon2", "FromAddon"),
		("scratchpad", "Scratch"),
		("userConfig", "Shared"),
		("userConfig", "UserOnly"),
	]
	assert tuple(store.alternatives("Scratch")) == (
		("scratchpad", "Scratch"),
		("addons", "addon1", "Scratch"),
	)


def test_store_catalogToleratesCorruptFile(store, env):
	writeModule(env.userDir, "A")
	(env.userDir / "Bad.json").write_text("{", encoding="utf-8")
	writeModule(env.addAddon("addon"), "B")
	errors = [("previous", None)]
	assert sorted(ref[-1] for ref, meta in store.catalog(errors=errors)) == ["A", "B"]
	assert [ref for ref, excInfo in errors] == ["previous", "Bad"]
	assert [module.name for module in store.list()] == ["A", "B"]


def test_store_catalogHidesUserConfigWhenDisabled(store, env):
	writeModule(env.userDir, "UserOnly")
	writeModule(env.userDir, "Shared", makeData("Shared", url=["user"]))
	writeModule(env.addAddon("addon"), "Shared", makeData("Shared", url=["addon"]))
	env.conf["disableUserConfig"] = True
	assert store.catalog() == [(("addons", "addon", "Shared"), {"name": "Shared", "url": ["addon"]})]


@pytest.mark.parametrize(
	("user", "base", "expected"),
	[
		pytest.param({"url": ["u"]}, {"url": ["b"]}, ["u"], id="userValue"),
		pytest.param({}, {"url": ["b"]}, ["b"], id="inheritedValue"),
		pytest.param(
			{"url": ["u"], "overrides": {"url": ["b"]}},
			{"url": ["b"]},
			["u"],
			id="overrideOfUnchangedBase",
		),
		pytest.param(
			{"url": ["u"], "overrides": {"url": ["old"]}},
			{"url": ["b"]},
			["b"],
			id="overrideOfChangedBase",
		),
		pytest.param(
			{"url": ["u"], "overrides": {"url": ["old"]}},
			{},
			None,
			id="overrideOfRemovedBase",
		),
		pytest.param({}, {}, None, id="none"),
	],
)
def test_store_catalogMergesUserLayerMeta(store, env, user, base, expected):
	writeModule(env.userDir, "Mod", makeData("Mod", **user))
	writeModule(env.addAddon("addon"), "Mod", makeData("Mod", **base))
	((ref, meta),) = store.catalog()
	assert ref == ("userConfig", "Mod")
	assert meta.get("url") == expected


def test_store_getLayers(store, env):
	writeModule(env.userDir, "Mod")
	writeModule(env.scratchpadDir, "Mod")
	writeModule(env.addAddon("addon"), "Mod")
	writeModule(env.addAddon("addon"), "AddonOnly")
	# The base layer is the first non-user alternative, whatever the requested ref.
	for ref in (("userConfig", "Mod"), ("scratchpad", "Mod")):
		assert [(layer.name, layer.storeRef) for layer in store.get(ref).layers] == [
			("scratchpad", ("scratchpad", "Mod")),
			("user", ("userConfig", "Mod")),
		]
	module = store.get(("addons", "addon", "Mod"))
	assert [(layer.name, layer.storeRef) for layer in module.layers] == [
		("addon", ("addons", "addon", "Mod")),
		("user", ("userConfig", "Mod")),
	]
	module = store.get(("addons", "addon", "AddonOnly"))
	assert [(layer.name, layer.storeRef) for layer in module.layers] == [
		("addon", ("addons", "addon", "AddonOnly")),
	]


def test_store_getWithUserConfigDisabled(store, env):
	writeModule(env.userDir, "Mod")
	writeModule(env.addAddon("addon"), "Mod")
	env.conf["disableUserConfig"] = True
	with pytest.raises(PermissionError):
		store.get(("userConfig", "Mod"))
	module = store.get(("addons", "addon", "Mod"))
	assert [layer.name for layer in module.layers] == ["addon"]


def newModule(name, layerName="user"):
	module = FakeWebModule()
	module.load(layerName, data=makeData(name))
	return module


def test_store_createInUserConfig(store, env):
	store.catalog()
	module = newModule("Neuf é")
	store.create(module)
	assert module.layers[0].storeRef == ("userConfig", "Neuf é")
	assert readModule(env.userDir / "Neuf é.json") == makeData("Neuf é")
	# The index of alternatives is refreshed after a modification.
	assert tuple(store.alternatives("Neuf é")) == (("userConfig", "Neuf é"),)
	assert store.get(("userConfig", "Neuf é")).name == "Neuf é"


def test_store_createDuplicate(store, env):
	writeModule(env.userDir, "Mod", makeData("Mod", url=["kept"]))
	with pytest.raises(DuplicateRefError):
		store.create(newModule("Mod"))
	assert readModule(env.userDir / "Mod.json")["WebModule"]["url"] == ["kept"]
	store.create(newModule("Mod"), force=True)
	assert readModule(env.userDir / "Mod.json") == makeData("Mod")


def test_store_createInScratchpad(store, env):
	env.conf["devMode"] = True
	module = newModule("Mod", layerName="scratchpad")
	store.create(module)
	assert module.layers[0].storeRef == ("scratchpad", "Mod")
	assert os.listdir(env.scratchpadDir) == ["Mod.json"]


def test_store_createUserLayerOverAddon(store, env):
	writeModule(env.addAddon("addon"), "Mod")
	module = store.get(("addons", "addon", "Mod"))
	module.load("user", data=makeData("Mod"))
	store.create(module)
	assert module.layers[-1].storeRef == ("userConfig", "Mod")
	assert store.catalog() == [(("userConfig", "Mod"), {"name": "Mod"})]


@pytest.mark.parametrize(
	("layerName", "settings"),
	[
		pytest.param("user", {"disableUserConfig": True}, id="userDisabled"),
		pytest.param("scratchpad", {}, id="scratchpadWithoutDevMode"),
		pytest.param("addon", {"devMode": True, "writeInAddons": True}, id="addon"),
	],
)
def test_store_createRefusedWithoutSupportingStore(store, env, layerName, settings):
	env.conf.update(settings)
	module = newModule("Mod", layerName=layerName)
	with pytest.raises(PermissionError):
		store.create(module)
	assert module.layers[0].storeRef is None
	assert not env.userDir.exists()
	assert not env.scratchpadDir.exists()


def test_store_createRequiresSingleNewLayer(store, env):
	module = newModule("Mod")
	module.load("scratchpad", data=makeData("Mod"))
	with pytest.raises(ValueError):
		store.create(module)
	assert not env.userDir.exists()


def test_store_updateRenamesUserLayer(store, env):
	writeModule(env.userDir, "Old")
	module = store.get(("userConfig", "Old"))
	layer = module.layers[0]
	layer.data["WebModule"]["name"] = "New"
	layer.dirty = True
	store.update(module)
	assert os.listdir(env.userDir) == ["New.json"]
	assert layer.storeRef == ("userConfig", "New")
	assert [ref for ref, meta in store.catalog()] == [("userConfig", "New")]


def test_store_updateByLayerName(store, env):
	writeModule(env.userDir, "Mod")
	writeModule(env.scratchpadDir, "Mod")
	module = store.get(("userConfig", "Mod"))
	module.getLayer("user").data["WebModule"]["url"] = ["u"]
	store.update(module, layerName="user")
	assert readModule(env.userDir / "Mod.json")["WebModule"]["url"] == ["u"]
	with pytest.raises(LookupError):
		store.update(module, layerName="addon")


def test_store_updateRequiresSingleDirtyLayer(store, env):
	writeModule(env.userDir, "Mod")
	writeModule(env.scratchpadDir, "Mod")
	module = store.get(("userConfig", "Mod"))
	with pytest.raises(ValueError):
		store.update(module)
	for layer in module.layers:
		layer.dirty = True
	with pytest.raises(ValueError):
		store.update(module)


@pytest.mark.parametrize(
	("location", "settings", "allowed"),
	[
		pytest.param("user", {}, True, id="user"),
		pytest.param("user", {"disableUserConfig": True}, False, id="userDisabled"),
		pytest.param("scratchpad", {}, False, id="scratchpad"),
		pytest.param("scratchpad", {"devMode": True}, True, id="scratchpadDevMode"),
		pytest.param("addon", {"devMode": True}, False, id="addonDevMode"),
		pytest.param("addon", {"devMode": True, "writeInAddons": True}, True, id="addonWritable"),
	],
)
def test_store_updatePermissions(store, env, location, settings, allowed):
	dirPath = {
		"user": env.userDir,
		"scratchpad": env.scratchpadDir,
		"addon": env.addAddon("addon"),
	}[location]
	path = writeModule(dirPath, "Mod")
	ref = {
		"user": ("userConfig", "Mod"),
		"scratchpad": ("scratchpad", "Mod"),
		"addon": ("addons", "addon", "Mod"),
	}[location]
	module = store.get(ref)
	module.layers[0].data["WebModule"]["url"] = ["changed"]
	env.conf.update(settings)
	if allowed:
		store.update(module, ref=ref)
		assert readModule(path)["WebModule"]["url"] == ["changed"]
	else:
		with pytest.raises((PermissionError, NotImplementedError)):
			store.update(module, ref=ref)
		assert readModule(path) == makeData("Mod")


def test_store_deleteUserLayerRevealsBase(store, env):
	writeModule(env.userDir, "Mod")
	writeModule(env.addAddon("addon"), "Mod")
	store.catalog()
	store.delete(store.get(("userConfig", "Mod")))
	assert os.listdir(env.userDir) == []
	assert tuple(store.alternatives("Mod")) == (("addons", "addon", "Mod"),)


def test_store_deleteChecks(store, env):
	path = writeModule(env.userDir, "Mod")
	writeModule(env.scratchpadDir, "Mod")
	module = store.get(("userConfig", "Mod"))
	with pytest.raises(ValueError):
		store.delete(module, ref=("userConfig", "Other"))
	env.conf["disableUserConfig"] = True
	with pytest.raises(PermissionError):
		store.delete(module)
	assert path.exists()
	module.layers.pop()
	with pytest.raises(PermissionError):
		store.delete(module)
	assert (env.scratchpadDir / "Mod.json").exists()


@pytest.mark.parametrize("writeInAddons", [False, True])
def test_store_deleteAddonLayerRefused(store, env, writeInAddons):
	path = writeModule(env.addAddon("addon"), "Mod")
	env.conf.update(devMode=True, writeInAddons=writeInAddons)
	module = store.get(("addons", "addon", "Mod"))
	with pytest.raises(PermissionError):
		store.delete(module)
	assert path.exists()


@pytest.mark.parametrize(
	("files", "conf", "expected"),
	[
		(("user",), {}, True),
		(("user",), {"disableUserConfig": True}, False),
		(("scratchpad",), {}, False),
		(("scratchpad",), {"devMode": True}, True),
		(("addon",), {"devMode": True, "writeInAddons": True}, False),
		(("addon", "user"), {}, True),
	],
	ids=["user", "userConfigDisabled", "scratchpad", "scratchpadInDevMode", "addon", "userOverAddon"],
)
def test_store_canDeleteMatchesDelete(store, env, files, conf, expected):
	if "addon" in files:
		writeModule(env.addAddon("addon"), "Mod")
	if "user" in files:
		writeModule(env.userDir, "Mod")
	if "scratchpad" in files:
		writeModule(env.scratchpadDir, "Mod")
	store.catalog()
	ref = next(iter(store.alternatives("Mod")))
	module = store.get(ref)
	env.conf.update(conf)
	assert store.canDelete(module) is expected
	if expected:
		store.delete(module)
	else:
		with pytest.raises(PermissionError):
			store.delete(module)


def test_store_deleteByLayerName(store, env):
	writeModule(env.userDir, "Mod")
	writeModule(env.scratchpadDir, "Mod")
	store.delete(store.get(("userConfig", "Mod")), layerName="user")
	assert os.listdir(env.userDir) == []
