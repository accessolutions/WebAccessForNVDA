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
		focus = api.getFocusObject()
		if not (
			isinstance(focus, WebAccessObject)
			and focus.webAccess.treeInterceptor
		):
			return
		self.send(
			eventName="updateNodeManager",
			treeInterceptor=focus.webAccess.treeInterceptor,
		)
	
	def fakeNext(self = None):
		return True

	def event_webModule(self, name=None, obj=None, webModule=None):
		funcName = 'event_%s' % name
		#log.info("webModule %s will handle the event %s" % (webModule.name, name))
		func = getattr(webModule, funcName, None)
		if func:
			func(obj, self.fakeNext)
	
	def event_treeInterceptor_gainFocus(self, treeInterceptor, firstGainFocus):
		# TODO: Isn't it dead code?
		log.error("event_treeInterceptor_gainFocus")
		hadFirstGainFocus=treeInterceptor._hadFirstGainFocus
		treeInterceptor._hadFirstGainFocus = True
		if not hadFirstGainFocus:
			# This treeInterceptor is gaining focus for the first time.
			# Fake a focus event on the focus object, as the treeInterceptor may have missed the actual focus event.
			#focus = api.getFocusObject()
			#self.event_gainFocus(focus, lambda: focus.event_gainFocus())
			if not treeInterceptor.passThrough:
				# We only set the caret position if in browse mode.
				# If in focus mode, the document must have forced the focus somewhere,
				# so we don't want to override it.
				initialPos = treeInterceptor._getInitialCaretPos()
				if initialPos:
					treeInterceptor.selection = treeInterceptor.makeTextInfo(initialPos)
				#browseMode.reportPassThrough(treeInterceptor)
		self.send(eventName="updateNodeManager", treeInterceptor=treeInterceptor)

	def event_updateNodeManager(self, treeInterceptor):
		if not (
			isinstance(treeInterceptor, WebAccessBmdti)
			and treeInterceptor.webAccess.nodeManager
		):
			return
		treeInterceptor.webAccess.nodeManager.update()

	def event_nodeManagerUpdated(self, nodeManager):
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
			ruleManager.rootRuleManager.update(nodeManager)

	def event_ruleManagerUpdated(self, ruleManager):
		# Doesn't work outside of the main thread for Google Chrome 83
		wx.CallAfter(ruleManager.checkPageTitle)
		profiles.requestUpdate()

	def event_gainFocus(self, obj):
		pass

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
