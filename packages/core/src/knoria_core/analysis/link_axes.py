"""Shared axes (part of link): columns of two tables holding the same small set of values,
with no key between them, where a breakdown by one reads as the other.
"""

from pydantic import BaseModel

from knoria_core.analysis.link_columns import Column
from knoria_core.analysis.link_keys import _integer
from knoria_core.analysis.link_relationships import Relationship

# Words that say what kind of column it is, not what it holds: sharing one names nothing.
_KIND_WORDS = frozenset(
    {"id", "cd", "code", "type", "yn", "nm", "name", "dt", "date", "no", "key", "flag", "div"}
)
AXIS_MAX_VALUES = 200
AXIS_OVERLAP = 0.6


class Axis(BaseModel):
    """Two columns of different tables holding the same values with no key between them."""

    table: str
    column: str
    other_table: str
    other_column: str
    shared: int
    overlap: float


def _words(name: str) -> set[str]:
    return {w for w in name.lower().split("_") if w and w not in _KIND_WORDS}


def shared_axes(columns: list[Column], relationships: list[Relationship]) -> list[Axis]:
    """Columns of two tables that hold the same small set of values and whose names
    share a word (channel, acquisition_channel): where figures of the two tables meet, a
    breakdown by one reads as the other. Keys and joined columns are not axes; the
    values are the profile's, so nothing is queried."""
    joined = {
        frozenset({(r.child_table, p.child), (r.parent_table, p.parent)})
        for r in relationships
        for p in r.pairs
    }
    eligible = [
        c
        for c in columns
        if c.complete and 2 <= len(c.values) <= AXIS_MAX_VALUES and not c.unique and _words(c.name)
    ]
    axes = []
    for i, a in enumerate(eligible):
        for b in eligible[i + 1 :]:
            if a.table_id == b.table_id or (_integer(a) and _integer(b)):
                continue
            if not _words(a.name) & _words(b.name):
                continue
            if frozenset({(a.table_id, a.name), (b.table_id, b.name)}) in joined:
                continue
            shared = len(a.values & b.values)
            overlap = shared / min(len(a.values), len(b.values))
            if shared >= 2 and overlap >= AXIS_OVERLAP:
                axes.append(
                    Axis(
                        table=a.table_id,
                        column=a.name,
                        other_table=b.table_id,
                        other_column=b.name,
                        shared=shared,
                        overlap=round(overlap, 4),
                    )
                )
    return axes
