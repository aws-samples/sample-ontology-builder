"""Definition table top.rows (D41): a top or an offset that picks the counted table's rows
(the latest snapshot, the three largest orders), not groups of rows alike in the
dimensions, and how the rows tied on the ranked figure are told apart.

The groups are rows when the breakdown holds the table's whole key (key_columns, counted
unique: key_verified), as written or added for `top.rows` after the asked dimensions.
A table with no key has none to add: with `top.rows`, every column of it the answer reads
(the dimensions', each figure's own and what reaches its parent) is added instead, and rows
alike in all of them are one. Ties on the ranked figure are broken by the key, else by
every dimension, in the ranking's direction (the latest snapshot of three at one time is
the one of the highest key), never by a dimension ascending that is not the row's.
"""

from collections.abc import Iterator, Sequence

from core.knowledge.model import TableKnowledge
from core.query.plan.bound import (
    BoundColumn,
    BoundDimension,
    BoundMeasure,
    BoundRows,
)
from core.query.plan.expression import columns_of
from core.query.plan.resolve_tables import bound_column, bound_table
from core.query.spec import QuerySpec

ADDED = "top.rows"


def _own(d: BoundDimension, table: str) -> str | None:
    """The column a dimension shows as it is on each row of `table`, if it does: no join, no
    bucket, no ranges, no labels, no presence."""
    plain = d.grain is None and not d.bins and d.labels is None and d.rows_in is None
    held = plain and d.column.table.id == table and not d.column.via
    return d.column.name if held else None


def _read(measures: Sequence[BoundMeasure]) -> Iterator[str]:
    """The columns of the counted table each figure (all of it: a question of one table) reads
    on the row: its column, its order, its expression's, and the columns its joins to a
    parent leave from."""
    for m in measures:
        columns: list[BoundColumn] = [
            *([m.target] if m.target is not None else []),
            *([m.by] if m.by is not None else []),
            *(columns_of(m.expression) if m.expression is not None else []),
        ]
        for c in columns:
            if not c.via:
                yield c.name
            else:
                yield from (mine for mine, _ in c.via[0].pairs)


def picked_rows(
    spec: QuerySpec,
    table: TableKnowledge,
    dimensions: tuple[BoundDimension, ...],
    measures: Sequence[BoundMeasure],
) -> tuple[tuple[BoundDimension, ...], BoundRows | None]:
    """The dimensions with those top.rows adds, and the rows the cut picks among (None: it
    cuts groups, or nothing)."""
    if spec.top is None and not spec.offset:
        return dimensions, None
    asked = spec.top is not None and spec.top.rows
    shown = {name: d.index for d in dimensions if (name := _own(d, table.id)) is not None}
    key = list(table.key_columns) if table.key_verified else []
    if not asked and not (key and set(key) <= set(shown)):
        return dimensions, None
    wanted = key or list(dict.fromkeys([*shown, *_read(measures)]))
    added: list[BoundDimension] = []
    for name in wanted:
        if name in shown:
            continue
        column = bound_column(table, name)
        index = len(dimensions) + len(added)
        added.append(BoundDimension(index, column.label or name, column, None, False, ADDED))
        shown[name] = index
    every = (*dimensions, *added)
    keys = tuple(shown[k] for k in key) if key else tuple(d.index for d in every)
    rows = BoundRows(bound_table(table), keys, bool(key), tuple(d.index for d in added))
    return every, rows
