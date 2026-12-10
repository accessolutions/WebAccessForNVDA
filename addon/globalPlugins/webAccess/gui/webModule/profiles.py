# globalPlugins/webAccess/gui/webModule/profiles.py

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

"""Embedded profiles manager dialog for a WebModule."""

__authors__ = ("André-Abush Clause <a.clause@accessolutions.fr>",)


from collections import OrderedDict
from copy import deepcopy

import addonHandler
import config
import wx
from gui import guiHelper

from ... import profiles, webModuleHandler
from ...utils import guarded, messageBox
from ...webModuleHandler import WebModule, getEditableWebModule, save
from .. import ContextualDialog, showContextualDialog

addonHandler.initTranslation()


def _ruleReferencesProfile(rule, key: str) -> bool:
	if rule.properties.profile == key:
		return True
	return any(criteria.properties.dump().get("profile") == key for criteria in rule.criteria)


def _clearWebModuleConfigProfile(webModule: WebModule) -> None:
	if any("profile" in layer.data["WebModule"] for layer in webModule.layers[:-1]):
		# An empty string overrides a profile defined in a lower layer.
		webModule.configProfile = ""
	else:
		layer = webModule.getWritableLayer()
		layer.data["WebModule"].pop("profile", None)
		layer.data["WebModule"].get("overrides", {}).pop("profile", None)
		layer.dirty = True


def _renameProfileInRuleData(data: dict, oldKey: str, newKey: str) -> None:
	if data.get("properties", {}).get("profile") == oldKey:
		data["properties"]["profile"] = newKey
	for criteria in data.get("criteria", ()):
		if criteria.get("properties", {}).get("profile") == oldKey:
			criteria["properties"]["profile"] = newKey


def propagateProfileRename(
	webModule: WebModule,
	oldKey: str,
	newKey: str,
	parent: wx.Window,
) -> bool | None:
	"""Propagate an embedded profile rename to referring rules of the same layer.

	`oldKey` and `newKey` are the previous and new embedded profile keys.
	The rules of the writable layer referring to the old key are updated upon confirmation.
	The rules of other layers (eg. read-only add-on layers) are listed, but not updated.

	Returns:
	 - `None` if there is no rule reference to update or the user declined.
	 - `True` if the rule references have been updated.
	 - `False` if the user cancelled.
	"""
	mgr = webModule.ruleManager
	writableLayer = webModule.getWritableLayer().name
	dependents = [rule for rule in mgr.getRules() if _ruleReferencesProfile(rule, oldKey)]
	if not dependents:
		return None
	sameLayer = sorted(
		(dependent for dependent in dependents if dependent.layer == writableLayer),
		key=lambda dependent: dependent.name,
	)
	otherLayers = sorted(
		(dependent for dependent in dependents if dependent.layer != writableLayer),
		key=lambda dependent: (dependent.layer, dependent.name),
	)
	parts = []
	if sameLayer:
		parts.append(
			# Translators: A prompt upon renaming an embedded profile referred to by rules
			_('The embedded profile "{oldName}" is referred to by the following rules:\n{rules}').format(
				oldName=oldKey,
				rules="\n".join(f"  - {dependent.name}" for dependent in sameLayer),
			),
		)
	if otherLayers:
		parts.append(
			# Translators: A mention upon renaming an embedded profile referred to by rules in other layers
			_("Rules of other layers referring to it, which will not be updated:\n{rules}").format(
				rules="\n".join(f"  - {dependent.name} ({dependent.layer})" for dependent in otherLayers),
			),
		)
	if webModuleHandler.hasCustomModule(webModule.name):
		parts.append(
			# Translators: A mention upon renaming an embedded profile of a WebModule having Python code
			_("The Python code of this WebModule may also refer to this profile by its name."),
		)
	if sameLayer:
		# Translators: A prompt upon renaming an embedded profile referred to by rules
		parts.append(_('Update these references to "{newName}"?').format(newName=newKey))
		style = wx.YES_NO | wx.CANCEL | wx.ICON_QUESTION
	else:
		# Translators: A prompt upon renaming an embedded profile referred to by rules
		parts.append(_("Rename anyway? These references will be considered as not matched."))
		style = wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING
	res = messageBox(
		"\n\n".join(parts),
		# Translators: The title of a prompt upon renaming an embedded profile
		caption=_("Embedded profile renamed"),
		style=style,
		parent=parent,
	)
	if res == wx.CANCEL or (not sameLayer and res != wx.YES):
		return False
	if res != wx.YES or not sameLayer:
		return None
	for dependent in sameLayer:
		dependentData = dependent.dump()
		_renameProfileInRuleData(dependentData, oldKey, newKey)
		mgr.removeRule(dependent)
		mgr.loadRule(dependent.layer, dependent.name, dependentData)
	webModule.getLayer(writableLayer, raiseIfMissing=True).dirty = True
	return True


class Dialog(ContextualDialog):
	def __init__(self, parent, modal: bool = False):
		self._modal = modal
		super().__init__(
			parent,
			style=wx.DEFAULT_DIALOG_STYLE | wx.MAXIMIZE_BOX | wx.RESIZE_BORDER,
		)
		scale = self.scale
		mainSizer = wx.BoxSizer(wx.VERTICAL)
		contentsSizer = wx.BoxSizer(wx.VERTICAL)

		# Translators: The label for the embedded profiles list in the Embedded Profiles Manager dialog
		item = wx.StaticText(self, label=_("Embedded profiles:"))
		contentsSizer.Add(item)
		contentsSizer.AddSpacer(scale(guiHelper.SPACE_BETWEEN_ASSOCIATED_CONTROL_VERTICAL))

		listRowSizer = wx.BoxSizer(wx.HORIZONTAL)
		item = self.profilesList = wx.ListBox(self, size=scale(350, 200))
		item.Bind(wx.EVT_LISTBOX, self.onProfilesListChoice)
		item.Bind(wx.EVT_LISTBOX_DCLICK, self.onProfilesListActivated)
		listRowSizer.Add(item, proportion=1, flag=wx.EXPAND)
		listRowSizer.AddSpacer(scale(guiHelper.SPACE_BETWEEN_ASSOCIATED_CONTROL_HORIZONTAL))

		buttons = guiHelper.ButtonHelper(wx.VERTICAL)
		# Translators: A button in the Embedded Profiles Manager dialog
		item = self.newButton = buttons.addButton(self, label=_("&New..."))
		item.Bind(wx.EVT_BUTTON, self.onNew)
		# Translators: A button in the Embedded Profiles Manager dialog
		item = self.renameButton = buttons.addButton(self, label=_("&Rename..."))
		item.Bind(wx.EVT_BUTTON, self.onRename)
		# Translators: A button in the Embedded Profiles Manager dialog
		item = self.deleteButton = buttons.addButton(self, label=_("&Delete"))
		item.Bind(wx.EVT_BUTTON, self.onDelete)
		# Translators: A button in the Embedded Profiles Manager dialog
		item = self.editSettingsButton = buttons.addButton(self, label=_("&Edit settings..."))
		item.Bind(wx.EVT_BUTTON, self.onEditSettings)
		listRowSizer.Add(buttons.sizer)

		contentsSizer.Add(listRowSizer, proportion=1, flag=wx.EXPAND)
		mainSizer.Add(
			contentsSizer,
			border=scale(guiHelper.BORDER_FOR_DIALOGS),
			flag=wx.ALL | wx.EXPAND,
			proportion=1,
		)
		mainSizer.Add(
			self.CreateSeparatedButtonSizer(wx.CLOSE),
			flag=wx.EXPAND | wx.BOTTOM | wx.LEFT | wx.RIGHT,
			border=scale(guiHelper.BORDER_FOR_DIALOGS),
		)
		self.EscapeId = wx.ID_CLOSE
		self.Bind(wx.EVT_BUTTON, self.onClose, id=wx.ID_CLOSE)
		self.Bind(wx.EVT_CHAR_HOOK, self.onCharHook)
		mainSizer.Fit(self)
		self.Sizer = mainSizer
		self.CentreOnScreen()
		self.profilesList.SetFocus()

	def initData(self, context):
		super().initData(context)
		self.profileKeys: tuple[str, ...] = ()
		self.lockedKeys: set[str] = set()
		self.editSettingsButton.Show(not self._modal)
		self.refreshTitle()
		self.refreshProfilesList()

	def refreshTitle(self):
		webModule = self.context["webModule"]
		# Translators: The title of the Embedded Profiles Manager dialog
		title = _("Web Module {name} - Embedded profiles").format(name=webModule.name)
		if config.conf["webAccess"]["devMode"]:
			title += " ({})".format("/".join(layer.name for layer in webModule.layers))
		self.Title = title

	def getSelectedProfileKey(self) -> str | None:
		index = self.profilesList.Selection
		if index == wx.NOT_FOUND or index >= len(self.profileKeys):
			return None
		return self.profileKeys[index]

	def refreshProfilesList(self, selectKey: str | None = None):
		webModule = self.context["webModule"]
		try:
			writableLayer = webModule.getWritableLayer()
		except LookupError:
			writableLayer = None
		# Keys defined in other layers cannot be renamed or deleted from this one
		self.lockedKeys = {
			key
			for layer in webModule.layers
			if layer is not writableLayer
			for key in layer.data.get("Profiles", {})
		}
		previousKey = self.getSelectedProfileKey()
		keys = self.profileKeys = tuple(webModule.getProfileKeys())
		self.profilesList.SetItems(
			[
				# Translators: An embedded profile defined in a read-only layer, in the Embedded Profiles Manager
				_("{name} (inherited)").format(name=key) if key in self.lockedKeys else key
				for key in keys
			],
		)
		targetKey = selectKey if selectKey is not None else previousKey
		if targetKey in keys:
			self.profilesList.Selection = keys.index(targetKey)
		elif keys:
			self.profilesList.Selection = 0
		else:
			self.profilesList.Selection = wx.NOT_FOUND
		self.refreshButtons()

	def refreshButtons(self):
		key = self.getSelectedProfileKey()
		unlocked = key is not None and key not in self.lockedKeys
		self.renameButton.Enable(unlocked)
		self.deleteButton.Enable(unlocked)
		self.editSettingsButton.Enable(key is not None)

	def promptProfileKey(self, title: str, value: str = "") -> str | None:
		webModule = self.context["webModule"]
		original = value
		existingKeys = set(webModule.getProfileKeys())
		while True:
			with wx.TextEntryDialog(
				self,
				# Translators: The label of a field in the dialog to name an embedded profile
				_("Profile name:"),
				title,
				value=value,
			) as dlg:
				if dlg.ShowModal() != wx.ID_OK:
					return None
				key = dlg.Value.strip()
			if not key:
				continue
			if original and key == original:
				return None
			if key in existingKeys:
				messageBox(
					# Translators: An error message in the Embedded Profiles Manager dialog
					_("An embedded profile with this name already exists."),
					# Translators: The title of an error message dialog
					_("Error"),
					wx.OK | wx.ICON_ERROR,
					self,
				)
				value = key
				continue
			if (
				key in config.conf.listProfiles()
				and messageBox(
					_(
						# Translators: A warning in the Embedded Profiles Manager dialog
						"An NVDA profile with this name exists. "
						"The embedded profile will take precedence. Do you want to continue?",
					),
					# Translators: The title of a warning dialog
					_("Warning"),
					wx.YES_NO | wx.ICON_WARNING,
					self,
				)
				!= wx.YES
			):
				value = key
				continue
			return key

	@guarded
	def onCharHook(self, evt: wx.KeyEvent):
		keyCode = evt.GetKeyCode()
		mods = evt.GetModifiers()
		if keyCode == wx.WXK_ESCAPE:
			evt.Skip()
			return
		if mods == wx.MOD_NONE:
			if keyCode == wx.WXK_DELETE and self.profilesList.HasFocus():
				self.onDelete(None)
				return
			if keyCode == wx.WXK_F2:
				self.onRename(None)
				return
			if (
				keyCode in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER)
				and self.profilesList.HasFocus()
				and not self._modal
				and self.editSettingsButton.Enabled
			):
				self.onEditSettings(None)
				return
		evt.Skip()

	@guarded
	def onProfilesListChoice(self, evt):
		self.refreshButtons()

	@guarded
	def onProfilesListActivated(self, evt):
		if not self._modal and self.editSettingsButton.Enabled:
			self.onEditSettings(evt)

	@guarded
	def onNew(self, evt):
		# Translators: The title of the dialog to create an embedded profile
		key = self.promptProfileKey(_("New embedded profile"))
		if key is None:
			return
		webModule = getEditableWebModule(self.context["webModule"])
		if not webModule:
			return
		webModule.setProfileData(key, OrderedDict())
		if not save(webModule, prompt=self.Title):
			return
		self.context["webModule"] = webModule
		self.refreshTitle()
		self.refreshProfilesList(selectKey=key)
		self.profilesList.SetFocus()

	@guarded
	def onRename(self, evt):
		oldKey = self.getSelectedProfileKey()
		if oldKey is None or oldKey in self.lockedKeys:
			wx.Bell()
			return
		# Translators: The title of the dialog to rename an embedded profile
		newKey = self.promptProfileKey(_("Rename embedded profile"), value=oldKey)
		if newKey is None:
			return
		webModule = getEditableWebModule(self.context["webModule"])
		if not webModule:
			return
		if propagateProfileRename(webModule, oldKey, newKey, self) is False:
			return
		dirtyData = profiles.popDirtyEmbeddedProfileData(webModule, oldKey)
		data = dirtyData if dirtyData is not None else deepcopy(webModule.getProfileData(oldKey) or {})
		webModule.deleteProfileData(oldKey)
		webModule.setProfileData(newKey, data)
		if (webModule.configProfile or None) == oldKey:
			webModule.configProfile = newKey
		if not save(webModule, prompt=self.Title):
			return
		self.context["webModule"] = webModule
		self.refreshTitle()
		self.refreshProfilesList(selectKey=newKey)
		self.profilesList.SetFocus()

	@guarded
	def onDelete(self, evt):
		key = self.getSelectedProfileKey()
		if key is None or key in self.lockedKeys:
			wx.Bell()
			return
		webModule = self.context["webModule"]
		parts = [
			# Translators: A confirmation prompt in the Embedded Profiles Manager dialog
			_("Are you sure you want to delete this embedded profile?") + f"\n\n{key}",
		]
		style = wx.YES_NO | wx.CANCEL | wx.ICON_QUESTION
		if (webModule.configProfile or None) == key:
			parts.append(
				_(
					# Translators: A mention in the confirmation prompt upon deleting an embedded profile
					"This profile is currently selected as the default configuration profile of the web module.",
				),
			)
			style = wx.YES_NO | wx.CANCEL | wx.NO_DEFAULT | wx.ICON_WARNING
		dependents = sorted(
			(rule for rule in webModule.ruleManager.getRules() if _ruleReferencesProfile(rule, key)),
			key=lambda rule: (rule.layer, rule.name),
		)
		if dependents:
			parts.append(
				_(
					# Translators: A mention in the confirmation prompt upon deleting an embedded profile
					"This profile is referred to by the following rules:\n{rules}\n"
					"These references will be considered as not matched.",
				).format(
					rules="\n".join(f"  - {dependent.name} ({dependent.layer})" for dependent in dependents),
				),
			)
			style = wx.YES_NO | wx.CANCEL | wx.NO_DEFAULT | wx.ICON_WARNING
		if (
			messageBox(
				"\n\n".join(parts),
				# Translators: The title of a confirmation prompt
				_("Confirm Deletion"),
				style,
				self,
			)
			!= wx.YES
		):
			return
		webModule = getEditableWebModule(webModule)
		if not webModule:
			return
		profiles.popDirtyEmbeddedProfileData(webModule, key)
		webModule.deleteProfileData(key)
		if (webModule.configProfile or None) == key:
			_clearWebModuleConfigProfile(webModule)
		if not save(webModule, prompt=self.Title):
			return
		self.context["webModule"] = webModule
		self.refreshTitle()
		self.refreshProfilesList()
		self.profilesList.SetFocus()

	@guarded
	def onEditSettings(self, evt):
		key = self.getSelectedProfileKey()
		if key is None:
			wx.Bell()
			return
		webModule = getEditableWebModule(self.context["webModule"])
		if not webModule:
			return
		self.context["webModule"] = webModule
		self.Disable()
		if not profiles.editEmbeddedProfile(webModule, key, onClose=self.onEditSettingsClosed):
			self.Enable()

	def onEditSettingsClosed(self):
		if not self:
			return
		webModule = self.context["webModule"]
		focus = self.context.get("focusObject")
		ti = getattr(focus, "treeInterceptor", None)
		if ti is not None and hasattr(ti, "webAccess"):
			running = ti.webAccess.loadedRootWebModule
			if running is not None:
				if running.name == webModule.name:
					webModule = running
				else:
					for sub in running.ruleManager.subModules.all():
						if sub.name == webModule.name:
							webModule = sub
							break
		self.context["webModule"] = webModule
		self.Enable()
		self.refreshTitle()
		self.refreshProfilesList(selectKey=self.getSelectedProfileKey())
		self.Raise()
		self.profilesList.SetFocus()

	@guarded
	def onClose(self, evt):
		if self._modal:
			self.EndModal(wx.ID_CLOSE)
		else:
			self.DestroyLater()


def show(context, parent=None):
	return showContextualDialog(Dialog, context, parent, modal=parent is not None)
