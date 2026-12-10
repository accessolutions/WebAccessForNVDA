# tests/unit/test_store.py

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

"""Tests for the generic data stores: `Store`, `DispatchStore` routing and `AddonsStore`."""

import logging
from types import SimpleNamespace

import pytest
from webAccess.store import DispatchStore, Store, UnknownRefError


class MemoryStore(Store):
	"""A store keeping its items in a dictionary, indexed by their name."""

	def __init__(self, name, *names, writable=True, failing=()):
		super().__init__(name=name)
		self.items = {}
		for itemName in names:
			self.items[itemName] = SimpleNamespace(name=itemName, storeRef=itemName)
		self.writable = writable
		self.failing = set(failing)
		self.calls = []

	def catalog(self, errors=None):
		for ref in self.items:
			yield ref, {"name": ref}

	def create(self, item, **kwargs):
		self.calls.append(("create", item.name, kwargs))
		self.items[item.name] = item
		item.storeRef = item.name
		return item.name

	def delete(self, item, ref=None, **kwargs):
		self.calls.append(("delete", ref, kwargs))
		del self.items[ref]

	def get(self, ref, **kwargs):
		if ref in self.failing:
			raise ValueError(ref)
		return self.items.get(ref)

	def supports(self, operation, **kwargs):
		return self.writable

	def update(self, item, ref=None, **kwargs):
		self.calls.append(("update", ref, kwargs))
		return ref


@pytest.fixture(scope="module")
def addonsMod(stubs):
	stubs.add("config", {"conf": {}}, package=True, replace=True)
	return stubs.load("webAccess.store.addons", "store/addons.py")


@pytest.fixture
def conf(addonsMod, monkeypatch):
	conf = {"webAccess": {"devMode": False, "writeInAddons": False}}
	monkeypatch.setattr(addonsMod.config, "conf", conf)
	return conf["webAccess"]


def makeAddon(name, isRunning=True, isPendingInstall=False):
	return SimpleNamespace(name=name, isRunning=isRunning, isPendingInstall=isPendingInstall)


@pytest.fixture
def addons(addonsMod, monkeypatch):
	"""The add-ons reported by NVDA, and the store of each of them."""
	available = [makeAddon("one"), makeAddon("two")]
	stores = {"one": MemoryStore("one", "a", "b"), "two": MemoryStore("two", "a")}
	monkeypatch.setattr(
		addonsMod.addonHandler,
		"getAvailableAddons",
		lambda: iter(available),
		raising=False,
	)
	return SimpleNamespace(available=available, stores=stores)


@pytest.fixture
def addonsStore(addonsMod, addons):
	return addonsMod.AddonsStore(addonStoreFactory=lambda addon: addons.stores[addon.name])


# Store


def test_list_skipsFailingItemsAndReportsThem():
	store = MemoryStore("mem", "a", "b", "c", failing=("b",))
	errors = []
	assert [item.name for item in store.list(errors=errors)] == ["a", "c"]
	assert [ref for ref, excInfo in errors] == ["b"]
	assert isinstance(errors[0][1][1], ValueError)


def test_list_logsFailingItemsWithoutErrorsList(caplog):
	store = MemoryStore("mem", "a", "b", failing=("a",))
	with caplog.at_level(logging.ERROR):
		assert [item.name for item in store.list()] == ["b"]
	assert "ref=a" in caplog.text


def test_list_skipsMissingItems(caplog):
	store = MemoryStore("mem", "a", "b")
	store.catalog = lambda errors=None: iter([("a", {}), ("gone", {}), ("b", {})])
	with caplog.at_level(logging.WARNING):
		assert [item.name for item in store.list()] == ["a", "b"]
	assert "gone" in caplog.text


def test_str_isName():
	assert str(MemoryStore("mem")) == "mem"


# DispatchStore


@pytest.fixture
def dispatch():
	return DispatchStore(
		name="dispatch",
		stores=[MemoryStore("first", "a", "b"), MemoryStore("second", "a", "c")],
	)


def test_dispatch_catalogPrefixesRefsWithStoreKey(dispatch):
	assert [ref for ref, meta in dispatch.catalog()] == [
		("first", "a"),
		("first", "b"),
		("second", "a"),
		("second", "c"),
	]


def test_dispatch_getRoutesAndTracksRef(dispatch):
	item = dispatch.get(("second", "a"))
	assert item is dispatch.stores[1].items["a"]
	assert item.storeRef == ("second", "a")
	assert dispatch.get(("first", "missing")) is None


@pytest.mark.parametrize(
	("ref", "exception"),
	[
		pytest.param(("third", "a"), UnknownRefError, id="unknownStore"),
		pytest.param("third", UnknownRefError, id="unknownBareStoreKey"),
		pytest.param((), ValueError, id="emptyTuple"),
	],
)
def test_dispatch_routeRejectsBadRefs(dispatch, ref, exception):
	with pytest.raises(exception):
		dispatch.route(ref)


def test_dispatch_routeRequiresRefOrItem(dispatch):
	with pytest.raises(ValueError):
		dispatch.route()


def test_dispatch_routeUsesItemRef(dispatch):
	item = dispatch.get(("first", "b"))
	store, kwargs = dispatch.route(item=item)
	assert store is dispatch.stores[0]
	assert kwargs == {"ref": "b", "item": item}


def test_dispatch_updateAndDeleteRouteToOwningStore(dispatch):
	item = dispatch.get(("second", "c"))
	dispatch.update(item, force=True)
	dispatch.delete(item)
	first, second = dispatch.stores
	assert first.calls == []
	assert second.calls == [("update", "c", {"force": True}), ("delete", "c", {})]
	assert "c" not in second.items


def test_dispatch_createUsesFirstSupportingStore():
	dispatch = DispatchStore(
		stores=[MemoryStore("readOnly", writable=False), MemoryStore("w1"), MemoryStore("w2")],
	)
	item = SimpleNamespace(name="new")
	assert dispatch.create(item, force=True) == ("w1", "new")
	readOnly, w1, w2 = dispatch.stores
	assert w1.calls == [("create", "new", {"force": True})]
	assert readOnly.calls == w2.calls == []


def test_dispatch_createRefusedWithoutSupportingStore():
	dispatch = DispatchStore(stores=[MemoryStore("readOnly", writable=False)])
	item = SimpleNamespace(name="new", storeRef=None)
	with pytest.raises(PermissionError):
		dispatch.create(item)
	assert item.storeRef is None
	assert dispatch.stores[0].calls == []


def test_dispatch_supports(dispatch):
	dispatch.stores[1].writable = False
	assert dispatch.supports("create")
	assert dispatch.supports("update", ref=("first", "a"))
	assert not dispatch.supports("update", ref=("second", "a"))
	# Without a ref, only "create" can be dispatched.
	assert not dispatch.supports("update")
	dispatch.stores[0].writable = False
	assert not dispatch.supports("create")


def test_dispatch_nestedRoundTrip():
	inner = DispatchStore(name="inner", stores=[MemoryStore("mem", "a")])
	outer = DispatchStore(stores=[MemoryStore("top", "a"), inner])
	assert [ref for ref, meta in outer.catalog()] == [("top", "a"), ("inner", "mem", "a")]
	item = outer.get(("inner", "mem", "a"))
	assert item.storeRef == ("inner", "mem", "a")
	outer.update(item)
	assert inner.stores[0].calls == [("update", "a", {})]


# AddonsStore


def test_addons_catalogOnlyRunningAddons(addonsStore, addons):
	addons.available.append(makeAddon("disabled", isRunning=False))
	addons.available.append(makeAddon("one", isPendingInstall=True))
	assert [ref for ref, meta in addonsStore.catalog()] == [
		("one", "a"),
		("one", "b"),
		("two", "a"),
	]


def test_addons_getRoutesToAddon(addonsStore, addons):
	item = addonsStore.get(("two", "a"))
	assert item is addons.stores["two"].items["a"]
	assert item.storeRef == ("two", "a")


@pytest.mark.parametrize("failures", [1, 2])
def test_addons_snapshotRetriesOnConcurrentMutation(addonsMod, addonsStore, monkeypatch, failures):
	attempts = []

	def getAvailableAddons():
		attempts.append(None)
		if len(attempts) <= failures:
			raise RuntimeError("OrderedDict mutated during iteration")
		return iter([makeAddon("one")])

	monkeypatch.setattr(addonsMod.addonHandler, "getAvailableAddons", getAvailableAddons)
	assert [ref for ref, meta in addonsStore.catalog()] == [("one", "a"), ("one", "b")]
	assert len(attempts) == failures + 1


def test_addons_snapshotGivesUpAfterThreeAttempts(addonsMod, addonsStore, monkeypatch):
	def getAvailableAddons():
		raise RuntimeError("OrderedDict mutated during iteration")

	monkeypatch.setattr(addonsMod.addonHandler, "getAvailableAddons", getAvailableAddons)
	with pytest.raises(RuntimeError):
		list(addonsStore.catalog())


@pytest.mark.parametrize(
	("devMode", "writeInAddons", "expected"),
	[(False, False, False), (True, False, False), (False, True, False), (True, True, True)],
)
def test_addons_supportsUpdateOnlyInDevModeWithWriteInAddons(
	addonsStore,
	conf,
	devMode,
	writeInAddons,
	expected,
):
	conf.update(devMode=devMode, writeInAddons=writeInAddons)
	assert addonsStore.supports("update", ref=("one", "a")) is expected
	assert not addonsStore.supports("create")
	assert not addonsStore.supports("mask")
	assert not addonsStore.supports("delete", ref=("one", "a"))


def test_addons_updateRefusedOutsideDevMode(addonsStore, addons, conf):
	conf.update(devMode=True, writeInAddons=False)
	item = addonsStore.get(("one", "a"))
	with pytest.raises(NotImplementedError):
		addonsStore.update(item)
	assert addons.stores["one"].calls == []


def test_addons_updateRoutesToAddon(addonsStore, addons, conf):
	conf.update(devMode=True, writeInAddons=True)
	item = addonsStore.get(("one", "b"))
	addonsStore.update(item)
	assert addons.stores["one"].calls == [("update", "b", {})]


@pytest.mark.parametrize("operation", ["create", "delete"])
def test_addons_readOnly(addonsStore, conf, operation):
	conf.update(devMode=True, writeInAddons=True)
	item = addonsStore.get(("one", "a"))
	with pytest.raises(NotImplementedError):
		getattr(addonsStore, operation)(item)
