# globalPlugins/webAccess/gui/webModule/manager.py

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


__authors__ = (
	"Julien Cochuyt <j.cochuyt@accessolutions.fr>",
	"André-Abush Clause <a.clause@accessolutions.fr>",
	"Gatien Bouyssou <gatien.bouyssou@francetravail.fr>",
)


from typing import TYPE_CHECKING

import addonHandler
import wx

addonHandler.initTranslation()
import gui
from gui import guiHelper

from ...utils import guarded
from .. import ContextualDialog, ListCtrlAutoWidth, showContextualDialog

if TYPE_CHECKING:
	from ...webModuleHandler.webModule import WebModule


class Dialog(ContextualDialog):
	def __init__(self, parent):
		super().__init__(
			parent,
			# Translators: The title of the Web Modules Manager dialog
			title=_("Web Modules Manager"),
			style=wx.DEFAULT_DIALOG_STYLE | wx.MAXIMIZE_BOX | wx.RESIZE_BORDER,
		)
		scale = self.scale
		mainSizer = wx.BoxSizer(wx.VERTICAL)
		gbSizer = wx.GridBagSizer()
		mainSizer.Add(
			gbSizer,
			border=scale(guiHelper.BORDER_FOR_DIALOGS),
			flag=wx.ALL | wx.EXPAND,
			proportion=1,
		)
		row = 0
		col = 0
		item = wx.StaticText(
			self,
			# Translators: The label for the modules list in the
			# Web Modules dialog.
			label=_("Available Web Modules:"),
		)
		gbSizer.Add(item, (row, col), flag=wx.EXPAND)

		row += 1
		gbSizer.Add(scale(0, guiHelper.SPACE_BETWEEN_ASSOCIATED_CONTROL_VERTICAL), (row, col))

		row += 1
		item = self.modulesList = ListCtrlAutoWidth(self, style=wx.LC_REPORT)
		# Translators: The label for a column of the web modules list
		item.InsertColumn(0, _("Name"), width=150)
		# Translators: The label for a column of the web modules list
		item.InsertColumn(1, _("Trigger"))
		item.Bind(
			wx.EVT_LIST_ITEM_FOCUSED,
			self.onModulesListItemSelected,
		)
		gbSizer.Add(item, (row, col), span=(10, 1), flag=wx.EXPAND)
		gbSizer.AddGrowableRow(row + 9)
		gbSizer.AddGrowableCol(col)

		col += 1
		gbSizer.Add(scale(guiHelper.SPACE_BETWEEN_ASSOCIATED_CONTROL_HORIZONTAL, 0), (row, col))

		col += 1
		item = self.moduleCreateButton = wx.Button(
			self,
			# Translators: The label for a button in the Web Modules Manager
			label=_("&New web module..."),
		)
		item.Bind(wx.EVT_BUTTON, self.onModuleCreate)
		gbSizer.Add(item, (row, col), flag=wx.EXPAND)

		row += 1
		gbSizer.Add(scale(0, guiHelper.SPACE_BETWEEN_VERTICAL_DIALOG_ITEMS), (row, col))

		row += 1
		# Translators: The label for a button in the Web Modules Manager dialog
		item = self.moduleEditButton = wx.Button(self, label=_("&Edit..."))
		item.Disable()
		item.Bind(wx.EVT_BUTTON, self.onModuleEdit)
		gbSizer.Add(item, (row, col), flag=wx.EXPAND)

		row += 1
		gbSizer.Add(scale(0, guiHelper.SPACE_BETWEEN_VERTICAL_DIALOG_ITEMS), (row, col))

		row += 1
		# Translators: The label for a button in the Web Modules Manager dialog
		item = self.rulesManagerButton = wx.Button(self, label=_("Manage &rules..."))
		item.Disable()
		item.Bind(wx.EVT_BUTTON, self.onRulesManager)
		gbSizer.Add(item, (row, col), flag=wx.EXPAND)

		row += 1
		gbSizer.Add(scale(0, guiHelper.SPACE_BETWEEN_VERTICAL_DIALOG_ITEMS), (row, col))

		row += 1
		# Translators: The label for a button in the Web Modules Manager dialog
		item = self.profilesManagerButton = wx.Button(self, label=_("Manage embedded &profiles..."))
		item.Disable()
		item.Bind(wx.EVT_BUTTON, self.onProfilesManager)
		gbSizer.Add(item, (row, col), flag=wx.EXPAND)

		row += 1
		gbSizer.Add(scale(0, guiHelper.SPACE_BETWEEN_VERTICAL_DIALOG_ITEMS), (row, col))

		row += 1
		item = self.moduleDeleteButton = wx.Button(
			self,
			# Translators: The label for a button in the
			# Web Modules Manager dialog
			label=_("&Delete"),
		)
		item.Disable()
		item.Bind(wx.EVT_BUTTON, self.onModuleDelete)
		gbSizer.Add(item, (row, col), flag=wx.EXPAND)

		mainSizer.Add(
			self.CreateSeparatedButtonSizer(wx.CLOSE),
			flag=wx.EXPAND | wx.BOTTOM | wx.LEFT | wx.RIGHT,
			border=scale(guiHelper.BORDER_FOR_DIALOGS),
		)
		self.Bind(wx.EVT_CHAR_HOOK, self.onCharHook)
		self.SetSize(scale(790, 400))
		self.SetSizer(mainSizer)
		self.CentreOnScreen()
		self.modulesList.SetFocus()

	def initData(self, context):
		super().initData(context)
		module = context.get("webModule", None)
		self.refreshModulesList(selectItem=module)

	@guarded
	def onCharHook(self, evt):
		keycode = evt.GetKeyCode()
		if keycode == wx.WXK_ESCAPE:
			# Try to limit the difficulty of closing the dialog using the keyboard
			# in the event of an error later in this function
			evt.Skip()
			return
		elif keycode == wx.WXK_DELETE:
			self.onModuleDelete(None)
			return
		elif keycode == wx.WXK_F2:
			self.onModuleEdit(None)
			return
		elif keycode == wx.WXK_F3:
			self.onRulesManager(None)
			return
		elif keycode == wx.WXK_F4 and evt.GetModifiers() == wx.MOD_NONE:
			self.onProfilesManager(None)
			return
		evt.Skip()

	def _refreshContextWebModule(self):
		focus = self.context.get("focusObject")
		ti = getattr(focus, "treeInterceptor", None)
		if ti is not None and hasattr(ti, "webAccess"):
			webModule = ti.webAccess.webModule
			if webModule is not None:
				self.context["webModule"] = webModule

	@guarded
	def onModuleCreate(self, evt=None):
		context = self.context.copy()
		context["new"] = True
		context.pop("data", None)
		from .editor import show

		if show(context, self):
			self._refreshContextWebModule()
			self.refreshModulesList(selectItem=context["webModule"])

	@guarded
	def onModuleDelete(self, evt=None):
		index = self.modulesList.GetFirstSelected()
		if index < 0:
			wx.Bell()
			return
		webModule = self.modules[index]
		from ...webModuleHandler import delete

		if delete(webModule=webModule):
			self._refreshContextWebModule()
			self.refreshModulesList()

	@guarded
	def onModuleEdit(self, evt=None):
		index = self.modulesList.GetFirstSelected()
		if index < 0:
			wx.Bell()
			return
		context = self.context.copy()
		context.pop("new", None)
		context.pop("data", None)
		context["webModule"] = self.modules[index]
		from .editor import show

		if show(context, self):
			self._refreshContextWebModule()
			self.refreshModulesList(selectItem=context["webModule"])

	@guarded
	def onModulesListItemSelected(self, evt):
		self.refreshButtons()

	@guarded
	def onProfilesManager(self, evt=None):
		index = self.modulesList.GetFirstSelected()
		if index < 0:
			wx.Bell()
			return
		webModule = self.modules[index]
		context = self.context.copy()
		context["webModule"] = webModule
		from .profiles import show

		show(context, self)
		self._refreshContextWebModule()
		self.refreshModulesList(selectItem=context["webModule"])

	@guarded
	def onRulesManager(self, evt=None):
		index = self.modulesList.GetFirstSelected()
		if index < 0:
			wx.Bell()
			return
		webModule = self.modules[index]
		context = self.context.copy()
		if not webModule.equals(context.get("webModule")):
			context["webModule"] = webModule
			context.pop("result", None)
		from ..rule.manager import show

		show(context, self)

	def refreshButtons(self):
		index = self.modulesList.GetFirstSelected()
		hasSelection = index >= 0
		self.moduleEditButton.Enable(hasSelection)
		self.rulesManagerButton.Enable(hasSelection)
		self.profilesManagerButton.Enable(hasSelection)
		from ...webModuleHandler import canDelete

		self.moduleDeleteButton.Enable(hasSelection and canDelete(self.modules[index]))

	def refreshModulesList(self, selectIndex: int | None = None, selectItem: "WebModule" = None):
		ctrl = self.modulesList
		ctrl.DeleteAllItems()
		contextModule = self.context.get("webModule")
		contextModules = (
			{
				(module.name, module.layers[0].storeRef): module
				for module in list(reversed(contextModule.ruleManager.subModules.all())) + [contextModule]
			}
			if contextModule
			else {}
		)
		modules = self.modules = []
		from ...webModuleHandler import getWebModules

		for index, module in enumerate(getWebModules()):
			if selectIndex is None and module.equals(selectItem):
				selectIndex = index
			module = contextModules.get((module.name, module.layers[0].storeRef), module)
			trigger = " {} ".format(_("and")).join(
				([f"url={url}" for url in (module.url if module.url else [])])
				+ ([f"title={module.windowTitle}"] if module.windowTitle else []),
			)
			ctrl.Append(
				(
					module.name,
					trigger,
				),
			)
			modules.append(module)

		if selectIndex is None:
			selectIndex = min(0, len(modules) - 1)
		else:
			selectIndex %= len(modules)
		if selectIndex >= 0:
			ctrl.Select(selectIndex, on=1)
			ctrl.Focus(selectIndex)
		self.refreshButtons()


def show(context):
	showContextualDialog(Dialog, context, gui.mainFrame)
