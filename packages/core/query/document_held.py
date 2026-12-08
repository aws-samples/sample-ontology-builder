"""A document's formula held as an executable definition for a question saying its word:
the formula as its segment writes it (DocumentDefinition.formula), read by code with its
grouping kept (core.knowledge.written_formula), each name bound to a column of numbers of
one table, checked on small values against the formula as written, and minted into the
structure a conversation's definition is (core.query.held.HeldDefinition): a figure on each
row of that table, referenced by its id from the spec and expanded by the code (plan/
held.placed). Told "Volatility-Adjusted Spread = \\frac{Spread Percentage}{volmeter \\times
0.1}", the writer refers to it; the formula, its denominator's group among it, is the code's.

The document's, not the conversation's: its id is of the document and the word ("doc:"
and a hash, the prefix reserved for it), it is source-based and not approved (자료 기준,
미승인) as every document definition is until someone adopts it, and it is held only for
the question saying its word, never stored with the knowledge. A conversation's own
definition of the same word is the person's: theirs is held, this one not.

What is not minted, and why (Minted.why): no formula written; a formula the reader does
not read, or whose value differs from the formula as written; words after it saying a
number it does not (a rule it does not read: "each component is capped at 1.0"); a name
no column of the catalog is, or that two tables' columns are (which, nobody can tell); a
column not of numbers; names in more than one table (a figure of one row is of one
table). Each said with its reason, for the measurement of the definitions (2026-12-08
audit §12).
"""

import hashlib
import re
from dataclasses import dataclass

from core.knowledge.concept_inference import numeric_columns
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.written_formula import Node, agrees, arithmetic_of, evaluate, parse
from core.query.held import DOCUMENT_PREFIX, HeldDefinition
from core.query.spec import ColumnRef, Expression

Reason = str


@dataclass(frozen=True)
class Minted:
    """A document definition read for execution: the definition minted, or why not."""

    held: HeldDefinition | None
    why: Reason = ""


def document_id(document: str, word: str) -> str:
    """The id of a document's definition of `word`: the same for every question saying it,
    while the document defines it."""
    key = f"{document}|{word.strip().casefold()}"
    return DOCUMENT_PREFIX + hashlib.sha256(key.encode()).hexdigest()[:8]


def minted(snapshot: KnowledgeSnapshot, d: DocumentDefinition) -> Minted:
    """`d`'s formula as an executable definition on `snapshot` (module doc), or the reason
    it is none."""
    if not d.formula:
        return Minted(None, "no_formula")
    sides = arithmetic_of(d.formula)
    node = parse(sides[0]) if sides else None
    if node is None:
        return Minted(None, "unread")
    if not agrees(sides[0], node):
        return Minted(None, "value_differs")
    if _numbers(d.formula) - _numbers(" ".join(sides)):
        # The words after the arithmetic say a number it does not ("each component is
        # capped at 1.0"): a rule of the computation the reader does not read.
        return Minted(None, "clause_number")
    by_name: dict[str, list[tuple[str, str]]] = {}
    for t in snapshot.tables:
        for c in t.columns:
            by_name.setdefault(c.name.casefold(), []).append((t.id, c.name))
    numbers = numeric_columns(snapshot)
    bound: dict[str, tuple[str, str]] = {}
    for name in node.names():
        places = by_name.get(name.casefold(), [])
        if not places:
            return Minted(None, "name_unbound")
        if len(places) > 1:
            return Minted(None, "name_ambiguous")
        if places[0] not in numbers:
            return Minted(None, "not_number")
        bound[name] = places[0]
    tables = {table for table, _ in bound.values()}
    if len(tables) != 1:
        return Minted(None, "tables_apart" if tables else "no_column")
    figure = _expression(node, bound)
    if not _same_values(node, figure, bound):
        return Minted(None, "value_differs")
    return Minted(
        HeldDefinition(
            id=document_id(d.document_id, d.word),
            term=d.word,
            kind="figure",
            table=next(iter(tables)),
            figure=figure,
            words=d.formula,
            whole=True,
        )
    )


# A number written on its own (not of a name: rsi14spot, ipcountrynum).
_NUMBER = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?![\w])")


def _numbers(text: str) -> set[float]:
    return {float(n) for n in _NUMBER.findall(text)}


def _expression(node: Node, bound: dict[str, tuple[str, str]]) -> Expression:
    if node.number is not None:
        return Expression(number=node.number)
    if node.name is not None:
        table, column = bound[node.name]
        return Expression(column=ColumnRef(table=table, column=column))
    assert node.left is not None and node.right is not None and node.op is not None
    return Expression(
        op=node.op, left=_expression(node.left, bound), right=_expression(node.right, bound)
    )


def _value(e: Expression, values: dict[tuple[str, str], float]) -> float | None:
    if e.number is not None:
        return e.number
    if e.column is not None:
        return values[(e.column.table, e.column.column)]
    assert e.left is not None and e.right is not None
    a, b = _value(e.left, values), _value(e.right, values)
    if a is None or b is None:
        return None
    if e.op == "+":
        return a + b
    if e.op == "-":
        return a - b
    if e.op == "*":
        return a * b
    return None if b == 0 else a / b


def _same_values(node: Node, figure: Expression, bound: dict[str, tuple[str, str]]) -> bool:
    """The figure minted computes the tree's value for each of a few sets of values."""
    names = node.names()
    for k in range(5):
        values = {n: 1.5 + ((i * 5 + k * 7) % 13) * 0.5 for i, n in enumerate(names)}
        by_column = {bound[n]: v for n, v in values.items()}
        if evaluate(node, values) != _value(figure, by_column):
            return False
    return True
