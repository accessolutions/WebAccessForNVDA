# globalPlugins/webAccess/updateThrottle.py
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

"""Coalescing and adaptive throttling of VirtualBuffer -> NodeManager/RuleManager updates.

This module does not depend on NVDA, so that it can be unit tested.
"""


class UpdateThrottle:
	"""State machine scheduling background document analyses for one TreeInterceptor.

	Goals:
	 - Start initial page analysis immediately (`0 ms` delay upon `_loadBufferDone`).
	 - Coalesce bursts of VirtualBuffer mutations (`_handleUpdate`) with a short trailing
	   debounce, allowing at most one in-flight background analysis per document.
	 - Bound CPU/GIL usage on very large or noisy pages with an adaptive cooldown
	   proportional to the duration of the last analysis.
	 - Avoid rebuilding large trees on every keystroke while typing in focus/form mode
	   (`passThrough=True`), using a longer trailing debounce and flushing immediately
	   as soon as browse mode is re-entered.
	"""

	def __init__(
		self,
		debounceSeconds: float = 0.12,
		passThroughDebounceSeconds: float = 1.0,
		minCooldownSeconds: float = 0.30,
		cooldownMultiplier: float = 4.0,
		maxCooldownSeconds: float = 2.0,
	):
		self.debounceSeconds = debounceSeconds
		self.passThroughDebounceSeconds = passThroughDebounceSeconds
		self.minCooldownSeconds = minCooldownSeconds
		self.cooldownMultiplier = cooldownMultiplier
		self.maxCooldownSeconds = maxCooldownSeconds

		self.generation: int = 0
		self.analyzedGeneration: int = 0
		self.inFlightGeneration: int | None = None
		self.lastCompletedAt: float | None = None
		self.lastDuration: float = 0.0

	@property
	def isDirty(self) -> bool:
		return self.generation > self.analyzedGeneration

	def _computeDelay(self, now: float, immediate: bool, passThrough: bool) -> float | None:
		if self.inFlightGeneration is not None or not self.isDirty:
			return None
		if immediate:
			return 0.0
		debounce = self.passThroughDebounceSeconds if passThrough else self.debounceSeconds
		debounceUntil = now + debounce
		if self.lastCompletedAt is None:
			return max(0.0, debounceUntil - now)
		cooldown = min(
			self.maxCooldownSeconds,
			max(self.minCooldownSeconds, self.cooldownMultiplier * self.lastDuration),
		)
		cooldownUntil = self.lastCompletedAt + cooldown
		return max(0.0, max(debounceUntil, cooldownUntil) - now)

	def markChanged(
		self,
		now: float,
		immediate: bool = False,
		passThrough: bool = False,
	) -> float | None:
		"""Record a buffer load or mutation and return the delay (in seconds) before
		dispatching an analysis, or `None` if an analysis is already in flight."""
		self.generation += 1
		return self._computeDelay(now, immediate=immediate, passThrough=passThrough)

	def flushDelay(self, now: float) -> float | None:
		"""Return `0.0` if dirty and no analysis is currently in flight, else `None`.

		Used eg. when leaving focus/form mode back to browse mode or gaining focus on a
		document with pending mutations.
		"""
		return self._computeDelay(now, immediate=True, passThrough=False)

	def tryBeginDispatch(self) -> int | None:
		"""Mark the current generation as in flight, returning it, or `None` if nothing
		should be dispatched."""
		if self.inFlightGeneration is not None or not self.isDirty:
			return None
		self.inFlightGeneration = self.generation
		return self.inFlightGeneration

	def onUpdateCompleted(
		self,
		startedGeneration: int,
		now: float,
		duration: float,
		succeeded: bool,
		passThrough: bool = False,
	) -> float | None:
		"""Record completion of an in-flight analysis and return a follow-up delay if new
		mutations arrived meanwhile, or `None` if up to date."""
		self.inFlightGeneration = None
		self.lastCompletedAt = now
		self.lastDuration = max(0.0, duration)
		if succeeded and startedGeneration > self.analyzedGeneration:
			self.analyzedGeneration = startedGeneration
		elif not succeeded and not self.isDirty:
			# Analysis aborted (eg. buffer mutated mid-parse): ensure a retry is scheduled.
			self.generation += 1
		if not self.isDirty:
			return None
		return self._computeDelay(now, immediate=False, passThrough=passThrough)
