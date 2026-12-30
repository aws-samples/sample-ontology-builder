"""Whose date the rows of a counted table are counted by, beside the one a period is named on.

A period is named on one date: the day an order was paid. The refunds counted beside those orders
have a day of their own, when each was made, and are counted by it (definition table across.time):
the orders paid in June, and the refunds made in June. Where the question, or a definition of a
document, means the refunds of the orders paid in June, whatever day they were made, the reading
says so by the way from a refund to its order, named with the period's date (period.parent).

A reading that names the date alone says neither. It was read as the first without a word: a rate
whose document counts both of its figures by one day was written so by its reader, and came out
by two (2026-12-30). Its writer is told once how each is counted and how to say the other; what it
writes then is answered, with the date each figure was counted on (measure.period_on).

But for one number made of both, a rate, that still says neither (in_one_number): made of rows of
two dates where the question may mean one, it is another figure than the one asked. It is not
answered so, and a later path, writing its own query, reads what the question and the documents say.

Asked only where both can be read: the rows have one date they are counted by, belong to one row of
the date's table by one relationship, and are no daily state of things. Not of a figure whose metric
has a date of its own, which no other counts, nor of rows whose own date the reading speaks of
itself: by a condition on it, or by a breakdown along it.
"""

import json
from collections.abc import Iterator
from dataclasses import dataclass

from core.knowledge.identifiers import canonical_tables
from core.knowledge.labels import labelled, table_label
from core.knowledge.model import KnowledgeSnapshot
from core.query.join_choice import route_description
from core.query.named_relations import references_of
from core.query.plan.errors import PlanRefusal
from core.query.plan.resolve import tables_counted
from core.query.plan.resolve_fields import time_of, way_to_date
from core.query.plan.resolve_tables import candidate_paths
from core.query.spec import ColumnRef, InnerQuery, QuerySpec, comes_to, condition_columns

# The code a reading is sent back by for it, and one that still leaves it unsaid is passed on by.
WHOSE_DATE = "period.whose_date"


@dataclass(frozen=True)
class OwnDated:
    """The rows of `table`, counted by `own`, a date of theirs, beside a period named on `on`, a
    date of the row each belongs to by `way`; `at`: where the reading names it."""

    table: str
    own: str
    on: ColumnRef
    way: tuple[str, ...]
    at: str


def own_dated(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> OwnDated | None:
    """The rows whose date `spec` leaves unsaid; None where it says it, or there is but one it can
    be. One way is all a period's date is named by, so of several such tables none is told."""
    found = [*_unsaid(snapshot, canonical_tables(spec, snapshot.table_aliases))]
    return found[0] if len(found) == 1 else None


def _unsaid(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> Iterator[OwnDated]:
    level = _as_asked(spec)
    period = level.period or level.period_relative
    on = period.column if period is not None else None
    try:
        counted = tables_counted(snapshot, level)
    except PlanRefusal:
        return  # refused for a figure of it, whatever date it is counted by
    if on is None or on.via or on.table not in counted:
        return
    metrics = {metric.id: metric for metric in snapshot.metrics}
    for table in (t for t in snapshot.tables if t.id in counted and t.id != on.table):
        own, _ = time_of(level, table, None)
        ways = candidate_paths(snapshot, table.id, on.table)
        dated = any(
            metrics[m.metric].time_column
            for m in level.measures
            if m.metric in metrics and metrics[m.metric].table == table.id
        )
        if own is None or len(ways) != 1 or dated or _spoken_of(level, table.id, own):
            continue
        named = on.model_copy(update={"via": list(ways[0])})
        if _read_by(snapshot, level, named, table.id):
            yield OwnDated(table.id, own, on, ways[0], _at(spec))


def _as_asked(spec: QuerySpec) -> QuerySpec:
    """What counts rows of the tables: the question, or its inner one over the period of either."""
    if (over := spec.over) is None:
        return spec
    own = {"measures": over.measures, "dimensions": over.dimensions, "filters": over.filters}
    return spec.model_copy(update={**own, "period": over.period or spec.period, "over": None})


def in_one_number(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> OwnDated | None:
    """The rows whose date `spec` leaves unsaid where a number of it is made of them and of those
    the period's date is of; None where they are only counted beside each other."""
    spec = canonical_tables(spec, snapshot.table_aliases)
    if not spec.answerable or (found := own_dated(snapshot, spec)) is None:
        return None
    try:
        inner = [] if spec.over is None else _made_of(snapshot, spec.over, [])
        made = [*inner, *_made_of(snapshot, spec, inner)]
    except PlanRefusal:
        return None  # refused for a figure of it, whatever date it is counted by
    return found if any({found.table, found.on.table} <= tables for tables in made) else None


def _made_of(
    snapshot: KnowledgeSnapshot, level: QuerySpec | InnerQuery, inner: list[set[str]]
) -> list[set[str]]:
    """The tables whose rows each figure of a level is made of, those the figures of the inner
    question it reads are made of (`inner`, m0 the first) among them."""
    own = []
    for m in level.measures:
        tables = {*tables_counted(snapshot, level.model_copy(update={"measures": [m]}))}
        read = {m.column, *(ref.column for ref in references_of([m]))}
        own.append(tables.union(*(of for i, of in enumerate(inner) if f"m{i}" in read)))
    places = range(len(level.measures))
    return [set().union(*(own[at] for at in comes_to(level.measures, i))) for i in places]


def _at(spec: QuerySpec) -> str:
    if spec.over is not None and spec.over.period is not None:
        return "over.period.column"
    return "period.column" if spec.period is not None else "period_relative.column"


def _spoken_of(level: QuerySpec, table: str, own: str) -> bool:
    """Whether a condition of the reading is on these rows' own date itself."""
    conditions = [*level.filters, *(c for m in level.measures for c in m.filters)]
    return any((table, own) in condition_columns(c) for c in conditions)


def _read_by(snapshot: KnowledgeSnapshot, level: QuerySpec, named: ColumnRef, table: str) -> bool:
    """Whether the rows of `table` can be counted by the date so named, along the trend the
    reading asks for too: where that is of another date, one has no bucket for the other's."""
    along = {(d.table, d.column) for d in level.dimensions if d.time_grain and not d.via}
    if any(at != (named.table, named.column) for at in along if at[0] in {named.table, table}):
        return False
    try:
        way_to_date(snapshot, level, named, [table])
    except PlanRefusal:
        return False
    return True


def repair(snapshot: KnowledgeSnapshot, spec: QuerySpec, found: OwnDated) -> str:
    """What the writer of `spec` is told: how the two are counted, and how to say the other; where
    one number is made of both, how to say their own as well."""

    def called(table: str, column: str) -> str:
        return f"{table}.{column}({labelled(snapshot, table, column)})"

    way = f"{json.dumps(found.way)}({route_description(snapshot, found.way)[0]})"
    theirs = labelled(snapshot, found.on.table, found.on.column)
    whose = f"{table_label(snapshot, found.on.table)}의 {theirs}"
    left = (
        "제 날짜로 세라고 하면 이 행을 세는 수치의 filters에 그 날짜의 기간 조건을 적으세요. 두 "
        "날짜로 센 수를 한 수치로 만들므로 둘 다 적지 않으면 답하지 않습니다."
        if in_one_number(snapshot, spec)
        else "제 날짜로 세는 것이 맞으면 그대로 두세요."
    )
    return (
        f"기간은 {called(found.on.table, found.on.column)}에 적혀 있는데, 함께 세는 {found.table}"
        f"({table_label(snapshot, found.table)})의 행은 제 날짜 {called(found.table, found.own)}로 "
        f"셉니다. 질문이나 정의가 이 행도 그 행이 속한 {whose}로 세라고 하면 {found.at}에 via로 "
        f"{way}를 더 적으세요. {left} 나머지는 그대로 두세요."
    )
