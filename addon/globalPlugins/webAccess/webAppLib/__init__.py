# globalPlugins/webAccess/webAppLib/__init__.py

# This file is part of Web Access for NVDA.
# Copyright (C) 2015-2024 Accessolutions (https://accessolutions.fr)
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

# Get ready for Python 3


__authors__ = (
	"Frédéric Brugnot <f.brugnot@accessolutions.fr>",
	"Julien Cochuyt <j.cochuyt@accessolutions.fr>",
	"André-Abush Clause <a.clause@accessolutions.fr>",
)


import os
import threading
import time

import api
import braille
import controlTypes
import core
import inputCore
import mouseHandler
import nvwave
import scriptHandler
import speech
import textInfos
import tones
import winUser
from keyboardHandler import KeyboardInputGesture, currentModifiers
from logHandler import log

from . import html as html


def speechOff():
	speech.setSpeechMode(speech.SpeechMode.off)


def speechOn(delay=0):
	"""Wait `delay` seconds, process the pending events, then turn speech back on.

	To be called from NVDA's main thread, as `api.processPendingEvents`.
	Blocking: During `delay`, NVDA processes no speech, braille, events nor input.
	Rather call `speechOn()` without delay with `core.callLater`.
	"""
	time.sleep(delay)
	api.processPendingEvents()
	speech.setSpeechMode(speech.SpeechMode.talk)


def playWebAccessSound(name):
	from ... import webAccess

	try:
		playSound(os.path.join(webAccess.SOUND_DIRECTORY, f"{name}.wav"))
	except Exception:
		log.exception()


def playSound(sound):
	sound = os.path.abspath(os.path.join(os.path.dirname(__file__), sound))
	nvwave.playWaveFile(sound)


def getParentByRole(obj, role, func=None, max=30):
	if func is None:
		func = lambda x: True
	while obj is not None and not (obj.role == role and func(obj)) and max > 0:
		obj = obj.parent
		max -= 1
	if max <= 0:
		return None
	return obj


def trace(msg="trace"):
	speech.speakMessage(msg)


def beep(freq=1000, dur=50):
	tones.beep(freq, dur)


def reportFocus(obj):
	obj.reportFocus()
	braille.handler.handleGainFocus(obj)


_startTime = 0


def logTimeStart():
	global _startTime
	_startTime = time.time()
	return _startTime


def logTime(msg, startTime=None):
	global _startTime
	if not startTime:
		startTime = _startTime
	t = time.time()
	log.info(f"time {msg} = {int((t - startTime) * 1000)} ms")
	_startTime = t


def focusVirtualBuffer(obj=None):
	# place le focus NVDA sur le premier objet qui a un attribut treeInterceptor afin d'accÃ©der au curseur virtuel
	if obj is None:
		obj = api.getFocusObject()
		if obj.role == controlTypes.Role.UNKNOWN:
			obj = obj.parent
	if hasattr(obj, "treeInterceptor") and obj.treeInterceptor is not None:
		api.setFocusObject(obj)
		return True
	for child in obj.children:
		if focusVirtualBuffer(child):
			return True
	return False


def leftClick(x, y):
	winUser.setCursorPos(x, y)
	winUser.mouse_event(winUser.MOUSEEVENTF_LEFTDOWN, 0, 0, None, None)
	winUser.mouse_event(winUser.MOUSEEVENTF_LEFTUP, 0, 0, None, None)


def routeReviewToFocus():
	obj = api.getFocusObject()
	try:
		pos = obj.makeTextInfo(textInfos.POSITION_CARET)
	except (NotImplementedError, RuntimeError):
		pos = obj.makeTextInfo(textInfos.POSITION_FIRST)
	api.setReviewPosition(pos)


def handleGesture(gesture):
	focus = api.getFocusObject()
	if not focus:
		return
	# to avoid infinite recursive call
	saveAppModule = focus.appModule
	focus.appModule = None
	gesture.script = scriptHandler.findScript(gesture)
	# process the gesture
	if gesture.script:
		gesture.speechEffectWhenExecuted = None  # to suppress speech cancelation
		inputCore.manager.executeGesture(gesture)
	else:
		gesture.send()
	focus.appModule = saveAppModule


def waitKeyUp(timeout=3.0):
	"""Wait for all modifier keys to be released.

	When called from NVDA's main thread, pending wx events are processed while waiting:
	When NVDA Remote is controlled from a remote leader, it injects the keys it receives
	using `wx.CallAfter`. Blocking the main thread would then prevent the release of the
	modifiers from ever being injected, freezing NVDA.

	Returns `False` if some modifiers are still held after `timeout` seconds.
	"""
	deadline = time.monotonic() + timeout
	isMainThread = threading.get_ident() == core.mainThreadId
	while currentModifiers:
		if time.monotonic() >= deadline:
			log.warning(f"Modifiers still held after {timeout}s: {currentModifiers}")
			return False
		if isMainThread:
			api.processPendingEvents(processEventQueue=False)
		time.sleep(0.01)
	return True


def sendGestures(gestureList):
	"""Send the named keyboard gestures, waiting 100 ms after each of them.

	Waits first for the modifier keys to be released (see `waitKeyUp`).

	Blocking: When called from NVDA's main thread, NVDA processes no speech, braille,
	events nor input while waiting after each gesture, including the events caused by
	the previous one. Prefer sending each gesture with `core.callLater`.
	"""
	waitKeyUp()
	for gesture in gestureList:
		KeyboardInputGesture.fromName(gesture).send()
		time.sleep(0.1)


def sendGesture(gesture):
	"""Send the named keyboard gesture. Blocking: see `sendGestures`."""
	sendGestures([gesture])


def mouseMove(x, y, relative=False):
	if relative:
		obj = api.getForegroundObject()
		left, top, _width, _height = obj.location
		x += left
		y += top
	winUser.setCursorPos(x, y)
	mouseHandler.executeMouseMoveEvent(x, y)


def leftMouseClick(x=None, y=None, relative=False):
	if x is not None:
		mouseMove(x, y, relative=relative)
	winUser.mouse_event(winUser.MOUSEEVENTF_LEFTDOWN, 0, 0, None, None)
	winUser.mouse_event(winUser.MOUSEEVENTF_LEFTUP, 0, 0, None, None)


def focusOnPosition(x, y, relative=False):
	"""Press the left mouse button at the given position, move 30 pixels down, release 300 ms later.

	Blocking: When called from NVDA's main thread, NVDA processes no speech, braille,
	events nor input during these 300 ms.
	"""
	mouseMove(x, y, relative=relative)
	winUser.mouse_event(winUser.MOUSEEVENTF_LEFTDOWN, 0, 0, None, None)
	mouseMove(x, y + 30, relative=relative)
	time.sleep(0.3)
	winUser.mouse_event(winUser.MOUSEEVENTF_LEFTUP, 0, 0, None, None)


def sleep(seconds):
	"""Block the calling thread for the given number of seconds.

	When called from NVDA's main thread, NVDA processes no speech, braille,
	events nor input meanwhile. Rather schedule the next steps with `core.callLater`.
	"""
	time.sleep(seconds)


def getColorBackground(obj):
	if obj is None:
		return None
	formatConfig = {
		"detectFormatAfterCursor": False,
		"reportFontName": True,
		"reportFontSize": True,
		"reportFontAttributes": True,
		"reportColor": True,
		"reportRevisions": False,
		"reportStyle": True,
		"reportAlignment": True,
		"reportSpellingErrors": True,
		"reportPage": False,
		"reportLineNumber": False,
		"reportTables": False,
		"reportLinks": True,
		"reportHeadings": False,
		"reportLists": False,
		"reportBlockQuotes": False,
		"reportComments": False,
	}
	info = obj.makeTextInfo(textInfos.POSITION_ALL)
	if info is None:
		return None
	for field in info.getTextWithFields(formatConfig):
		if isinstance(field, textInfos.FieldCommand):
			f = field.field
			if isinstance(f, textInfos.FormatField) and "background-color" in f:
				return f["background-color"]
	# end of loop
	return None


def searchNameByColor(obj, background):
	formatConfig = {
		"detectFormatAfterCursor": False,
		"reportFontName": True,
		"reportFontSize": True,
		"reportFontAttributes": True,
		"reportColor": True,
		"reportRevisions": False,
		"reportStyle": True,
		"reportAlignment": True,
		"reportSpellingErrors": True,
		"reportPage": False,
		"reportLineNumber": False,
		"reportTables": False,
		"reportLinks": True,
		"reportHeadings": False,
		"reportLists": False,
		"reportBlockQuotes": False,
		"reportComments": False,
	}
	info = obj.makeTextInfo(textInfos.POSITION_ALL)
	for field in info.getTextWithFields(formatConfig):
		if isinstance(field, textInfos.FieldCommand):
			f = field.field
			if isinstance(f, textInfos.FormatField):
				# log.info ("trace : %s" % repr(f))
				try:
					red = f["background-color"][0]
					trace(repr(f["background-color"]))
				except (KeyError, IndexError, TypeError):
					red = -1
		elif isinstance(field, str):
			if red == background and len(field) > 3:
				return str(field)
	# end of loop
	return ""
