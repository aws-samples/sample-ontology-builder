"""A value an exact comparison writes, read as the column stores it (definition table
cond.stored_value).

A text column of fixed width (CHAR(n), or a file written from one) stores its values
padded with spaces: 'Overdue                  '. A question, a person's answer and the spec
written from them say the value as it reads, 'Overdue', and compared as written it meets
no row: the answer's nothing (or, by `!=`, its everything) is the padding's, not the
data's (BIRD-Interact s2u: an at-risk list of 0 for 98, its three-of-four conditions each
needing an 'Overdue' or a 'Replace Now' none of the rows held as written).

Where the knowledge lists the values a text column holds (ColumnKnowledge.values: every
value its profile knew, listed only when it knew every one), a value an exact comparison
writes (=, !=, in, not in, a mapped value) names the listed values equal to it but for
their trailing spaces, the pad of fixed-length text, which SQL itself sets aside when it
compares CHAR values. Each is compared exactly as stored: no SQL trims a column, and a
column whose values are not listed, a time column or a pattern (like) is read as written.
The binding is to the values measured, never a normalization of the data.

A value equal to none of them is as written: the listing is the profile's, and an empty
answer of a value it does not hold is said by the checks of an empty answer (query/
literal_shapes.py, the empty retry). A value equal to several (one value stored with
different padding: 'Good' and 'Good   ') names each of them, and the answer says which
(filter.stored_values): the person said one value, and counting one of its paddings would
silently leave the rows of the others out.
"""

from collections.abc import Iterator, Sequence

from pydantic import BaseModel

from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot
from core.knowledge.sql import is_time
from core.query.notes import Note, note
from core.query.spec import Condition, Mapped, QuerySpec

# The comparisons that name values exactly: a pattern or an order compares letters.
EXACT = frozenset({"=", "!=", "in", "not in"})
# The pad of fixed-length text: SQL compares CHAR values as if padded with it.
PAD = " "


def _text(column: ColumnKnowledge) -> bool:
    """A column of text not read as days."""
    return column.type.lower().startswith(("string", "varchar", "char")) and not is_time(column)


def stored_forms(column: ColumnKnowledge | None, value: str) -> tuple[str, ...]:
    """The values `column` stores that `value` names (the module's rule), in the listing's
    order; the value as written where the column lists none of them, lists no values, is
    no text or is read as days."""
    if column is None or not column.values or not _text(column):
        return (value,)
    letters = value.rstrip(PAD)
    return tuple(v for v in column.values if v.rstrip(PAD) == letters) or (value,)


def stored(column: ColumnKnowledge | None, values: Sequence[str]) -> tuple[str, ...]:
    """Each of `values` as the column stores it (stored_forms), each once, in order."""
    return tuple(dict.fromkeys(v for value in values for v in stored_forms(column, value)))


def _written(value: object) -> Iterator[Condition | Mapped]:
    """Every condition and mapped expression a spec writes, wherever it is."""
    if isinstance(value, Condition | Mapped):
        yield value
    elif isinstance(value, BaseModel):
        for name in type(value).model_fields:
            yield from _written(getattr(value, name))
    elif isinstance(value, list):
        for inner in value:
            yield from _written(inner)


def _values(written: Condition | Mapped) -> list[str]:
    """The values `written` compares its column with exactly (none of a pattern, an order,
    a code set or no value)."""
    if isinstance(written, Mapped):
        return [n.value for n in written.numbers]
    if written.op not in EXACT or written.code_set is not None:
        return []
    return written.value if isinstance(written.value, list) else [written.value]


def stored_said(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[Note]:
    """filter.stored_values for each value the spec writes that names several stored
    values (one value stored with different padding): the values counted as it. What the
    spec says about its words names no value it compares."""
    tables = {t.id: t for t in snapshot.tables}
    read = spec.model_copy(update={"used_terms": [], "assumed_terms": [], "clarify": None})
    said: list[Note] = []
    for written in _written(read):
        table = tables.get(written.table)
        column = (
            next((c for c in table.columns if c.name == written.column), None) if table else None
        )
        if table is None or column is None:
            continue  # an unknown column: the compiler says so
        for value in _values(written):
            forms = stored_forms(column, value)
            if len(forms) < 2:
                continue
            told = note(
                "filter.stored_values",
                column=f"{table.label or table.name}.{column.label or column.name}",
                value=value,
                n=len(forms),
                values=", ".join(repr(f) for f in forms),
            )
            if told not in said:
                said.append(told)
    return said
