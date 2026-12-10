# globalPlugins/webAccess/webAppScheduler.py
# -*- coding: utf-8 -*-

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
	"Gatien Bouyssou <gatien.bouyssou@francetravail.fr>",
)


import threading
import time
import wx

import api
import textInfos
import queue

from . import profiles
from .overlay import WebAccessBmdti, WebAccessObject
from .webAppLib import *


TRACE = lambda *args, **kwargs: None  # @UnusedVariable
#TRACE = log.info


scheduler = None


class WebAppScheduler(threading.Thread):
	
	lastTreeInterceptor = None
	
	def __init__(self):
		super().__init__()
		self.daemon = True
		self.queue = queue.Queue()
		global scheduler
		scheduler = self
		
	def run(self):
		self.stop = False
		while not self.stop:
			try:
				event = self.queue.get(True, 0.5)
			except queue.Empty:
				event = {"eventName": "timeout"}
			if isinstance(event, dict):
				eventName = event.pop("eventName")
				#log.info (u"eventName : %s" % eventName)
				#self.checkTreeInterceptor (eventName)
				func = getattr(self, "event_%s" % eventName, None)
				if func:
					try:
						func(**event)
					except Exception:
						log.exception("Error executing event {}".format(eventName))

				else:
					log.info("event %s is not found" % eventName)
		log.info("webAppScheduler stopped!")

	def send(self, **kwargs):
		self.queue.put(kwargs)
		
	def event_stop(self):
		self.stop = True
		
	def event_timeout(self):
		profiles.onTimeout()
	
	def fakeNext(self = None):
		return True

	def event_webModule(self, name=None, obj=None, webModule=None):
		funcName = 'event_%s' % name
		#log.info("webModule %s will handle the event %s" % (webModule.name, name))
		func = getattr(webModule, funcName, None)
		if func:
			# WebModule event handlers may use speech, wx or NVDAObjects.
			wx.CallAfter(func, obj, self.fakeNext)

	def event_updateNodeManager(self, treeInterceptor, generation=None):
		helper = getattr(treeInterceptor, "webAccess", None)
		if helper is None:
			return
		if not isinstance(treeInterceptor, WebAccessBmdti):
			# Eg. a TreeInterceptor created by a previous instance of this add-on,
			# before it was reloaded: Release its pending update so it is neither stuck
			# nor retried.
			if generation is not None:
				try:
					helper.onScheduledUpdateCompleted(
						generation=generation,
						duration=0.,
						succeeded=True,
					)
				except Exception:
					log.exception()
			return
		if generation is None:
			if helper.nodeManager:
				helper.nodeManager.update()
			return
		t0 = time.monotonic()
		succeeded = True
		try:
			nodeMgr = helper._nodeManager
			if nodeMgr is not None:
				ok = bool(nodeMgr.update(notifyScheduler=False))
				if ok:
					self.event_nodeManagerUpdated(nodeManager=nodeMgr)
				elif nodeMgr.abortedMidParse:
					succeeded = False
		finally:
			helper.onScheduledUpdateCompleted(
				generation=generation,
				duration=time.monotonic() - t0,
				succeeded=succeeded,
			)

	def event_nodeManagerUpdated(self, nodeManager, force=False):
		if not (
			nodeManager
			and nodeManager.treeInterceptor
			and isinstance(nodeManager.treeInterceptor, WebAccessBmdti)
		):
			return
		# Do not load the root WebModule from this thread: Its URL and window title
		# are retrieved through COM objects bound to the main thread, hence it would
		# not be found. Once loaded from the main thread, this event is sent again.
		webModule = nodeManager.treeInterceptor.webAccess.loadedRootWebModule
		if webModule is None:
			return
		ruleManager = webModule.ruleManager
		if ruleManager is not None:
			ruleManager.rootRuleManager.update(nodeManager, force=force)

	def event_ruleManagerUpdated(self, ruleManager):
		# Doesn't work outside of the main thread for Google Chrome 83
		wx.CallAfter(ruleManager.checkPageTitle)
		profiles.requestUpdate()

	def onNodeMoveto(self, node, reason):
		focus = api.getFocusObject()
		if not isinstance(focus, WebAccessObject):
			return
		webModule = focus.webAccess.webModule
	
		if webModule is not None:
			scheduler.send(
				eventName="webModule",
				name='node_gainFocus',
				obj=node, webModule=webModule
			)
