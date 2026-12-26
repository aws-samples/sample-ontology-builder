"""The definitions that say what a calculation's codes are, found by the codes it reads.

A figure names the rows it counts by a word of its own ("the refunds of a month"), and the
catalog says which code those are. What is ruled of every row of the kind ("a line struck out
counts in no figure") hangs on what the document calls such a row and lists its codes under,
pages away or in another document, and no word of the figure's says that name: read without
the rule, the figure counted what was struck out, and nothing told that a rule was left
(2026-12-26: six of the ten wrong of fifty-three held in eight businesses' documents). So it
is looked for by the codes themselves, table, column and value, never by a word: in what the
definition was read to before its calculation is, and again in what the calculation reads
(application/documents/calculation_readings).
"""

from collections.abc import Iterator
from typing import Any

from core.knowledge.document_definitions import DocumentDefinition

# A code of a column (its table, the column, the value), or a table alone: every row of it.
type Place = tuple[str, ...]


def places_read(part: Any, table: str = "") -> Iterator[Place]:
    """The codes a structure or a held calculation, as stored, tells rows apart by, and the
    tables it reads."""
    if isinstance(part, list):
        for each in part:
            yield from places_read(each, table)
    if not isinstance(part, dict):
        return
    table = part.get("table") or table
    if table:
        yield (table,)
    if table and part.get("column"):
        value = part.get("value")
        for each in value if isinstance(value, list) else [value]:
            if each not in (None, ""):
                yield table, part["column"], str(each)
    for each in part.values():
        yield from places_read(each, table)


def places_told(d: DocumentDefinition) -> set[Place]:
    """The codes a definition says the meaning of, whole or in part, and the table each row of
    which is what it is of."""
    read = d.said_whole or d.partial or {}
    told: set[Place] = {
        (c["table"], c["column"], str(c["value"])) for c in read.get("code_labels") or []
    }
    if read.get("mapped") and read.get("table") and not any(read.get(k) for k in _SOME):
        told.add((read["table"],))
    return told


# What of a structure is of some of its table's rows, or of one column of them.
_SOME = ("column", "conditions", "comparisons", "related_rows", "code_labels", "reads")
