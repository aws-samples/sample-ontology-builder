"""Every one of the things a breakdown is by, those no row was counted for too (definition
table roster.every): "show every registered branch", a branch of no loan at 0 loans.

The rows of a question hold only the things some row counts. What registers them is a table
of the catalog: the one a breakdown's column is of, or the one a key of the counted rows
names (`tickets.venue_id` names a row of `venues`). Its rows are read apart, by its own rules
(I10) and the question's conditions on it, never its period or a condition on the counted
rows (a branch with no loan in March is a branch), and met with the figures' groups
(nodes.Roster): a figure that adds up is 0 for a thing no row counts, any other has no value;
none has, where the breakdown asks for it so (Dimension.blank).
A question over an inner query is read through it: the inner breakdown its own takes as it
is, and the inner conditions as its own.

The table that registers them may register others beside: every member of the staff, of whom
some drive. The kinds a breakdown leaves unlisted (Dimension.unlisted, set by the code:
query/roster_kinds.py) are kept off these rows alone, never off the counted ones, so that no
figure can change by it: a delivery an office worker made is counted, and that worker shown.

A code no table registers (a repair's kind) is every value the counted table holds at any
time. That list is the counted rows' own, so it is read only where nothing but the breakdown's
own columns is asked of them: whether a condition on another column keeps some of the values
(the servers of one game) or only says which rows are counted (the dear repairs) is not known.
An identifier the counted rows hold is no such list (a server nobody has logged in to is in
none of them): no table registering it by a single key, the writer is told to break down by
the table that does (fill.unlisted).

Where several relationships are one (same_rows.py), a reference that names none is of each of
them (bound.ways): a condition on the customer is about the customers whichever of them the
breakdown names, and whichever the plan reads it by. One that names another than the breakdown
names is a condition of the counted rows, as the question says two roles.

Read of the bound spec, so the table is the one the breakdown reads and no other: two tables
registering one key, a breakdown by something else beside it (a kind of loan by branch: which
kinds a branch of no loan has is not known), a time bucket, a snapshot of the things, a
condition read partly on them, one on the counted rows' own copy of what the things' rows
say too (the customer of a repair, and of its shop), or one on what an inner query made of a
column of theirs (the year a shop opened in, or a label chosen by it, and not of the counted
rows') is refused, for another path to write. So is a project of a default filter, whose scope
keeps some of the things, and a family read combined, each member of which registers its own.
"""

import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import replace
from itertools import product

from core.knowledge.labels import table_label
from core.knowledge.model import KnowledgeSnapshot, TableKnowledge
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
    ways,
)
from core.query.plan.errors import ResolveError, Unsupported
from core.query.plan.expression import condition_columns
from core.query.plan.resolve_tables import (
    _followed,
    _is_time,
    _table,
    bound_column,
    predicate,
    read_by,
    table_rules,
)
from core.query.plan.same_rows import together
from core.query.spec import QuerySpec

_Written = tuple[SpecPath, BoundCondition]
# The ways from a counted row to a thing it names (bound.ways).
_Ways = tuple[tuple[BoundJoin, ...], ...]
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
    None where it asks for none. `inner`: the inner query its rows are of; where that one's
    figures are of several tables, the breakdown is read on each, and is by the same things."""
    filled = {i for i, d in enumerate(spec.dimensions) if d.fill and d.time_grain is None}
    asked = [d for d in dimensions if d.index in filled]
    if not asked:
        return None
    unplanned = Unsupported("plan.unplanned", field=f"{asked[0].source}.fill")
    shapes = (spec.windows, spec.near, spec.during, spec.top_share)
    if not spec.measures or any(shapes):
        raise unplanned
    if spec.combined or any(t.default_filter for t in snapshot.terms):
        # Which of the things are the asker's, or another member's, their one table says
        # only where the condition or the members are read on it too: not planned yet.
        raise unplanned
    kept = list(filters)
    tied = list(presences)
    if inner is not None:
        # Its first n subjects: whose conditions keep which of the things is not read here.
        if any((inner.top, inner.offset, inner.windows, inner.near, inner.during)):
            raise unplanned
        if inner.parts:
            return one_roster(
                [bound_roster(snapshot, spec, dimensions, kept, tied, p) for p in inner.parts]
            )
        kept += inner.filters
        tied += inner.rows_in
    registered = []
    for d in asked:
        source = _source(d.column, inner)
        if source is None:
            raise unplanned
        named = _registered(snapshot, d, source)
        registered.append((named, named[0][-1].parent if named[0] else source.table))
    (first, table), *others = registered
    # The things of every breakdown asked so, by a relationship each may be read by.
    chains = tuple(chain for chain in first if all(chain in named for named, _ in others))
    if not chains or any(of != table for _, of in others):
        raise unplanned
    if table.partition_keys or any(j.parent_conditions or j.aligned_on for c in chains for j in c):
        raise unplanned

    def read(column: BoundColumn) -> BoundColumn | None:
        own = _source(column, inner)
        return _read_on(snapshot, own, chains) if own is not None else None

    keys = []
    for d in dimensions:
        column = read(d.column) if d.plain else None
        name = read(d.name) if d.name is not None else None
        if column is None or (d.name is not None and name is None):
            raise unplanned  # which of its groups a thing of no row has is not known
        keys.append((d.index, column, name))
    # Of the counted table itself, its rows are the counted ones: a thing is a value of the
    # breakdown's columns, which a condition on another of its columns says nothing of.
    held = {way for _, *shown in keys for c in shown if c is not None for way in _reads(c)}
    apart = chains[0] or any([name] == table.knowledge.key_columns for name, _ in held)

    def of_things(column: BoundColumn) -> BoundColumn | None:
        own = read(column)
        return own if own is not None and (apart or not held.isdisjoint(_reads(own))) else None

    if any(of_things(c) for p in tied for c in _whose(p)) or (tied and not apart):
        raise unplanned  # the things another table's rows keep: not said by their own rows
    own, things = [], table.knowledge
    for path, condition in kept:
        columns = {c: of_things(c) for c in condition_columns(condition)}
        if not any(columns.values()):
            of = [s for c in columns for s in _made_of(c, inner)]
            if not apart or any(of_things(s) or _said_too(snapshot, s, things) for s in of):
                raise unplanned  # which of the things it keeps is not known
            continue  # a condition of the counted rows: which are counted, not which there are
        found = _moved(condition, columns)
        if found is None:
            raise unplanned
        own.append((path, found))
    for d in asked:
        if (left := spec.dimensions[d.index].unlisted) is not None:
            of_kind = predicate(bound_column(things, left.column), "not in", left.values)
            own.append((f"{d.source}.unlisted", of_kind))
    return BoundRoster(
        table=table,
        keys=tuple(keys),
        filters=tuple(own),
        rules=table_rules(snapshot, things),
        source=frozenset(f"{d.source}.fill" for d in asked),
        blank=frozenset(f"{d.source}.blank" for d in asked if spec.dimensions[d.index].blank),
        named_by=chains[:1] if chains[0] else (),
    )


def one_roster(rosters: Sequence[BoundRoster | None]) -> BoundRoster | None:
    """The things of a question whose figures are aggregated in several parts, `rosters` as
    each reads them: its breakdown is by the same ones, else which are meant is not known."""

    def said(r: BoundRoster | None) -> object:
        if r is None:
            return None
        named = [(i, c.table.id, c.name, n and (n.table.id, n.name)) for i, c, n in r.keys]
        return r.table.id, named, [path for path, _ in r.filters]

    first = rosters[0]
    for other in rosters[1:]:
        if said(other) != said(first):
            asked = first or other
            assert asked is not None
            raise Unsupported("plan.unplanned", field=min(asked.source))
    by = tuple(dict.fromkeys(way for r in rosters if r is not None for way in r.named_by))
    return first if first is None or by == first.named_by else replace(first, named_by=by)


def _source(column: BoundColumn, inner: BoundSpec | None) -> BoundColumn | None:
    """The column of a table that `column` is: itself, or the inner breakdown an inner
    result's column holds as it is; None for its figure, or a breakdown made of one."""
    if inner is None or column.table.id != "over":
        return column
    found = _inner_breakdown(column, inner)
    if found is None or not found[0].plain:
        return None
    d, named = found
    return d.name if named else d.column


def _made_of(column: BoundColumn, inner: BoundSpec | None) -> list[BoundColumn]:
    """The columns of a table that `column` is made of: itself, or those of the inner breakdown
    an inner result's column holds (the date of its year, the number of its range, whose
    presence it is, what a name stands for, each that its labels' conditions read); none for
    its figure."""
    if inner is None or column.table.id != "over":
        return [column]
    found = _inner_breakdown(column, inner)
    if found is None:
        return []
    d, _ = found
    if d.labels is not None:
        return [c for when, _ in d.labels.branches for c in condition_columns(when)]
    return [d.column]


def _inner_breakdown(column: BoundColumn, inner: BoundSpec) -> tuple[BoundDimension, bool] | None:
    """The inner breakdown an inner result's column holds, and whether it is the name shown
    beside it; None for a figure."""
    found = _INNER.fullmatch(column.name)
    return found and (inner.dimensions[int(found[1])], found[2] is not None)


def _whose(r: BoundRowsIn) -> Iterator[BoundColumn]:
    """The columns of a counted row that say whose rows elsewhere are asked of: those it is
    tied by, and those of each relationship it is followed for."""
    yield from r.mine
    counted = r.mine[0].table
    joins = {j for one_of in r.followed for way in one_of.ways for j in way}
    for join in joins:
        if join.child == counted.id:
            yield from (bound_column(counted.knowledge, child) for child, _ in join.pairs)


def _reads(column: BoundColumn) -> set[tuple[str, tuple[BoundJoin, ...]]]:
    """A column of what the things' rows hold, by each way it may be read (bound.ways)."""
    return {(column.name, way) for way in ways(column.via)}


def _registered(snapshot: KnowledgeSnapshot, d: BoundDimension, column: BoundColumn) -> _Ways:
    """The ways from the counted rows to the table that registers what `d` is by, its
    `column`: the one the column names a row of by a key of its own, else the one the column
    is of. Refused for a column a code list names (the list holds every one, and it is not
    read here), and for one naming rows of a table that is not found by it alone (part of a
    key, a relation of several rows, an identifier related to none): the rows that name some
    of them are no register of them all."""
    table = _table(snapshot, column.table.id)
    if table.key_columns == [column.name]:
        return ways(column.via)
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
        # One column's joins to one table, and those the analysis read as one with the first.
        group = together(snapshot, [(j,) for j in named])[0]
        onward = ways(read_by(snapshot, group, group[0]))
        return tuple((*way, *joins) for way in ways(column.via) for joins in onward)
    known = next(c for c in table.columns if c.name == column.name)
    if known.code_domain:
        raise Unsupported("plan.unplanned", field=f"{d.source}.fill")
    names = known.role == "identifier" or any(
        j.child_table == table.id and column.name in (child for child, _ in j.pairs)
        for j in snapshot.joins
    )
    # What tells the rows of the table the counted ones refer to, alone or as a part of its
    # key, is registered there.
    own = [column.name] in table.unique_sets or (column.via and column.name in table.key_columns)
    if names and not own:
        raise ResolveError("fill.unlisted", dimension=d.label)
    return ways(column.via)


def _said_too(snapshot: KnowledgeSnapshot, column: BoundColumn, things: TableKnowledge) -> bool:
    """Whether the things' own rows say what `column`, read of the counted rows, does (the
    customer of a repair, and of the shop it was done at), so that a condition on it may be
    meant of them too: a table both refer to, or a column of one name. Two codes of one name
    are told apart by values they have none of in common (a repair's status and a shop's);
    identifiers never are, whose values listed are some of the many there are. A date is each
    row's own."""

    def names(table: str, own: str) -> set[tuple[str, str]]:
        return {
            (j.parent_table, parent)
            for j in snapshot.joins
            if j.child_table == table
            for child, parent in j.pairs
            if child == own
        }

    if column.via:
        reached = {j.parent.id for way in ways(column.via) for j in way}
        return any(j.child_table == things.id and j.parent_table in reached for j in snapshot.joins)
    mine = next((c for c in column.table.knowledge.columns if c.name == column.name), None)
    if mine is None or _is_time(mine):
        return False
    named = names(column.table.id, column.name)
    return any(
        named & names(things.id, c.name)
        or (
            c.name == column.name
            and (
                "identifier" in (mine.role, c.role)
                or not (mine.values and c.values and set(mine.values).isdisjoint(c.values))
            )
        )
        for c in things.columns
    )


def _read_on(snapshot: KnowledgeSnapshot, column: BoundColumn, chains: _Ways) -> BoundColumn | None:
    """`column` as a row of the table `chains` end at holds it: its own, one it reaches, or
    the key the counted row names it by. None: a column of something else, or one the
    question reads by another relationship than any of `chains`."""
    if not chains[0]:
        return column
    for via, chain in product(ways(column.via), chains):
        if via[: len(chain)] == chain:
            return replace(column, via=via[len(chain) :])
        if via == chain[:-1]:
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
