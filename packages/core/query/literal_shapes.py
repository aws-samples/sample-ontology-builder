"""A condition's literal written unlike every value its column holds: compared as it is, it meets no
row, and the answer's nothing is the literal's, not the data's ('2026-07-31 00:00:00' against values
written 2026-07-31T04:58:44.921Z).

A value's shape is its characters' kinds in order (a digit 9, a letter a, every other
character itself): "2026-07-31T04:58:44.921Z" is "9999-99-99a99:99:99.999a". A literal of
a text column whose shape none of the column's sampled values has, where they agree on a
few shapes, is unlike them; an equality or a list only (a range compares by order, a
pattern by its own marks).
"""

import re

from core.knowledge.model import KnowledgeSnapshot
from core.query.spec import QuerySpec, column_leaves

# The sampled values must be this many at least, of at most this many shapes, for a
# literal of another shape to be said unlike them.
SAMPLES = 3
SHAPES = 2


def shape(value: str) -> str:
    return re.sub(r"[A-Za-z]", "a", re.sub(r"\d", "9", value))


def unlike_stored(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[str]:
    """The table.column of each condition of `spec` (its own, a measure's) on a text
    column whose literal's shape none of its sampled values has (module docstring), one
    inside a tree (cond.tree) too: meeting no row, it is its branch's nothing."""
    tables = {t.id: t for t in snapshot.tables}
    found: list[str] = []
    for c in column_leaves([*spec.filters, *(f for m in spec.measures for f in m.filters)]):
        if c.op not in ("=", "in", "between"):
            continue
        table = tables.get(c.table)
        column = next((x for x in table.columns if x.name == c.column), None) if table else None
        if column is None or not column.type.lower().startswith(("string", "varchar", "char")):
            continue
        stored = {shape(str(v)) for v in column.values if str(v)}
        if len(column.values) < SAMPLES or len(stored) > SHAPES:
            continue
        if not all("9" in s for s in stored):
            continue  # words (codes, names): another of them is another value, not a form
        values = c.value if isinstance(c.value, list) else [c.value]
        if any(shape(str(v)) not in stored for v in values if str(v)):
            found.append(f"{c.table}.{c.column}")
    return list(dict.fromkeys(found))
