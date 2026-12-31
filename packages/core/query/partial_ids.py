"""An identifier the person wrote cut short ("Qx7pLm…"), read as the values it begins.

A person pasting a long identifier often cuts it with an ellipsis. A path reading it as the values
starting with what was written (`LIKE 'Qx7pLm%'`, `SUBSTR(c, 1, n) = '…'`, `starts_with`) answers
another question than one of an exact value: the reading is an assumption, said
(answer.prefix_read). Where the answer's own rows show the values it matched (bounded: the rows
read, at most the rows shown), one value is named in the note; several are asked back, one option
each, never answered as if they were one device (a serial hash cut with "…" read as a prefix,
nothing said).
"""

import re

import sqlglot
from sqlglot import exp

from core.query.asked_words import asked
from core.query.notes import Note, note
from core.query.spec import Clarification, Option
from core.sqltree import UNREAD

# A word of an identifier's characters, four or more, the person cut with an ellipsis.
_CUT = re.compile(r"(?<![\w+/=-])([A-Za-z0-9+/=_-]{4,})(?:…|\.{3})")
# The values an ask back offers (more are left for the person to say).
OPTIONS = 8


def cut_ids(question: str) -> list[str]:
    """The identifiers the question writes cut short (what was written, the ellipsis
    left out), in order."""
    return list(dict.fromkeys(m.group(1) for m in _CUT.finditer(question)))


def _literal(node: exp.Expression | None) -> str | None:
    while isinstance(node, exp.Lower | exp.Upper | exp.Paren):
        node = node.this
    return node.name if isinstance(node, exp.Literal) and node.is_string else None


def prefixes_read(sql: str, cut: list[str]) -> list[str]:
    """The cut identifiers the SQL reads as the values they begin."""
    if not cut or not sql:
        return []
    try:
        tree = sqlglot.parse_one(sql, read="trino")
    except UNREAD:
        return []
    wanted = {c.lower(): c for c in cut}
    found: list[str] = []
    for node in tree.find_all(exp.Like, exp.ILike, exp.EQ, exp.Anonymous, exp.StartsWith):
        written: str | None = None
        if isinstance(node, exp.Like | exp.ILike):
            pattern = _literal(node.expression)
            if pattern and pattern.endswith("%") and "%" not in pattern[:-1]:
                written = pattern[:-1]
        elif isinstance(node, exp.EQ):
            left, right = node.this, node.expression
            if isinstance(right, exp.Substring | exp.Left) or (
                isinstance(right, exp.Anonymous) and right.name.lower() == "substr"
            ):
                left, right = right, left
            if isinstance(left, exp.Substring | exp.Left) or (
                isinstance(left, exp.Anonymous) and left.name.lower() == "substr"
            ):
                written = _literal(right)
        elif isinstance(node, exp.StartsWith):
            written = _literal(node.expression)
        elif node.name.lower() == "starts_with" and len(node.expressions) == 2:
            written = _literal(node.expressions[1])
        if written is not None and written.lower() in wanted:
            found.append(wanted[written.lower()])
    return list(dict.fromkeys(found))


def _matched(prefix: str, rows: list[list[str | None]]) -> list[str]:
    """The values of the rows that begin with `prefix` and are longer: the values read."""
    lowered = prefix.lower()
    return sorted(
        {
            str(v)
            for row in rows
            for v in row
            if isinstance(v, str) and len(v) > len(prefix) and v.lower().startswith(lowered)
        }
    )


def prefix_reading(
    question: str, sql: str, rows: list[list[str | None]], picked: frozenset[str] = frozenset()
) -> tuple[list[Note], Clarification | None]:
    """The notes saying each cut identifier the SQL read as a prefix (with the value it
    matched, when the rows show one), and the question back when the rows show it
    matched several values, unless the conversation picked one for it before (`picked`:
    the words its terms are of); ([], None): no cut identifier read so."""
    notes: list[Note] = []
    for prefix in prefixes_read(sql, cut_ids(question)):
        values = _matched(prefix, rows)
        word = f"{prefix}…"
        if len(values) > 1 and word not in picked:
            options = [
                Option(label=v, meaning=f"'{word}'은(는) 값 '{v}'") for v in values[:OPTIONS]
            ]
            return [], Clarification(
                kind="choice",
                term=word,
                question=asked("prefix", word=word, options=", ".join(o.label for o in options)),
                options=options,
            )
        if len(values) == 1:
            notes.append(note("answer.prefix_read_one", prefix=prefix, value=values[0]))
        else:
            notes.append(note("answer.prefix_read", prefix=prefix))
    return notes, None
