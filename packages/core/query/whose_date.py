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
from core.query.plan.errors import PlanRefusal
from core.query.plan.resolve import tables_counted
from core.query.plan.resolve_fields import time_of, way_to_date
from core.query.plan.resolve_tables import candidate_paths
from core.query.spec import ColumnRef, QuerySpec, condition_columns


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


def _at(spec: QuerySpec) -> str:
    if spec.over is not None and spec.over.period is not None:
        return "over.period.column"
    return "period.column" if spec.period is not None else "period_relative.column"


def _spoken_of(level: QuerySpec, table: str, own: str) -> bool:
    """Whether the reading says something of these rows' own date itself."""
    along = [d for d in level.dimensions if d.time_grain]
    conditions = [*level.filters, *(c for m in level.measures for c in m.filters)]
    read = [(d.table, d.column) for d in along]
    read += [column for c in conditions for column in condition_columns(c)]
    return (table, own) in read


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


def repair(snapshot: KnowledgeSnapshot, found: OwnDated) -> str:
    """What the writer is told: how the two are counted, and how to say the other."""

    def called(table: str, column: str) -> str:
        return f"{table}.{column}({labelled(snapshot, table, column)})"

    way = f"{json.dumps(found.way)}({route_description(snapshot, found.way)[0]})"
    theirs = labelled(snapshot, found.on.table, found.on.column)
    whose = f"{table_label(snapshot, found.on.table)}의 {theirs}"
    return (
        f"기간은 {called(found.on.table, found.on.column)}에 적혀 있는데, 함께 세는 {found.table}"
        f"({table_label(snapshot, found.table)})의 행은 제 날짜 {called(found.table, found.own)}로 "
        f"셉니다. 질문이나 정의가 이 행도 그 행이 속한 {whose}로 세라고 하면 {found.at}에 via로 "
        f"{way}를 더 적으세요. 제 날짜로 세는 것이 맞으면 그대로 두세요. 나머지는 그대로 "
        "두세요."
    )
