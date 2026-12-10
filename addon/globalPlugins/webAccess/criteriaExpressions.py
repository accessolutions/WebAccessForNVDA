# globalPlugins/webAccess/criteriaExpressions.py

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

"""Boolean expressions of the criteria fields (tag, ID, class, role, states…).

Syntax (standard boolean logic):

	expr  := and ('|' and)*        OR, lowest precedence
	and   := unary ('&' unary)*    AND
	unary := '!' unary | '(' expr ')' | value
	                               NOT, highest precedence

 - Spaces around operators and values are ignored. Values can contain spaces, except
   for the class field, where spaces separate class names, as an implicit AND.
 - A value starting or ending with `*` is a partial match ("contains"). Elsewhere, values
   are exact matches.
 - The `\\` character escapes the following one, eg. `image\\(1\\).png`.

Data saved before format 0.18 used another interpretation (see `parseLegacyExpression`),
converted upon loading (see `migrateLegacyExpression`).

This module does not depend on NVDA, so that it can be unit tested.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import lru_cache
from itertools import product
from typing import Any

MAX_NESTING = 50
"""Maximum nesting of negations and parentheses in an expression."""


class ExpressionSyntaxError(ValueError):
	"""Raised when parsing an invalid expression."""

	def __init__(self, message: str, position: int):
		super().__init__(f"{message} (at position {position + 1})")
		self.message = message
		self.position = position


class ExpressionTooComplex(ValueError):
	"""Raised when an expression cannot be converted to a reasonable number of clauses."""


# Model ####################################################################################


SPECIAL_CHARS = "&|!()\\"


def escapeValue(text: str, escapeWildcards: bool = False) -> str:
	if not text:
		return ""
	last = len(text) - 1
	return "".join(
		"\\" + char
		if char in SPECIAL_CHARS or (escapeWildcards and char == "*" and (i == 0 or i == last))
		else char
		for i, char in enumerate(text)
	)


@dataclass(frozen=True)
class Value:
	text: str
	"""The value, unescaped, without the `*` marking a partial match."""
	partial: bool = False
	raw: str | None = None
	"""The value as written, used for formatting, if known."""

	def format(self) -> str:
		if self.raw is not None:
			return self.raw
		if self.partial:
			return f"*{escapeValue(self.text)}*"
		return escapeValue(self.text, escapeWildcards=True)

	def __eq__(self, other):
		return isinstance(other, Value) and (self.text, self.partial) == (other.text, other.partial)

	def __hash__(self):
		return hash((self.text, self.partial))


@dataclass(frozen=True)
class Not:
	operand: "Node"


@dataclass(frozen=True)
class And:
	operands: tuple["Node", ...]


@dataclass(frozen=True)
class Or:
	operands: tuple["Node", ...]


Node = Value | Not | And | Or


def makeAnd(operands) -> Node:
	operands = tuple(operands)
	return operands[0] if len(operands) == 1 else And(operands)


def makeOr(operands) -> Node:
	operands = tuple(operands)
	return operands[0] if len(operands) == 1 else Or(operands)


# Parser ###################################################################################


class _Parser:
	def __init__(self, text: str, spaceIsAnd: bool, partial: bool):
		self.text = text
		self.pos = 0
		self.spaceIsAnd = spaceIsAnd
		self.partial = partial
		self.depth = 0

	def error(self, message: str, position: int | None = None):
		raise ExpressionSyntaxError(message, self.pos if position is None else position)

	def skipSpaces(self) -> bool:
		start = self.pos
		while self.pos < len(self.text) and self.text[self.pos].isspace():
			self.pos += 1
		return self.pos > start

	def peek(self) -> str:
		return self.text[self.pos] if self.pos < len(self.text) else ""

	def parse(self) -> Node | None:
		self.skipSpaces()
		if not self.peek():
			return None
		node = self.parseOr()
		self.skipSpaces()
		if self.peek():
			if self.peek() == ")":
				self.error("Unbalanced ')'")
			self.error(f"Unexpected {self.peek()!r}")
		return node

	def parseOr(self) -> Node:
		operands = [self.parseAnd()]
		while True:
			self.skipSpaces()
			if self.peek() != "|":
				return makeOr(operands)
			self.pos += 1
			operands.append(self.parseAnd())

	def parseAnd(self) -> Node:
		operands = [self.parseUnary()]
		while True:
			hadSpaces = self.skipSpaces()
			char = self.peek()
			if char == "&":
				self.pos += 1
				operands.append(self.parseUnary())
			elif self.spaceIsAnd and hadSpaces and char and char not in "|)":
				# Implicit AND between space-separated class names
				operands.append(self.parseUnary())
			else:
				return makeAnd(operands)

	def parseUnary(self) -> Node:
		self.skipSpaces()
		char = self.peek()
		if char and char in "!(":
			if self.depth >= MAX_NESTING:
				# Rather than exhausting the recursion limit, here and when using the expression
				self.error("Too deeply nested")
			self.depth += 1
			try:
				return self.parseNested(char)
			finally:
				self.depth -= 1
		if not char:
			self.error("Expected a value")
		if char in "&|)":
			self.error(f"Unexpected {char!r}")
		return self.parseValue()

	def parseNested(self, char: str) -> Node:
		if char == "!":
			self.pos += 1
			return Not(self.parseUnary())
		start = self.pos
		self.pos += 1
		node = self.parseOr()
		self.skipSpaces()
		if self.peek() != ")":
			self.error("Missing ')'", start)
		self.pos += 1
		return node

	def parseValue(self) -> Value:
		start = self.pos
		tokens: list[tuple[str, bool]] = []
		rawEnd = start
		while self.pos < len(self.text):
			char = self.text[self.pos]
			if char == "\\":
				if self.pos + 1 >= len(self.text):
					self.error("Incomplete escape sequence")
				tokens.append((self.text[self.pos + 1], True))
				self.pos += 2
				rawEnd = self.pos
			elif char in "&|!()":
				break
			elif char.isspace():
				if self.spaceIsAnd:
					break
				tokens.append((char, False))
				self.pos += 1
			else:
				tokens.append((char, False))
				self.pos += 1
				rawEnd = self.pos
		# Unescaped trailing spaces are not part of the value
		while tokens and not tokens[-1][1] and tokens[-1][0].isspace():
			tokens.pop()
		raw = self.text[start:rawEnd]
		self.pos = rawEnd
		partial = False
		if self.partial and tokens and (tokens[0] == ("*", False) or tokens[-1] == ("*", False)):
			partial = True
			while tokens and not tokens[0][1] and (tokens[0][0] == "*" or tokens[0][0].isspace()):
				tokens.pop(0)
			while tokens and not tokens[-1][1] and (tokens[-1][0] == "*" or tokens[-1][0].isspace()):
				tokens.pop()
		text = "".join(char for char, escaped in tokens)
		if not text:
			self.error("Empty value", start)
		return Value(text, partial, raw)


def parseExpression(text: str | None, spaceIsAnd: bool = False, partial: bool = True) -> Node | None:
	"""Parse an expression, `None` if empty. Raises `ExpressionSyntaxError`.

	`spaceIsAnd`: Spaces separate values as an implicit AND (class field).
	`partial`: Values starting or ending with `*` are partial matches (not for rule names).
	"""
	return _Parser(text or "", spaceIsAnd, partial).parse()


# Formatting and traversal #################################################################


PRECEDENCE = {Or: 1, And: 2, Not: 3, Value: 4}


def formatExpression(node: Node | None) -> str:
	"""Format an expression, with parentheses only where needed."""
	if node is None:
		return ""

	def fmt(node, parentPrecedence):
		precedence = PRECEDENCE[type(node)]
		if isinstance(node, Value):
			text = node.format()
		elif isinstance(node, Not):
			text = "!" + fmt(node.operand, precedence)
		else:
			separator = " | " if isinstance(node, Or) else " & "
			text = separator.join(fmt(operand, precedence) for operand in node.operands)
		if precedence < parentPrecedence:
			return f"({text})"
		return text

	return fmt(node, 0)


def iterValues(node: Node | None) -> Iterator[Value]:
	if node is None:
		return
	if isinstance(node, Value):
		yield node
	elif isinstance(node, Not):
		yield from iterValues(node.operand)
	else:
		for operand in node.operands:
			yield from iterValues(operand)


def mapValues(node: Node | None, func: Callable[[Value], Value]) -> Node | None:
	if node is None:
		return None
	if isinstance(node, Value):
		return func(node)
	if isinstance(node, Not):
		return Not(mapValues(node.operand, func))
	return type(node)(tuple(mapValues(operand, func) for operand in node.operands))


def evaluate(node: Node | None, predicate: Callable[[Value], bool]) -> bool:
	"""Evaluate an expression, `predicate` telling whether a value holds. Empty is true."""
	if node is None:
		return True
	if isinstance(node, Value):
		return predicate(node)
	if isinstance(node, Not):
		return not evaluate(node.operand, predicate)
	if isinstance(node, And):
		return all(evaluate(operand, predicate) for operand in node.operands)
	return any(evaluate(operand, predicate) for operand in node.operands)


# Conjunctive normal form ##################################################################


Literal = tuple[bool, Value]
"""`(negated, value)`"""


def toCnf(node: Node | None, maxClauses: int = 64) -> list[list[Literal]]:
	"""Convert to a conjunction (AND) of clauses, each a disjunction (OR) of literals.

	Raises `ExpressionTooComplex` beyond `maxClauses`.
	"""
	if node is None:
		return []

	def cnf(node, negated) -> list[list[Literal]]:
		if isinstance(node, Value):
			return [[(negated, node)]]
		if isinstance(node, Not):
			return cnf(node.operand, not negated)
		isAnd = isinstance(node, And) != negated  # De Morgan
		parts = [cnf(operand, negated) for operand in node.operands]
		if isAnd:
			clauses = [clause for part in parts for clause in part]
		else:
			count = 1
			for part in parts:
				count *= len(part)
			if count > maxClauses:
				raise ExpressionTooComplex(f"More than {maxClauses} clauses")
			clauses = [
				[literal for clause in combination for literal in clause] for combination in product(*parts)
			]
		if len(clauses) > maxClauses:
			raise ExpressionTooComplex(f"More than {maxClauses} clauses")
		return clauses

	candidates: list[tuple[list[Literal], frozenset[Literal]]] = []
	for clause in cnf(node, False):
		deduped = list(dict.fromkeys(clause))
		litSet = frozenset(deduped)
		# A clause containing both a value and its negation is always true
		if any((not negated, value) in litSet for negated, value in deduped):
			continue
		# Drop clauses subsumed by an existing shorter or equal clause, and prune supersets
		if any(existingSet <= litSet for _, existingSet in candidates):
			continue
		candidates = [
			(existing, existingSet) for existing, existingSet in candidates if not (litSet < existingSet)
		]
		candidates.append((deduped, litSet))
	return [clause for clause, _ in candidates]


def getLiteralTest(literal: Literal) -> str:
	"""The search test of a literal: `eq`, `in`, `notEq` or `notIn`."""
	negated, value = literal
	test = "in" if value.partial else "eq"
	return "not" + test[0].upper() + test[1:] if negated else test


def buildSearchKwargs(
	prop: str,
	node: Node | None,
	convert: Callable[[str], Any] = lambda text: text,
	maxClauses: int = 64,
) -> dict[str, Any]:
	"""The search keyword arguments for `NodeField.searchNode` matching an expression.

	Each clause of the conjunctive normal form becomes an argument, which is satisfied
	(in the "simple" search mode, by the node or by any of its ancestors) when any of its
	literals holds:
	 - `eq_prop#i` / `in_prop#i`: Positive literals of the same kind (values list).
	 - `notEq_prop#i` / `notIn_prop#i`: A single negative literal, excluding the nodes
	   (and, in the "simple" search mode, their whole sub-tree) having this value.
	 - `any_prop#i`: Other clauses, as a list of `(test, value)` literals.

	`convert` converts the values (eg. to integers for roles and states).
	"""
	kwargs = {}
	for index, clause in enumerate(toCnf(node, maxClauses)):
		tests = {getLiteralTest(literal) for literal in clause}
		if len(tests) == 1 and (len(clause) == 1 or not clause[0][0]):
			test = tests.pop()
			kwargs[f"{test}_{prop}#{index}"] = [convert(value.text) for negated, value in clause]
		else:
			kwargs[f"any_{prop}#{index}"] = [
				(getLiteralTest(literal), convert(literal[1].text)) for literal in clause
			]
	return kwargs


@lru_cache(maxsize=512)
def getCompiledSearchKwargs(prop: str, expr: str) -> tuple[tuple[str, tuple[Any, ...]], ...]:
	"""Cached immutable `(key, valuesTuple)` pairs for `NodeField.searchNode`."""
	isIntProp = prop in ("role", "states")
	node = parseExpression(
		expr,
		spaceIsAnd=(prop == "className"),
		partial=not isIntProp,
	)
	raw = buildSearchKwargs(prop, node, convert=int if isIntProp else str)
	return tuple((key, tuple(values)) for key, values in raw.items())


# Legacy interpretation (data formats before 0.18) #########################################


def parseLegacyExpression(
	text: str | None,
	spaceIsAnd: bool = False,
	partial: bool = True,
) -> Node | None:
	"""Parse an expression as interpreted before format 0.18.

	The expression was split on `&` (and spaces, for the class field), then each part on
	`|`, without parentheses. Within a part, the values were grouped by kind, each group
	being required (AND): the exact values (OR), the partial values (OR), and the negated
	values (AND of negations). Hence, `a | !b` meant "a and not b", and `a & b | c` meant
	"a and (b or c)".
	"""
	text = text or ""
	if spaceIsAnd:
		text = text.replace(" ", "&")
	ands = []
	for part in text.split("&"):
		part = part.strip()
		eq, in_, notEq, notIn = [], [], [], []
		for item in part.split("|"):
			item = item.strip()
			if not item:
				continue
			negated = item[0] == "!"
			if negated:
				item = item[1:].strip()
				if not item:
					continue
			hasStar = "*" in (item[0], item[-1])
			stripped = item.strip("*").strip() if hasStar else item
			if not stripped:
				continue
			isPartial = partial and hasStar
			raw = escapeValue(item) if (partial or not hasStar) else None
			value = Value(stripped, isPartial, raw)
			(notIn if negated and isPartial else notEq if negated else in_ if isPartial else eq).append(value)
		group = []
		if eq:
			group.append(makeOr(eq))
		if in_:
			group.append(makeOr(in_))
		group.extend(Not(value) for value in notEq + notIn)
		if group:
			ands.append(makeAnd(group))
	if not ands:
		return None
	# Flatten nested ANDs
	flat = []
	for node in ands:
		flat.extend(node.operands if isinstance(node, And) else (node,))
	return makeAnd(flat)


def parseLegacyContextExpression(text: str | None) -> Node | None:
	"""Parse a context expression (page type, parent element) as interpreted before 0.18.

	`term ('&' term)*`, `term` being `'!'? name ('|' name)*`, the `!` negating the whole
	term: `!A | B` meant "neither A nor B".
	"""
	terms = []
	for part in (text or "").split("&"):
		part = part.strip()
		negated = part.startswith("!")
		if negated:
			part = part[1:]
		names = [
			Value(name.strip(), False, escapeValue(name.strip())) for name in part.split("|") if name.strip()
		]
		if not names:
			continue
		term = makeOr(names)
		terms.append(Not(term) if negated else term)
	return makeAnd(terms) if terms else None


def _migrate(text: str | None, legacy: Node | None, **parseKwargs) -> str | None:
	if legacy is None:
		# Ignored by the legacy interpretation (operators or wildcards only): Clear it rather
		# than let it become a constraint, or be rejected.
		return "" if text and text.strip() else None
	try:
		current = parseExpression(text, **parseKwargs)
	except ExpressionSyntaxError:
		current = None
	formatted = formatExpression(legacy)
	if current is not None and formatExpression(current) == formatted:
		return None
	return formatted


def migrateLegacyExpression(
	text: str | None,
	spaceIsAnd: bool = False,
	partial: bool = True,
) -> str | None:
	"""Rewrite an expression of a criteria field saved before format 0.18.

	Returns the expression in the current syntax, selecting exactly the same elements as
	before, or `None` if the expression has the same meaning in both syntaxes.
	"""
	return _migrate(
		text,
		parseLegacyExpression(text, spaceIsAnd=spaceIsAnd, partial=partial),
		spaceIsAnd=spaceIsAnd,
		partial=partial,
	)


def migrateLegacyContextExpression(text: str | None) -> str | None:
	"""Like `migrateLegacyExpression`, for the context criteria (rule names)."""
	return _migrate(text, parseLegacyContextExpression(text), partial=False)


# Migration of rules data ##################################################################


LEGACY_FIELDS = {"tag": False, "id": False, "className": True, "src": False, "role": False, "states": False}
"""The selector fields holding expressions, with whether spaces mean AND (class field).

The "Document URL" field keeps its own syntax, URLs containing "&" or parentheses.
"""


def _migrateCriteria(criteria: dict) -> list[tuple[str, str, str]]:
	"""Migrate, in place, the expressions of a mapping of criteria. Returns `(field, old, new)`."""
	changes = []
	for field, spaceIsAnd in LEGACY_FIELDS.items():
		value = criteria.get(field)
		if not isinstance(value, str):
			continue
		newValue = migrateLegacyExpression(
			value,
			spaceIsAnd=spaceIsAnd,
			partial=(field not in ("role", "states")),
		)
		if newValue is not None:
			if newValue:
				criteria[field] = newValue
			else:
				criteria.pop(field, None)
			changes.append((field, value, newValue))
	return changes


def migrateLegacyRelativePath(path: str) -> str:
	"""Migrate the criteria embedded in a relative path, eg. `u{'className': 'a|!b'}`."""
	import re
	from ast import literal_eval

	def replace(match):
		try:
			criteria = literal_eval(match.group())
		except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
			return match.group()
		if not isinstance(criteria, dict) or not _migrateCriteria(criteria):
			return match.group()
		return repr(criteria)

	return re.sub(r"{[^}]*}", replace, path)


def migrateLegacyRules(rules: dict) -> list[str]:
	"""Migrate, in place, the expressions of serialized rules saved before format 0.18.

	Concerns the criteria fields (see `LEGACY_FIELDS`), the criteria embedded in relative
	paths, and the context criteria (page type, parent element) of all the selectors of
	all the alternatives. Returns a message describing each rewrite.
	"""
	from .ruleHandler.references import CONTEXT_REFERENCE_FIELDS, iterSelectorsData

	messages = []
	for ruleName, rule in rules.items():
		for index, crit in enumerate(rule.get("criteria") or ()):
			for selectorKey, selectorData in iterSelectorsData(crit):
				location = f"rule {ruleName!r}, alternative #{index + 1}" + (
					f" ({selectorKey})" if selectorKey else ""
				)
				changes = _migrateCriteria(selectorData)
				path = selectorData.get("relativePath")
				if isinstance(path, str) and "{" in path:
					newPath = migrateLegacyRelativePath(path)
					if newPath != path:
						selectorData["relativePath"] = newPath
						changes.append(("relativePath", path, newPath))
				for field in CONTEXT_REFERENCE_FIELDS:
					value = selectorData.get(field)
					if isinstance(value, str):
						newValue = migrateLegacyContextExpression(value)
						if newValue is not None:
							if newValue:
								selectorData[field] = newValue
							else:
								selectorData.pop(field, None)
							changes.append((field, value, newValue))
				for field, old, new in changes:
					messages.append(
						f"{location}, {field}: {old!r} rewritten as {new!r}, "
						"with the same meaning, in standard boolean logic (format 0.18)",
					)
	return messages
