"""Where a query spec counts the rows of a table, and what it says of them there.

A figure counts the rows of its table, and what a ratio is divided by those of its own. Rows
elsewhere that things are kept by (spec.RowsIn) are counted too: of a thing with no other row than
one that is no row of the business, it is said that it has one. So are the rows whose values a
query inside lists for the one outside to count. Nothing else of a spec counts any: a table read
for a name or a condition is read, and that is all. A date picked among the rows a thing has, the
periods a row is inside of and the steps of a funnel are read of rows taken for that thing, and are
told apart (`picked`).

What is said of the rows of a place is every condition all of them meet (`Place.holds`): its own,
those of its level and those of the metric it counts. A condition may be of the row of another
table that the rows counted reach by a relation. Of one row they reach by one relation, those said
of it are read as its own (`Relations.said_of`); a condition by another relation is of another row.
"""

from collections.abc import Collection, Iterable, Iterator, Sequence
from typing import Any, Literal, NamedTuple

from pydantic import BaseModel

from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
from core.query.default_filter import _counts
from core.query.join_choice import starts_at
from core.query.plan.resolve_tables import relationships
from core.query.spec import (
    Between,
    Condition,
    ConditionTree,
    DatePoint,
    During,
    InnerQuery,
    Near,
    QuerySpec,
    RowsIn,
    Window,
    condition_columns,
    with_columns,
)

type Rows = Condition | ConditionTree
# The joins from the rows counted to a row they reach.
type Path = tuple[str, ...]
# One relation between two tables: every path that is read to reach the one row it does
# (knowledge/same_rows.py).
type Relation = frozenset[Path]
# Where a part of a spec stands in it: the names of the fields and the places in the lists.
type At = tuple[str | int, ...]

# The relation of a row to itself.
ITSELF: Relation = frozenset({()})


class Place(NamedTuple):
    """A place where a spec counts or reads the rows of `table`."""

    kind: Literal["figure", "below", "listed", "kept", "picked"]
    table: str
    # Every condition that all of these rows meet, as it is written.
    holds: tuple[Rows, ...]
    # The part of the spec that counts them: a measure, a query inside, rows elsewhere. () for
    # those picked.
    at: At = ()


def level_of(spec: QuerySpec) -> tuple[QuerySpec | InnerQuery, At]:
    """The query of a spec that reads the tables' rows, itself or the one inside it, and where."""
    return (spec, ()) if spec.over is None else (spec.over, ("over",))


def places(metrics: dict[str, MetricKnowledge], spec: QuerySpec) -> list[Place]:
    """Each place of `spec`, a definition's figures and conditions in it as they are computed."""
    level, at = level_of(spec)
    found = []
    for i, m in enumerate(level.measures):
        above, below = _counts(metrics, m)
        metric = metrics.get(m.metric or "")
        where = (*at, "measures", i)
        if above:
            holds = (*level.filters, *m.filters, *_own(metric))
            found.append(Place("figure", above, holds, where))
        if below:
            divisor = metrics[m.divide_by or (metric.divide_by if metric else None) or ""]
            found.append(Place("below", below, (*level.filters, *_own(divisor)), where))
    if at and not level.measures:
        tables = dict.fromkeys(d.table for d in level.dimensions)
        found += [Place("listed", t, tuple(level.filters), at) for t in tables]
    found += [Place("kept", r.table, (*r.filters, *r.kept), a) for a, r in rows_elsewhere(spec)]
    return found + list(_picked(spec))


def rows_elsewhere(value: Any, at: At = ()) -> list[tuple[At, RowsIn]]:
    """Every row elsewhere that a spec, or a part of one, keeps things by, wherever it stands."""
    own = [(at, value)] if isinstance(value, RowsIn) else []
    return own + [one for name, x in _parts(value) for one in rows_elsewhere(x, (*at, name))]


def _own(metric: MetricKnowledge | None) -> list[Rows]:
    """A metric's own conditions, on its table's columns."""
    if metric is None:
        return []
    return [
        Condition(table=metric.table, column=f.column, op=f.op, value=f.value)
        for f in metric.filters
    ]


def _parts(value: Any) -> Iterator[tuple[str | int, Any]]:
    if isinstance(value, list):
        yield from enumerate(value)
    elif isinstance(value, BaseModel):
        yield from value


def _picked(spec: QuerySpec) -> Iterator[Place]:
    """The rows a spec reads of a thing without counting them."""

    def of(point: DatePoint) -> Place:
        return Place("picked", point.table, tuple(point.filters))

    def read(value: Any) -> Iterator[Place]:
        if isinstance(value, Window) and value.anchor_pick is not None:
            yield Place("picked", value.anchor.table, tuple(value.anchor_filters))
        elif isinstance(value, Between):
            yield from (of(point) for point in (value.start, value.end) if point.pick is not None)
        elif isinstance(value, During):
            yield Place("picked", value.table, (*spec.filters, *value.filters))
        elif isinstance(value, Near):
            yield Place("picked", value.target, tuple(value.filters))
        for _, x in _parts(value):
            yield from read(x)

    yield from read(spec)
    if spec.funnel is not None:
        for step in spec.funnel.steps:
            table = step.table or spec.funnel.table
            yield Place("picked", table, (*spec.filters, *step.filters))


def firm(conditions: Iterable[Rows], above: Path = ()) -> Iterator[tuple[Rows, Path]]:
    """Conditions that all have to hold, each that is of others that do as those, with the joins
    to the row they are of. Of the one row kept of each thing (spec.OneRow), what it is picked
    among holds of it."""
    for c in conditions:
        if isinstance(c, ConditionTree) and c.all_of:
            yield from firm(c.all_of, above)
        elif isinstance(c, ConditionTree) and c.one_row is not None:
            yield from firm(c.one_row.among, (*above, *c.one_row.via))
        else:
            yield c, above


class Relations:
    """The relations between the tables of a snapshot, those of two tables looked for once."""

    def __init__(self, snapshot: KnowledgeSnapshot):
        self._snapshot = snapshot
        self._joins = {j.id: j for j in snapshot.joins}
        self._found: dict[tuple[str, str], list[Relation]] = {}

    def by(self, start: str, table: str, via: Sequence[str] = ()) -> Relation | None:
        """The relation by which a row of `start` reaches the one of `table` that a column named
        by the joins `via` is read of. None where they start elsewhere, and where none are named
        and no one relation is nearest."""
        if start == table and not via:
            return ITSELF
        if not starts_at(self._joins, via, start):
            return None
        nearest = self._nearest(start, table)
        if not via:
            return nearest[0] if len(nearest) == 1 else None
        path = tuple(via)
        return next((group for group in nearest if path in group), frozenset({path}))

    def _nearest(self, start: str, table: str) -> list[Relation]:
        if (start, table) not in self._found:
            self._found[start, table] = [
                frozenset(tuple(join.id for join in chain) for chain in group)
                for group in relationships(self._snapshot, start, table)
            ]
        return self._found[start, table]

    def said_of(self, place: Place, table: str, by: Relation) -> list[Rows]:
        """What a place says of the row of `table` that its rows reach by the relation `by`: each
        condition that reads a column of it, those columns written as the row's own. One that
        reads a row of `table` reached otherwise says nothing of this one."""
        said = [self._as_its_own(place.table, c, above, table) for c, above in firm(place.holds)]
        return [own for own, ways in said if ways == {by}]

    def ways(self, place: Place, columns: Collection[tuple[str, str]]) -> set[Relation | None]:
        """The relations by which a place's conditions read any of `columns`, those of one
        table."""
        found = set[Relation | None]()
        for c, above in firm(place.holds):
            for table in {t for t, n in condition_columns(c) if (t, n) in columns}:
                found |= self._as_its_own(place.table, c, above, table)[1]
        return found

    def apart(self, place: Place, columns: Collection[tuple[str, str]]) -> list[list[Rows]] | None:
        """What a place says of `columns`, those of one table: its conditions on each row of it
        apart, told by the relation its own rows reach it by, written as that row's own. None where
        one is of two such rows at once, or of one no relation leads to."""
        found: dict[Relation, list[Rows]] = {}
        for c, above in firm(place.holds):
            for table in {t for t, n in condition_columns(c) if (t, n) in columns}:
                own, ways = self._as_its_own(place.table, c, above, table)
                [way] = ways if len(ways) == 1 else [None]
                if way is None:
                    return None
                found.setdefault(way, []).append(own)
        return list(found.values())

    def _as_its_own(
        self, start: str, c: Rows, above: Path, table: str
    ) -> tuple[Rows, set[Relation | None]]:
        """A condition of the rows of `start` with the columns it reads of `table` written as
        those of a row by itself, and the relations it reads them by."""
        ways = set[Relation | None]()

        def read(of: str, name: str, via: list[str]) -> tuple[str, str, list[str]]:
            if of != table:
                return of, name, via
            ways.add(self.by(start, table, (*above, *via)))
            return of, name, []

        return with_columns(c, read), ways


def of_table(c: Rows, table: str) -> bool:
    """Whether a condition reads columns of `table`, and of no other."""
    return {of for of, _ in condition_columns(c)} == {table}
