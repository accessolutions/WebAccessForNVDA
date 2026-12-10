# tests/unit/support.py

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

"""Helpers shared by the unit tests: NVDA stubs, add-on module loading and fake nodes."""

import importlib.util
import os
import sys
import types
import weakref
from types import SimpleNamespace

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
ADDON_PACKAGE_DIR = os.path.join(ROOT, "addon", "globalPlugins", "webAccess")


class ModuleStubs:
	"""Modules registered in `sys.modules` for the time of a test module, then removed.

	A module already present is left untouched, unless explicitly replaced.
	"""

	def __init__(self):
		self._added = []
		self._replaced = {}

	def add(self, name, attrs=None, *, package=False, replace=False):
		if name in sys.modules and not replace:
			return sys.modules[name]
		mod = types.ModuleType(name)
		if package:
			mod.__path__ = []
		for key, value in (attrs or {}).items():
			setattr(mod, key, value)
		self._register(name, mod)
		return mod

	def load(self, name, relPath, *, package=False):
		"""Execute an add-on module from its source file, registered under `name`."""
		path = os.path.join(ADDON_PACKAGE_DIR, *relPath.split("/"))
		if package:
			spec = importlib.util.spec_from_file_location(
				name,
				os.path.join(path, "__init__.py"),
				submodule_search_locations=[path],
			)
		else:
			spec = importlib.util.spec_from_file_location(name, path)
		mod = importlib.util.module_from_spec(spec)
		self._register(name, mod)
		spec.loader.exec_module(mod)
		return mod

	def _register(self, name, mod):
		if name in sys.modules:
			self._replaced.setdefault(name, sys.modules[name])
		else:
			self._added.append(name)
		sys.modules[name] = mod

	def restore(self):
		for name in reversed(self._added):
			sys.modules.pop(name, None)
		sys.modules.update(self._replaced)
		self._added.clear()
		self._replaced.clear()


class DummyObj:
	"""A lightweight object accepting attributes and weak references."""

	def __init__(self, **kwargs):
		self.__dict__.update(kwargs)


class FakeAutoPropertyObject:
	"""Mimics `baseObject.AutoPropertyObject`: `_get_x` / `_set_x` methods back the `x` property."""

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


def normalizeGestureIdentifier(identifier):
	"""A simplified `inputCore.normalizeGestureIdentifier`: lower case, sorted modifiers."""
	source, main = identifier.lower().split(":", 1)
	return f"{source}:{'+'.join(sorted(main.split('+')))}"


class FakeScriptableObject(FakeAutoPropertyObject):
	def bindGesture(self, gestureIdentifier, scriptName):
		if "_gestureMap" not in self.__dict__:
			self._gestureMap = {}
		self._gestureMap[normalizeGestureIdentifier(gestureIdentifier)] = getattr(
			self,
			f"script_{scriptName}",
		)

	def bindGestures(self, gestures):
		for gestureIdentifier, scriptName in gestures.items():
			self.bindGesture(gestureIdentifier, scriptName)

	def getScript(self, gesture):
		gestureMap = self.__dict__.get("_gestureMap", {})
		for identifier in gesture.normalizedIdentifiers:
			if identifier in gestureMap:
				return gestureMap[identifier]
		return None


class FakeEnum:
	"""Any member name is its own value, e.g. `Role.BUTTON == "BUTTON"`."""

	def __getattr__(self, name):
		return name


class FakeOffsets:
	def __init__(self, startOffset=0, endOffset=0):
		self.startOffset = startOffset
		self.endOffset = endOffset


def loadRuleHandler(stubs):
	"""Execute `ruleHandler/__init__.py` with the NVDA modules and add-on siblings it needs stubbed."""
	stubs.add("wx")
	stubs.add("api")
	stubs.add(
		"baseObject",
		{"AutoPropertyObject": FakeAutoPropertyObject, "ScriptableObject": FakeScriptableObject},
	)
	stubs.add("browseMode")
	stubs.add(
		"controlTypes",
		{"OutputReason": SimpleNamespace(CARET="caret"), "Role": FakeEnum(), "State": FakeEnum()},
	)
	stubs.add("inputCore", {"normalizeGestureIdentifier": normalizeGestureIdentifier})
	for name in ("mouseHandler", "queueHandler", "scriptHandler", "speech", "ui", "winUser"):
		stubs.add(name)
	offsets = stubs.add("textInfos.offsets", {"Offsets": FakeOffsets, "OffsetsTextInfo": FakeOffsets})
	stubs.add("textInfos", {"offsets": offsets}, package=True)
	stubs.add("core", {"callLater": lambda *a, **kw: None})
	stubs.add("garbageHandler", {"TrackedObject": object})
	stubs.add("config", {"conf": {}})
	stubs.add(
		"webAccess.nodeHandler",
		{"REASON_FOCUS": "focus", "REASON_SHORTCUT": "shortcut", "NodeField": object},
	)
	stubs.add("webAccess.utils", {"logException": lambda f: f})
	stubs.add(
		"webAccess.webAppLib",
		{"html": None, "logTimeStart": lambda: 0, "playWebAccessSound": lambda *a, **kw: None},
	)
	stubs.add("webAccess.webAppScheduler")
	return stubs.load("webAccess.ruleHandler", "ruleHandler", package=True)


def loadNodeHandler(stubs):
	"""Execute `nodeHandler.py` with the NVDA modules it needs stubbed."""
	stubs.add("baseObject", {"AutoPropertyObject": FakeAutoPropertyObject})
	stubs.add(
		"controlTypes",
		{
			"OutputReason": SimpleNamespace(FOCUS="focus", QUICKNAV="quicknav"),
			"Role": FakeEnum(),
			"State": FakeEnum(),
		},
	)
	stubs.add("mouseHandler")
	nvdaObjects = stubs.add("NVDAObjects", package=True)
	nvdaObjects.IAccessible = stubs.add("NVDAObjects.IAccessible")
	stubs.add("NVDAHelper", {"VBuf_getTextInRange": lambda handle, start, end, markup: ""})
	stubs.add(
		"textInfos",
		{
			"POSITION_ALL": "all",
			"POSITION_CARET": "caret",
			"POSITION_SELECTION": "selection",
			"ControlField": dict,
			"FormatField": dict,
			"offsets": SimpleNamespace(Offsets=lambda start, end: (start, end)),
		},
	)
	stubs.add("treeInterceptorHandler", {"runningTable": set()})
	stubs.add("speech")
	stubs.add("ui")
	stubs.add("winUser")
	stubs.add("garbageHandler", {"TrackedObject": object})
	stubs.add(
		"webAccess.webAppLib",
		{
			"logTime": lambda *a, **kw: None,
			"logTimeStart": lambda: 0,
			"playWebAccessSound": lambda *a, **kw: None,
		},
	)
	return stubs.load("webAccess.nodeHandler", "nodeHandler.py")


class FakeTextInfo:
	"""What `NodeManager.parseXML` needs from a text info: control field normalization."""

	def _normalizeControlField(self, attrs):
		field = dict(attrs)
		field.setdefault("role", "section")
		field.setdefault("states", set())
		return field


def makeRuleAndCriteria(ruleType=None, ruleData=None, critData=None):
	"""Rule and Criteria level properties, the latter inheriting from the former."""
	from webAccess.ruleHandler import ruleTypes
	from webAccess.ruleHandler.properties import PropertiesBase

	class FakeProperties(PropertiesBase):
		__slots__ = ("_ruleType",)

		def __init__(self, ruleType, *maps):
			object.__setattr__(self, "_ruleType", ruleType)
			super().__init__(*maps)

		@property
		def ruleType(self):
			return self._ruleType

	ruleType = ruleType or ruleTypes.MARKER
	rule = FakeProperties(ruleType, {})
	rule.load(ruleData or {})
	crit = FakeProperties(ruleType)
	crit._map = rule._map.new_child()
	crit.load(critData or {})
	return rule, crit


def makeReadyRuleManager(ruleHandler, mainNode=None, webModuleName="TestModule"):
	"""A `RuleManager` considered up to date with a fake node manager."""
	webModule = DummyObj(name=webModuleName, layers=[])
	mgr = ruleHandler.RuleManager(webModule)
	webModule.createRule = lambda data: ruleHandler.Rule(mgr, data)
	nodeManager = DummyObj(isReady=True, identifier=1, mainNode=mainNode, treeInterceptor=None)
	mgr._nodeManager = weakref.ref(nodeManager)
	# Only weakly referenced by the RuleManager
	mgr._keepAlive = (webModule, nodeManager)
	mgr.nodeManagerIdentifier = 1
	mgr._ready = True
	return mgr


# Fake documents for CSS selectors


class Node:
	def __init__(self, *children):
		self.parent = None
		self.children = list(children)
		for child in children:
			child.parent = self


class Elem(Node):
	def __init__(self, tag, *children, id=None, cls=None, src=None, **attrs):
		super().__init__(*children)
		self.tag = tag
		self.id = id
		self.className = cls
		self.src = src
		self.control = {f"IAccessible2::attribute_{k.replace('_', '-')}": v for k, v in attrs.items()}

	def __repr__(self):
		return f"<{self.tag}#{self.id}.{self.className}>"


class Text(Node):
	def __init__(self, text):
		super().__init__()
		self.text = text


class Format(Node):
	"""A formatting node, transparent for CSS."""


def walkElements(node):
	if hasattr(node, "control"):
		yield node
	for child in node.children:
		yield from walkElements(child)
