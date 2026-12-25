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
"""

from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from typing import Any, cast

from pydantic import BaseModel

from core.knowledge.model import JoinKnowledge, KnowledgeSnapshot
from core.query.join_choice import Reference, references
from core.query.plan.resolve_tables import relationships
from core.query.plan.same_rows import Chain, standing_for
from core.query.spec import ColumnsCompared, InnerQuery, QuerySpec, condition_leaves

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


def said_of_rows(asked: Asked) -> list[BaseModel | None]:
    """What a question says of the rows it counts or lists."""
    figures = [part for m in asked.measures for part in (*m.filters, m.expression)]
    return [*asked.filters, *asked.dimensions, *figures]


def with_references[Q: Asked](asked: Q, read: Callable[[Any], Any]) -> Q:
    """The question with each reference of what it says of its rows as `read` has it."""
    figures = [
        m.model_copy(
            update={"filters": _each(m.filters, read), "expression": _each(m.expression, read)}
        )
        for m in asked.measures
    ]
    said = {"filters": _each(asked.filters, read), "dimensions": _each(asked.dimensions, read)}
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


def ways_beside(snapshot: KnowledgeSnapshot, asked: Asked) -> dict[str, Way]:
    """The relation a question names, by each table it says something of that names none."""
    rows = _rows_of(snapshot, asked)
    if rows is None or not snapshot.same_rows:
        return {}
    refs = references_of(said_of_rows(asked))
    named = named_by(snapshot, rows, refs)
    found = {}
    for table in dict.fromkeys(r.table for r in refs if not r.via):
        way = _left(snapshot, rows, table, named)
        if way is not None and not _once(snapshot, rows, asked, {table: way}):
            found[table] = way
    return found


def read_by[Q: Asked](asked: Q, ways: Mapping[str, Way]) -> Q:
    """The question with each reference to one of these tables that names no relation by the
    one it is given."""

    def read(ref: Any) -> Any:
        way = ways.get(ref.table)
        return ref if ref.via or way is None else ref.model_copy(update={"via": [*way]})

    return with_references(asked, read)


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


def _once(snapshot: KnowledgeSnapshot, rows: str, asked: Asked, ways: Mapping[str, Way]) -> bool:
    """Whether the question read by `ways` says once what it says of two things: it would break
    down by one twice, count one figure twice, compare one with itself, or hold a row to what
    none is."""
    from core.query.restated_rows import none_left  # it reads the plan, which reads the rules

    joins = {j.id: j for j in snapshot.joins}
    one = read_by(asked, ways)

    def held(ref: Any) -> Any:
        way = way_of(snapshot, rows, ref)
        if way is None:
            return ref
        table, column, via = held_at(joins, ref.table, ref.column, way)
        return ref.model_copy(update={"table": table, "column": column, "via": [*via]})

    def told_apart(q: Asked) -> Iterator[int]:
        """How many things it says, of each of the parts that say them beside each other."""
        conditions = (*q.filters, *(c for m in q.measures for c in m.filters))
        leaves = [x for c in conditions for x in condition_leaves(c)]
        compared = [(x.column, x.other) for x in leaves if isinstance(x, ColumnsCompared)]
        said: list[Sequence[BaseModel]] = [q.dimensions, q.measures, *compared]
        for parts in said:
            yield len({_each(x, held).model_dump_json(exclude={"label"}) for x in parts})

    if any(now < was for was, now in zip(told_apart(asked), told_apart(one), strict=True)):
        return True
    figures = [m.filters for m in one.measures] or [[]]
    return any(none_left(snapshot, rows, [*one.filters, *own]) for own in figures)
