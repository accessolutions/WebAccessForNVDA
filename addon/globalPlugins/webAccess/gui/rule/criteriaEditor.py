# globalPlugins/webAccess/gui/rule/criteriaEditor.py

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
	"Shirley Noël <shirley.noel@pole-emploi.fr>",
	"Julien Cochuyt <j.cochuyt@accessolutions.fr>",
	"André-Abush Clause <a.clause@accessolutions.fr>",
	"Sendhil Randon <sendhil.randon-ext@francetravail.fr>",
	"Gatien Bouyssou <gatien.bouyssou@francetravail.fr>",
)


from collections import OrderedDict
from collections.abc import Mapping, Sequence
from copy import deepcopy
from typing import Any, ClassVar

import addonHandler
import controlTypes
import gui
import speech
import ui
import wx
from gui import guiHelper
from logHandler import log

from ...config import EditorMode, UiMode, getUiMode
from ...criteriaExpressions import (
	ExpressionSyntaxError,
	ExpressionTooComplex,
	Value,
	escapeValue,
	formatExpression,
	mapValues,
	parseExpression,
	toCnf,
)
from ...cssSelectors import CssSyntaxError, compileSelector, suggestSelectors
from ...ruleHandler import ruleTypes
from ...ruleHandler.gestureBindings import joinGestures
from ...ruleHandler.properties import suggestOverrideValue
from ...ruleHandler.references import (
	ContextNotSupported,
	findCaseInsensitiveHomonyms,
	findCyclePathIfSaved,
	iterContextNames,
	iterSelectorsData,
	parseContextExpression,
)
from ...ruleHandler.searchMode import (
	CSS_REPLACED_FIELDS,
	SEARCH_MODE_SHORT_LABELS,
	SearchMode,
	getSearchMode,
	normalizeSelectorData,
)
from ...utils import guarded, messageBox, updateOrDrop
from .. import (
	ContextualMultiCategorySettingsDialog,
	DropDownWithHideableChoices,
	EditorType,
	InvalidValue,
	SizeFrugalComboBox,
	SummaryTextCtrl,
	ValidationError,
	showContextualDialog,
	stripAccel,
	stripAccelAndColon,
)
from . import createMissingSubModule
from .abc import RuleAwarePanelBase
from .gestures import GesturesPanelBase, getGesturesSummary
from .properties import Properties, PropertiesPanelBase, Property

addonHandler.initTranslation()


def getStatesLblExprForSet(states):
	return " & ".join(
		escapeValue(state.displayString if isinstance(state, controlTypes.State) else str(state))
		for state in states
	)


def translateExprValues(expr, func, raiseOnSyntaxError=False):
	if isinstance(expr, int):
		expr = str(expr)
	if not expr or not expr.strip():
		return ""
	try:
		node = parseExpression(expr, partial=False)
	except ExpressionSyntaxError as e:
		if raiseOnSyntaxError:
			raise ValidationError(str(e)) from e
		return expr
	return formatExpression(mapValues(node, lambda value: Value(str(func(value.text)))))


def translateRoleIdToLbl(expr):
	def translate(value):
		try:
			return controlTypes.Role(int(value)).displayString
		except (KeyError, ValueError):
			return value

	return translateExprValues(expr, translate)


def translateRoleLblToId(expr, raiseOnError=True):
	def translate(value):
		for role in controlTypes.Role:
			if role.displayString == value:
				return str(role.value)
		if raiseOnError:
			raise ValidationError(value)
		return value

	return translateExprValues(expr, translate, raiseOnSyntaxError=raiseOnError)


def translateStatesIdToLbl(expr):
	def translate(value):
		try:
			return controlTypes.State(int(value)).displayString
		except (KeyError, ValueError):
			return value

	return translateExprValues(expr, translate)


def translateStatesLblToId(expr, raiseOnError=True):
	def translate(value):
		for state in controlTypes.State:
			if state.displayString == value:
				return str(state.value)
		if raiseOnError:
			raise ValidationError(value)
		return value

	return translateExprValues(expr, translate, raiseOnSyntaxError=raiseOnError)


def getSummary_context(data) -> Sequence[str]:
	parts = []
	for key, label in list(CriteriaPanel.FIELDS.items()):
		if key not in CriteriaPanel.CONTEXT_FIELDS or (
			key not in data and key not in data.get("properties", {})
		):
			continue
		value = data[key]
		parts.append(f"{stripAccel(label)} {value}")
	if not parts:
		# Translators: A mention on the Criteria summary report
		parts.append(_("General - Applies to the whole web module"))
	return parts


def getSummary_selector_full(data, condensed=False) -> Sequence[str]:
	if set(data.keys()) == {"start", "end"}:
		parts = []
		sections = {
			"start": _("Start:"),
			"end": _("End:"),
		}
		contexts = {key: getSummary_context(data[key]) for key in ("start", "end")}
		sameContext = contexts["start"] == contexts["end"]
		if sameContext:
			subParts = next(iter(contexts.values()))
			if condensed:
				parts.append(", ".join(subParts))
			else:
				parts.extend(subParts)
		indent = "    "
		for key in ("start", "end"):
			if not (condensed and sameContext):
				parts.append(sections[key])
			if not sameContext:
				subParts = contexts[key]
				if condensed:
					parts.append(indent + ", ".join(subParts))
				else:
					parts.extend(indent + subPart for subPart in subParts)
			subParts = getSummary_selector_unit(data[key])
			if condensed:
				if sameContext:
					parts.append(f"{sections[key]} {' '.join(subParts)}")
				else:
					parts.append(indent + ", ".join(subParts))
			else:
				parts.extend(indent + subPart for subPart in subParts)
		return parts
	else:
		parts = []
		parts.extend(getSummary_context(data))
		subParts = getSummary_selector_unit(data)
		if condensed:
			parts.append(", ".join(subParts))
		else:
			parts.extend(subParts)
		return parts


def getSummary_selector_unit(data) -> Sequence[str]:
	parts = []
	mode = getSearchMode(data)
	if mode is not SearchMode.SIMPLE:
		# Translators: A mention on the Criteria Summary report
		parts.append(_("Search mode: {mode}").format(mode=SEARCH_MODE_SHORT_LABELS[mode]))
	for key, label in list(CriteriaPanel.FIELDS.items()):
		if key in CriteriaPanel.CONTEXT_FIELDS or key not in data:
			continue
		# Values not relevant to the search mode are kept while editing, but ignored
		if (key == "css") != (mode is SearchMode.CSS) and (key == "css" or key in CSS_REPLACED_FIELDS):
			continue
		value = data[key]
		if not isinstance(value, InvalidValue):
			if key == "role":
				value = translateRoleIdToLbl(value)
			elif key == "states":
				value = translateStatesIdToLbl(value)
		parts.append(f"{stripAccel(label)} {value}")
	if parts:
		return parts
	# Translators: A mention on the Criteria Summary report
	return [_("No criteria")]


def getSummary(context, data, indent="", condensed=False, ruleData=None) -> str:
	parts = []

	parts.extend(
		getSummary_selector_full(
			data.get("selector", {}),
			condensed=condensed,
		),
	)

	# Gestures: Only those specific to this alternative, not those inherited from the rule
	if ruleData is None:
		ruleData = context.get("data", {}).get("rule")
	if ruleData:
		ruleType = ruleData.get("type")
		ruleGestures = ruleData.get("gestures", {})
		ruleProps = ruleData.get("properties", {})
	elif "rule" in context:
		rule = context["rule"]
		ruleType = rule.type
		ruleGestures = joinGestures(
			{k: (s.value, a) for k, (s, a) in rule.gestures.items()},
			rule.disabledGestures,
		)
		ruleProps = rule.properties.dump()
	else:
		ruleType = None
		ruleGestures = {}
		ruleProps = {}
	if ruleType in ruleTypes.ACTION_TYPES:
		subParts = [
			("  " if not condensed else "") + label
			for label in getGesturesSummary(
				context,
				data.get("gestures", {}),
				ruleGestures,
			)
		]
		if subParts:
			# Translators: The label for a section on the Criteria Summary report
			parts.append(_("{section}:").format(section=GesturesPanel.title))
			if condensed:
				parts.append("  " + ", ".join(subParts))
			else:
				parts.extend(subParts)

	# Properties
	subParts = []
	props = Properties(context, data.get("properties", {}), ruleProps, iterOnlyFirstMap=True)
	for prop in props:
		if prop.value == prop.default:
			# Translators: An override equal to the inherited rule value on the Criteria Summary report
			value = _("{value} (same as the rule)").format(value=prop.displayValue)
		elif prop.name in ruleProps:
			# Translators: An override replacing a rule property value on the Criteria Summary report
			value = _("{value} (replaces: {ruleValue})").format(
				value=prop.displayValue,
				ruleValue=prop.displayDefault,
			)
		else:
			value = prop.displayValue
		subParts.append(
			# Translators: A mention on the Criteria Summary report
			_("{indent}{field}: {value}").format(
				indent="  " if not condensed else "",
				field=prop.displayName,
				value=value,
			),
		)
	if subParts:
		# Translators: The label for a section on the Criteria Summary report
		parts.append(_("{section}:").format(section=PropertiesPanel.title))
		if condensed:
			parts.append("  " + ", ".join(subParts))
		else:
			parts.extend(subParts)

	if parts:
		return "{}{}".format(indent, f"\n{indent}".join(parts))


@guarded
def _getSelectorValidationError(selectorData: Mapping[str, Any]) -> str | None:
	"""Validate normalized selector data, returning a translated error message or `None`.

	Used by `testCriteria` when testing from a panel other than the offending `CriteriaPanel`
	(eg. `GeneralPanel`, or the other end of a dual-node zone upon `Ctrl+F5`).
	"""
	mode = getSearchMode(selectorData)
	if mode is SearchMode.CSS:
		css = selectorData.get("css") or ""
		try:
			compileSelector(css)
		except CssSyntaxError as e:
			if not css.strip():
				return _("You must enter a CSS selector.")
			return _("Invalid CSS selector: {error}").format(error=e)
	if not any(key != "mode" for key in selectorData):
		return _("You must choose at least one criteria.")
	for field in ("role", "states"):
		if isinstance(selectorData.get(field), InvalidValue):
			return _('Unknown identifier in the field "{field}"').format(
				field=stripAccelAndColon(CriteriaPanel.FIELDS[field]),
			)
	index = selectorData.get("index")
	if isinstance(index, InvalidValue) or (isinstance(index, int) and index == 0):
		return _("Index, if set, must be a non-zero integer.")
	for field in ("contextPageType", "contextParent", "tag", "id", "className", "src", "role", "states"):
		if mode is SearchMode.CSS and field in CSS_REPLACED_FIELDS:
			continue
		value = selectorData.get(field)
		if not isinstance(value, str) or not value.strip():
			continue
		fieldLabel = stripAccelAndColon(CriteriaPanel.FIELDS[field])
		try:
			if field in ("contextPageType", "contextParent"):
				parseExpression(value, partial=False)
				if field == "contextParent":
					parseContextExpression(value)
			else:
				toCnf(
					parseExpression(
						value,
						spaceIsAnd=(field == "className"),
						partial=field not in ("role", "states"),
					),
				)
		except ExpressionSyntaxError as e:
			return _('Syntax error in the field "{field}": {error}').format(field=fieldLabel, error=e)
		except ExpressionTooComplex:
			return _('The expression of the field "{field}" is too complex.').format(field=fieldLabel)
		except ContextNotSupported:
			return _(
				'The field "{field}" only supports names combined with "|", '
				'negated names ("!A"), and their combination with "&", eg. "(A | B) & !C".',
			).format(field=fieldLabel)
	return None


def testCriteria(context, restrictDualNodeTo=None, parent=None):
	ruleData = deepcopy(context["data"]["rule"])
	ruleData["name"] = "__tmp__"
	if restrictDualNodeTo:
		critData = {
			"selector": deepcopy(
				context["data"]["criteria"]["selector"][restrictDualNodeTo],
			),
		}
		caption = {
			# Translators: The title of a dialog in the Criteria Set editor
			"start": _("Start Criteria test"),
			# Translators: The title of a dialog in the Criteria Set editor
			"end": _("End Criteria test"),
		}[restrictDualNodeTo]
	else:
		critData = deepcopy(context["data"]["criteria"])
		if isDualNode(critData):
			# Translators: The title of a dialog in the Criteria Set editor
			caption = _("Combined Criteria test")
		else:
			# Translators: The title of a dialog in the Criteria Set editor
			caption = _("Criteria test")
	for unusedKey, selectorData in iterSelectorsData(critData):
		normalizeSelectorData(selectorData)
		error = _getSelectorValidationError(selectorData)
		if error is not None:
			messageBox(
				message=error,
				caption=_("Error"),
				style=wx.OK | wx.ICON_ERROR,
				parent=parent,
			)
			return
	critData.pop("new", None)
	critData.pop("criteriaIndex", None)
	ruleData["criteria"] = [critData]
	# Ensure the user is informed about all the match occurrences, even if only
	# the first is retained by a disabled "multiple" property.
	# All rule types do not support this property, hence force the rule type "marker".
	# Rather than filtering out properties not supported for this type, simply drop them all
	# as they have no impact on the actual search.
	ruleData["type"] = ruleTypes.MARKER
	ruleData["properties"] = {"multiple": True}
	critData["properties"] = {"multiple": True}
	mgr = context["webModule"].ruleManager
	from ...ruleHandler import Rule

	rule = Rule(mgr, ruleData)
	import time

	start = time.time()
	results = rule.getResults()
	duration = time.time() - start
	if results:
		message = ngettext(
			# Translators: Reported upon testing criteria
			"Found {count} result in {duration:.3f} seconds.",
			"Found {count} results in {duration:.3f} seconds.",
			len(results),
		).format(count=len(results), duration=duration)
	else:
		# Translators: Reported upon testing criteria
		message = _("No result found on the current page.")
	messageBox(message, caption=caption, parent=parent)


def isDualNode(data):
	return set(data.get("selector", {}).keys()) == {"start", "end"}


def supportsSimpleMode(data):
	"""Whether the given alternative (Criteria) has no gestures nor properties overrides.

	The simple mode of the Criteria editor does not offer to edit them.
	"""
	return not (data.get("gestures") or data.get("properties"))


def convertToDualNode(data):
	if isDualNode(data):
		raise ValueError("This selector is already dual node")
	selector = data.get("selector", {})
	data["selector"] = {"start": selector.copy(), "end": selector.copy()}


def convertToSingleNode(data):
	if not isDualNode(data):
		raise ValueError("This selector is not dual node")
	data["selector"] = data["selector"]["start"]


class CriteriaEditorPanel(RuleAwarePanelBase):
	def getData(self):
		# Should always be initialized, as the Rule Editor populates it with at least
		# the index of this Alternative Criteria Set ("criteriaIndex").
		return self.context["data"]["criteria"]


class GeneralPanel(CriteriaEditorPanel):
	# Translators: The label for a Criteria editor category.
	title = _("General")

	def __init__(self, parent):
		self.hideable: Mapping[Sequence[wx.Window]] = {}
		super().__init__(parent)

	def makeSettings(self, settingsSizer):
		scale = self.scale
		gbSizer = wx.GridBagSizer()
		gbSizer.EmptyCellSize = (0, 0)
		settingsSizer.Add(gbSizer, flag=wx.EXPAND, proportion=1)

		row = 0
		# Translator: The label for a field on the Criteria editor
		item = wx.StaticText(self, label=_("Criteria Set &name:"))
		gbSizer.Add(item, pos=(row, 0))
		gbSizer.Add(scale(guiHelper.SPACE_BETWEEN_ASSOCIATED_CONTROL_HORIZONTAL, 0), pos=(row, 1))
		item = self.criteriaName = wx.TextCtrl(self)
		gbSizer.Add(item, pos=(row, 2), flag=wx.EXPAND)

		items = self.hideable["order"] = []
		row += 1
		item = gbSizer.Add(scale(0, guiHelper.SPACE_BETWEEN_VERTICAL_DIALOG_ITEMS), pos=(row, 0))
		items.append(item)

		row += 1
		# Translator: The label for a field on the Criteria editor
		item = wx.StaticText(self, label=_("&Sequence order:"))
		items.append(item)
		gbSizer.Add(item, pos=(row, 0))
		item = gbSizer.Add(scale(guiHelper.SPACE_BETWEEN_ASSOCIATED_CONTROL_HORIZONTAL, 0), pos=(row, 1))
		items.append(item)
		item = self.sequenceOrderChoice = wx.Choice(self)
		items.append(item)
		gbSizer.Add(item, pos=(row, 2), flag=wx.EXPAND)

		row += 1
		item = gbSizer.Add(scale(0, guiHelper.SPACE_BETWEEN_VERTICAL_DIALOG_ITEMS), pos=(row, 0))

		row += 1
		# Translator: The label for a field on the Criteria editor
		item = wx.StaticText(self, label=_("Summar&y:"))
		gbSizer.Add(item, pos=(row, 0))
		gbSizer.Add(scale(guiHelper.SPACE_BETWEEN_ASSOCIATED_CONTROL_HORIZONTAL, 0), pos=(row, 1))
		item = self.summaryText = SummaryTextCtrl(self)
		gbSizer.Add(item, pos=(row, 2), span=(2, 1), flag=wx.EXPAND)
		gbSizer.AddGrowableRow(row + 1)

		row += 2
		gbSizer.Add(scale(0, guiHelper.SPACE_BETWEEN_VERTICAL_DIALOG_ITEMS), pos=(row, 0))

		row += 1
		# Translator: The label for a field on the Criteria editor
		item = wx.StaticText(self, label=_("Technical n&otes:"))
		gbSizer.Add(item, pos=(row, 0))
		gbSizer.Add(scale(guiHelper.SPACE_BETWEEN_ASSOCIATED_CONTROL_HORIZONTAL, 0), pos=(row, 1))
		item = self.commentText = wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_RICH)
		gbSizer.Add(item, pos=(row, 2), flag=wx.EXPAND)
		gbSizer.AddGrowableRow(row)

		items = self.hideable["convert.dual"] = []
		row += 1
		item = gbSizer.Add(scale(0, guiHelper.SPACE_BETWEEN_VERTICAL_DIALOG_ITEMS), pos=(row, 0))
		items.append(item)

		row += 1
		# Translators: The label for a button in the Criteria Editor dialog
		item = wx.Button(self, label=_("Convert to free &zone (two sets of criteria)"))
		item.Bind(wx.EVT_BUTTON, self.Parent.Parent.onConvertToDualNode)
		item.Disable()
		items.append(item)
		item = gbSizer.Add(item, pos=(row, 0), span=(1, 3), flag=wx.EXPAND)
		items.append(item)
		for item in items:
			item.Show(False)

		items = self.hideable["convert.single"] = []
		row += 1
		item = gbSizer.Add(scale(0, guiHelper.SPACE_BETWEEN_VERTICAL_DIALOG_ITEMS), pos=(row, 0))
		items.append(item)

		row += 1
		# Translators: The label for a button in the Criteria Editor dialog
		item = wx.Button(self, label=_("Convert to simple &zone (one set of criteria)"))
		item.Bind(wx.EVT_BUTTON, self.Parent.Parent.onConvertToSingleNode)
		item.Disable()
		items.append(item)
		item = gbSizer.Add(item, pos=(row, 0), span=(1, 3), flag=wx.EXPAND)
		items.append(item)
		for item in items:
			item.Show(False)

		if getattr(self.Parent.Parent, "simpleMode", False):
			# In simple mode, the Gestures and Properties panels are not available:
			# Offer a way to reach them, as the F12 shortcut is not discoverable.
			row += 1
			gbSizer.Add(scale(0, guiHelper.SPACE_BETWEEN_VERTICAL_DIALOG_ITEMS), pos=(row, 0))

			row += 1
			item = wx.Button(
				self,
				# Translators: The label for a button in the Criteria Editor dialog
				label=_("&Properties and shortcuts specific to this criteria set... (F12)"),
			)
			item.Bind(wx.EVT_BUTTON, lambda evt: self.Parent.Parent.switchToFullEditor())
			gbSizer.Add(item, pos=(row, 0), span=(1, 3), flag=wx.EXPAND)

		gbSizer.AddGrowableCol(2)

	def initData(self, context):
		super().initData(context)
		self.sequenceOrderChoice.Clear()
		nbAlternatives = len(context["data"]["rule"]["criteria"])
		if context.get("new"):
			nbAlternatives += 1
		data = self.getData()
		if nbAlternatives == 1:
			for item in self.hideable["order"]:
				item.Show(False)
		else:
			for index in range(nbAlternatives):
				self.sequenceOrderChoice.Append(str(index + 1))
			# Default to the last position (append) if unset, e.g. when adding a new alternative.
			index = data.get("criteriaIndex", nbAlternatives - 1)
			self.sequenceOrderChoice.SetSelection(index)
		if self.getRuleType() == ruleTypes.ZONE:
			key = "convert.single" if isDualNode(data) else "convert.dual"
			for item in self.hideable[key]:
				if isinstance(item, wx.Button):
					item.Enable()
				item.Show(True)
		self.criteriaName.Value = data.get("name", "")
		self.commentText.Value = data.get("comment", "")
		self.refreshSummary()

	def updateData(self):
		data = self.getData()
		updateOrDrop(data, "name", self.criteriaName.Value)
		updateOrDrop(data, "comment", self.commentText.Value)

	def getSummary(self):
		if not self.context:
			return ""
		self.Parent.Parent.currentCategory.updateData()
		return getSummary(self.context, self.getData())

	def refreshSummary(self):
		self.summaryText.Value = self.getSummary()

	def onPanelActivated(self):
		self.refreshSummary()
		super().onPanelActivated()

	def spaceIsPressedOnTreeNode(self):
		self.criteriaName.SetFocus()

	def onSave(self):
		super().onSave()
		data = self.getData()
		index = self.sequenceOrderChoice.Selection
		data["criteriaIndex"] = index if index != -1 else 0


class CriteriaPanel(CriteriaEditorPanel):
	"""Criteria Panel of the Alternative Criteria Set Editor

	To accomodate with the Rule Creation Wizard which reuses this panel split on two different pages,
	several method are split in two: "<method>_context" and "<method>_others".
	"""

	# Translators: The label for a Criteria editor category.
	title = _("Criteria")

	# The semi-column is part of the labels because some localizations
	# (ie. French) require it to be prepended with one space.
	FIELDS: ClassVar[OrderedDict[str, str]] = OrderedDict(
		(
			# Translator: The label for a Rule Criteria field
			("contextPageTitle", pgettext("webAccess.ruleCriteria", "Page &title:")),
			# Translator: The label for a Rule Criteria field
			("contextPageType", pgettext("webAccess.ruleCriteria", "Page t&ype")),
			# Translator: The label for a Rule Criteria field
			("contextParent", pgettext("webAccess.ruleCriteria", "&Parent element")),
			# Translator: The label for a Rule Criteria field
			("text", pgettext("webAccess.ruleCriteria", "&Text:")),
			# Translator: The label for a Rule Criteria field
			("role", pgettext("webAccess.ruleCriteria", "&Role:")),
			# Translator: The label for a Rule Criteria field
			("css", pgettext("webAccess.ruleCriteria", "CSS se&lector:")),
			# Translator: The label for a Rule Criteria field
			("tag", pgettext("webAccess.ruleCriteria", "T&ag:")),
			# Translator: The label for a Rule Criteria field
			("id", pgettext("webAccess.ruleCriteria", "&ID:")),
			# Translator: The label for a Rule Criteria field
			("className", pgettext("webAccess.ruleCriteria", "&Class:")),
			# Translator: The label for a Rule Criteria field
			("states", pgettext("webAccess.ruleCriteria", "&States:")),
			# Translator: The label for a Rule Criteria field
			("src", pgettext("webAccess.ruleCriteria", "Ima&ge source:")),
			# Translator: The label for a Rule Criteria field
			("url", pgettext("webAccess.ruleCriteria", "Document &URL:")),
			# Translator: The label for a Rule Criteria field
			("relativePath", pgettext("webAccess.ruleCriteria", "R&elative path:")),
			# Translator: The label for a Rule Criteria field
			("index", pgettext("webAccess.ruleCriteria", "Inde&x:")),
		),
	)

	CONTEXT_FIELDS: ClassVar[list[str]] = ["contextPageTitle", "contextPageType", "contextParent"]

	searchModeAvailable: bool = True
	"""Whether the search mode can be chosen, unless the Criteria editor is in simple mode.

	Even if not, it is shown for a selector already using another mode than `SearchMode.SIMPLE`.
	"""

	def makeSettings(self, settingsSizer):
		scale = self.scale
		self.hidable = {}
		gbSizer = wx.GridBagSizer()
		gbSizer.EmptyCellSize = (0, 0)
		settingsSizer.Add(gbSizer, flag=wx.EXPAND, proportion=1)
		row = 0
		row = self.makeSettings_context(gbSizer, row)
		if row is not None:
			row += 1
			gbSizer.Add(scale(0, guiHelper.SPACE_BETWEEN_VERTICAL_DIALOG_ITEMS), pos=(row, 0))
			row += 1
		else:
			row = 0
		self.makeSettings_others(gbSizer, row)
		gbSizer.AddGrowableCol(2)

	def makeSettings_context(self, gbSizer, row):
		# This part is shown on its own page on the Rule Creation Wizard
		scale = self.scale
		hidable = self.hidable
		item = wx.StaticText(self, label=_("Context:"))
		gbSizer.Add(item, pos=(row, 0))
		gbSizer.Add(scale(guiHelper.SPACE_BETWEEN_ASSOCIATED_CONTROL_HORIZONTAL, 0), pos=(row, 1))
		item = self.contextMacroDropDown = DropDownWithHideableChoices(self)
		item.setChoices(
			(
				# Translator: A selection value for the Context field on the Criteria editor
				("general", _("General - Applies to the whole web module")),
				# Translator: A selection value for the Context field on the Criteria editor
				("contextPageTitle", _("Page title - Applies only to pages with the given title")),
				# Translator: A selection value for the Context field on the Criteria editor
				("contextPageType", _("Page type - Applies only to pages with the given type")),
				# Translator: A selection value for the Context field on the Criteria editor
				("contextParent", _("Parent element - Applies only within the results of another rule")),
				# Translator: A selection value for the Context field on the Criteria editor
				("advanced", _("Advanced")),
			),
		)
		item.Bind(wx.EVT_COMBOBOX, self.onContextMacroChoice)
		gbSizer.Add(item, pos=(row, 2), flag=wx.EXPAND)

		row += 1
		items = hidable["contextPageTitle"] = []
		item = gbSizer.Add(scale(0, guiHelper.SPACE_BETWEEN_VERTICAL_DIALOG_ITEMS), pos=(row, 0))
		items.append(item)

		row += 1
		item = wx.StaticText(self, label=self.FIELDS["contextPageTitle"])
		items.append(item)
		gbSizer.Add(item, pos=(row, 0))
		item = gbSizer.Add(scale(guiHelper.SPACE_BETWEEN_ASSOCIATED_CONTROL_HORIZONTAL, 0), pos=(row, 1))
		items.append(item)
		item = self.contextPageTitleCombo = wx.ComboBox(self, size=(-1, 30))
		items.append(item)
		gbSizer.Add(item, pos=(row, 2), flag=wx.EXPAND)

		row += 1
		items = hidable["contextPageType"] = []
		item = gbSizer.Add(scale(0, guiHelper.SPACE_BETWEEN_VERTICAL_DIALOG_ITEMS), pos=(row, 0))
		items.append(item)

		row += 1
		item = wx.StaticText(self, label=self.FIELDS["contextPageType"])
		items.append(item)
		gbSizer.Add(item, pos=(row, 0))
		item = gbSizer.Add(scale(guiHelper.SPACE_BETWEEN_ASSOCIATED_CONTROL_HORIZONTAL, 0), pos=(row, 1))
		items.append(item)
		item = self.contextPageTypeCombo = wx.ComboBox(self)
		items.append(item)
		gbSizer.Add(item, pos=(row, 2), flag=wx.EXPAND)

		row += 1
		items = hidable["contextParent"] = []
		item = gbSizer.Add(scale(0, guiHelper.SPACE_BETWEEN_VERTICAL_DIALOG_ITEMS), pos=(row, 0))
		items.append(item)

		row += 1
		item = wx.StaticText(self, label=self.FIELDS["contextParent"])
		items.append(item)
		gbSizer.Add(item, pos=(row, 0))
		item = gbSizer.Add(scale(guiHelper.SPACE_BETWEEN_ASSOCIATED_CONTROL_HORIZONTAL, 0), pos=(row, 1))
		items.append(item)
		item = self.contextParentCombo = wx.ComboBox(self)
		items.append(item)
		gbSizer.Add(item, pos=(row, 2), flag=wx.EXPAND)
		return row

	def makeSettings_others(self, gbSizer, row):
		scale = self.scale
		hidable = self.hidable
		items = hidable["searchMode"] = []
		item = self.searchModeRadio = wx.RadioBox(
			self,
			# Translators: The label for a group of radio buttons on the Criteria editor
			label=_("Search &mode"),
			choices=[mode.displayString for mode in SearchMode],
			majorDimension=1,
			style=wx.RA_SPECIFY_COLS,
		)
		item.Bind(wx.EVT_RADIOBOX, self.onSearchModeRadio)
		items.append(item)
		gbSizer.Add(item, pos=(row, 0), span=(1, 3), flag=wx.EXPAND)

		row += 1
		item = gbSizer.Add(scale(0, guiHelper.SPACE_BETWEEN_VERTICAL_DIALOG_ITEMS), pos=(row, 0))
		items.append(item)

		row += 1
		item = wx.StaticText(self, label=self.FIELDS["text"])
		gbSizer.Add(item, pos=(row, 0))
		item = gbSizer.Add(scale(guiHelper.SPACE_BETWEEN_ASSOCIATED_CONTROL_HORIZONTAL, 0), pos=(row, 1))
		item = self.textCombo = SizeFrugalComboBox(self)
		gbSizer.Add(item, pos=(row, 2), flag=wx.EXPAND)

		row += 1
		gbSizer.Add(scale(0, guiHelper.SPACE_BETWEEN_VERTICAL_DIALOG_ITEMS), pos=(row, 0))

		row += 1
		item = wx.StaticText(self, label=self.FIELDS["role"])
		gbSizer.Add(item, pos=(row, 0))
		gbSizer.Add(scale(guiHelper.SPACE_BETWEEN_ASSOCIATED_CONTROL_HORIZONTAL, 0), pos=(row, 1))
		item = self.roleCombo = wx.ComboBox(self)
		gbSizer.Add(item, pos=(row, 2), flag=wx.EXPAND)

		row += 1
		gbSizer.Add(scale(0, guiHelper.SPACE_BETWEEN_VERTICAL_DIALOG_ITEMS), pos=(row, 0))

		row += 1
		items = hidable["css"] = []
		item = wx.StaticText(self, label=self.FIELDS["css"])
		items.append(item)
		gbSizer.Add(item, pos=(row, 0))
		item = gbSizer.Add(scale(guiHelper.SPACE_BETWEEN_ASSOCIATED_CONTROL_HORIZONTAL, 0), pos=(row, 1))
		items.append(item)
		item = self.cssText = SizeFrugalComboBox(self)
		items.append(item)
		gbSizer.Add(item, pos=(row, 2), flag=wx.EXPAND)

		row += 1
		item = gbSizer.Add(scale(0, guiHelper.SPACE_BETWEEN_VERTICAL_DIALOG_ITEMS), pos=(row, 0))
		items.append(item)

		row += 1
		item = wx.StaticText(self, label=self.FIELDS["tag"])
		gbSizer.Add(item, pos=(row, 0))
		gbSizer.Add(scale(guiHelper.SPACE_BETWEEN_ASSOCIATED_CONTROL_HORIZONTAL, 0), pos=(row, 1))
		item = self.tagCombo = wx.ComboBox(self)
		gbSizer.Add(item, pos=(row, 2), flag=wx.EXPAND)

		row += 1
		gbSizer.Add(scale(0, guiHelper.SPACE_BETWEEN_VERTICAL_DIALOG_ITEMS), pos=(row, 0))

		row += 1
		item = wx.StaticText(self, label=self.FIELDS["id"])
		gbSizer.Add(item, pos=(row, 0))
		gbSizer.Add(scale(guiHelper.SPACE_BETWEEN_ASSOCIATED_CONTROL_HORIZONTAL, 0), pos=(row, 1))
		item = self.idCombo = SizeFrugalComboBox(self)
		gbSizer.Add(item, pos=(row, 2), flag=wx.EXPAND)

		row += 1
		gbSizer.Add(scale(0, guiHelper.SPACE_BETWEEN_VERTICAL_DIALOG_ITEMS), pos=(row, 0))

		row += 1
		item = wx.StaticText(self, label=self.FIELDS["className"])
		gbSizer.Add(item, pos=(row, 0))
		gbSizer.Add(scale(guiHelper.SPACE_BETWEEN_ASSOCIATED_CONTROL_HORIZONTAL, 0), pos=(row, 1))
		item = self.classNameCombo = SizeFrugalComboBox(self)
		gbSizer.Add(item, pos=(row, 2), flag=wx.EXPAND)

		row += 1
		gbSizer.Add(scale(0, guiHelper.SPACE_BETWEEN_VERTICAL_DIALOG_ITEMS), pos=(row, 0))

		row += 1
		item = wx.StaticText(self, label=self.FIELDS["states"])
		gbSizer.Add(item, pos=(row, 0))
		gbSizer.Add(scale(guiHelper.SPACE_BETWEEN_ASSOCIATED_CONTROL_HORIZONTAL, 0), pos=(row, 1))
		item = self.statesCombo = SizeFrugalComboBox(self)
		gbSizer.Add(item, pos=(row, 2), flag=wx.EXPAND)

		row += 1
		gbSizer.Add(scale(0, guiHelper.SPACE_BETWEEN_VERTICAL_DIALOG_ITEMS), pos=(row, 0))

		row += 1
		item = wx.StaticText(self, label=self.FIELDS["src"])
		gbSizer.Add(item, pos=(row, 0))
		gbSizer.Add(scale(guiHelper.SPACE_BETWEEN_ASSOCIATED_CONTROL_HORIZONTAL, 0), pos=(row, 1))
		item = self.srcCombo = SizeFrugalComboBox(self)
		gbSizer.Add(item, pos=(row, 2), flag=wx.EXPAND)

		row += 1
		gbSizer.Add(scale(0, guiHelper.SPACE_BETWEEN_VERTICAL_DIALOG_ITEMS), pos=(row, 0))

		row += 1
		item = wx.StaticText(self, label=self.FIELDS["url"])
		gbSizer.Add(item, pos=(row, 0))
		gbSizer.Add(scale(guiHelper.SPACE_BETWEEN_ASSOCIATED_CONTROL_HORIZONTAL, 0), pos=(row, 1))
		item = self.urlCombo = SizeFrugalComboBox(self)
		gbSizer.Add(item, pos=(row, 2), flag=wx.EXPAND)

		row += 1
		gbSizer.Add(scale(0, guiHelper.SPACE_BETWEEN_VERTICAL_DIALOG_ITEMS), pos=(row, 0))

		row += 1
		item = wx.StaticText(self, label=self.FIELDS["relativePath"])
		gbSizer.Add(item, pos=(row, 0))
		gbSizer.Add(scale(guiHelper.SPACE_BETWEEN_ASSOCIATED_CONTROL_HORIZONTAL, 0), pos=(row, 1))
		item = self.relativePathCombo = wx.TextCtrl(self)
		gbSizer.Add(item, pos=(row, 2), flag=wx.EXPAND)

		row += 1
		gbSizer.Add(scale(0, guiHelper.SPACE_BETWEEN_VERTICAL_DIALOG_ITEMS), pos=(row, 0))

		row += 1
		item = wx.StaticText(self, label=self.FIELDS["index"])
		gbSizer.Add(item, pos=(row, 0))
		gbSizer.Add(scale(guiHelper.SPACE_BETWEEN_ASSOCIATED_CONTROL_HORIZONTAL, 0), pos=(row, 1))
		item = self.indexText = wx.TextCtrl(self)
		gbSizer.Add(item, pos=(row, 2), flag=wx.EXPAND)

		row += 1
		gbSizer.Add(scale(0, guiHelper.SPACE_BETWEEN_VERTICAL_DIALOG_ITEMS), pos=(row, 0))

		row += 1
		## Translators: The label for a button in the Criteria Editor dialog
		# item = wx.Button(self, label=_("Test these criteria (F5)"))
		# item.Bind(wx.EVT_BUTTON, self.onTestCriteria)
		# gbSizer.Add(item, pos=(row, 0), span=(1, 3), flag=wx.EXPAND)
		vBoxSizer = wx.BoxSizer(wx.VERTICAL)
		self.makeSettings_buttons(vBoxSizer)
		gbSizer.Add(vBoxSizer, pos=(row, 0), span=(1, 3), flag=wx.EXPAND)

		# The fields replaced by the CSS selector in `SearchMode.CSS`, with their row spacers
		items = hidable["cssReplaced"] = []
		for ctrl in (self.tagCombo, self.idCombo, self.classNameCombo, self.srcCombo):
			ctrlRow = gbSizer.FindItem(ctrl).Pos.Row
			for pos in ((ctrlRow, 0), (ctrlRow, 1), (ctrlRow, 2), (ctrlRow + 1, 0)):
				item = gbSizer.FindItemAtPosition(pos)
				if item is not None:
					items.append(item)

	def getSearchMode(self) -> SearchMode:
		return tuple(SearchMode)[self.searchModeRadio.Selection]

	def updateSearchModeVisibility(self):
		mode = self.getSearchMode()
		hidable = self.hidable

		def setItemsShown(items, show):
			for item in items:
				item.Show(show)
				window = item.GetWindow() if isinstance(item, wx.SizerItem) else item
				if isinstance(window, wx.Window):
					# Hidden controls can still be targeted by their accelerator
					window.Enable(show)

		self.Freeze()
		setItemsShown(hidable["searchMode"], self.searchModeShown)
		setItemsShown(hidable["css"], mode is SearchMode.CSS)
		setItemsShown(hidable["cssReplaced"], mode is not SearchMode.CSS)
		self.Thaw()
		self._sendLayoutUpdatedEvent()

	@guarded
	def onSearchModeRadio(self, evt):
		self.updateSearchModeVisibility()

	def makeSettings_buttons(self, vBoxSizer):
		# Translators: The label for a button in the Criteria Editor dialog
		item = wx.Button(self, label=_("Test these criteria (F5)"))
		item.Bind(wx.EVT_BUTTON, self.onTestCriteria)
		vBoxSizer.Add(item, flag=wx.EXPAND)

	def getData(self):
		return super().getData().setdefault("selector", {})

	def initData(self, context):
		super().initData(context)
		self.initData_context(context)
		self.initData_others(context)

	def initData_context(self, context):
		data = self.getData()
		self.contextPageTitleCombo.Set([context.get("pageTitle") or ""])
		mgr = context["webModule"].ruleManager
		if mgr.isReady:
			# Rule names are escaped, as they could contain characters having a meaning
			self.contextPageTypeCombo.Set([escapeValue(name) for name in mgr.getPageTypes()])
			node = mgr.nodeManager.getCaretNode()
			parents = []
			for result in mgr.getResults():
				rule = result.rule
				if rule.type in (ruleTypes.PARENT, ruleTypes.ZONE) and result.containsNode(node):
					parents.insert(0, escapeValue(rule.name))
			self.contextParentCombo.Set(parents)
		self.refreshContextMacroChoices(initial=True)
		self.contextPageTitleCombo.Value = data.get("contextPageTitle") or ""
		self.contextPageTypeCombo.Value = data.get("contextPageType") or ""
		self.contextParentCombo.Value = data.get("contextParent") or ""

	def initData_others(self, context):
		data = self.getData()
		mgr = context["webModule"].ruleManager
		if mgr.isReady:
			node = mgr.nodeManager.getCaretNode()
			textNode = node
			node = node.parent
			t = textNode.text
			if not t or t == " ":
				t = ""
			textChoices = [t]
			if node.previousTextNode is not None:
				textChoices.append("<" + (node.previousTextNode.text or ""))

			roleChoices = []
			tagChoices = []
			idChoices = []
			classChoices = []
			statesChoices = []
			srcChoices = []
			urlChoices = []
			# todo: actually there are empty choices created
			while node is not None:
				roleChoices.append(escapeValue(node.role.displayString) if node.role else "")
				tagChoices.append(escapeValue(node.tag, escapeWildcards=True) if node.tag else "")
				idChoices.append(escapeValue(node.id, escapeWildcards=True) if node.id else "")
				classChoices.append(
					" ".join(escapeValue(cls, escapeWildcards=True) for cls in node.className.split())
					if node.className
					else "",
				)
				statesChoices.append(getStatesLblExprForSet(node.states) or "")
				srcChoices.append(escapeValue(node.src, escapeWildcards=True) if node.src else "")
				urlChoices.append(node.url or "")
				node = node.parent

			self.textCombo.Set(textChoices)
			self.roleCombo.Set(roleChoices)
			self.tagCombo.Set(tagChoices)
			self.idCombo.Set(idChoices)
			self.classNameCombo.Set(classChoices)
			self.statesCombo.Set(statesChoices)
			self.srcCombo.Set(srcChoices)
			self.urlCombo.Set(urlChoices)
			# Selectors for the element at the caret, then similar elements, then its ancestors
			try:
				cssChoices = suggestSelectors(textNode)
			except Exception:
				log.exception()
				cssChoices = []
			self.cssText.Set(cssChoices)

		self.textCombo.Value = data.get("text", "")
		value = data.get("role", "")
		if isinstance(value, InvalidValue):
			self.roleCombo.Value = value.raw
		else:
			self.roleCombo.Value = translateRoleIdToLbl(value)
		self.tagCombo.Value = data.get("tag", "")
		self.idCombo.Value = data.get("id", "")
		self.classNameCombo.Value = data.get("className", "")
		value = data.get("states", "")
		if isinstance(value, InvalidValue):
			self.statesCombo.Value = value.raw
		else:
			self.statesCombo.Value = translateStatesIdToLbl(value)
		self.srcCombo.Value = data.get("src", "")
		self.urlCombo.Value = data.get("url", "")
		self.relativePathCombo.Value = str(data.get("relativePath", ""))
		value = data.get("index", "")
		if isinstance(value, InvalidValue):
			self.indexText.Value = value.raw
		else:
			self.indexText.Value = str(value)
		self.cssText.Value = data.get("css", "")
		mode = getSearchMode(data)
		self.searchModeRadio.Selection = tuple(SearchMode).index(mode)
		# Determined once, so that the group does not vanish while choosing a mode
		self.searchModeShown = mode is not SearchMode.SIMPLE or (
			self.searchModeAvailable and not getattr(self.Parent.Parent, "simpleMode", False)
		)
		self.updateSearchModeVisibility()

	def updateData(self):
		self.updateData_context()
		self.updateData_others()

	def updateData_context(self):
		data = self.getData()
		updateOrDrop(data, "contextPageTitle", self.contextPageTitleCombo.Value)
		updateOrDrop(data, "contextPageType", self.contextPageTypeCombo.Value)
		updateOrDrop(data, "contextParent", self.contextParentCombo.Value)

	def updateData_others(self):
		data = self.getData()
		updateOrDrop(data, "text", self.textCombo.Value)
		value = self.roleCombo.Value
		try:
			updateOrDrop(data, "role", translateRoleLblToId(value))
		except ValidationError:
			data["role"] = InvalidValue(value)
		updateOrDrop(data, "tag", self.tagCombo.Value)
		updateOrDrop(data, "id", self.idCombo.Value)
		updateOrDrop(data, "className", self.classNameCombo.Value)
		value = self.statesCombo.Value
		try:
			updateOrDrop(data, "states", translateStatesLblToId(value))
		except ValidationError:
			data["states"] = InvalidValue(value)
		updateOrDrop(data, "src", self.srcCombo.Value)
		updateOrDrop(data, "url", self.urlCombo.Value)
		updateOrDrop(data, "relativePath", self.relativePathCombo.Value)
		value = self.indexText.Value
		try:
			value = int(value) if value.strip() else None
		except ValueError:
			value = InvalidValue(value)
		updateOrDrop(data, "index", value)
		# The values of the fields not relevant to the search mode are kept while editing,
		# and dropped upon saving (see `searchMode.normalizeSelectorData`)
		mode = self.getSearchMode()
		if mode is SearchMode.SIMPLE:
			data.pop("mode", None)
		else:
			data["mode"] = mode.value
		updateOrDrop(data, "css", self.cssText.Value)

	def copySelector(self):
		self.updateData()
		selectorData = deepcopy(self.getData())
		normalizeSelectorData(selectorData)
		data = {"webAccess.selector": selectorData}
		import json

		data = json.dumps(data, indent=4)
		import api

		if api.copyToClip(data):
			# Translators: A message from the Rule Editor dialog
			ui.message(_("Criteria data copied to clipboard"))
			return
		wx.Bell()

	def pasteSelector(self):
		self.updateData()
		import api

		data = api.getClipData()
		if not data:
			wx.Bell()
			return
		import json

		try:
			data = json.loads(data)
		except ValueError:
			wx.Bell()
			return
		if not (isinstance(data, dict) and len(data) == 1):
			wx.Bell()
			return
		key, data = data.popitem()
		try:
			if key == "webAccess.rule":
				data = data["criteria"]
				if len(data) != 1:
					wx.Bell()
					return
				data = data[0]["selector"]
			elif key == "webAccess.criteria":
				data = data["selector"]
			elif key == "webAccess.selector":
				pass
			else:
				wx.Bell()
				return
		except (AttributeError, IndexError, KeyError, TypeError):
			wx.Bell()
			return
		if not data or set(data.keys()) == {"start", "end"}:
			wx.Bell()
			return
		if self.getData() and (
			messageBox(
				# Translators: A prompt for confirmation on the Criteria Editor
				message=_("Replace editor content with data from the clipboard?"),
				# Translators: The title of a prompt for confirmation on the Criteria Editor
				caption=_("Paste"),
				style=wx.YES_NO | wx.CANCEL | wx.ICON_QUESTION,
				parent=self,
			)
			!= wx.YES
		):
			return
		self.getData().clear()
		self.getData().update(data)

	def refreshContextMacroChoices(self, initial=False):
		context = self.context
		dropDown = self.contextMacroDropDown
		ruleType = context["data"]["rule"].get("type")
		if ruleType is None:
			dropDown.setAllChoicesEnabled(False)
		else:
			dropDown.setAllChoicesEnabled(True)
			self.contextMacroDropDown.setChoiceEnabled(
				"contextPageTitle",
				ruleType not in (ruleTypes.PAGE_TITLE_1, ruleTypes.PAGE_TITLE_2),
				default="advanced",
			)
			if initial:
				data = self.getData()
				filled = [
					field
					for field in ("contextPageTitle", "contextPageType", "contextParent")
					if data.get(field)
				]
				if not filled:
					dropDown.setSelectedChoiceKey("general")
				elif len(filled) > 1:
					dropDown.setSelectedChoiceKey("advanced")
				else:
					dropDown.setSelectedChoiceKey(filled[0], default="general")
		self.onContextMacroChoice(None)

	def onContextMacroChoice(self, evt):
		choice = self.contextMacroDropDown.getSelectedChoiceKey()
		fields = dict.fromkeys(
			("contextPageTitle", "contextPageType", "contextParent"),
			False,
		)
		if choice in fields:
			fields[choice] = True
		elif choice == "advanced":
			for field in fields:
				fields[field] = True
		self.Freeze()
		for field, show in list(fields.items()):
			for item in self.hidable[field]:
				item.Show(show)
		self.Thaw()
		self._sendLayoutUpdatedEvent()

	@guarded
	def onTestCriteria(self, evt):
		if not self.isValid_forTest():
			return
		testCriteria(self.context, parent=self)

	def onPanelActivated(self):
		self.refreshContextMacroChoices()
		super().onPanelActivated()

	def isValid(self):
		self.updateData()
		return self.isValid_context() and self.isValid_others()

	def isValid_forTest(self) -> bool:
		self.updateData()
		return self.isValid_contextSyntax() and self.isValid_others()

	def checkExpression(self, field: str, ctrl: wx.Control, spaceIsAnd: bool = False) -> bool:
		"""Check the syntax of the expression of a field, reporting any error.

		See `criteriaExpressions` (and `references` for the context fields).
		"""
		text = ctrl.Value
		if not text.strip():
			return True
		fieldLabel = stripAccelAndColon(self.FIELDS[field])
		position = None
		try:
			if field in ("contextPageType", "contextParent"):
				parseExpression(text, partial=False)
				if field == "contextParent":
					parseContextExpression(text)
			else:
				toCnf(
					parseExpression(
						text,
						spaceIsAnd=spaceIsAnd,
						partial=field not in ("role", "states"),
					),
				)
		except ExpressionSyntaxError as e:
			position = e.position
			# Translators: Error message when the field doesn't meet the required syntax
			message = _('Syntax error in the field "{field}": {error}').format(field=fieldLabel, error=e)
		except ExpressionTooComplex:
			# Translators: Error message when an expression has too many combinations
			message = _('The expression of the field "{field}" is too complex.').format(field=fieldLabel)
		except ContextNotSupported:
			message = _(
				# Translators: Error message when the "Parent element" expression is not supported
				'The field "{field}" only supports names combined with "|", '
				'negated names ("!A"), and their combination with "&", eg. "(A | B) & !C".',
			).format(field=fieldLabel)
		else:
			return True
		messageBox(
			message=message,
			caption=_("Error"),
			style=wx.OK | wx.ICON_ERROR,
			parent=self,
		)
		ctrl.SetFocus()
		if position is not None:
			try:
				ctrl.SetInsertionPoint(min(position, len(text)))
			except Exception:
				log.debug("Could not set the insertion point", exc_info=True)
		return False

	def isValid_contextSyntax(self) -> bool:
		for field, ctrl in (
			("contextPageType", self.contextPageTypeCombo),
			("contextParent", self.contextParentCombo),
		):
			if not self.checkExpression(field, ctrl):
				return False
		return True

	def isValid_context(self):
		"""Check the references to other rules of the context criteria.

		- A reference to a missing rule is allowed (eg. a rule to be created later),
		  upon confirmation, suggesting names differing only by case.
		- A reference making the rule refer to itself, directly or not, is refused (#13).
		"""
		if not self.isValid_contextSyntax():
			return False
		data = self.getData()
		mgr = self.getRuleManager()
		ruleData = self.context["data"]["rule"]
		ruleName = ruleData.get("name")
		knownNames = tuple(mgr._rules.keys())
		for field, combo in (
			("contextPageType", self.contextPageTypeCombo),
			("contextParent", self.contextParentCombo),
		):
			missing = [
				name
				for name in dict.fromkeys(iterContextNames(data.get(field)))
				if name != ruleName and mgr.resolveRule(name) is None
			]
			if not missing:
				continue
			lines = []
			for name in missing:
				homonyms = findCaseInsensitiveHomonyms(name, knownNames)
				if homonyms:
					lines.append(
						# Translators: A missing rule referred to in context criteria, with suggestions
						_("  - {name} (did you mean: {suggestions}?)").format(
							name=name,
							suggestions=", ".join(homonyms),
						),
					)
				else:
					lines.append(f"  - {name}")
			if (
				messageBox(
					message=_(
						# Translators: A prompt on the Criteria Editor when context criteria refer to missing rules
						'The field "{field}" refers to rules not found in this WebModule:\n{rules}\n\n'
						"These references will be considered as not matched. Continue anyway?",
					).format(field=stripAccelAndColon(self.FIELDS[field]), rules="\n".join(lines)),
					# Translators: The title of a message dialog
					caption=_("Warning"),
					style=wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING,
					parent=self,
				)
				!= wx.YES
			):
				combo.SetFocus()
				return False
		path = self.findReferenceCycle()
		if path:
			messageBox(
				message=_(
					# Translators: An error on the Criteria Editor when context criteria form a cycle
					"The context criteria would make this rule refer to itself, "
					"which is not supported:\n{path}",
				).format(path=" → ".join(path)),
				caption=_("Error"),
				style=wx.OK | wx.ICON_ERROR,
				parent=self,
			)
			self.contextParentCombo.SetFocus()
			return False
		return True

	def findReferenceCycle(self) -> list[str] | None:
		"""The reference cycle the edited rule would take part in once saved, if any."""
		context = self.context
		mgr = self.getRuleManager()
		ruleData = deepcopy(context["data"]["rule"])
		critData = context["data"].get("criteria")
		if critData is None:
			# Simple mode of the Rule editor (`SimpleSingleNodeCriteriaPanel`):
			# The sole alternative is edited in place, within the rule data,
			# and `context["new"]` tells whether the rule is new.
			ruleIsNew = bool(context.get("new"))
		else:
			# Criteria editor: The edited alternative is apart from the rule data,
			# and `context["new"]` tells whether the alternative is new, not the rule.
			ruleIsNew = context.get("ruleIsNew")
			alternatives = ruleData.setdefault("criteria", [])
			alternative = {k: v for k, v in critData.items() if k not in ("new", "criteriaIndex")}
			# New alternatives are given the index they will be inserted at
			index = critData.get("criteriaIndex")
			if index is None or index >= len(alternatives):
				alternatives.append(alternative)
			else:
				alternatives[index] = alternative
		rulesData = {
			name: rule.dump()
			for name, rule in ((name, mgr.resolveRule(name)) for name in mgr._rules)
			if rule is not None
		}
		# `context["rule"]` might be stale for a new rule.
		rule = context.get("rule")
		oldName = rule.name if rule is not None and ruleIsNew is False else None
		return findCyclePathIfSaved(rulesData, ruleData.get("name"), ruleData, oldName=oldName)

	def isValid_others(self):
		data = self.getData()
		if self.getSearchMode() is SearchMode.CSS:
			css = self.cssText.Value
			try:
				compileSelector(css)
			except CssSyntaxError as e:
				if not css.strip():
					# Translators: An error message on the Criteria Editor
					message = _("You must enter a CSS selector.")
				else:
					# Translators: An error message on the Criteria Editor
					message = _("Invalid CSS selector: {error}").format(error=e)
				messageBox(
					message=message,
					caption=_("Error"),
					style=wx.OK | wx.ICON_ERROR,
					parent=self,
				)
				self.cssText.SetFocus()
				self.cssText.SetInsertionPoint(min(e.position, len(css)))
				return False

		if not any(key != "mode" for key in data):
			messageBox(
				# Translators: An error message on the Criteria Editor
				message=_("You must choose at least one criteria."),
				caption=_("Error"),
				style=wx.OK | wx.ICON_ERROR,
				parent=self,
			)
			self.SetFocus()
			return False

		# The fields replaced by the CSS selector are not checked in this mode
		if self.getSearchMode() is not SearchMode.CSS:
			for field, ctrl, spaceIsAnd in (
				("tag", self.tagCombo, False),
				("id", self.idCombo, False),
				("className", self.classNameCombo, True),
				("src", self.srcCombo, False),
			):
				if not self.checkExpression(field, ctrl, spaceIsAnd=spaceIsAnd):
					return False

		roleLblExpr = self.roleCombo.Value
		if roleLblExpr.strip():
			if not self.checkExpression("role", self.roleCombo):
				return False
			try:
				translateRoleLblToId(roleLblExpr)
			except ValidationError:
				messageBox(
					message=(
						# Translators: Error message when the field doesn't match any known identifier
						_('Unknown identifier in the field "{field}"')
					).format(field=stripAccelAndColon(self.FIELDS["role"])),
					caption=_("Error"),
					style=wx.OK | wx.ICON_ERROR,
					parent=self,
				)
				self.roleCombo.SetFocus()
				return False

		statesLblExpr = self.statesCombo.Value
		if statesLblExpr:
			if not self.checkExpression("states", self.statesCombo):
				return False
			try:
				translateStatesLblToId(statesLblExpr)
			except ValidationError:
				messageBox(
					message=(
						# Translators: Error message when the field doesn't match any known identifier
						_('Unknown identifier in the field "{field}"')
					).format(field=stripAccelAndColon(self.FIELDS["states"])),
					caption=_("Error"),
					style=wx.OK | wx.ICON_ERROR,
					parent=self,
				)
				self.statesCombo.SetFocus()
				return False

		index = self.indexText.Value
		if index.strip():
			try:
				index = int(index)
			except ValueError:
				index = 0
			if index == 0:
				messageBox(
					# Translators: Error message when the index is not a non-zero integer
					message=_("Index, if set, must be a non-zero integer."),
					caption=_("Error"),
					style=wx.OK | wx.ICON_ERROR,
					parent=self,
				)
				self.indexText.SetFocus()
				return False

		return True


class StartCriteriaPanel(CriteriaPanel):
	# Translators: The label for a Criteria editor category.
	title = _("Start Criteria")

	def getData(self):
		return super().getData()["start"]

	def onTestCriteria(self, evt):
		self.updateData()
		testCriteria(self.context, restrictDualNodeTo="start", parent=self)


class EndCriteriaPanel(CriteriaPanel):
	# Translators: The label for a Criteria editor category.
	title = _("End Criteria")

	def getData(self):
		return super().getData()["end"]

	def onTestCriteria(self, evt):
		self.updateData()
		testCriteria(self.context, restrictDualNodeTo="end", parent=self)


class GesturesPanel(GesturesPanelBase, CriteriaEditorPanel):
	def getInheritedGestures(self):
		return self.getRuleData().get("gestures", {})


class PropertyOverrideSelectMenu(wx.Menu):
	"""Menu to select a property to override on the CriteriaPropertiesPanel"""

	def __init__(self, menuIdProps: Mapping[int, Property]):
		super().__init__(title=_("Select a property to override"))
		for menuId, prop in menuIdProps.items():
			self.Append(menuId, prop.displayName)


class PropertiesPanel(PropertiesPanelBase, CriteriaEditorPanel):
	def makeSettings(self, settingsSizer):
		super().makeSettings(settingsSizer)
		scale = self.scale
		gbSizer = self.gbSizer

		# Translators: The label for a list on the Criteria Editor dialog
		self.listLabel.Label = _("Properties specific to this criteria set")
		listCtrl = self.listCtrl
		# Translators: A hint stating a list is empty and how to populate it on the Criteria Editor dialog
		listCtrl.descriptionIfEmpty = _("None. Press alt+n to override a property.")
		# Translators: A column header in the Criteria Editor dialog
		self.listCtrl.InsertColumn(2, _("Rule value"))

		col = 4
		row = 3
		gbSizer.Add(scale(0, guiHelper.SPACE_BETWEEN_ASSOCIATED_CONTROL_HORIZONTAL), pos=(row, col))

		col += 1
		# Translators: The label for a button on the Criteria Editor dialog
		item = self.addPropBtn = wx.Button(self, label=_("&New"))  # FIXME, size=(-1, 30))
		item.Enable(False)
		item.Bind(wx.EVT_BUTTON, self.onAddPropBtn)
		gbSizer.Add(item, pos=(row, col))

		row += 1
		gbSizer.Add(scale(0, guiHelper.SPACE_BETWEEN_VERTICAL_DIALOG_ITEMS), pos=(row, col))

		row += 1
		# Translators: The label for a button on the Criteria Editor dialog
		item = self.delPropBtn = wx.Button(self, label=_("&Delete"))  # FIXME, size=(-1, 30))
		item.Enable(False)
		item.Bind(wx.EVT_BUTTON, self.onDelPropBtn)
		gbSizer.Add(item, pos=(row, col))

	# Called by PropertiesPanelBase.initData
	def initData_properties(self):
		context = self.context
		self.props = Properties(
			context,
			self.getData(),
			context["data"]["rule"].setdefault("properties", {}),
			iterOnlyFirstMap=True,
		)

	def listCtrl_insert(self, index: int, prop: Property) -> None:
		super().listCtrl_insert(index, prop)
		self.listCtrl.SetStringItem(index, 2, prop.displayDefault)

	def listCtrl_update_all(self):
		super().listCtrl_update_all()
		props = self.props
		self.delPropBtn.Enable(bool(props))
		self.addPropBtn.Enable(len(props.getSupportedPropertiesName()) > len(props))

	@guarded
	def onAddPropBtn(self, evt):
		props = self.props
		overrideable = tuple(
			props.getProperty(name)
			for name in props.getSupportedPropertiesName()
			if name not in props._map.maps[0]
		)
		startId = wx.Window.NewControlId(len(overrideable))
		try:
			menuIdProp = {startId + index: prop for index, prop in enumerate(overrideable)}
			menu = PropertyOverrideSelectMenu(menuIdProp)
			menuId = self.GetPopupMenuSelectionFromUser(menu)
		except Exception:
			try:
				# Reserved IDs are automatically reclaimed upon assignment to the MenuItem
				# In case something went wrong, try to unreserve them manually to avoid
				# running out of stock.
				wx.Window.UnreserveControlId(startId, len(overrideable))
			except Exception:
				log.debug("Could not unreserve control ids", exc_info=True)
			raise  # Notified by @guarded
		prop = menuIdProp[menuId] if menuId != wx.ID_NONE else None
		if not prop:
			return
		# Setting any value actually adds to the ChainMap based container
		prop.value = suggestOverrideValue(
			prop.name,
			prop.default,
			tuple(prop.choices.keys()) if prop.choices is not None else None,
		)
		self.prop = prop
		self.listCtrl_update_all()
		if prop.editorType in (EditorType.COMBO, EditorType.TEXT):
			self.editor.SetFocus()
		else:
			self.listCtrl.SetFocus()

	@guarded
	def onDelPropBtn(self, evt):
		self.prop.reset()
		self.listCtrl_update_all()
		if not self.props:
			self.addPropBtn.SetFocus()

	def prop_reset(self):
		# On this panel, resetting a property means no longer overriding it,
		# just like the "Delete" button.
		prop = self.prop
		self.onDelPropBtn(None)
		if self.props:
			self.listCtrl.SetFocus()
		speech.cancelSpeech()  # Avoid announcing the whole eventual control refresh
		ui.message(
			# Translators: Announced when removing a property override in the Criteria editor
			_("{property}: Inherited from the rule ({value})").format(
				property=prop.displayName,
				value=prop.displayValue,
			),
		)


class CriteriaEditorDialog(ContextualMultiCategorySettingsDialog):
	# Translators: The title of the Criteria Editor dialog.
	title = _("WebAccess Criteria Set editor")
	categoryClasses: ClassVar[list[type]] = [GeneralPanel, CriteriaPanel, GesturesPanel, PropertiesPanel]
	INITIAL_SIZE = (900, 580)

	def __init__(
		self,
		parent,
		*args,
		dualNode=False,
		simpleMode=True,
		**kwargs,
	):
		catList = self.categoryClasses = [GeneralPanel]
		if dualNode:
			catList.append(StartCriteriaPanel)
			catList.append(EndCriteriaPanel)
		else:
			catList.append(CriteriaPanel)
		self.simpleMode = simpleMode
		if not simpleMode:
			catList.append(GesturesPanel)
			catList.append(PropertiesPanel)
		super().__init__(parent, *args, **kwargs)

	def getData(self):
		# Should always be initialized, as the Rule Editor populates it with at least
		# the index of this Alternative Criteria Set ("criteriaIndex").
		return self.context["data"]["criteria"]

	def initData(self, context):
		super().initData(context)
		reload = context.pop("CriteriaEditorFocusOnReload", None)
		if reload is not None:
			catList = self.catListCtrl
			catType = reload.pop("catType")
			if not isinstance(self.currentCategory, catType):
				index = self.categoryClasses.index(catType)
				catList.Select(index)
				catList.Focus(index)  # Triggers category change
			if reload["catList.focus"]:
				catList.SetFocus()
			else:
				self.currentCategory.SetFocus()

	def makeSettings(self, settingsSizer):
		super().makeSettings(settingsSizer)

	def onCharHook(self, evt):
		# Bound by MultiCategorySettingsDialog.makeSettings
		keyCode = evt.GetKeyCode()
		mods = evt.GetModifiers()
		if keyCode == wx.WXK_F5 and mods in (wx.MOD_NONE, wx.MOD_CONTROL):
			currCat = self.currentCategory
			restrictDualNodeTo = None
			if mods == wx.MOD_NONE:
				if isinstance(currCat, StartCriteriaPanel):
					restrictDualNodeTo = "start"
				elif isinstance(currCat, EndCriteriaPanel):
					restrictDualNodeTo = "end"
			if isinstance(currCat, CriteriaPanel):
				if not currCat.isValid_forTest():
					return
			else:
				currCat.updateData()
			testCriteria(self.context, restrictDualNodeTo=restrictDualNodeTo, parent=self)
		elif keyCode == wx.WXK_F8 and mods == wx.MOD_NONE:
			from ..inspector import show

			try:
				node = self.context["webModule"].ruleManager.nodeManager.getCaretNode().parent
			except Exception:
				log.debug("Could not retrieve the caret node", exc_info=True)
				wx.Bell()
				return
			show(parent=self, node=node)
			return
		elif keyCode == wx.WXK_F12 and mods == wx.MOD_NONE:
			self.switchToFullEditor()
			return
		elif self.catListCtrl.HasFocus():
			cat = self.currentCategory
			if isinstance(cat, CriteriaPanel):
				if keyCode in (ord("C"), wx.WXK_INSERT, wx.WXK_NUMPAD_INSERT) and mods == wx.MOD_CONTROL:
					cat.copySelector()
					return
				elif (
					keyCode == ord("V")
					and mods == wx.MOD_CONTROL
					or keyCode in (wx.WXK_INSERT, wx.WXK_NUMPAD_INSERT)
					and mods == wx.MOD_SHIFT
				):
					cat.pasteSelector()
					return
		super().onCharHook(evt)

	def onConvertToDualNode(self, evt):
		convertToDualNode(self.getData())
		self.EndModal(wx.ID_CONVERT)

	def onConvertToSingleNode(self, evt):
		if (
			messageBox(
				_(
					# Translators: A prompt for confirmation on the Criteria Set editor
					"""This will delete your End Criteria choices.

Do you want to proceed?""",
				),
				# Translators: The title of prompt for confirmation on the Criteria Set editor
				caption=_("Convert to simple zone (one set of criteria)"),
				style=wx.ICON_WARNING | wx.YES_NO | wx.NO_DEFAULT,
				parent=self,
			)
			!= wx.YES
		):
			return
		convertToSingleNode(self.getData())
		self.EndModal(wx.ID_CONVERT)

	def switchToFullEditor(self):
		if not self.simpleMode:
			wx.Bell()
			return
		currCat = self.currentCategory
		currCat.updateData()
		self.context["CriteriaEditorFocusOnReload"] = {
			"catType": type(currCat),
			"catList.focus": self.catListCtrl.HasFocus(),
		}
		self.EndModal(wx.ID_MORE)

	def _validateAllPanels(self):
		# Ensure all panels are loaded, hence validated
		for catId in range(len(self.categoryClasses)):
			self._getCategoryPanel(catId)
		super()._validateAllPanels()

	def _saveAllPanels(self):
		super()._saveAllPanels()

		critData = self.getData()
		ruleData = self.context["data"]["rule"]

		if (
			set(critData.get("selector", {}).keys()) == {"start", "end"}
			and (
				any(key == "mutation" and value for key, value in critData.get("properties", {}).items())
				or any(key == "mutation" and value for key, value in ruleData.get("properties", {}).items())
			)
			and (
				messageBox(
					_(
						# Translators: A warning message on the Criteria editor
						"""The "Transform" property is not supported with free zones (two sets of criteria).

Do you want to proceed anyway?
""",
					),
					# Translators: The title of a message dialog
					caption=_("Warning"),
					style=wx.ICON_WARNING | wx.YES_NO | wx.CANCEL | wx.NO_DEFAULT,
					parent=self,
				)
				!= wx.YES
			)
		):
			raise ValidationError()  # Cancels closing of the dialog

		if createMissingSubModule(self.context, self.getData(), self) is False:
			raise ValidationError()  # Cancels closing of the dialog


def show(context, parent=None):
	if parent is None:
		parent = gui.mainFrame
	data = context.get("data", {}).get("criteria", {})
	simpleMode = getUiMode(UiMode.CRITERIA_EDITOR, canPrefer=supportsSimpleMode(data)) == EditorMode.SIMPLE
	while True:
		res = showContextualDialog(
			CriteriaEditorDialog,
			context,
			parent,
			dualNode=isDualNode(data),
			simpleMode=simpleMode,
		)
		if res == wx.ID_MORE:
			simpleMode = False
		elif res != wx.ID_CONVERT:
			break
	return res == wx.ID_OK
