"""Every one of the things a breakdown is by, those no row was counted for too (definition
table roster.every): "show every registered branch", a branch of no loan at 0 loans.

The rows of a question hold only the things some row counts. What registers them is a table
of the catalog: the one a breakdown's column is of, or the one a key of the counted rows
names (`tickets.venue_id` names a row of `venues`). Its rows are read apart, by its own rules
(I10) and the question's conditions on it, never its period or a condition on the counted
rows (a branch with no loan in March is a branch), and met with the figures' groups
(nodes.Roster): a figure that adds up is 0 for a thing no row counts, any other has no value.
A question over an inner query is read through it: the inner breakdown its own takes as it
is, and the inner conditions as its own.

A column no table registers (a repair's kind) is every value the counted table holds at any
time: only a condition on the column itself keeps some of them.

Read of the bound spec, so the table is the one the breakdown reads and no other: two tables
registering one key, a breakdown by something else beside it (a kind of loan by branch: which
kinds a branch of no loan has is not known), a time bucket, a snapshot of the things or a
condition read partly on them is refused, for another path to write.
"""

import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import replace

from core.knowledge.labels import table_label
from core.knowledge.model import KnowledgeSnapshot
from core.query.plan.bound import (
    BoundColumn,
    BoundCondition,
    BoundDimension,
    BoundJoin,
    BoundPredicate,
    BoundRoster,
    BoundRowsIn,
    BoundSpec,
    BoundTree,
    SpecPath,
)
from core.query.plan.errors import ResolveError, Unsupported
from core.query.plan.expression import condition_columns
from core.query.plan.resolve_tables import (
    _bound_join,
    _followed,
    _table,
    bound_column,
    table_rules,
)
from core.query.spec import QuerySpec

_Written = tuple[SpecPath, BoundCondition]
# An inner result's breakdown as the outer question reads it (resolve._over): its column,
# or the name shown beside it.
_INNER = re.compile(r"d(\d+)(_name)?")


def bound_roster(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    dimensions: Sequence[BoundDimension],
    filters: Iterable[_Written],
    presences: Iterable[BoundRowsIn] = (),
    inner: BoundSpec | None = None,
) -> BoundRoster | None:
    """The things `spec`'s breakdown asks every one of (Dimension.fill with no time bucket),
    None where it asks for none. `inner`: the inner query its rows are of."""
    filled = {i for i, d in enumerate(spec.dimensions) if d.fill and d.time_grain is None}
    asked = [d for d in dimensions if d.index in filled]
    if not asked:
        return None
    unplanned = Unsupported("plan.unplanned", field=f"{asked[0].source}.fill")
    shapes = (spec.windows, spec.near, spec.during, spec.top_share)
    if not spec.measures or any(shapes):
        raise unplanned
    kept = list(filters)
    tied = list(presences)
    if inner is not None:
        # Its first n subjects, or its figures of several tables: whose conditions keep which
        # of the things is not read here.
        if any((inner.top, inner.offset, inner.parts, inner.windows, inner.near, inner.during)):
            raise unplanned
        kept += inner.filters
        tied += inner.rows_in
    registered = set()
    for d in asked:
        source = _source(d.column, inner)
        if source is None:
            raise unplanned
        joins = _registered(snapshot, d, source)
        registered.add((joins, joins[-1].parent if joins else source.table))
    if len(registered) != 1:
        raise unplanned
    [(chain, table)] = registered
    if table.partition_keys or any(j.parent_conditions or j.aligned_on for j in chain):
        raise unplanned

    def read(column: BoundColumn) -> BoundColumn | None:
        own = _source(column, inner)
        return _read_on(snapshot, own, chain) if own is not None else None

    keys = []
    for d in dimensions:
        column = read(d.column) if _plain(d) else None
        name = read(d.name) if d.name is not None else None
        if column is None or (d.name is not None and name is None):
            raise unplanned  # which of its groups a thing of no row has is not known
        keys.append((d.index, column, name))
    # Of the counted table itself, its rows are the counted ones: a thing is a value of the
    # breakdown's columns, which a condition on another of its columns says nothing of.
    held = {c for _, *shown in keys for c in shown if c is not None}
    apart = chain or any([c.name] == table.knowledge.key_columns for c in held)

    def of_things(column: BoundColumn) -> BoundColumn | None:
        own = read(column)
        return own if apart or own in held else None

    if any(of_things(c) for p in tied for c in p.mine):
        raise unplanned  # the things another table's rows keep: not said by their own rows
    own = []
    for path, condition in kept:
        columns = {c: of_things(c) for c in condition_columns(condition)}
        if not any(columns.values()):
            continue  # a condition of the counted rows: which are counted, not which there are
        found = _moved(condition, columns)
        if found is None:
            raise unplanned
        own.append((path, found))
    return BoundRoster(
        table=table,
        keys=tuple(keys),
        filters=tuple(own),
        rules=table_rules(snapshot, table.knowledge),
        source=frozenset(f"{d.source}.fill" for d in asked),
    )


def one_roster(parts: Sequence[BoundSpec]) -> BoundRoster | None:
    """The things of a question whose figures are aggregated in several parts: each part's
    breakdown is by the same ones, else which are meant is not known."""

    def said(r: BoundRoster | None) -> object:
        if r is None:
            return None
        named = [(i, c.table.id, c.name, n and (n.table.id, n.name)) for i, c, n in r.keys]
        return r.table.id, named, [path for path, _ in r.filters]

    first = parts[0].roster
    for p in parts[1:]:
        if said(p.roster) != said(first):
            asked = first or p.roster
            assert asked is not None
            raise Unsupported("plan.unplanned", field=min(asked.source))
    return first


def _plain(d: BoundDimension) -> bool:
    """A breakdown by a column as it is: no bucket, range, label or presence."""
    return d.grain is None and not d.bins and d.labels is None and d.rows_in is None


def _source(column: BoundColumn, inner: BoundSpec | None) -> BoundColumn | None:
    """The column of a table that `column` is: itself, or the inner breakdown an inner
    result's column holds as it is; None for its figure, or a breakdown made of one."""
    if inner is None or column.table.id != "over":
        return column
    found = _INNER.fullmatch(column.name)
    at = int(found[1]) if found else len(inner.dimensions)
    if found is None or at >= len(inner.dimensions) or not _plain(inner.dimensions[at]):
        return None
    d = inner.dimensions[at]
    return d.name if found[2] else d.column


def _registered(
    snapshot: KnowledgeSnapshot, d: BoundDimension, column: BoundColumn
) -> tuple[BoundJoin, ...]:
    """The joins from the counted rows to the table that registers what `d` is by, its
    `column`: the one the column names a row of by a key of its own, else the one the column
    is of. Refused for a column a code list names: the list holds every one, and it is not
    read here."""
    table = _table(snapshot, column.table.id)
    if table.key_columns == [column.name]:
        return column.via
    named = [
        j
        for j in snapshot.joins
        if j.child_table == table.id
        and [child for child, _ in j.pairs] == [column.name]
        and not j.parent_conditions
        and _followed(j)
    ]
    if len({j.parent_table for j in named}) > 1:
        tables = ", ".join(sorted({table_label(snapshot, j.parent_table) for j in named}))
        raise ResolveError("fill.which_table", dimension=d.label, tables=tables)
    if named:
        return (*column.via, _bound_join(snapshot, named[0]))
    if next(c for c in table.columns if c.name == column.name).code_domain:
        raise Unsupported("plan.unplanned", field=f"{d.source}.fill")
    return column.via


def _read_on(
    snapshot: KnowledgeSnapshot, column: BoundColumn, chain: tuple[BoundJoin, ...]
) -> BoundColumn | None:
    """`column` as a row of the table `chain` ends at holds it: its own, one it reaches, or
    the key the counted row names it by. None: a column of something else."""
    via, ids = [j.id for j in column.via], [j.id for j in chain]
    if via[: len(ids)] == ids:
        return replace(column, via=column.via[len(ids) :])
    if via == ids[:-1]:
        key = dict(chain[-1].pairs).get(column.name)
        if key is not None:
            return bound_column(_table(snapshot, chain[-1].parent.id), key)
    return None


def _moved(c: BoundCondition, read: dict[BoundColumn, BoundColumn | None]) -> BoundCondition | None:
    """`c` with each column read as `read` says; None where one is not, or a number
    computed on the row is compared."""
    if isinstance(c, BoundPredicate):
        on = read[c.column]
        return None if on is None or c.code_set is not None else replace(c, column=on)
    if isinstance(c, BoundTree):
        items = [_moved(inner, read) for inner in c.items]
        kept = [i for i in items if i is not None]
        return replace(c, items=tuple(kept)) if len(kept) == len(items) else None
    return None


def roster_columns(r: BoundRoster) -> Iterator[tuple[str, BoundColumn]]:
    """Each grain key's name (single.grain_keys) with the column a thing's row holds it in."""
    for index, column, name in r.keys:
        yield f"d{index}", column
        if name is not None:
            yield f"d{index}_name", name
