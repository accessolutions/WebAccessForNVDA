# globalPlugins/webAccess/webModuleHandler/webModule.py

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
	"Yannick Plassiard <yan@mistigri.org>",
	"Frédéric Brugnot <f.brugnot@accessolutions.fr>",
	"Julien Cochuyt <j.cochuyt@accessolutions.fr>",
	"André-Abush Clause <a.clause@accessolutions.fr>",
	"Gatien Bouyssou <gatien.bouyssou@francetravail.fr>",
)


from collections import OrderedDict
from copy import deepcopy

import addonHandler

addonHandler.initTranslation()
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, ClassVar

import api
import baseObject
import config
import controlTypes
import NVDAState
import scriptHandler
import speech
import ui
from logHandler import log

from ..lib.markdown2 import markdown
from ..lib.packaging import version
from ..webAppLib import playWebAccessSound

if TYPE_CHECKING:
	from ..profiles import ProfileContext, ProfileHandle


class InvalidApiVersion(version.InvalidVersion):
	pass


def _mergeProfileData(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
	merged = deepcopy(dict(base))
	for key, value in override.items():
		if isinstance(value, Mapping) and isinstance(merged.get(key), Mapping):
			merged[key] = _mergeProfileData(merged[key], value)
		else:
			merged[key] = deepcopy(value)
	return merged


def _diffProfileData(data: Mapping[str, Any], base: Mapping[str, Any]) -> dict[str, Any]:
	diff = {}
	for key, value in data.items():
		baseValue = base.get(key)
		if isinstance(value, Mapping) and isinstance(baseValue, Mapping):
			subDiff = _diffProfileData(value, baseValue)
			if subDiff:
				diff[key] = subDiff
		elif key not in base or value != baseValue:
			diff[key] = deepcopy(value)
	return diff


class WebModuleDataLayer(baseObject.AutoPropertyObject):
	def __init__(self, name, data, storeRef, readOnly=None):
		self.name = name
		self.data = data
		self.storeRef = storeRef
		if readOnly is not None:
			self.readOnly = readOnly
		self.dirty = False

	def __repr__(self):
		return f"<WebModuleDataLayer (name={self.name!r}, storeRef={self.storeRef!r}>"

	def _get_readOnly(self):
		if not NVDAState.shouldWriteToDisk():
			return True
		storeRef = self.storeRef
		if storeRef is not None:
			if not (isinstance(storeRef, tuple) and len(storeRef) > 1):
				log.error(f"Unhandled storeRef format: {storeRef!r}")
				return True
			storeName = self.storeRef[0]
			if storeName == "userConfig":
				if config.conf["webAccess"]["disableUserConfig"]:
					return True
			elif storeName == "scratchpad":
				if not config.conf["webAccess"]["devMode"]:
					return True
			elif storeName == "addons" and not (
				config.conf["webAccess"]["devMode"] and config.conf["webAccess"]["writeInAddons"]
			):
				return True
		return False


class WebModule(baseObject.ScriptableObject):
	API_VERSION = version.parse("0.13")
	"""The version of the Python API offered to custom WebModules.

	Bump the minor version upon each addition, so that custom WebModules can declare
	the version they rely on, and are cleanly refused by older versions of this add-on.

	0.8: Introduces configuration profiles.
	0.9: Introduces `Rule.alternativesMode` (see `ruleHandler.alternatives.AlternativesMode`).
	0.10: Alternatives (Criteria) overrides & disabled gestures:
		`Rule.disabledGestures`, `Criteria.disabledGestures`,
		`Criteria.getEffectiveGestures()`, `PropertiesBase.isOverride`, `isOverridden()`
		and `getInheritedValue()`.
	0.11: Search modes of selectors: `Selector.mode` (see `ruleHandler.searchMode.SearchMode`),
		`Selector.css` and the `cssSelectors` module. References between rules:
		`RuleManager.resolveRule()`, `getActiveRules()` and `getDependents()`.
	0.12: Negative values for `Selector.index` (counting from the end).
	0.13: Built-in actions "movetoNext" and "movetoPrevious" (see
		`ruleHandler.NAVIGATION_ACTIONS`), `Result.movetoSibling()`, `Result.getBinding()`
		and the `predicate` parameter of `RuleManager.quickNav()`.
	"""
	MIN_API_VERSION = version.parse("0.7")
	"""The oldest version still supported by custom WebModules.

	Raise only upon a breaking change of the API.
	"""

	FORMAT_VERSION_STR = "0.18-dev"
	FORMAT_VERSION = version.parse(FORMAT_VERSION_STR)

	def __init__(self):
		super().__init__()
		self.layers: Sequence[WebModuleDataLayer] = []
		self.activePageTitle = None
		self.activePageIdentifier = None
		from ..ruleHandler import RuleManager

		self.ruleManager = RuleManager(self)

	def __repr__(self):
		return "WebModule {name}".format(
			name=self.name if self.name is not None else "<noName>",
		)

	def _get_help(self):
		return self._getLayeredProperty("help")

	def _set_help(self, value):
		self._setLayeredProperty("help", value)

	def _get_name(self):
		return self._getLayeredProperty("name")

	def _set_name(self, value):
		self._setLayeredProperty("name", value)

	_cache_pageTitle = False

	def _get_configProfile(self):
		"""The profile activated along with this WebModule.

		Stored as "profile" in the JSON data.
		"""
		return self._getLayeredProperty("profile")

	def _set_configProfile(self, value):
		self._setLayeredProperty("profile", value)

	def _get_pageTitle(self):
		title = self.activePageTitle
		if not title:
			try:
				title = self.ruleManager.getPageTitle()
			except Exception:
				log.exception(
					f'Error while retrieving page title in WebModule "{self.name}"',
				)
		if not title:
			title = api.getForegroundObject().name
		return title or ""

	def _get_url(self):
		return self._getLayeredProperty("url")

	def _set_url(self, value):
		self._setLayeredProperty("url", value)

	def _get_windowTitle(self):
		return self._getLayeredProperty("windowTitle")

	def _set_windowTitle(self, value):
		self._setLayeredProperty("windowTitle", value)

	def chooseNVDAObjectOverlayClasses(self, obj, clsList):
		"""
		Choose NVDAObject overlay classes for a given NVDAObject.

		This works in a similar manner as the methods with the same name in
		AppModule and GlobalPlugin but comes into play much later: It is
		called only when the TreeInterceptor is set on the NVDAObject. Hence,
		if removing a class from the list, beware its earlier presence might
		have had side effects.

		Also, this method should return:
		 - A sequence of the newly classes for which the method
		   `initOverlayClass` should be called once the object is mutated.
		 - `True`, if the object should be mutated but no method should
		   be called.
		 - Any negative value, if the object should not be mutated at all.
		"""
		return False

	def getScript(self, gesture):
		return super().getScript(gesture) or self.ruleManager.getScript(gesture)

	def createRule(self, data):
		from ..ruleHandler import Rule

		return Rule(self.ruleManager, data)

	def dump(self, layerName):
		layer = self.getLayer(layerName, raiseIfMissing=True)
		data = layer.data
		data["formatVersion"] = self.FORMAT_VERSION_STR
		data["Rules"] = self.ruleManager.dump(layerName)
		return layer

	def equals(self, obj):
		"""Check if `obj` represents an instance of the same `WebModule`.

		This cannot be achieved by implementing the usual `__eq__` method
		because `baseObjects.AutoPropertyObject.__new__` requires it to
		operate on identity as it stores the instance as key in a `WeakKeyDictionnary`
		in order to later invalidate property cache.
		"""
		if type(self) is not type(obj):
			return False
		if self.name != obj.name:
			return False
		if len(self.layers) != len(obj.layers):
			return False
		for i in range(len(self.layers)):
			l1 = self.layers[i]
			l2 = obj.layers[i]
			if l1.name != l2.name or l1.storeRef != l2.storeRef:
				return False
		return True

	def getProfileKeys(self) -> list[str]:
		"""The keys of the profiles embedded in this WebModule, across all layers."""
		keys = []
		for layer in self.layers:
			for key in layer.data.get("Profiles", {}):
				if key not in keys:
					keys.append(key)
		return keys

	def getProfileData(
		self,
		key: str,
		layers: Sequence[WebModuleDataLayer] | None = None,
	) -> dict[str, Any] | None:
		"""The configuration of an embedded profile, merged across the given, or all, layers.

		Each layer only stores its differences with the layers below.
		"""
		merged = None
		for layer in self.layers if layers is None else layers:
			data = layer.data.get("Profiles", {}).get(key)
			if data is not None:
				merged = _mergeProfileData(merged or {}, data)
		return merged

	def setProfileData(self, key: str, data: Mapping[str, Any]) -> None:
		"""Store in the writable layer the differences with the layers below."""
		layer = self.getWritableLayer()
		base = self.getProfileData(key, layers=self.layers[: self.layers.index(layer)]) or {}
		diff = _diffProfileData(data, base)
		profiles = layer.data.setdefault("Profiles", OrderedDict())
		if profiles.get(key) != diff:
			profiles[key] = diff
			layer.dirty = True

	def deleteProfileData(self, key: str) -> None:
		"""Delete an embedded profile from the writable layer.

		Raises `LookupError` if it is not defined in this layer.
		"""
		layer = self.getWritableLayer()
		del layer.data.get("Profiles", {})[key]
		layer.dirty = True

	def getProfiles(self, context: "ProfileContext") -> Sequence[str]:
		"""Override to activate profiles depending on the given context.

		Returns profile references, either keys of profiles embedded in this WebModule
		or names of NVDA profiles, from the lowest to the highest priority.

		When overridden, it is called upon each focus change and caret movement
		while this WebModule is active. Calling `pushProfile` or `requestProfileUpdate`
		from it has no effect.
		"""
		return ()

	def pushProfile(self, ref: str) -> "ProfileHandle":
		"""Activate a profile while this WebModule is active, until the returned handle is released.

		The handle can be used as a context manager:
			with self.pushProfile("myProfile"):
				...

		The profile is applied right away. Note that speech queued meanwhile might be spoken
		after it is released.
		"""
		from .. import profiles

		return profiles.pushProfile(self, ref)

	def requestProfileUpdate(self) -> None:
		"""Request the profiles to be resolved again, eg. when `getProfiles` would return a
		different result.
		"""
		from .. import profiles

		profiles.requestUpdate()

	def isReadOnly(self):
		try:
			return not bool(self.getWritableLayer())
		except LookupError:
			return True

	def load(self, layerName, index=None, data=None, storeRef=None, readOnly=None):
		# Build the new layer before unloading the existing one, which is kept if this fails.
		layer = None
		if data is not None:
			from .dataRecovery import recover

			recover(data)
			layer = WebModuleDataLayer(layerName, data, storeRef, readOnly=readOnly)
		elif storeRef is not None:
			from . import store

			layer = store.getData(storeRef)
			layer.name = layerName
			if readOnly is not None:
				layer.readOnly = readOnly
			data = layer.data
			from .dataRecovery import recover

			recover(data)
		for candidateIndex, candidate in enumerate(self.layers):
			if candidate.name == layerName:
				self.unload(layerName)
				if index is None:
					index = candidateIndex
		if layer is None:
			data = OrderedDict({"WebModule": OrderedDict()})
			data["WebModule"] = OrderedDict()
			data["WebModule"]["name"] = self.name
			for attr in ("url", "windowTitle"):  # FIXME: Why not "help" as whell?
				value = getattr(self, attr)
				if value:
					data["WebModule"][attr] = value
					if self.layers:
						# Let further updates of the lower layers take precedence.
						data["WebModule"].setdefault("overrides", {})[attr] = value
			layer = WebModuleDataLayer(layerName, data, storeRef, readOnly=readOnly)
		if index is not None:
			self.layers.insert(index, layer)
		else:
			self.layers.append(layer)
		self.ruleManager.load(layer=layer.name, index=index, data=data.get("Rules", {}))

	def getLayer(self, layerName, raiseIfMissing=False):
		for layer in self.layers:
			if layer.name == layerName:
				return layer
		if raiseIfMissing:
			raise LookupError(repr(layerName))
		return None

	def getWritableLayer(self) -> WebModuleDataLayer:
		"""Retrieve the top layer of this WebModule, if it is writable.

		Lower layers are never returned, even if writable: Changes written to them
		would be hidden by the top layer.

		Raises `LookupError` if there is no layer or if the top layer is read-only.

		See also: `webModuleHandler.getEditableWebModule`
		"""
		for layer in reversed(self.layers):
			if not layer.readOnly:
				return layer
			break
		raise LookupError("No suitable data layer")

	def unload(self, layerName):
		for index, layer in enumerate(self.layers):
			if layer.name == layerName:
				break
		else:
			raise LookupError(layerName)
		self.ruleManager.unload(layerName)
		del self.layers[index]

	def terminate(self):
		from .. import profiles

		profiles.releaseProfiles(self)
		self.ruleManager.terminate()
		profiles.requestUpdate()

	def _getLayeredProperty(self, name, startLayerIndex=-1, raiseIfMissing=False):
		for index, layer in list(enumerate(self.layers))[startLayerIndex::-1]:
			data = layer.data["WebModule"]
			if name not in data:
				continue
			if index > 0 and name in data.get("overrides", {}):
				overridden = self._getLayeredProperty(name, startLayerIndex=index - 1)
				if overridden != data["overrides"][name]:
					return overridden
			return data[name]
		if raiseIfMissing:
			raise LookupError(f"name={name!r}, startLayerIndex={startLayerIndex!r}")

	def _setLayeredProperty(self, name, value):
		layer = self.getWritableLayer()
		data = layer.data["WebModule"]
		if data.get(name) != value:
			layer.dirty = True
			data[name] = value
		if layer is self.layers[0]:
			return
		overrides = data.setdefault("overrides", {})
		overridden = self._getLayeredProperty(name, startLayerIndex=-2)
		if overridden is None:
			if overrides.pop(name, None) is not None:
				layer.dirty = True
		elif overrides.get(name) != overridden:
			layer.dirty = True
			overrides[name] = overridden

	def event_webModule_pageChanged(self, pageTitle, nextHandler):
		speech.cancelSpeech()
		playWebAccessSound("pageChanged")
		speech.speakMessage(pageTitle)

	def event_webModule_gainFocus(self, obj, nextHandler):
		if obj.role not in [
			controlTypes.Role.DOCUMENT,
			controlTypes.Role.FRAME,
			controlTypes.Role.INTERNALFRAME,
		]:
			nextHandler()

	def event_focusEntered(self, obj, nextHandler):
		nextHandler()

	def event_gainFocus(self, obj, nextHandler):
		nextHandler()

	def event_webModule_loseFocus(self, obj, nextHandler):
		playWebAccessSound("webAppLoseFocus")
		nextHandler()

	def script_contextualHelp(self, gesture):
		if not self.help:
			# Translators: Presented when requesting a missing contextual help
			ui.message(_("No contextual help available."))
			return
		ui.browseableMessage(
			markdown(self.help),
			# Translators: Title of the Contextual Help dialog
			_("Contextual Help"),
			True,
		)

	def script_title(self, gesture):
		title = self.pageTitle
		repeatCount = scriptHandler.getLastScriptRepeatCount()
		if repeatCount == 0:
			ui.message(title)
		elif repeatCount == 1:
			speech.speakSpelling(title)
		else:
			if api.copyToClip(title):
				ui.message(_("%s copied to clipboard") % title)

	def script_sayWebModuleName(self, gesture):
		# Translators: Speak name of current web module
		ui.message(_("Current web module is: {name}").format(name=self.name))

	__gestures: ClassVar[dict[str, str]] = {
		"kb:nvda+h": "contextualHelp",
		"kb:nvda+t": "title",
		"kb:nvda+shift+t": "sayWebModuleName",
	}
