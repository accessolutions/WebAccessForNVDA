# tests/unit/test_updateThrottle.py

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

import pytest
from webAccess.updateThrottle import UpdateThrottle


class TestUpdateThrottle:
	def test_initialLoadIsImmediate(self):
		throttle = UpdateThrottle()
		assert throttle.markChanged(now=10.0, immediate=True) == 0.0
		gen = throttle.tryBeginDispatch()
		assert gen == 1
		# No duplicate dispatch while in flight
		assert throttle.tryBeginDispatch() is None
		assert throttle.onUpdateCompleted(gen, now=10.02, duration=0.02, succeeded=True) is None
		assert not throttle.isDirty

	def test_burstCoalescedAndInFlightQueuesSingleFollowUp(self):
		throttle = UpdateThrottle(debounceSeconds=0.12, minCooldownSeconds=0.30)
		assert throttle.markChanged(now=0.0, immediate=True) == 0.0
		gen1 = throttle.tryBeginDispatch()
		assert gen1 == 1

		# Three mutations arrive while gen1 is running: none dispatches immediately
		assert throttle.markChanged(now=0.01) is None
		assert throttle.markChanged(now=0.02) is None
		assert throttle.markChanged(now=0.03) is None

		# When gen1 finishes at t=0.05 (fast 10ms update), follow-up respects 300ms min cooldown
		followUp = throttle.onUpdateCompleted(gen1, now=0.05, duration=0.01, succeeded=True)
		assert followUp == pytest.approx(0.30)
		assert throttle.isDirty

		gen2 = throttle.tryBeginDispatch()
		assert gen2 == 4
		assert throttle.onUpdateCompleted(gen2, now=0.36, duration=0.01, succeeded=True) is None
		assert not throttle.isDirty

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
		assert throttle.markChanged(now=0.30) == pytest.approx(0.70)

		gen2 = throttle.tryBeginDispatch()
		# Very heavy 1.0s analysis -> 4 * 1.0s = 4.0s capped to maxCooldownSeconds (2.0s)
		throttle.onUpdateCompleted(gen2, now=1.30, duration=1.0, succeeded=True)
		assert throttle.markChanged(now=1.30) == pytest.approx(2.0)

	def test_passThroughUsesLongerTrailingDebounceAndFlushesOnBrowseMode(self):
		throttle = UpdateThrottle(debounceSeconds=0.12, passThroughDebounceSeconds=1.0)
		# Typing in focus/form mode schedules a 1.0s trailing debounce
		assert throttle.markChanged(now=5.0, passThrough=True) == pytest.approx(1.0)
		assert throttle.markChanged(now=5.3, passThrough=True) == pytest.approx(1.0)

		# Switching back to browse mode flushes immediately (0.0s)
		assert throttle.flushDelay(now=5.4) == 0.0

	def test_failedMidParseSchedulesRetry(self):
		throttle = UpdateThrottle(debounceSeconds=0.12, minCooldownSeconds=0.30)
		throttle.markChanged(now=0.0, immediate=True)
		gen1 = throttle.tryBeginDispatch()
		retryDelay = throttle.onUpdateCompleted(gen1, now=0.05, duration=0.05, succeeded=False)
		assert retryDelay is not None
		assert throttle.isDirty

	def test_nothingToDispatchWhenUpToDate(self):
		throttle = UpdateThrottle()
		assert not throttle.isDirty
		assert throttle.flushDelay(now=0.0) is None
		assert throttle.tryBeginDispatch() is None

	def test_firstMutationDebouncedWithoutCooldown(self):
		throttle = UpdateThrottle(debounceSeconds=0.12, minCooldownSeconds=0.30)
		assert throttle.markChanged(now=100.0) == pytest.approx(0.12)

	def test_flushWhileInFlightDeferredToCompletion(self):
		throttle = UpdateThrottle(
			debounceSeconds=0.12,
			passThroughDebounceSeconds=1.0,
			minCooldownSeconds=0.30,
		)
		throttle.markChanged(now=0.0, immediate=True)
		gen = throttle.tryBeginDispatch()
		assert throttle.markChanged(now=0.01, passThrough=True) is None
		assert throttle.flushDelay(now=0.02) is None
		# The follow-up uses the pass-through debounce, longer than the cooldown
		followUp = throttle.onUpdateCompleted(gen, now=0.05, duration=0.01, succeeded=True, passThrough=True)
		assert followUp == pytest.approx(1.0)
		assert throttle.flushDelay(now=0.06) == 0.0

	def test_cooldownElapsedOnlyDebounceRemains(self):
		throttle = UpdateThrottle(debounceSeconds=0.12, minCooldownSeconds=0.30)
		throttle.markChanged(now=0.0, immediate=True)
		throttle.onUpdateCompleted(throttle.tryBeginDispatch(), now=0.1, duration=0.1, succeeded=True)
		assert throttle.markChanged(now=10.0) == pytest.approx(0.12)

	def test_negativeDurationClamped(self):
		throttle = UpdateThrottle(minCooldownSeconds=0.30, debounceSeconds=0.0)
		throttle.markChanged(now=0.0, immediate=True)
		throttle.onUpdateCompleted(throttle.tryBeginDispatch(), now=1.0, duration=-5.0, succeeded=True)
		assert throttle.lastDuration == 0.0
		assert throttle.markChanged(now=1.0) == pytest.approx(0.30)

	def test_staleCompletionDoesNotRegressAnalyzedGeneration(self):
		throttle = UpdateThrottle()
		throttle.markChanged(now=0.0, immediate=True)
		throttle.onUpdateCompleted(throttle.tryBeginDispatch(), now=0.1, duration=0.1, succeeded=True)
		assert throttle.onUpdateCompleted(0, now=0.2, duration=0.1, succeeded=True) is None
		assert throttle.analyzedGeneration == 1
		assert not throttle.isDirty

	def test_failureAlwaysSchedulesRetry(self):
		throttle = UpdateThrottle(debounceSeconds=0.12, minCooldownSeconds=0.30)
		throttle.markChanged(now=0.0, immediate=True)
		throttle.onUpdateCompleted(throttle.tryBeginDispatch(), now=0.1, duration=0.1, succeeded=True)
		# Even a failure reported while up to date leaves the document dirty
		assert throttle.onUpdateCompleted(1, now=0.2, duration=0.1, succeeded=False) == pytest.approx(0.40)
		assert throttle.isDirty
		gen = throttle.tryBeginDispatch()
		assert gen == 2
		assert throttle.onUpdateCompleted(gen, now=0.6, duration=0.1, succeeded=True) is None

	def test_repeatedFailuresKeepRetrying(self):
		throttle = UpdateThrottle()
		throttle.markChanged(now=0.0, immediate=True)
		now = 0.0
		for _ in range(3):
			gen = throttle.tryBeginDispatch()
			assert gen is not None
			now += 1.0
			assert throttle.onUpdateCompleted(gen, now=now, duration=0.01, succeeded=False) is not None
		assert throttle.analyzedGeneration == 0


@pytest.fixture
def makeTreeInterceptor(nodeHandler, monkeypatch):
	"""Factory of a fake tree interceptor whose virtual buffer serves `state["xml"]`.

	`state["postLen"]`, when set, is the document length reported from the second text info on.
	"""

	def factory(xml, textLen=5):
		state = {"xml": xml, "len": textLen, "postLen": None, "normalizedSnapshots": []}

		class FakeTextInfo:
			def __init__(self, obj, endOffset):
				self.obj = obj
				self._startOffset = 0
				self._endOffset = endOffset

			def _normalizeControlField(self, attrs):
				state["normalizedSnapshots"].append(dict(attrs))
				field = nodeHandler.textInfos.ControlField(attrs)
				field.setdefault("role", "button")
				field.setdefault("states", set())
				return field

			def _normalizeFormatField(self, attrs):
				return nodeHandler.textInfos.FormatField(attrs)

		class FakeTreeInterceptor:
			VBufHandle = 1
			isReady = True

			def __init__(self):
				self.calls = 0

			def makeTextInfo(self, pos):
				self.calls += 1
				if self.calls >= 2 and state["postLen"] is not None:
					return FakeTextInfo(self, state["postLen"])
				return FakeTextInfo(self, state["len"])

		ti = FakeTreeInterceptor()
		monkeypatch.setattr(nodeHandler.treeInterceptorHandler, "runningTable", {ti})
		monkeypatch.setattr(
			nodeHandler,
			"VBuf_getTextInRange",
			lambda handle, start, end, markup: state["xml"],
		)
		return ti, state

	return factory


class TestNodeManagerUpdate:
	def test_unchangedXmlSkipsReparseAndPreservesIdentifier(self, nodeHandler, makeTreeInterceptor):
		xml = (
			'<control controlIdentifier_docHandle="1" controlIdentifier_ID="10" '
			'HTMLAttrib::aria-expanded="false"><text>Items</text></control>'
		)
		ti, _state = makeTreeInterceptor(xml, textLen=5)
		mgr = nodeHandler.NodeManager(ti, initialUpdate=False)
		parseCalls = 0
		origParse = mgr.parseXML

		def countingParse(text):
			nonlocal parseCalls
			parseCalls += 1
			return origParse(text)

		mgr.parseXML = countingParse
		assert mgr.update(notifyScheduler=False)
		assert parseCalls == 1
		firstId = mgr.identifier
		assert firstId is not None

		# Second update with identical XML must skip parseXML and keep identifier
		assert mgr.update(notifyScheduler=False)
		assert parseCalls == 1
		assert mgr.identifier == firstId

	def test_constantLengthStateChangeAndSkippedNormalizeAttrsPreserved(
		self,
		nodeHandler,
		makeTreeInterceptor,
	):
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
		ti, state = makeTreeInterceptor(xmlCollapsed, textLen=5)
		mgr = nodeHandler.NodeManager(ti, initialUpdate=False)
		assert mgr.update(notifyScheduler=False)
		firstId = mgr.identifier
		btn = mgr.mainNode
		# Expensive lookup triggers were withheld from `_normalizeControlField`
		assert "table-rowheadercells" not in state["normalizedSnapshots"][0]
		assert "HTMLAttrib::aria-placeholder" not in state["normalizedSnapshots"][0]
		# Raw attributes were restored onto `node.control` for CSS attribute selectors
		assert btn.control.get("HTMLAttrib::aria-placeholder") == "Search"
		assert btn.control.get("HTMLAttrib::aria-expanded") == "false"

		# Text length stays 5, only aria-expanded changes from "false" to "true"
		state["xml"] = xmlExpanded
		assert mgr.update(notifyScheduler=False)
		assert mgr.identifier > firstId
		assert mgr.mainNode.control.get("HTMLAttrib::aria-expanded") == "true"

	def test_midParseSizeChangeSetsAbortedMidParse(self, nodeHandler, makeTreeInterceptor):
		xml = (
			'<control controlIdentifier_docHandle="1" controlIdentifier_ID="10"><text>Items</text></control>'
		)
		ti, state = makeTreeInterceptor(xml, textLen=5)
		state["postLen"] = 12
		mgr = nodeHandler.NodeManager(ti, initialUpdate=False)
		assert not mgr.update(notifyScheduler=False)
		assert mgr.abortedMidParse
		assert not mgr.isReady
