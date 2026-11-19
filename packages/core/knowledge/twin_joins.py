"""Joins that are one reference found twice, and joins that would share an id.

A child column can match two columns of one parent that hold the same values for the
rows it reaches (a profile's `id` and its `qrcodeenrollment_profileid`): the analysis
measures two joins with the same coverage, and both get the id of the child's columns
(assemble.join_id). Two relationships under one id cannot be told apart by a QuerySpec's
`via` nor offered as different choices: the person is asked which of two identical
routes to take, and either answer resolves to whichever the lookup by id finds first.

Twins (same child table and columns, same parent table and conditions, same measured
coverage, different parent columns) are one reference: the join onto the parent's
earliest-listed of those columns is kept, a table's key being listed before the columns
that copy it. Any other joins still sharing an id keep the first's id; each later one
is told apart by its parent columns and conditions, the same each time the snapshot is
read, so a reference to the first id still finds what it found.
"""

from collections.abc import Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.knowledge.model import JoinKnowledge, TableKnowledge


def distinct_joins(
    joins: Sequence[JoinKnowledge], tables: Sequence[TableKnowledge]
) -> list[JoinKnowledge]:
    """`joins` with each set of measured twins down to one, and every id distinct."""
    order = {
        (table.id, column.name): at for table in tables for at, column in enumerate(table.columns)
    }

    def twin_key(join: JoinKnowledge) -> tuple[object, ...]:
        return (
            join.child_table,
            tuple(child for child, _ in join.pairs),
            join.parent_table,
            tuple(sorted(join.parent_conditions)),
            join.coverage,
        )

    def rank(join: JoinKnowledge) -> tuple[int, ...]:
        return tuple(order.get((join.parent_table, parent), 1 << 30) for _, parent in join.pairs)

    # Only measured joins can be twins: an unmeasured one has no coverage to match.
    best: dict[tuple[object, ...], int] = {}
    for at, join in enumerate(joins):
        if join.coverage is None:
            continue
        key = twin_key(join)
        if key not in best or rank(join) < rank(joins[best[key]]):
            best[key] = at
    out: list[JoinKnowledge] = []
    seen: set[str] = set()
    for at, join in enumerate(joins):
        if join.coverage is not None and best[twin_key(join)] != at:
            continue
        if join.id in seen:
            join = join.model_copy(update={"id": _told_apart(join)})
        seen.add(join.id)
        out.append(join)
    return out


def _told_apart(join: JoinKnowledge) -> str:
    parents = "+".join(parent for _, parent in join.pairs)
    conditions = ",".join(f"{column}={value}" for column, value in sorted(join.parent_conditions))
    return f"{join.id}={parents}" + (f"|{conditions}" if conditions else "")
