"""What a text's containment read: the distinct values a `like` condition matched, said
in a note (filter.matched_values), and the values where its word is only part of a longer
word said apart (filter.matched_within_word). "당뇨병" read as '%diabetes%' over
free-text descriptions counted "Prediabetes" too (2026-10-22, Synthea: 8 patients with
diabetes, 35 with prediabetes among them): the answer says which values it included.
One small read of the distinct values (MATCHED_SHOWN + 1 at most) per condition, within
the person's rules (protect_row_policies) and the question's scan cap."""

import logging
import re
from collections.abc import Callable
from typing import Any

from sqlglot import exp

from core.knowledge.model import KnowledgeSnapshot
from core.query.notes import Note, note
from core.query.spec import Condition, QuerySpec
from core.sqltree import column as col
from core.sqltree import table as table_ref

log = logging.getLogger(__name__)

# The distinct values a note lists; past it, how many more.
MATCHED_SHOWN = 20


def _conditions(spec: QuerySpec) -> list[Condition]:
    found = [c for c in spec.filters if c.op == "like" and isinstance(c.value, str)]
    for m in spec.measures:
        found += [c for c in m.filters if c.op == "like" and isinstance(c.value, str)]
    return found


def _word(pattern: str) -> str:
    """The pattern's text without its wildcards: what it looks for."""
    return re.sub(r"[%_]+", " ", pattern).strip().lower()


def within_word(value: str, word: str) -> bool:
    """Whether `word` is in `value` only inside a longer word ("prediabetes" for
    "diabetes"), never as a word of its own."""
    text = value.lower()
    if not word or word not in text:
        return False
    for found in re.finditer(re.escape(word), text):
        before = text[found.start() - 1] if found.start() else " "
        after = text[found.end()] if found.end() < len(text) else " "
        if not before.isalnum() and not after.isalnum():
            return False
    return True


def matched_notes(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, run_sql: Callable[..., Any]
) -> list[Note]:
    """The notes saying what each `like` condition of `spec` matched; none where its
    values are not read (a failure is no answer's)."""
    from core.query.row_policy import protect_row_policies

    notes: list[Note] = []
    tables = {t.id: t for t in snapshot.tables}
    for c in _conditions(spec):
        table = tables.get(c.table or "")
        column = next((x for x in table.columns if x.name == c.column), None) if table else None
        if table is None or column is None:
            continue
        text = exp.cast(col(None, column.name), "VARCHAR")
        probe = (
            exp.select(exp.alias_(text.copy(), "v"))
            .distinct()
            .from_(table_ref(table.database, table.name))
            .where(
                exp.Like(
                    this=exp.Lower(this=text.copy()),
                    expression=exp.Lower(this=exp.Literal.string(str(c.value))),
                )
            )
            .order_by("1")
            .limit(MATCHED_SHOWN + 1)
        )
        try:
            sql = protect_row_policies(snapshot, probe.sql("trino"))
            found = run_sql(table.id, sql)
        except Exception as error:  # what was matched is said when read, never required
            log.warning("filter.matched_unread error=%s", type(error).__name__)
            continue
        values = [str(r[0]) for r in found.rows if r and r[0] is not None]
        if not values:
            continue
        shown = values[:MATCHED_SHOWN]
        more = " 외 더 있음" if len(values) > MATCHED_SHOWN else ""
        label = column.label or column.name
        notes.append(
            note(
                "filter.matched_values",
                column=label,
                pattern=str(c.value),
                n=str(len(shown)) + ("+" if more else ""),
                values=", ".join(shown) + more,
            )
        )
        word = _word(str(c.value))
        inside = [v for v in shown if within_word(v, word)]
        if inside and len(inside) < len(shown):
            notes.append(
                note(
                    "filter.matched_within_word",
                    word=word,
                    values=", ".join(inside),
                )
            )
    return notes
