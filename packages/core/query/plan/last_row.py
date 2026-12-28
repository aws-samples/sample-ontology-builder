"""Definition table agg.first_last, of whom: a first or last value where several rows share
the place it is read at.

`last(stopped by day)` is the value on the row of the newest day. A table of a row a day for
each branch has a row of every branch on that day: over all of them, or a region's, it is
one branch's value, whichever the engine meets, shown as everyone's. The table's measured key
says so: the order is one of its columns, and another (who the rows are of) is held to one
value by no breakdown and no condition. Refused, and read again: each one's own last value in
an inner query, then those added, averaged or counted as asked, or a breakdown by it.

Only what the knowledge shows is refused. A breakdown or a condition by a column whose values
nothing measured says several of them share (a second name of the branch) is taken to tell
them apart, and a time in the key beside the order (an hour of the day) is not one of whom.
"""

from collections.abc import Iterable, Iterator, Sequence

from core.knowledge.model import TableKnowledge
from core.query.plan.bound import (
    BoundColumn,
    BoundCondition,
    BoundDimension,
    BoundMeasure,
    BoundPredicate,
    BoundThingRows,
    BoundTree,
)
from core.query.plan.conditions import required
from core.query.plan.errors import ResolveError
from core.query.plan.expression import condition_columns
from core.query.plan.resolve_tables import bound_column


def one_row_each(
    measures: Iterable[BoundMeasure],
    dimensions: Sequence[BoundDimension],
    filters: Iterable[BoundCondition],
) -> None:
    """Each first or last value read on one row of its group, as far as the knowledge says."""
    every = list(filters)
    for m in measures:
        table = m.table.knowledge
        if m.agg not in ("first", "last") or m.by is None or not table.key_verified:
            continue
        if m.by.name not in table.key_columns:
            continue  # what the rows alike in it share is not said
        kept = m.overall.keeps if m.overall is not None else range(len(dimensions))
        shown = [d for i, d in enumerate(dimensions) if i in kept]
        held = [*every, *m.metric_filters, *m.filters]
        shared = [
            [c for c in key if c != m.by.name and _several(table, c, shown, held)]
            for key in [table.key_columns, *table.unique_sets]
        ]
        if all(shared):
            labels = {c.name: c.label or c.name for c in table.columns}
            raise ResolveError(
                "measure.by_shared",
                measure=m.label,
                by=m.by.name,
                by_label=m.by.label,
                whom=", ".join(shared[0]),
                whom_label=", ".join(labels[c] for c in shared[0]),
            )


def _several(
    table: TableKnowledge,
    key: str,
    shown: Iterable[BoundDimension],
    held: Iterable[BoundCondition],
) -> bool:
    """Whether a group holds rows of several values of the table's `key`, as the knowledge
    shows: its values are more than one, no time, and nothing the group is alike in is one
    of them, or may be."""
    column = bound_column(table, key)
    timed = key in table.temporal_partition_keys or column.form is not None or not column.text
    if timed or len(_values(table, key)) == 1:
        return False
    return all(_shares(c, key, table) for c in [*_grouped(shown), *_picked(held)])


def _grouped(shown: Iterable[BoundDimension]) -> Iterator[BoundColumn]:
    """The columns the rows of a group are alike in: a breakdown's own, or those a label of
    each row is chosen by. No range of a number or a day, nor having rows elsewhere, is one, nor
    the class a thing is in: several are in one."""
    for d in shown:
        if d.labels is not None:
            for condition, _ in d.labels.branches:
                yield from _own_columns(condition)
        elif d.grain is None and not d.bins and d.rows_in is None:
            yield d.column


def _own_columns(c: BoundCondition) -> Iterator[BoundColumn]:
    """The columns a condition reads of the row itself, none of what its thing has elsewhere."""
    if isinstance(c, BoundTree):
        for x in c.items:
            yield from _own_columns(x)
    elif not isinstance(c, BoundThingRows):
        yield from condition_columns(c)


def _picked(held: Iterable[BoundCondition]) -> Iterator[BoundColumn]:
    """The columns a condition of every counted row holds to one value, or to a text's form
    (`like`: one name, or several of it)."""
    for c in required(held):
        if not isinstance(c, BoundPredicate) or c.code_set is not None:
            continue
        if c.op == "like" or (c.op in ("=", "in") and len(c.values) == 1):
            yield c.column


def _shares(column: BoundColumn, key: str, table: TableKnowledge) -> bool:
    """Whether several of the table's `key` share a value of the column, as measured: a time
    and a number measured are of no one of them."""
    roles = {c.name: c.role for c in column.table.knowledge.columns}
    if roles.get(column.name) in ("time", "measure"):
        return True
    names = {column.name}
    if column.via:
        # The row it is read from, back to the counted one's columns that reach it.
        there = column.table.knowledge
        if not _alone(there, column.name):
            return _fewer(there, column.name)
        if any(j.evidence.cardinality != "1:1" for j in column.via[1:]):
            return True
        names = {mine for mine, _ in column.via[0].pairs}
    if key in names or table.names.get(key) in names:
        return False
    if names <= set(table.key_columns):
        return True  # another part of the key, which takes the two to be one row
    return len(names) == 1 and _fewer(table, next(iter(names)), key)


def _alone(table: TableKnowledge, name: str) -> bool:
    """Whether each row of the table has a value of the column of its own."""
    key = table.key_columns if table.key_verified else []
    named = len(key) == 1 and table.names.get(key[0]) == name
    return key == [name] or [name] in table.unique_sets or named


def _fewer(table: TableKnowledge, name: str, key: str | None = None) -> bool:
    """Whether the column holds fewer values than the table's `key` (its own, one column),
    so that several of them share one: counted, or both read off the values listed (every one
    of a column of few; none of a column of many)."""
    if key is None:
        if [name] in table.counted_not_unique:
            return True
        if not table.key_verified or len(table.key_columns) != 1:
            return False
        [key] = table.key_columns
    few, many = _values(table, name), _values(table, key)
    return bool(few) and (not many or len(few) < len(many))


def _values(table: TableKnowledge, name: str) -> list[str]:
    return next((c.values for c in table.columns if c.name == name), [])
