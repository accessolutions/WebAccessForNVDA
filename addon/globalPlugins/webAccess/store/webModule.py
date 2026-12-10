# globalPlugins/webAccess/store/webModule.py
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

"""Web Module data store."""


__author__ = "Julien Cochuyt <j.cochuyt@accessolutions.fr>"


from collections import OrderedDict
import errno
from functools import wraps
import os
import os.path
from pprint import pformat
import re
import sys

import config
from fileUtils import FaultTolerantFile
import globalVars
from logHandler import log
import NVDAState

from ..lib.packaging import version
from ..webModuleHandler import (
	PACKAGE_NAME,
	InvalidApiVersion,
	WebModule,
	WebModuleDataLayer,
	getWebModuleFactory
)
from . import DispatchStore
from . import DuplicateRefError
from . import MalformedRefError
from . import Store
from . import isValidFileName
from .addons import AddonsStore


import json


def invalidatesAlternatives(method):
	"""Decorate a `WebModuleStore` method modifying the underlying stores.
	
	The index used by `WebModuleStore.alternatives` is reset once the method returns or raises.
	"""
	@wraps(method)
	def wrapper(self, *args, **kwargs):
		try:
			return method(self, *args, **kwargs)
		finally:
			self._alternatives = None
	return wrapper


class WebModuleJsonFileDataStore(Store):

	def __init__(self, name, basePath, dirName="webModules"):
		super().__init__(name=name)
		self.basePath = basePath
		self.path = os.path.join(basePath, dirName)

	def __repr__(self):
		return "<WebModuleJsonFileDataStore (name={!r}, path={!r}".format(self.name, self.path)

	def catalog(self, errors=None):
		if not os.path.isdir(self.path):
			return
		for f in os.listdir(self.path):
			if os.path.isfile(os.path.join(self.path, f)):
				matches = re.match("^(.*)\.json$", f)
				if not matches:
					continue
				ref = matches.group(1)
				try:
					data = self.get(ref).data
					meta = {}
					for key in ("name", "url", "windowTitle", "overrides"):
						# "WebApp" corresponds to legacy format version (pre 0.1)
						value = data.get("WebModule", data.get("WebApp", {})).get(key)
						if value:
							meta[key] = value
				except Exception:
					if errors:
						errors.append((ref, sys.exc_info()))
					else:
						log.exception(
							"Error while retrieving item: ref={}".format(ref)
						)
					continue
				yield ref, meta

	def create(self, item, force=False):
		ref = self.getNewRef(item)
		path = self.getCheckedPath(ref, new=True, force=force)
		self.write(path, item.data)
		self.setRef(item, ref)
		return ref

	def delete(self, item, ref=None):
		if ref is None:
			ref = self.getRef(item)
		path = self.getCheckedPath(ref)
		return os.remove(path)

	def get(self, ref):
		path = self.getCheckedPath(ref)
		data = self.read(path)
		item = WebModuleDataLayer(None, data, ref)
		return item

	def getCheckedPath(self, ref, new=False, force=False):
		if not isValidFileName(ref):
			raise MalformedRefError("Invalid file name: {ref!r}".format(ref=ref))
		path = self.getPath(ref)
		if os.path.lexists(path):
			if not os.path.isfile(path):
				raise Exception(
					"Non-file resource found at path: {path}".format(
						path=path
						)
					)
			elif new and not force:
				raise DuplicateRefError(
					"File already exists: {path}".format(path=path)
				)
		elif not new:
			raise Exception("File not found: {path}".format(path=path))
		else:
			try:
				os.lstat(path)
			except Exception as e:
				# Malformed path
				if e.errno == errno.EINVAL:
					raise MalformedRefError(
						"Invalid path: {path}".format(path=path)
					)
				# File not found, as expected
				elif e.errno == errno.ENOENT:
					pass
				# Houston?
				else:
					raise
		return path

	def getNewRef(self, item):
		return item.data["WebModule"]["name"]

	def getPath(self, ref):
		return os.path.join(self.path, "{ref}.json".format(ref=ref))

	def getRef(self, item):
		ref = item.storeRef
		if isinstance(ref, tuple):
			return ref[-1]
		return ref

	def hasRef(self, layer):
		return (
			hasattr(item, "storeRef")
			and item.storeRef
		)

	def setRef(self, item, ref):
		if hasattr(item, "storeRef") and isinstance(item.storeRef, tuple):
			ref = item.storeRef[:-1] + (ref,)
		item.storeRef = ref

	def supports(self, operation, **kwargs):
		if operation in ["create", "delete", "mask", "update"]:
			if not NVDAState.shouldWriteToDisk():
				return False
			if self.basePath == globalVars.appArgs.configPath:
				return not config.conf["webAccess"]["disableUserConfig"]
			return config.conf["webAccess"]["devMode"]
		return super().supports(operation, **kwargs)

	def update(self, item, ref=None, force=False):
		if ref is None:
			ref = self.getRef(item)
		path = self.getCheckedPath(ref)
		newRef = self.getNewRef(item)
		if ref != newRef:
			# Changing only the case designates the same file on Windows.
			sameFile = os.path.normcase(self.getPath(newRef)) == os.path.normcase(path)
			newPath = self.getCheckedPath(newRef, new=True, force=force or sameFile)
			os.replace(path, newPath)
			self.setRef(item, newRef)
			path = newPath
		self.write(path, item.data)

	def read(self, path):
		try:
			# "utf-8-sig" also accepts files saved with a BOM by some text editors.
			with open(path, "r", encoding="utf-8-sig") as f:
				return json.load(f)
		except Exception:
			log.exception("Failed reading file: {}".format(path))
			raise

	def write(self, path, data):
		try:
			# Serialize first so that a failure does not truncate the file.
			text = json.dumps(data, indent=4)
			dir = os.path.dirname(path)
			if not os.path.isdir(dir):
				os.makedirs(dir)
			with FaultTolerantFile(path) as f:
				f.write(text.encode("utf-8"))
		except Exception:
			log.exception(
				"Failed writing file: {path}".format(path=path)
			)
			raise
		return True


class WebModuleStore(DispatchStore):

	def __init__(self, *args, **kwargs):
		# The order of this list is meaningful. See `catalog`
		stores = kwargs["stores"] = []
		store = self.userStore = WebModuleJsonFileDataStore(
			name="userConfig", basePath=globalVars.appArgs.configPath
		)
		stores.append(store)
		if not globalVars.appArgs.secure and config.conf["development"]["enableScratchpadDir"]:
			store = self.scratchpadStore = WebModuleJsonFileDataStore(
				name="scratchpad", basePath=config.getScratchpadDir()
			)
			stores.append(store)
		else:
			self.scratchpadStore = None
		stores.append(AddonsStore(
			addonStoreFactory=lambda addon: WebModuleJsonFileDataStore(
					name=addon.name, basePath=addon.path,
			)
		))
		# Store refs found by the last full scan of the underlying stores, indexed by key ref.
		# Scanning reads and parses every web module file, so lookups such as `alternatives`
		# must not trigger one each time. See `_getAlternatives`.
		self._alternatives = None
		super().__init__(*args, **kwargs)

	def alternatives(self, keyRef):
		return iter(self._getAlternatives().get(keyRef, ()))

	def catalog(self, errors=None):
		full = OrderedDict()
		for storeRef, meta in super().catalog(errors=errors):
			full[storeRef] = meta
		self._setAlternatives(full)
		uniqueKeyRefs = set()
		consolidated = OrderedDict()
		for storeRef, meta in list(full.items()):
			keyRef = self._getKeyRef(storeRef)
			if keyRef in uniqueKeyRefs:
				continue
			if not self._isUserConfig(storeRef):
				uniqueKeyRefs.add(keyRef)
				consolidated[storeRef] = meta
				continue
			elif config.conf["webAccess"]["disableUserConfig"]:
				continue
			base = None
			for alternative in self.alternatives(keyRef):
				if alternative != storeRef:
					assert not self._isUserConfig(alternative)
					base = full[alternative]
					break
			if base is None:
				uniqueKeyRefs.add(keyRef)
				consolidated[storeRef] = meta
				continue
			# Mirror `WebModule._getLayeredProperty`: A value of the user layer prevails
			# unless it overrides a base value that has changed since.
			overrides = meta.get("overrides", {})
			for property_ in ["url", "windowTitle"]:
				if property_ in meta and (
					property_ not in overrides
					or overrides[property_] == base.get(property_)
				):
					continue
				if property_ in base:
					meta[property_] = base[property_]
				elif property_ in meta:
					del meta[property_]
			uniqueKeyRefs.add(keyRef)
			consolidated[storeRef] = meta
		return list(consolidated.items())

	@invalidatesAlternatives
	def create(self, item, **kwargs):
		layers = [layer for layer in reversed(item.layers) if layer.storeRef is None]
		if len(layers) != 1:
			raise ValueError("Expecting a single new data layer, found {}.".format(len(layers)))
		layer = layers[0]
		layer = item.dump(layer.name)
		layer.storeRef = super().create(layer, **kwargs)

	@invalidatesAlternatives
	def delete(self, item, layerName=None, ref=None, **kwargs):
		if layerName is not None:
			layer = item.getLayers(layerName, raiseIfMissing=True)
		else:
			for layerName in ("user", "scratchpad", "addon"):
				layer = item.getLayer(layerName)
				if layer is not None:
					break
			else:
				raise Exception("No data layer candidate for deletion")
		if ref is not None and layer.storeRef != ref:
			raise ValueError("References mismatch: layer.storeRef={!r} != {ref}")
		ref = layer.storeRef
		if self._isUserConfig(ref):
			if config.conf["webAccess"]["disableUserConfig"]:
				raise Exception("UserConfig is disabled")
		elif not config.conf["webAccess"]["devMode"]:
			raise Exception("This action is allowed only in Developer Mode")
		super().delete(layer, ref=ref, **kwargs)

	def get(self, ref):
		keyRef = self._getKeyRef(ref)
		alternatives = self.alternatives(keyRef)
		if self._isUserConfig(ref):
			if config.conf["webAccess"]["disableUserConfig"]:
				raise Exception("User Configuration is disabled")
			baseRef = None
			userRef = ref
			for alternative in alternatives:
				if not self._isUserConfig(alternative):
					baseRef = alternative
					break
		else:
			baseRef = ref
			userRef = None
			if not config.conf["webAccess"]["disableUserConfig"]:
				for alternative in alternatives:
					if self._isUserConfig(alternative):
						userRef = alternative
						break
		log.debug(f"ref={ref!r} ({ref}), keyRef={keyRef!r} ({keyRef})")
		ctor = getWebModuleFactory(keyRef)
		item = ctor()
		layers = []
		if baseRef is not None:
			try:
				baseLayerName = "addon" if baseRef[0] == "addons" else baseRef[0]
			except Exception:
				baseLayerName = str(baseRef)
			layers.append((baseLayerName, baseRef))
		if userRef is not None:
			layers.append(("user", userRef))
		for layerName, storeRef in layers:
			item.load(layerName, storeRef=storeRef)
		item.alternatives = self.alternatives(keyRef)
		return item

	def getData(self, ref):
		return super().get(ref)

	def getSupportingStores(self, operation, **kwargs):
		if operation == "create":
			item = kwargs.get("item")
			if isinstance(item, WebModule):
				if len(item.layers) == 1:
					item = item.layers[0]
				else:
					raise Exception("item={!r}".format(item))
			elif not isinstance(item, WebModuleDataLayer):
				raise TypeError("item={!r}".format(item))
			layerName = item.name
			if layerName == "user":
				if self.userStore.supports(operation):
					return (self.userStore,)
			elif layerName == "scratchpad":
				if self.scratchpadStore and self.scratchpadStore.supports(operation):
					return (self.scratchpadStore,)
			return tuple()
		return super().getSupportingStores(operation, **kwargs)

	@invalidatesAlternatives
	def update(self, item, layerName=None, ref=None, **kwargs):
		if layerName is not None or ref is not None:
			for layer in reversed(item.layers):
				if (
					layer.storeRef
					and (layerName is None or layer.name == layerName)
					and (ref is None or layer.storeRef == ref)
				):
					break
			else:
				raise LookupError("layerName={!r}, ref={!r}".format(layerName, ref))
		else:
			layers = [layer for layer in reversed(item.layers) if layer.storeRef and layer.dirty]
			if len(layers) != 1:
				raise ValueError("Expecting a single dirty data layer, found {}.".format(len(layers)))
			layer = layers[0]
		ref = layer.storeRef
		if self._isUserConfig(ref):
			if config.conf["webAccess"]["disableUserConfig"]:
				raise Exception("UserConfig is disabled")
		elif not config.conf["webAccess"]["devMode"]:
			raise Exception("This action is allowed only in Developer Mode")
		layer = item.dump(layer.name)
		super().update(layer, ref=ref, **kwargs)

	def _getAlternatives(self):
		"""Store refs from the last full scan, indexed by key ref, scanning only if needed.
		
		A new scan occurs on each call to `catalog` and after each modification made through
		this store.
		"""
		if self._alternatives is None:
			self._setAlternatives(storeRef for storeRef, meta in super().catalog())
		return self._alternatives

	def _setAlternatives(self, storeRefs):
		alternatives = {}
		for storeRef in storeRefs:
			alternatives.setdefault(self._getKeyRef(storeRef), []).append(storeRef)
		self._alternatives = {keyRef: tuple(refs) for keyRef, refs in alternatives.items()}

	def _getKeyRef(self, storeRef):
		# Consider only the tail of DispatcherStore refs
		if isinstance(storeRef, tuple) and (len(storeRef) > 0):
			return storeRef[-1]
		else:
			return storeRef

	def _isUserConfig(self, ref):
		try:
			return ref[0] == "userConfig"
		except Exception:
			pass
		return False
