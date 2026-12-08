# tests/unit/test_updateThrottle.py
# -*- coding: utf-8 -*-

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

"""Tests for `updateThrottle` and `NodeManager.update` change detection."""


import importlib.util
import os
import sys
from types import SimpleNamespace
import types
import unittest

from . import ADDON_PACKAGE_DIR  # noqa: F401 (installs the stubs)
from webAccess.updateThrottle import UpdateThrottle


def _loadNodeHandlerModule():
	"""Load `nodeHandler` in isolation with minimal NVDA stubs."""
	added = []

	def stub(name, attrs=None):
		if name in sys.modules:
			return sys.modules[name]
		mod = types.ModuleType(name)
		if attrs:
			for k, v in attrs.items():
				setattr(mod, k, v)
		sys.modules[name] = mod
		added.append(name)
		return mod

	class FakeAutoPropertyObject:
		def __getattr__(self, name):
			if not name.startswith("_"):
				getter = getattr(self, f"_get_{name}", None)
				if callable(getter):
					return getter()
			raise AttributeError(f"'{type(self).__name__}' object has no attribute '{name}'")

		def __setattr__(self, name, value):
			if not name.startswith("_"):
				setter = getattr(type(self), f"_set_{name}", None)
				if callable(setter):
					setter(self, value)
					return
			object.__setattr__(self, name, value)

	class FakeEnum:
		def __getattr__(self, name):
			return name

	stub("baseObject", {"AutoPropertyObject": FakeAutoPropertyObject})
	stub("controlTypes", {
		"OutputReason": SimpleNamespace(FOCUS="focus", QUICKNAV="quicknav"),
		"Role": FakeEnum(),
		"State": FakeEnum(),
	})
	stub("mouseHandler")
	nvdaObj = stub("NVDAObjects")
	nvdaObj.__path__ = []
	iaMod = stub("NVDAObjects.IAccessible")
	nvdaObj.IAccessible = iaMod
	stub("NVDAHelper", {"VBuf_getTextInRange": lambda handle, s, e, m: ""})
	stub("textInfos", {
		"POSITION_ALL": "all",
		"POSITION_CARET": "caret",
		"POSITION_SELECTION": "selection",
		"ControlField": dict,
		"FormatField": dict,
		"offsets": SimpleNamespace(Offsets=lambda s, e: (s, e)),
	})
	stub("treeInterceptorHandler", {"runningTable": set()})
	stub("ui")
	stub("winUser")
	stub("garbageHandler", {"TrackedObject": object})
	stub("webAccess.webAppLib", {
		"logTime": lambda *a, **kw: None,
		"logTimeStart": lambda: 0,
		"playWebAccessSound": lambda *a, **kw: None,
	})

	spec = importlib.util.spec_from_file_location(
		"webAccess.nodeHandler",
		os.path.join(ADDON_PACKAGE_DIR, "nodeHandler.py"),
	)
	mod = importlib.util.module_from_spec(spec)
	sys.modules["webAccess.nodeHandler"] = mod
	added.append("webAccess.nodeHandler")
	try:
		spec.loader.exec_module(mod)
	except Exception:
		for name in reversed(added):
			sys.modules.pop(name, None)
		raise

	def cleanup():
		sys.modules["webAccess"].__dict__.pop("nodeHandler", None)
		for name in reversed(added):
			sys.modules.pop(name, None)

	return mod, cleanup


class TestUpdateThrottle(unittest.TestCase):

	def test_initialLoadIsImmediate(self):
		throttle = UpdateThrottle()
		self.assertEqual(throttle.markChanged(now=10.0, immediate=True), 0.0)
		gen = throttle.tryBeginDispatch()
		self.assertEqual(gen, 1)
		# No duplicate dispatch while in flight
		self.assertIsNone(throttle.tryBeginDispatch())
		self.assertIsNone(throttle.onUpdateCompleted(gen, now=10.02, duration=0.02, succeeded=True))
		self.assertFalse(throttle.isDirty)

	def test_burstCoalescedAndInFlightQueuesSingleFollowUp(self):
		throttle = UpdateThrottle(debounceSeconds=0.12, minCooldownSeconds=0.30)
		self.assertEqual(throttle.markChanged(now=0.0, immediate=True), 0.0)
		gen1 = throttle.tryBeginDispatch()
		self.assertEqual(gen1, 1)

		# Three mutations arrive while gen1 is running: none dispatches immediately
		self.assertIsNone(throttle.markChanged(now=0.01))
		self.assertIsNone(throttle.markChanged(now=0.02))
		self.assertIsNone(throttle.markChanged(now=0.03))

		# When gen1 finishes at t=0.05 (fast 10ms update), follow-up respects 300ms min cooldown
		followUp = throttle.onUpdateCompleted(gen1, now=0.05, duration=0.01, succeeded=True)
		self.assertAlmostEqual(followUp, 0.30)
		self.assertTrue(throttle.isDirty)

		gen2 = throttle.tryBeginDispatch()
		self.assertEqual(gen2, 4)
		self.assertIsNone(throttle.onUpdateCompleted(gen2, now=0.36, duration=0.01, succeeded=True))
		self.assertFalse(throttle.isDirty)

	def test_adaptiveCooldownAndCapOnLargePage(self):
		throttle = UpdateThrottle(
			debounceSeconds=0.12,
			minCooldownSeconds=0.30,
			cooldownMultiplier=4.0,
			maxCooldownSeconds=2.0,
		)
		throttle.markChanged(now=0.0, immediate=True)
		gen1 = throttle.tryBeginDispatch()
		# Heavy 200ms analysis -> cooldown becomes 4 * 0.2 = 0.8s (target t = 1.00)
		throttle.onUpdateCompleted(gen1, now=0.20, duration=0.20, succeeded=True)
		self.assertAlmostEqual(throttle.markChanged(now=0.30), 0.70)

		gen2 = throttle.tryBeginDispatch()
		# Very heavy 1.0s analysis -> 4 * 1.0s = 4.0s capped to maxCooldownSeconds (2.0s)
		throttle.onUpdateCompleted(gen2, now=1.30, duration=1.0, succeeded=True)
		self.assertAlmostEqual(throttle.markChanged(now=1.30), 2.0)

	def test_passThroughUsesLongerTrailingDebounceAndFlushesOnBrowseMode(self):
		throttle = UpdateThrottle(debounceSeconds=0.12, passThroughDebounceSeconds=1.0)
		# Typing in focus/form mode schedules a 1.0s trailing debounce
		self.assertAlmostEqual(throttle.markChanged(now=5.0, passThrough=True), 1.0)
		self.assertAlmostEqual(throttle.markChanged(now=5.3, passThrough=True), 1.0)

		# Switching back to browse mode flushes immediately (0.0s)
		self.assertEqual(throttle.flushDelay(now=5.4), 0.0)

	def test_failedMidParseSchedulesRetry(self):
		throttle = UpdateThrottle(debounceSeconds=0.12, minCooldownSeconds=0.30)
		throttle.markChanged(now=0.0, immediate=True)
		gen1 = throttle.tryBeginDispatch()
		retryDelay = throttle.onUpdateCompleted(gen1, now=0.05, duration=0.05, succeeded=False)
		self.assertIsNotNone(retryDelay)
		self.assertTrue(throttle.isDirty)


class TestNodeManagerUpdate(unittest.TestCase):

	@classmethod
	def setUpClass(cls):
		cls.nh, cls._cleanup = _loadNodeHandlerModule()

	@classmethod
	def tearDownClass(cls):
		cls._cleanup()

	def _makeFixture(self, xml: str, textLen: int = 5):
		nh = self.nh
		state = {"xml": xml, "len": textLen, "postLen": None, "normalizedSnapshots": []}

		class FakeTextInfo:
			def __init__(self, obj, endOffset):
				self.obj = obj
				self._startOffset = 0
				self._endOffset = endOffset

			def _normalizeControlField(self, attrs):
				state["normalizedSnapshots"].append(dict(attrs))
				field = nh.textInfos.ControlField(attrs)
				field.setdefault("role", "button")
				field.setdefault("states", set())
				return field

			def _normalizeFormatField(self, attrs):
				return nh.textInfos.FormatField(attrs)

		class FakeTI:
			VBufHandle = 1
			isReady = True

			def __init__(self):
				self.calls = 0

			def makeTextInfo(self, pos):
				self.calls += 1
				if self.calls >= 2 and state["postLen"] is not None:
					return FakeTextInfo(self, state["postLen"])
				return FakeTextInfo(self, state["len"])

		ti = FakeTI()
		nh.treeInterceptorHandler.runningTable.add(ti)
		self.addCleanup(nh.treeInterceptorHandler.runningTable.discard, ti)
		origGetText = nh.VBuf_getTextInRange
		nh.VBuf_getTextInRange = lambda handle, start, end, markup: state["xml"]
		self.addCleanup(setattr, nh, "VBuf_getTextInRange", origGetText)
		return ti, state

	def test_unchangedXmlSkipsReparseAndPreservesIdentifier(self):
		xml = (
			'<control controlIdentifier_docHandle="1" controlIdentifier_ID="10" '
			'HTMLAttrib::aria-expanded="false"><text>Items</text></control>'
		)
		ti, _state = self._makeFixture(xml, textLen=5)
		mgr = self.nh.NodeManager(ti, initialUpdate=False)
		parseCalls = 0
		origParse = mgr.parseXML

		def countingParse(text):
			nonlocal parseCalls
			parseCalls += 1
			return origParse(text)

		mgr.parseXML = countingParse
		self.assertTrue(mgr.update(notifyScheduler=False))
		self.assertEqual(parseCalls, 1)
		firstId = mgr.identifier
		self.assertIsNotNone(firstId)

		# Second update with identical XML must skip parseXML and keep identifier
		self.assertTrue(mgr.update(notifyScheduler=False))
		self.assertEqual(parseCalls, 1)
		self.assertEqual(mgr.identifier, firstId)

	def test_constantLengthStateChangeAndSkippedNormalizeAttrsPreserved(self):
		xmlCollapsed = (
			'<control controlIdentifier_docHandle="1" controlIdentifier_ID="10" '
			'table-rowheadercells="1,2;" HTMLAttrib::aria-placeholder="Search" '
			'HTMLAttrib::aria-expanded="false"><text>Items</text></control>'
		)
		xmlExpanded = (
			'<control controlIdentifier_docHandle="1" controlIdentifier_ID="10" '
			'table-rowheadercells="1,2;" HTMLAttrib::aria-placeholder="Search" '
			'HTMLAttrib::aria-expanded="true"><text>Items</text></control>'
		)
		ti, state = self._makeFixture(xmlCollapsed, textLen=5)
		mgr = self.nh.NodeManager(ti, initialUpdate=False)
		self.assertTrue(mgr.update(notifyScheduler=False))
		firstId = mgr.identifier
		btn = mgr.mainNode
		# Expensive lookup triggers were withheld from `_normalizeControlField`
		self.assertNotIn("table-rowheadercells", state["normalizedSnapshots"][0])
		self.assertNotIn("HTMLAttrib::aria-placeholder", state["normalizedSnapshots"][0])
		# Raw attributes were restored onto `node.control` for CSS attribute selectors
		self.assertEqual(btn.control.get("HTMLAttrib::aria-placeholder"), "Search")
		self.assertEqual(btn.control.get("HTMLAttrib::aria-expanded"), "false")

		# Text length stays 5, only aria-expanded changes from "false" to "true"
		state["xml"] = xmlExpanded
		self.assertTrue(mgr.update(notifyScheduler=False))
		self.assertGreater(mgr.identifier, firstId)
		btnAfter = mgr.mainNode
		self.assertEqual(btnAfter.control.get("HTMLAttrib::aria-expanded"), "true")

	def test_midParseSizeChangeSetsAbortedMidParse(self):
		xml = (
			'<control controlIdentifier_docHandle="1" controlIdentifier_ID="10">'
			'<text>Items</text></control>'
		)
		ti, state = self._makeFixture(xml, textLen=5)
		state["postLen"] = 12
		mgr = self.nh.NodeManager(ti, initialUpdate=False)
		self.assertFalse(mgr.update(notifyScheduler=False))
		self.assertTrue(mgr.abortedMidParse)
		self.assertFalse(mgr.isReady)


if __name__ == "__main__":
	unittest.main()
