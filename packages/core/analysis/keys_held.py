"""The columns of a table that hold another table's keys under a name that does not say so, as
its interpreter is told of them (interpret.evidence).

The link stage finds such a pair and keeps it for a person to confirm (link_relationships.UNSAID:
lists are lettered and numbered alike, so the values cannot tell). What the column is said to be
decides then (knowledge.described_joins, knowledge.reference_readings), and that is written by
who interprets its table: one table at a time, the other never named to it. A short name that
could stand for the other table's thing was therefore read as another word, or as a code whose
meaning no one gives, and nothing after it could say otherwise (2026-12-29: of 83 relations the
questions of sixteen businesses need, 11 were not in the knowledge, and 9 of them were kept so).

So the table those keys are of is shown beside the column: its name, its columns, a few of its
rows' values, how many of the column's rows find one and how many of the keys the column holds.
First to who reads what the column is named for (held_names), for that the values are alike
settles nothing here either; and, where it is that table's things, to the interpreter.
"""

from collections.abc import Iterable, Mapping, Sequence

from pydantic import BaseModel, Field

from core.analysis.link_relationships import UNSAID, Relationship
from core.analysis.profile import ColumnProfile, TableProfile

# How much of the other table is shown: its columns, and of each a few values, the short ones.
COLUMNS_SHOWN = 12
VALUES_SHOWN = 4
VALUE_LENGTH = 40
# The tables one column is told of, at most, and the columns of one table.
TABLES_A_COLUMN = 3
COLUMNS_A_TABLE = 8


class HeldKeys(BaseModel):
    """A column whose values are keys of another table, that nothing in the names says; or of
    other rows of its own (`alike`: analysis/own_rows.py)."""

    column: str
    # The table those are the keys of, its key, and what of its rows is shown.
    table: str
    key: str
    # The share of the column's rows with a value that find a row there.
    found: float
    # How many of the table's keys there are, and how many different values the column has.
    keys: int
    values: int
    shown: dict[str, list[str]] = {}
    # Of a column measured to name other rows of its own table alone (analysis/own_rows.py): how
    # many of its rows name one, and the columns the two hold the same in.
    rows: int = Field(default=0, exclude_if=lambda v: not v)
    alike: list[str] = Field(default=[], exclude_if=lambda v: not v)


def held_keys(
    relationships: Iterable[Relationship], profiles: Mapping[str, TableProfile]
) -> dict[str, list[HeldKeys]]:
    """Of each table (by its full name) the columns that hold another's keys, those found in more
    of their rows first."""
    found: dict[str, list[HeldKeys]] = {}
    for rel in relationships:
        m, child, parent = rel.measurement, profiles.get(rel.child_table), None
        if rel.why in UNSAID and m is not None and len(rel.pairs) == 1:
            parent = profiles.get(rel.parent_table)
        if child is None or parent is None or m is None or rel.parent_conditions:
            continue
        column = _column(child, rel.pairs[0].child)
        # One row a key: what several rows are of is no thing a value names.
        if column is None or (m.max_rows_per_parent_key or 0) > 1:
            continue
        found.setdefault(rel.child_table, []).append(
            HeldKeys(
                column=column.name,
                table=rel.parent_table,
                key=rel.pairs[0].parent,
                found=round(m.named_containment, 4),
                keys=m.parent_rows,
                values=column.distinct,
                shown=_shown(parent, rel.pairs[0].parent),
            )
        )
    return {table: _most(held) for table, held in found.items()}


def _most(held: Sequence[HeldKeys]) -> list[HeldKeys]:
    kept: dict[str, list[HeldKeys]] = {}
    for one in sorted(held, key=lambda h: (-h.found, h.column, h.table)):
        if one.column in kept or len(kept) < COLUMNS_A_TABLE:
            kept.setdefault(one.column, []).append(one)
    return [one for of in kept.values() for one in of[:TABLES_A_COLUMN]]


def _column(profile: TableProfile, name: str) -> ColumnProfile | None:
    return next((c for c in profile.columns if c.name == name), None)


def _shown(profile: TableProfile, key: str) -> dict[str, list[str]]:
    """A few values of each column of the table, its key first."""
    columns = sorted(profile.columns, key=lambda c: c.name != key)[:COLUMNS_SHOWN]
    return {
        c.name: [v.value for v in c.values if len(v.value) <= VALUE_LENGTH][:VALUES_SHOWN]
        for c in columns
    }
