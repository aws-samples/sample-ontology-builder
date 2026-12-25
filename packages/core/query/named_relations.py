"""The relation a question names to a table, for what it says of that table beside it and names
none for: "the rentals of the copy's store 2, by city" are by the city of the copy's store.

Several relations may lead to a table and each reach one row so far (plan/same_rows.py). What
names none of them is not asked about then: the plan follows the one a document says for it, or
the same one every time. The rows that come after the analysis may part them, and a question that
named another for the rest of what it said was read half by each (2026-12-25: asked of store 2 by
store, it answered of store 1).

A reference names the relation it goes by, as far as each table on the way; and on from the column
it is of, where that leads to another table by itself (the copy's own store_id: the store, by way
of the copy). Two relations named to one table are two things, and say nothing of what names none.
Nor does one by which the question would say once what it says of two things: broken down by the
store, and by the copy's store.

What a figure's own words name is that figure's alone: "the rentals of store 1, and those of a
copy in city 2" says nothing of whose store 1 is (2026-12-26: it was the copy's, 10 rentals of 60).
It is the question's where every figure's do. What the question's own conditions and breakdowns
name is each figure's. A number a document defines is one figure with all it is computed of.
"""

from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from typing import Any, cast

from pydantic import BaseModel

from core.knowledge.model import JoinKnowledge, KnowledgeSnapshot
from core.query.held import tag_of
from core.query.join_choice import Reference, references
from core.query.plan.resolve_tables import relationships
from core.query.plan.same_rows import Chain, standing_for
from core.query.spec import (
    ColumnsCompared,
    InnerQuery,
    Measure,
    QuerySpec,
    condition_leaves,
)

# What says something of the rows it counts, and of tables they lead to.
type Asked = QuerySpec | InnerQuery
# A relation, by the joins it goes by.
type Way = tuple[str, ...]
# The table and column that hold a value some rows are read by, and the relation to it.
type Held = tuple[str, str, Way]


def way_of(snapshot: KnowledgeSnapshot, rows: str, ref: Reference) -> Way | None:
    """The relation a reference goes by from `rows`: the one it names, or the only one there
    is. None where it names none of several."""
    if ref.via:
        return tuple(ref.via)
    ways = [chain for group in relationships(snapshot, rows, ref.table) for chain in group]
    return tuple(j.id for chain in ways for j in chain) if len(ways) < 2 else None


def held_at(joins: Mapping[str, JoinKnowledge], table: str, column: str, way: Way) -> Held:
    """Where a column read through `way` is held: a table's key by the column that leads to
    it (the store's, through the staff: the staff's own store_id)."""
    while way and (join := joins.get(way[-1])) is not None and join.parent_table == table:
        if [parent for _, parent in join.pairs] != [column]:
            break
        [(column, _)] = join.pairs
        table, way = join.child_table, way[:-1]
    return table, column, way


def references_of(parts: Iterable[BaseModel | None]) -> list[Reference]:
    """The references of `parts`, but for those of what other rows are required by."""
    found = [(at, r) for part in parts if part is not None for at, r in references(part)]
    return [r for at, r in found if "rows_in" not in at.split(".")]


def asked_for[Q: Asked](asked: Q, figure: Measure | None) -> Q:
    """The question as it is asked for one of its figures alone; for all of them, None."""
    if figure is None:
        return asked
    return cast(Q, asked.model_copy(update={"measures": [figure]}))


def with_references[Q: Asked](
    asked: Q, read: Callable[[Measure | None], Callable[[Any], Any]]
) -> Q:
    """The question with each reference of what it says of its rows as `read` has it: of what one
    of its figures says, or of what it says of them all (None)."""
    figures = []
    for m in asked.measures:
        by = read(m)
        own = {"filters": _each(m.filters, by), "expression": _each(m.expression, by)}
        figures.append(m.model_copy(update=own))
    by = read(None)
    said = {"filters": _each(asked.filters, by), "dimensions": _each(asked.dimensions, by)}
    return cast(Q, asked.model_copy(update={**said, "measures": figures}))


def _each(value: Any, read: Callable[[Any], Any]) -> Any:
    if isinstance(value, list):
        return [_each(v, read) for v in value]
    if not isinstance(value, BaseModel):
        return value
    parts = {name: getattr(value, name) for name in type(value).model_fields if name != "rows_in"}
    now = {name: _each(part, read) for name, part in parts.items()}
    changed = {name: part for name, part in now.items() if part != parts[name]}
    value = value.model_copy(update=changed) if changed else value
    return read(value) if isinstance(value, Reference) else value


def named_by(
    snapshot: KnowledgeSnapshot, rows: str, refs: Iterable[Reference]
) -> dict[str, set[Way]]:
    """The relations from `rows` that `refs` name, by the table each leads to."""
    named: dict[str, set[Way]] = defaultdict(set)
    joins = {j.id: j for j in snapshot.joins}
    for ref in refs:
        way = way_of(snapshot, rows, ref) or ()
        passed = [joins[name].parent_table for name in way if name in joins]
        if [rows, *passed][-1] != ref.table:
            continue  # it names none of several, or one that does not lead there
        for i, table in enumerate(passed, 1):
            named[table].add(way[:i])
        for j in snapshot.joins:
            if j.child_table == ref.table and [child for child, _ in j.pairs] == [ref.column]:
                named[j.parent_table].add((*way, j.id))
    return named


def figures_asked(asked: Asked, of: Measure | None = None) -> list[list[Measure]]:
    """The figures a question asks for, each with those it is made of: all of them, or those `of`
    is one of. What a document's calculation is computed of (Measure.held) is its number's, and
    no figure asked for."""
    measures = asked.measures

    def made_of(place: int, seen: frozenset[int]) -> Iterator[Measure]:
        yield measures[place]
        derive = measures[place].derive
        for i in derive.reads() if derive is not None else ():
            if 0 <= i < len(measures) and i not in seen:
                yield from made_of(i, seen | {i})

    each = [
        list(made_of(i, frozenset({i})))
        for i, m in enumerate(measures)
        if "#" not in (tag_of(m) or "")
    ]
    return [figure for figure in each if of is None or any(m is of for m in figure)]


def named_in(
    snapshot: KnowledgeSnapshot,
    rows: str,
    asked: Asked,
    figures: Iterable[Sequence[Measure]],
    of: Callable[[Reference], bool] = lambda ref: True,
) -> dict[str, set[Way]]:
    """The relations from `rows` that a question names for what it says of `figures`, by the table
    each leads to: in its own conditions and breakdowns, or in every one of those. `of`: which of
    its references are heard."""

    def named(parts: Iterable[BaseModel | None]) -> dict[str, set[Way]]:
        return named_by(snapshot, rows, filter(of, references_of(parts)))

    found = named([*asked.filters, *asked.dimensions])
    each = [named([x for m in figure for x in (*m.filters, m.expression)]) for figure in figures]
    for table in set[str]().union(*each):
        ways = set.intersection(*(one.get(table, set()) for one in each))
        found[table] = found.get(table, set()) | ways
    return found


def ways_beside(
    snapshot: KnowledgeSnapshot, asked: Asked, figure: Measure | None = None
) -> dict[str, Way]:
    """The relation a question names, by each table it says something of that names none: of all
    its figures, or of `figure` alone."""
    rows = _rows_of(snapshot, asked)
    if rows is None or not snapshot.same_rows:
        return {}
    said = asked_for(asked, figure)
    named = named_in(snapshot, rows, asked, figures_asked(asked, figure))
    figures = [part for m in said.measures for part in (*m.filters, m.expression)]
    refs = references_of([*said.filters, *said.dimensions, *figures])
    found = {}
    for table in dict.fromkeys(r.table for r in refs if not r.via):
        way = _left(snapshot, rows, table, named)
        if way is not None and not _once(snapshot, rows, asked, figure, {table: way}):
            found[table] = way
    return found


def _read_by[Q: Asked](asked: Q, ways: Mapping[str, Way]) -> Q:
    """The question with each reference to one of these tables that names no relation by the
    one it is given."""

    def read(ref: Any) -> Any:
        way = ways.get(ref.table)
        return ref if ref.via or way is None else ref.model_copy(update={"via": [*way]})

    return with_references(asked, lambda _: read)


def _rows_of(snapshot: KnowledgeSnapshot, asked: Asked) -> str | None:
    """The table whose rows a question counts or lists, where it is one: beside figures of
    another's, each part reads what is said its own way (plan/resolve._read_as)."""
    metrics = {m.id: m.table for m in snapshot.metrics}
    tables = {m.table or metrics.get(m.metric or "") for m in asked.measures}
    if isinstance(asked, QuerySpec) and asked.records_from is not None:
        tables.add(asked.records_from.table)
    known = tables & {t.id for t in snapshot.tables}
    return next(iter(known)) if len(known) == 1 and known == tables - {None} else None


def _stretches(chain: Chain) -> list[tuple[str, Way]]:
    """Each table a relation passes, and the relation as far as there."""
    return [(j.parent_table, tuple(x.id for x in chain[:i])) for i, j in enumerate(chain, 1)]


def _left(
    snapshot: KnowledgeSnapshot, rows: str, table: str, named: Mapping[str, set[Way]]
) -> Way | None:
    """Of several relations to a table that reach one row, the one followed for those that go as
    `named` says: to a table on the way that it names one of them to alone, by that one. None
    where all of them do, or none."""
    groups = relationships(snapshot, rows, table)
    ways = groups[0] if len(groups) == 1 else ()
    passed = {stretch for chain in ways for stretch in _stretches(chain)}

    def as_named(end: str, way: Way) -> bool:
        said = named.get(end, set())
        return way in said or len(said) != 1 or (end, *said) not in passed

    left = [chain for chain in ways if all(as_named(*s) for s in _stretches(chain))]
    if not 0 < len(left) < len(ways):
        return None
    return tuple(j.id for j in standing_for(snapshot, left))


def _once(
    snapshot: KnowledgeSnapshot,
    rows: str,
    asked: Asked,
    figure: Measure | None,
    ways: Mapping[str, Way],
) -> bool:
    """Whether the question, asked for `figure` alone or for them all, says once by `ways` what
    it says of two things: it would break down by one twice, count one figure twice, compare one
    with itself, or hold a row to what none is."""
    from core.query.restated_rows import none_left  # it reads the plan, which reads the rules

    joins = {j.id: j for j in snapshot.joins}
    figures = _read_by(asked, ways).measures
    one = _read_by(asked_for(asked, figure), ways)

    def held(ref: Any) -> Any:
        way = way_of(snapshot, rows, ref)
        if way is None:
            return ref
        table, column, via = held_at(joins, ref.table, ref.column, way)
        return ref.model_copy(update={"table": table, "column": column, "via": [*via]})

    def told_apart(q: Asked, figures: Sequence[Measure]) -> Iterator[int]:
        """How many things it says, of each of the parts that say them beside each other."""
        conditions = (*q.filters, *(c for m in q.measures for c in m.filters))
        leaves = [x for c in conditions for x in condition_leaves(c)]
        compared = [(x.column, x.other) for x in leaves if isinstance(x, ColumnsCompared)]
        said: list[Sequence[BaseModel]] = [q.dimensions, figures, *compared]
        for parts in said:
            yield len({_each(x, held).model_dump_json(exclude={"label"}) for x in parts})

    apart = told_apart(asked_for(asked, figure), asked.measures)
    if any(now < was for was, now in zip(apart, told_apart(one, figures), strict=True)):
        return True
    # Of one column wherever they read one value, the copy's own store_id and the copy's store.
    each = [m.filters for m in one.measures] or [[]]
    kept = [[_each(c, held) for c in (*one.filters, *own)] for own in each]
    return any(none_left(snapshot, rows, conditions) for conditions in kept)
