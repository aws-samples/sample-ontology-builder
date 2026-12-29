"""Recover a deeply nested native query only by removing repeated NULL guards.

Ontop sometimes expands a calculation as CASE WHEN p THEN CASE WHEN q THEN
CASE WHEN p THEN x ELSE NULL END ELSE NULL END ELSE NULL END. In that last
branch p is already true, even under SQL's three-valued logic. Keep the first
test, all other tests and the value expression in their original order. No
change to the recursion limit shared by other requests.
"""

from typing import NamedTuple

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.tokenizer_core import Token, TokenType


class TooDeep(ValueError):
    """The native query could not be read, even after checking for repeated guards."""


class _Guard(NamedTuple):
    then: int
    otherwise: int
    end: int


def _guards(tokens: list[Token]) -> dict[int, _Guard]:
    """Only searched CASE with one branch and an explicit ELSE NULL."""
    stack: list[list[int]] = []
    guards: dict[int, _Guard] = {}
    for i, token in enumerate(tokens):
        kind = token.token_type
        if token.comments or kind == TokenType.SEMICOLON:
            return {}
        if kind == TokenType.CASE:
            stack.append([i])
        elif stack and kind in (TokenType.WHEN, TokenType.THEN, TokenType.ELSE):
            stack[-1].append(i)
        elif kind == TokenType.END and stack:
            clause = stack.pop()
            if len(clause) != 4:
                continue
            start, when, then, otherwise = clause
            if (
                when == start + 1
                and when + 1 < then
                and then + 1 < otherwise
                and tokens[when].token_type == TokenType.WHEN
                and tokens[then].token_type == TokenType.THEN
                and tokens[otherwise].token_type == TokenType.ELSE
                and otherwise == i - 2
                and tokens[i - 1].token_type == TokenType.NULL
            ):
                guards[start] = _Guard(then, otherwise, i)
    return {} if stack else guards


def _fixed(condition: str) -> bool:
    """Only NULL/zero checks on sums of qualified columns, not row predicates.
    Reject unknown functions, subqueries, windows, parameters and text.
    """
    predicate = sqlglot.parse_one(condition, read="trino")
    allowed = {
        exp.And,
        exp.Not,
        exp.Is,
        exp.EQ,
        exp.Paren,
        exp.Null,
        exp.Literal,
        exp.Cast,
        exp.DataType,
        exp.DataTypeParam,
        exp.Sum,
        exp.Column,
        exp.Identifier,
    }
    found = False
    for node in predicate.walk():
        if type(node) not in allowed:
            return False
        if isinstance(node, exp.Column):
            if not node.table or not node.find_ancestor(exp.Sum):
                return False
            found = True
        if isinstance(node, exp.Cast) and node.to.this != exp.DataType.Type.DECIMAL:
            return False
        if isinstance(node, exp.Literal) and (
            node.is_string
            or (not isinstance(node.parent, exp.DataTypeParam) and node.name.strip("0."))
        ):
            return False
        if isinstance(node, exp.Sum):
            operand = node.this.this if isinstance(node.this, exp.Cast) else node.this
            if not isinstance(operand, exp.Column):
                return False
        if isinstance(node, exp.Is) and not isinstance(node.expression, exp.Null):
            return False
        if isinstance(node, exp.EQ):
            value = node.expression.unnest()
            if isinstance(value, exp.Cast):
                value = value.this
            if not isinstance(value, exp.Literal) or not isinstance(node.this.unnest(), exp.Sum):
                return False
    return found


def _retained(sql: str, tokens: list[Token], omit: list[tuple[int, int]]) -> str | None:
    """Slice only proven duplicates. No token may disappear entirely, and every
    token outside those slices must survive in order with its original meaning.
    """
    original = [(t.token_type, t.text) for t in tokens]
    parts, kept = [], []
    start = at = 0
    for first, stop in sorted(omit):
        if first < start:
            return None
        parts.append(sql[at : tokens[first].start])
        kept.extend(original[start:first])
        at = tokens[stop - 1].end + 1
        start = stop
    kept.extend(original[start:])
    reduced = " ".join([*parts, sql[at:]])
    actual = [(t.token_type, t.text) for t in sqlglot.tokenize(reduced, read="trino")]
    return reduced if kept == actual and set(kept) == set(original) else None


def _shorter(sql: str) -> str | None:
    tokens = sqlglot.tokenize(sql, read="trino")
    guards = _guards(tokens)
    inherited: dict[int, set[str]] = {}
    fixed: dict[str, bool] = {}
    omit: list[tuple[int, int]] = []
    for start, guard in sorted(guards.items()):
        known = inherited.pop(start, set())
        child = guards.get(guard.then + 1)
        direct = child is not None and child.end + 1 == guard.otherwise
        if not known and not direct:
            continue
        condition = sql[tokens[start + 1].end + 1 : tokens[guard.then].start].strip()
        if condition in known:
            if condition not in fixed:
                fixed[condition] = _fixed(condition)
            if fixed[condition]:
                omit.append((start, guard.then + 1))
                omit.append((guard.otherwise, guard.end + 1))
        # Pass knowledge only through a direct THEN arm. In particular it
        # must never cross into a subquery, a second expression or an ELSE.
        if direct:
            known.add(condition)
            inherited[guard.then + 1] = known
    return _retained(sql, tokens, omit) if omit else None


def shallower(sql: str) -> tuple[str, exp.Expr]:
    """One recovery attempt after parser stack exhaustion. Never return unchecked SQL."""
    try:
        if shorter := _shorter(sql):
            tree = sqlglot.parse_one(shorter, read="trino")
            if isinstance(tree, exp.Query):
                return shorter, tree
    except RecursionError, SqlglotError:
        pass
    raise TooDeep from None
