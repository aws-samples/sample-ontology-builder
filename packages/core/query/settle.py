"""One reading of a spec that can be written two ways: before it is compiled, an ad-hoc
aggregate that computes exactly a published metric is that metric, and a metric carries
no aggregation of its own beside it.

A spec engine writes the revenue of a table as its published metric one time and as
sum(amount) over the table the next; both say the same, yet the metric carries what the
analysis decided about it (its time column, its caveats). Settled here, every run
computes it the same way. One counted by a date the metric is not (jobs by the day they
were delivered, where the metric's is the day they were received) is not that metric.
"""

import os
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date

from core.knowledge.labels import table_label
from core.knowledge.model import (
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from core.knowledge.semantics import _norm, namesakes
from core.knowledge.sql import table_cover
from core.knowledge.time_sense import last_activity, record_keeping
from core.query.asked_words import READER
from core.query.day_state import of_its_day
from core.query.document_days import days_of
from core.query.key_days import KeyConditionRefused, as_period
from core.query.notes import Note, note
from core.query.period_coverage import days_by_date, held_by_days
from core.query.spec import (
    ColumnRef,
    Condition,
    ConditionTree,
    Measure,
    Period,
    QuerySpec,
    RowsIn,
    condition_columns,
    required,
)


def _tables_of(conditions: list[Condition | ConditionTree]) -> set[str]:
    """The tables these conditions read: each column of a tree's too."""
    return {t for c in conditions for t, _ in condition_columns(c) if t}


def _plain(measure: Measure) -> bool:
    """An aggregate of one column with nothing of its own around it."""
    return (
        measure.metric is None
        and measure.derive is None
        and measure.aggregation not in {None, "first", "last"}
        and measure.table is not None
        and not (measure.filters or measure.rows_in or measure.window)
        and not (measure.gap or measure.between or measure.moved or measure.divide_by)
        and measure.expression is None
        and measure.overall is None
        and measure.denominator_scope is None
        and measure.when_missing is None
    )


# How many characters of a metric id's random part a model's mistyped id must share with it.
SAME_PREFIX = 6
_ID_PREFIX = "metric_"


def _context_tables(snapshot: KnowledgeSnapshot, spec: QuerySpec, measure: Measure) -> set[str]:
    """The tables the spec reads besides the measure: its other measures' (metrics,
    tables), its breakdowns', its conditions'."""
    metrics = {m.id: m for m in snapshot.metrics}
    found = {
        t
        for m in spec.measures
        if m is not measure
        for t in [m.table, metrics[m.metric].table if m.metric in metrics else None]
        if t
    }
    found |= {d.table for d in spec.dimensions if d.table}
    found |= _tables_of([*spec.filters, *measure.filters])
    return found


def _named_metric(
    snapshot: KnowledgeSnapshot,
    published: list[MetricKnowledge],
    measure: Measure,
    spec: QuerySpec,
) -> MetricKnowledge | None:
    """The metric a measure naming an id the knowledge holds no metric of means, never
    guessed (an unknown "...subtotal" is not read as the table's "total_due", 330 for
    300): the one valid metric that its label names (a label, alias or synonym),
    whose random id the model's begins as by more than chance (SAME_PREFIX characters after
    "metric_", one in 16^6, and no other alike), and that the rest of the spec reads beside
    (its table one the spec reads, or joined to one). Else None: the plan says the metric is
    unknown, and a repair reads the question again (a long random id the model made up
    for the purchase orders' "총 결제 금액 합계", beside their supplier)."""
    from core.knowledge.name_collisions import names_of

    wrote = measure.metric or ""
    if not wrote.startswith(_ID_PREFIX) or any(m.id == wrote for m in snapshot.metrics):
        return None
    said = _norm(measure.label)
    named = [m for m in published if said and said in names_of(m) and m.id.startswith(_ID_PREFIX)]

    def shared(m: MetricKnowledge) -> int:
        return len(os.path.commonprefix([m.id, wrote])) - len(_ID_PREFIX)

    best = max((shared(m) for m in named), default=0)
    found = [m for m in named if shared(m) == best]
    if len(found) != 1 or best < SAME_PREFIX:
        return None
    [metric] = found
    beside = _context_tables(snapshot, spec, measure)
    joined = {
        other
        for j in snapshot.joins
        for a, other in ((j.child_table, j.parent_table), (j.parent_table, j.child_table))
        if a == metric.table
    }
    if not beside or not ({metric.table} | joined) & beside:
        return None
    return metric


def _dates_named(spec: QuerySpec, table_id: str | None) -> set[str]:
    """The dates of a table's own rows the spec counts them by, as it names them: the one its
    period is on, else those it is broken down by (the plan's time of a figure of no metric:
    plan/resolve_fields.time_of)."""
    asked = spec.period or spec.period_relative
    on = asked.column if asked is not None else None
    if on is not None and on.table == table_id and on.column and not on.via:
        return {on.column}
    return {
        d.column
        for d in spec.dimensions
        if d.time_grain and d.table == table_id and d.column and not d.via
    }


def _counted_by(table: TableKnowledge | None, metric: MetricKnowledge, dates: set[str]) -> bool:
    """Whether a figure of rows counted by `dates` is a metric's: one of another date of its
    own is another figure (the jobs delivered in March are no metric of the jobs received in
    it), of the same column and the same aggregation or not."""
    own = metric.time_column
    if own is None or not dates or table is None or record_keeping(table, own):
        return True
    return dates == {own}


def settle(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> QuerySpec:
    published = [m for m in snapshot.metrics if m.status == "valid"]
    tables = {t.id: t for t in snapshot.tables}
    measures = []
    for measure in spec.measures:
        if (named := _named_metric(snapshot, published, measure, spec)) is not None:
            measure = measure.model_copy(update={"metric": named.id})
        if measure.metric and (measure.aggregation or measure.table or measure.column):
            # A metric computes itself: an aggregation written beside it says nothing.
            measure = measure.model_copy(
                update={"aggregation": None, "table": None, "column": None, "by": None}
            )
        if _plain(measure):
            same = [
                m
                for m in published
                if m.table == measure.table
                and m.aggregation == measure.aggregation
                and m.target_column == measure.column
                and not m.filters
                and not m.divide_by
                and _counted_by(tables.get(m.table), m, _dates_named(spec, m.table))
            ]
            if len(same) == 1:
                measure = Measure(metric=same[0].id, label=measure.label)
        measures.append(measure)
    return spec.model_copy(update={"measures": measures}) if measures != spec.measures else spec


# The question's sense of time as the metric semantics that answer it, and the order a
# question that says none reads them in (a count of an activity means its events, then
# a day's state, then a total to date).
_SENSE = {"period": "event", "day_state": "state", "to_date": "cumulative"}
DEFAULT_ORDER = ("event", "state", "cumulative")
# A condition that keeps the rows of some dates (not one that leaves some out).
_BOUNDS = frozenset({"=", "in", "between", ">", ">=", "<", "<="})
# Each semantics in words, by language: Korean's in the answer's notes and in the Korean
# words of a refusal; a refusal's values in the reader's language (READER) too, for the
# person reading it (refusals.to_person, the screen's catalogue).
_WORDS = {
    "ko": {"event": "기간 내 발생", "state": "그날 상태", "cumulative": "그날까지 누적"},
    "en": {
        "event": "what happened in the period",
        "state": "the state on the day",
        "cumulative": "the total up to the day",
    },
    "ja": {"event": "期間内の発生", "state": "その日の状態", "cumulative": "その日までの累計"},
}
_SAID = _WORDS["ko"]


def _senses(kinds: tuple[str, ...], language: str) -> str:
    """Semantics listed in `language`'s words (Korean's where it has none)."""
    words = [_WORDS.get(language, _SAID)[k] for k in kinds]
    if language == "ja":
        return "、".join(words)
    if language == "en" and len(words) > 1:
        return f"{', '.join(words[:-1])} and {words[-1]}"
    return ", ".join(words)


# A sense of time stated of figures none of which has a time to read it by.
NO_TIME = "sense.no_time"


@dataclass(frozen=True)
class SenseReading:
    """The spec with each metric read as the question's sense of time says, what the
    answer says of it, and the refusal when a stated sense has no metric of it."""

    spec: QuerySpec
    notes: tuple[Note, ...] = ()
    refused: str = ""
    code: str = ""  # the refusal's
    # The refusal's values, each semantics in the reader's language: what the person reads.
    params: dict[str, str] = field(default_factory=dict)
    # The measures time_sense was read for (each naming a valid metric, among namesakes
    # or not): what a compiler counts it consumed by (the plan's I1).
    read: tuple[int, ...] = ()
    # Of a question of a day's state, the figures whose days nothing else in the answer says
    # (period_coverage.said does): those read beside what happened, and those of no sense of time.
    apart: tuple[int, ...] = ()


def _refused(
    spec: QuerySpec, code: str, senses: dict[str, tuple[str, ...]] | None = None, **values: str
) -> SenseReading:
    """`spec` refused by `code`: in Korean (the answer's words), and by the values the
    person reads it by, each of `senses` (a placeholder's semantics) in the reader's
    language. A sense refused before the plan is said as every other refusal is, in the
    reader's language: its words alone were Korean whatever the question's."""
    said = note(code, **values, **{k: _senses(v, "ko") for k, v in (senses or {}).items()})
    reader = READER.get()
    worded = {k: _senses(v, reader) for k, v in (senses or {}).items()}
    return SenseReading(spec, refused=said.text, code=code, params={**values, **worded})


def _own_sense(snapshot: KnowledgeSnapshot, table_id: str | None) -> str | None:
    """The sense of time a table's own figure has: an event table's is what happened over
    the period; a snapshot's of each day (its day a dated partition, the plan's day_key)
    is that day's state; any other table's, none."""
    table = next((t for t in snapshot.tables if t.id == table_id), None)
    if table is None:
        return None
    if table.role == "event":
        return "period"
    if table.role == "snapshot" and table.temporal_partition_keys:
        return "day_state"
    return None


def _calculated(snapshot: KnowledgeSnapshot, measure: Measure) -> Measure | MetricKnowledge:
    """What a figure is calculated by: the metric it is, or itself."""
    return next((m for m in snapshot.metrics if m.id == measure.metric), measure)


def _counted(snapshot: KnowledgeSnapshot, measure: Measure) -> TableKnowledge | None:
    """The table a figure's rows are counted from."""
    of = _calculated(snapshot, measure).table
    return next((t for t in snapshot.tables if t.id == of), None)


def _parted(snapshot: KnowledgeSnapshot, measure: Measure) -> bool:
    """Whether a figure's table has a partition for each day: the plan reads one of them, the
    newest where none is asked, and says which."""
    table = _counted(snapshot, measure)
    return table is not None and bool(table.temporal_partition_keys)


def _by_date(snapshot: KnowledgeSnapshot, measure: Measure) -> bool:
    """Whether the rows of a figure's table are each of a date (what stood in each tank on a day,
    what was let out on one), and not of its things as they are now: by its time character
    (analysis/time_character.py), or, in knowledge from before it was decided, a date in its key."""
    table = _counted(snapshot, measure)
    if table is None:
        return False
    keyed = any(_dated(c) and c.name in table.grain_columns for c in table.columns)
    return keyed or table.time_character in ("periodic", "event") or _parted(snapshot, measure)


def _state_of_a_day(snapshot: KnowledgeSnapshot, spec: QuerySpec, measure: Measure) -> bool | None:
    """Whether a figure of a snapshot's rows is the state its things are in on one day, by what the
    table keeps and the day of those rows, whatever the writer of the question calls it: one row
    of each thing as it is now, or as it was each day, and then those of one day alone. Over
    several days it is no state: the water of a tank is counted again for every day it stood
    there. None of any other figure."""
    table = _counted(snapshot, measure)
    if table is None or table.role != "snapshot" or _reads_entries(spec, measure):
        return None
    period, parted = spec.period, _parted(snapshot, measure)
    days = days_of(table) | {*table.temporal_partition_keys[:1]}
    if not days:
        return table.time_character == "current_state" and period is None
    kept = _days_kept(snapshot, spec, measure)
    if period is None and parted:
        # Read on its newest partition, whatever days its own conditions keep.
        return not any((table.id, day) in kept for day in days)
    on = period.column if period is not None else None
    ends: dict[str | None, tuple[str, str]] = {}
    for day in days:
        its = kept.get((table.id, day), ("", ""))
        if its is None or (period is not None and not _in_the_period(period, its)):
            return False
        if period is not None and not any(its):
            if on is not None and on.table == table.id and on.column != day:
                return False  # the period is on another date of its rows, of any day
            its = str(period.start), str(period.end)
        ends[day] = its
    if all(_from_to(its) and its[0][:10] == its[1][:10] for its in ends.values()):
        return True
    if measure.aggregation in ("first", "last") and measure.by in ends:
        # One row's, the first or the last of the days it is picked from, which has to be said.
        first, last = ends[measure.by]
        said = last if measure.aggregation == "last" else first
        return bool(said) and not (first and last and first > last)
    # How many rows such a table has in a period is counted on one day of it (the plan's day
    # selection).
    return parted and _calculated(snapshot, measure).aggregation == "count"


def _listed_as_asked(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> bool:
    """Whether the rows a question lists, no figure of them, are of the sense of time it asks for:
    of a table of what happened, what did; of one kept by the day, those of one day alone, which
    are how its things stood that day ("the tanks that were too full on the last of May"). Of
    several days they are no state: one tank is listed for every day it was full."""
    if spec.records_from is None or spec.measures or spec.over is not None:
        return False
    listed = spec.records_from.table
    if spec.time_sense == "period":
        return _own_sense(snapshot, listed) == "period"
    dated = _as_dated(snapshot, spec) if spec.time_sense == "day_state" else None
    # A figure that reads every row there is, and picks no day of them.
    every = Measure(table=listed, aggregation="max", label="")
    return dated is not None and _state_of_a_day(snapshot, dated, every) is True


def _of_its_days(snapshot: KnowledgeSnapshot, spec: QuerySpec, measure: Measure) -> bool:
    """Whether the rows of a figure of what happened have a first day and a last one: those of the
    question's period, or of conditions on a date of theirs (_events_of)."""
    of = measure.table or ""
    own = _events_of(snapshot, of)
    kept = _days_kept(snapshot, spec, measure)
    theirs = [days for (table, _), days in kept.items() if table in own]
    if (period := spec.period) is None:
        return any(map(_from_to, theirs))
    others = _reached(snapshot, of) - own
    elsewhere = period.column is not None and period.column.table in others
    return not elsewhere and all(_in_the_period(period, days) for days in theirs)


def _events_of(snapshot: KnowledgeSnapshot, table: str) -> set[str]:
    """The tables whose dates say when the rows of a table of events happened: itself, and the
    events each is a part of (the order a line is of). A date of what they belong to otherwise (the
    day the member who paid joined) is no time of theirs."""
    return {
        t for t in _reached(snapshot, table) if t == table or _own_sense(snapshot, t) == "period"
    }


def _days_kept(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, measure: Measure
) -> dict[tuple[str, str], tuple[str, str] | None]:
    """The first and the last day a figure's conditions keep of each date (days_by_date): None of a
    date that a first and a last do not say the days of, listed one by one or kept by a tree (any
    of, none of) or by the way a condition names."""
    conditions = (*spec.filters, *measure.filters)
    others = [c for c in conditions if isinstance(c, ConditionTree) or c.via]
    read = {place: None for c in others for place in condition_columns(c)}
    return days_by_date(snapshot, spec, measure) | read


def _from_to(days: tuple[str, str] | None) -> bool:
    """Whether the days conditions keep of a date are those from a first to a last."""
    first, last = days or ("", "")
    return bool(first and last) and first[:10] <= last[:10]


def _in_the_period(period: Period, days: tuple[str, str] | None) -> bool:
    """Whether the days a figure's own conditions keep of a date, if any, are days of the
    question's period. Every figure is counted over that period too: with the last day of May for
    the question's, what was let out in May would be that day's, and with May for it, the water left
    on the last day of April none."""
    if days is None or not any(days):
        return days is not None
    first, last = str(period.start), str(period.end)
    return _from_to(days) and first <= days[0][:10] and days[1][:10] <= last


def _as_dated(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> QuerySpec | None:
    """A question as the plan dates it: the days its conditions say as a period does, the day of a
    table's dated partition among them, are its period, of every figure (key_days). None of one the
    plan refuses for a condition on the partition: it says how the day is written, and nothing is
    counted."""
    try:
        return as_period(snapshot, spec)
    except KeyConditionRefused:
        return None


def _own_date(snapshot: KnowledgeSnapshot, spec: QuerySpec, measure: Measure) -> str | None:
    """The label of the date a period over what happened is stated on, for a figure of a
    table's own rows (no metric): the counted table's own, or (with its table) that of the row
    each of them belongs to (definition table period.parent); None otherwise."""
    asked = spec.period or spec.period_relative
    on = asked.column if asked is not None else None
    if spec.time_sense != "period" or measure.metric or on is None or measure.table is None:
        return None
    table = next((t for t in snapshot.tables if t.id == on.table), None)
    column = next((c for c in table.columns if c.name == on.column), None) if table else None
    if table is None or column is None or not _dated(column):
        return None
    if table.id == measure.table:
        return column.label or column.name
    if table.id not in _reached(snapshot, measure.table):
        return None
    return f"{table_label(snapshot, table.id)}.{column.label or column.name}"


@dataclass(frozen=True)
class RowDate:
    """A date a counted row has: a column of its own table, or of the table whose row it
    belongs to; `clock` where it is only when the row was written (time_sense.py)."""

    table: str
    column: str
    label: str
    own: bool
    clock: bool


def row_dates(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[RowDate]:
    """The dates a period over what happened could be stated on for the figures of `spec` that
    count a table's own rows and have no time of their own (by_sense's sense.no_time): those of
    the table counted, then those of each table its rows belong to, the nearest first. Any of
    them named, _own_date reads it; none is taken unnamed (the members of March are not those
    who joined in March unless the question says so). When a row was written is among them only
    where it is the one date there is."""
    counted = spec.over.measures if spec.over is not None else spec.measures
    tables = {t.id: t for t in snapshot.tables}
    found: dict[tuple[str, str], RowDate] = {}
    for measure in counted:
        if measure.metric or measure.table not in tables:
            continue
        for table in (tables[t] for t in _reached_in_turn(snapshot, measure.table) if t in tables):
            own = table.id == measure.table
            for column in filter(_dated, table.columns):
                label = column.label or column.name
                found.setdefault(
                    (table.id, column.name),
                    RowDate(
                        table.id,
                        column.name,
                        label if own else f"{table_label(snapshot, table.id)}.{label}",
                        own,
                        record_keeping(table, column.name),
                    ),
                )
    return [d for d in found.values() if not d.clock] or list(found.values())


# The dates the writer is told of, the nearest first: enough to choose from, never the catalog
# told again.
_MOST_DATES = 20
# What the writer is told of a period it stated on no date of the rows its figures count, where
# they have dates (row_dates), or the rows its things are to have in another table do
# (_dates_elsewhere): the answer path sends that reading back once with it.
_UNDATED = (
    "이 수치는 지표가 아니라 테이블의 행을 셉니다. 그래서 질문이 말한 기간을 그 행의 어느 날짜로 "
    "보는지 적어야 합니다."
)
_ON_ITS_ROWS = (
    "세는 행이 가진 날짜는 다음과 같습니다:\n{dates}\n"
    "질문의 기간이 이 가운데 어느 날짜를 말하는지 정해, 그 컬럼을 기간의 column에 적어 다시 "
    "답하세요(period.column, 상대로 말한 기간이면 period_relative.column)."
)
_OF_ROWS_ELSEWHERE = (
    "질문의 기간이 세는 행이 아니라 rows_in이 보는 다른 테이블의 행의 것이면, 기간은 지우고 그 "
    "rows_in의 filters에 그 행의 날짜를 between으로 적으세요:\n{dates}\n"
)
_WHERE_UNSAID = (
    "질문과 정의로 정할 수 없으면 어느 날짜인지 되물으세요. 질문이 기간을 말하지 않았다면 "
    "time_sense는 unstated입니다."
)


def stated_on(spec: QuerySpec) -> ColumnRef | None:
    """The date `spec` states its period on (an inner question's own period first), if it names
    one."""
    asked = (spec.over.period if spec.over is not None else None) or spec.period
    asked = asked or spec.period_relative
    return asked.column if asked is not None else None


def _dates_elsewhere(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[RowDate]:
    """The dates of the rows a spec's things are to have in another table, or none of, where the
    spec keeps those too by the period it states (RowsIn.within) and by no days of their own: the
    question's may be of those alone ("customers who ordered in August")."""
    tables = {t.id: t for t in snapshot.tables}
    found: dict[tuple[str, str], RowDate] = {}
    for rows in _rows_elsewhere(spec):
        table = tables.get(rows.table)
        if table is None or rows.within != "question" or rows.period or rows.date:
            continue
        dates = {c.name: c.label or c.name for c in table.columns if _dated(c)}
        if any(c.column in dates and c.op in _BOUNDS for c in rows.filters):
            continue
        for name, label in dates.items():
            called = f"{table_label(snapshot, table.id)}.{label}"
            clock = record_keeping(table, name)
            found[table.id, name] = RowDate(table.id, name, called, False, clock)
    return [d for d in found.values() if not d.clock] or list(found.values())


def on_which_date(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> str:
    """What the writer of `spec`, refused as sense.no_time, is told of the dates its rows have,
    where a period over what happened could be read on one of them, and of those of the rows its
    things are to have in another table, which it may be of; "" where there are none."""
    if spec.time_sense != "period":
        return ""
    own, elsewhere = row_dates(snapshot, spec), _dates_elsewhere(snapshot, spec)
    if not own and not elsewhere:
        return ""

    def listed(dates: list[RowDate], whose: Callable[[RowDate], str]) -> str:
        return "\n".join(
            f"- {d.table}.{d.column} ({d.label}): {whose(d)}"
            + (", 그 행이 기록된 때" if d.clock else "")
            for d in dates[:_MOST_DATES]
        )

    told, named = [_UNDATED], stated_on(spec)
    if named is not None:
        told.append(f"적은 {named.table}.{named.column}은(는) 그 행의 날짜가 아닙니다.")
    if own:
        own_or_its = listed(
            own, lambda d: "세는 행의 날짜" if d.own else "세는 행이 속한 행의 날짜"
        )
        told.append(_ON_ITS_ROWS.format(dates=own_or_its))
    else:
        told.append("세는 행에는 날짜가 없습니다.")
    if elsewhere:
        told.append(
            _OF_ROWS_ELSEWHERE.format(dates=listed(elsewhere, lambda _: "rows_in의 행의 날짜"))
        )
    return " ".join([*told, _WHERE_UNSAID])


def _dated(column: ColumnKnowledge) -> bool:
    return column.role == "time" or column.type.lower().startswith(("date", "timestamp"))


def _rows_elsewhere(spec: QuerySpec) -> Iterator[RowsIn]:
    """The rows in other tables a spec keeps, counts or parts its things by. (An inner question
    refused is given by itself: _over_inner.)"""
    yield from spec.rows_in
    for measure in spec.measures:
        yield from measure.rows_in
    yield from (d.rows_in for d in spec.dimensions if d.rows_in is not None)


def _dated_by_conditions(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> frozenset[int]:
    """The figures of their tables' own rows whose period is said by their conditions, where the
    question's is said so alone (March and April side by side, each a figure of its own; no
    period of the spec): all of them, each bounded on a date of its own table. None where one is
    not: read as all of its rows, it would be answered with everything. Unless each period the
    question states is held by the days of one of them, on whichever date (period_coverage): of
    the rows a thing has in another table ("customers who ordered in August", whose own date is the
    day they joined), or of another figure beside one of all its rows, which is said to be ("March's
    sign-ups, and all members")."""
    if spec.time_sense != "period" or spec.period or spec.period_relative:
        return frozenset()
    tables = {t.id: t for t in snapshot.tables}
    own = [i for i, m in enumerate(spec.measures) if not m.metric and not m.derive]
    bounded = []
    for index in own:
        measure = spec.measures[index]
        table = tables.get(measure.table or "")
        dates = {c.name for c in table.columns if _dated(c)} if table else set()
        if any(
            isinstance(c, Condition)
            and (c.table, c.column) in {(measure.table, name) for name in dates}
            and c.op in _BOUNDS
            and not c.via
            for c in [*measure.filters, *spec.filters]
        ):
            bounded.append(index)
    return frozenset(own if bounded == own or held_by_days(snapshot, spec) else ())


def _a_period_of_days(snapshot: KnowledgeSnapshot, spec: QuerySpec, measure: Measure) -> bool:
    """Whether a daily snapshot's own figure answers what happened over a period without adding its
    days' states up (the definition table's sense.snapshot_period): (a) split day by day by a time
    bucket of a day, each value is that day's; (b) a count of distinct values, each held on any day
    of the period counted once; (c) along another of its dates (the day a subject first did
    something), the subjects of that date in the period, counted on one day of the snapshot (the
    definition table's snap.as_of)."""
    tables = {t.id: t for t in snapshot.tables}
    table = tables[measure.table or ""]
    day = table.temporal_partition_keys[0]
    # The date the figure is read along (§2.1): the period's column of its table, else
    # its own time bucket's, else its day.
    named = spec.period.column if spec.period is not None else None
    if named is not None and named.table == table.id:
        along = {named.column}
    else:
        dated = {c.name for c in table.columns if _dated(c)}
        along = {d.column for d in spec.dimensions if d.time_grain and d.table == table.id}
        along = (along & dated) or {day}
    if along != {day}:
        return len(along) == 1 and measure.aggregation in ("count", "count_distinct")
    if measure.aggregation == "count_distinct":
        return True
    return _split_by_day(snapshot, spec, table.id, {day})


def _split_by_day(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, table_id: str, own: set[str]
) -> bool:
    """Whether a time bucket of a day splits the figure of `table_id` day by day: on one
    of its own dates (`own`), or on the time axis of another figure's table (met on its
    days)."""
    tables = {t.id: t for t in snapshot.tables}
    metrics = {m.id: m.table for m in snapshot.metrics}
    figures = {m.table or metrics.get(m.metric or "") for m in spec.measures}
    for d in spec.dimensions:
        if d.time_grain != "day" or d.table not in figures:
            continue
        if d.table == table_id:
            if d.column in own:
                return True
        elif any(c.name == d.column and c.role == "time" for c in tables[d.table].columns):
            return True
    return False


def _a_day_of_events(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, measure: Measure, entries: bool
) -> bool:
    """Whether the question's own grain is a day for a figure of what happened (an event table's own
    figure, or a daily snapshot's entries; the definition table's sense.event_day): a period of one
    day (which its own conditions keep it to, if they say its days), or a time bucket of a day
    splitting it by its date (its table's own, a snapshot's day for its entries, or another figure
    table's time axis). Each day's events are then the day's; asked "as of a day" with no day grain,
    its events would be a total running to it, which no definition gives."""
    period = spec.period
    if period is not None and period.start == period.end:
        own = _events_of(snapshot, measure.table or "")
        kept = days_by_date(snapshot, spec, measure)
        return all(_in_the_period(period, kept[place]) for place in kept if place[0] in own)
    table = next(t for t in snapshot.tables if t.id == measure.table)
    own = (
        {table.temporal_partition_keys[0]}
        if entries
        else {c.name for c in table.columns if _dated(c)}
    )
    return _split_by_day(snapshot, spec, table.id, own)


def _apart_from_its_day(snapshot: KnowledgeSnapshot, spec: QuerySpec, measure: Measure) -> str:
    """A daily snapshot the figure's rows reach for a condition or a breakdown (a state of
    the subject) by a join that does not meet each row on its own day (not measured
    aligned: it is read as it is on its newest day), or "": the state of the day asked
    would be another day's (the definition table's sense.event_day)."""
    asked = _tables_of([*spec.filters, *measure.filters])
    asked |= {d.table for d in spec.dimensions if d.table and not d.time_grain}
    for target in sorted(asked - {measure.table}):
        for chain in _shortest_paths(snapshot, measure.table or "", target):
            for j in chain:
                if _own_sense(snapshot, j.parent_table) == "day_state" and not j.aligned_on:
                    return j.parent_table
    return ""


def _shortest_paths(
    snapshot: KnowledgeSnapshot, start: str, goal: str
) -> list[list[JoinKnowledge]]:
    """Every shortest N:1 chain of joins from one table to another (none: unreached)."""
    joins = [j for j in snapshot.joins if j.cardinality in ("N:1", "1:1")]
    frontier: list[list[JoinKnowledge]] = [[]]
    seen = {start}
    while frontier:
        found, nxt = [], []
        for chain in frontier:
            here = chain[-1].parent_table if chain else start
            for j in joins:
                if j.child_table != here:
                    continue
                if j.parent_table == goal:
                    found.append([*chain, j])
                elif j.parent_table not in seen:
                    nxt.append([*chain, j])
        if found:
            return found
        seen |= {chain[-1].parent_table for chain in nxt}
        frontier = nxt
    return []


def _reads_entries(spec: QuerySpec, measure: Measure) -> bool:
    """Whether the measure counts a sticky value's entries: its own conditions or the
    question's say so, or its reading of its metric."""
    return measure.reading == "entries" or any(
        c.reading == "entries" for c in required([*measure.filters, *spec.filters])
    )


def _over_a_period(
    snapshot: KnowledgeSnapshot,
    valid: dict[str, MetricKnowledge],
    chosen: MetricKnowledge,
    spec: QuerySpec,
) -> MetricKnowledge | None:
    """The namesake defined over a period for a figure of a daily snapshot whose time semantics was
    never measured, when the question asks over more than a day and not for the day's state: an
    event metric of the same label. Unmeasured never qualifies as a period's figure; None keeps the
    figure as it is."""
    period = spec.period
    if period is None or period.end <= period.start or spec.time_sense == "day_state":
        return None
    if (
        chosen.time_semantics not in (None, "unknown")
        or _own_sense(snapshot, chosen.table) != "day_state"
    ):
        return None
    # Of one figure: the same label, or the same name on another table (its label told
    # apart there, "유저 ARPPU" beside "ARPPU").
    # Read only where the spec's other columns are reached from it too (a breakdown by
    # the snapshot's own column stays the snapshot's figure: no event row reaches it).
    asked = {d.table for d in spec.dimensions if d.table} | _tables_of(spec.filters)
    events = sorted(
        (
            m
            for m in valid.values()
            if (m.label == chosen.label or m.name == chosen.name) and m.time_semantics == "event"
        ),
        key=lambda m: m.id,
    )
    events = [m for m in events if asked <= _reached(snapshot, m.table)]
    return events[0] if events else None


def _one_entity(snapshot: KnowledgeSnapshot, a: MetricKnowledge, b: MetricKnowledge) -> bool:
    """Whether two metrics count one concept's entities: their counted columns are both
    identifiers of one concept, or a join meets one on the other."""
    ends = {f"{a.table}.{a.target_column}", f"{b.table}.{b.target_column}"}
    if any(ends <= set(c.identifiers) for c in snapshot.concepts):
        return True
    return any(
        len(j.pairs) == 1
        and {f"{j.child_table}.{j.pairs[0][0]}", f"{j.parent_table}.{j.pairs[0][1]}"} == ends
        for j in snapshot.joins
    )


def _covering(
    snapshot: KnowledgeSnapshot,
    valid: dict[str, MetricKnowledge],
    chosen: MetricKnowledge,
    spec: QuerySpec,
) -> MetricKnowledge | None:
    """For a period its table's data does not reach back to (its first day after the
    period's start, or its newest before it), the namesake counting the same entities on
    an entity table (one row per entity, the counted column its grain) along its
    last-activity column (knowledge/time_sense.last_activity), whose data is not known to start
    after the period: an entity's last activity counts who was active then where an
    event log kept for fewer days counts nothing (analysis/period_active.py). Only for a
    plain count of entities (no filter, no ratio): a count of some of them is not the
    count of those active. None keeps the figure as it is."""
    period = spec.period
    if (
        period is None
        or chosen.aggregation != "count_distinct"
        or chosen.target_column is None
        or chosen.filters
        or chosen.divide_by
    ):
        return None
    tables = {t.id: t for t in snapshot.tables}
    table = tables.get(chosen.table)
    if table is None:
        return None
    first, last = table_cover(table)
    if not (
        (first is not None and first > period.start) or (last is not None and last < period.start)
    ):
        return None
    asked = {d.table for d in spec.dimensions if d.table} | _tables_of(spec.filters)

    def entity_count(m: MetricKnowledge) -> bool:
        other = tables.get(m.table)
        if other is None or m.id == chosen.id or m.table == chosen.table:
            return False
        start, _ = table_cover(other)
        return (
            last_activity(other, m.time_column)
            and m.aggregation == "count_distinct"
            and not m.filters
            and m.divide_by is None
            and other.grain_columns == [m.target_column]
            and _current_state(other, m.target_column)
            and (start is None or start <= period.start)
            and namesakes(chosen, m)
            and _one_entity(snapshot, chosen, m)
            and asked <= _reached(snapshot, m.table)
        )

    found = sorted((m for m in valid.values() if entity_count(m)), key=lambda m: m.id)
    return found[0] if found else None


def _current_state(table: TableKnowledge, counted: str | None) -> bool:
    """Whether a table keeps one row per entity with its latest values: its time
    character (analysis/time_character.py), or, in knowledge from before it was decided,
    one row per counted entity and no dated partition."""
    if table.time_character is not None:
        return table.time_character == "current_state"
    return (
        table.role != "event"
        and not table.temporal_partition_keys
        and counted is not None
        and table.grain_columns == [counted]
    )


def _history_table(table: TableKnowledge) -> bool:
    """Whether a table keeps a row per occurrence (an event or history log)."""
    if table.time_character is not None:
        return table.time_character == "event"
    return table.role == "event"


def _along_last_activity(table: TableKnowledge, m: MetricKnowledge) -> bool:
    """Whether a metric's period is read on a current-state table's last-activity column."""
    return last_activity(table, m.time_column) and _current_state(table, m.target_column)


def _past_from_current_state(
    snapshot: KnowledgeSnapshot, m: MetricKnowledge, spec: QuerySpec, today: date | None = None
) -> date | None:
    """The day a current-state table's last activity was read as of (its newest day
    measured, else today), when the question's period ends before it: an entity active
    then and again since has only its latest activity kept, so the period counts fewer
    than were active in it. None: no period, the period reaches that day, or the metric
    is not read along a current state's last activity."""
    period = spec.period
    table = next((t for t in snapshot.tables if t.id == m.table), None)
    if period is None or table is None or not _along_last_activity(table, m):
        return None
    _, newest = table_cover(table)
    as_of = newest or today or date.today()
    return as_of if period.end < as_of else None


def _history(
    snapshot: KnowledgeSnapshot,
    valid: dict[str, MetricKnowledge],
    chosen: MetricKnowledge,
    spec: QuerySpec,
) -> MetricKnowledge | None:
    """For a past period read along a current-state table's last activity
    (_past_from_current_state), the namesake counting the same entities on an event or
    history table whose data covers the period: the occurrences kept count everyone
    active then, where the last activity has lost those active again since. Only for a
    plain count of entities (no filter, no ratio), as _covering. None: no such history;
    the figure stays, and the answer says the limitation."""
    if (
        _past_from_current_state(snapshot, chosen, spec) is None
        or chosen.aggregation != "count_distinct"
        or chosen.filters
        or chosen.divide_by
    ):
        return None
    period = spec.period
    assert period is not None
    tables = {t.id: t for t in snapshot.tables}
    asked = {d.table for d in spec.dimensions if d.table} | _tables_of(spec.filters)

    def counted_then(m: MetricKnowledge) -> bool:
        other = tables.get(m.table)
        if other is None or m.id == chosen.id or m.table == chosen.table:
            return False
        first, last = table_cover(other)
        return (
            _history_table(other)
            and m.aggregation == "count_distinct"
            and not m.filters
            and m.divide_by is None
            and m.time_column is not None
            and (first is None or first <= period.start)
            and (last is None or last >= period.start)
            and namesakes(chosen, m)
            and _one_entity(snapshot, chosen, m)
            and asked <= _reached(snapshot, m.table)
        )

    found = sorted((m for m in valid.values() if counted_then(m)), key=lambda m: m.id)
    return found[0] if found else None


def _reached(snapshot: KnowledgeSnapshot, start: str) -> set[str]:
    """The tables a table's rows reach N:1, itself among them."""
    return set(_reached_in_turn(snapshot, start))


def _reached_in_turn(snapshot: KnowledgeSnapshot, start: str) -> list[str]:
    """The tables a table's rows reach N:1: itself, then the nearest before the farther."""
    found = [start]
    for here in found:  # those found on the way are read after it
        for j in snapshot.joins:
            if (
                j.child_table == here
                and j.cardinality in ("N:1", "1:1")
                and j.parent_table not in found
            ):
                found.append(j.parent_table)
    return found


def _over_inner(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> SenseReading:
    """A question over an inner one: the figures counted of the rows are the inner query's,
    so the question's sense of time is read on them, as of a question of its own (the
    outer figures, of the inner rows, have no time); `read` names inner measures."""
    over = spec.over
    assert over is not None
    inner = QuerySpec(
        answerable=True,
        measures=over.measures,
        dimensions=over.dimensions,
        filters=list[Condition | ConditionTree](over.filters),
        period=over.period or spec.period,
        windows=over.windows,
        rows_in=over.rows_in,
        time_sense=spec.time_sense,
        stated=spec.stated,
    )
    reading = by_sense(snapshot, inner)
    if reading.refused:
        return reading
    asked = spec.model_copy(
        update={
            "over": over.model_copy(update={"measures": reading.spec.measures}),
            # Settled there (a state of figures of no time: their rows as they are now).
            "time_sense": reading.spec.time_sense,
        }
    )
    return SenseReading(asked, reading.notes, read=reading.read, apart=reading.apart)


def by_sense(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> SenseReading:
    """Each measure's metric among its namesakes (valid metrics of one label and another
    measured semantics): the one of the question's stated sense; none stated, the first
    of DEFAULT_ORDER there is; a stated sense no namesake has is refused, never
    substituted. A metric with no namesake of another semantics is as it was.

    A figure of a table's own rows (no metric) has its table's sense: an event table's is
    what happened over the period (read by its aggregation), a snapshot's is one day's
    state (read by its day selection). That sense asked is read for it; another is
    refused, never read as its own (a snapshot's last day, a period's events). A period
    asked of a snapshot's figure is read where its days give one without adding their
    states up (_a_period_of_days); a day's state asked of what happened, where the
    question's grain is a day: that day's events (_a_day_of_events), a state of the
    subject from another daily table met on the row's own day (_apart_from_its_day); and
    beside a figure that is such a state (_state_of_a_day), over days of its own
    (_of_its_days): the water let out in a month beside what stood in the tanks on its last
    day. The question states one sense for all its figures, and theirs is another: each is
    read by its own, as where none is stated, and the answer says its days (`apart`). Both are
    judged by the days the plan counts them over (_as_dated).

    Rows listed with no figure are read as they are where that is the sense asked for
    (_listed_as_asked); any other sense of a listing the plan does not plan. A day's state asked
    where the newest row of each thing is, is that row's (day_state.of_its_day)."""
    if (state := of_its_day(snapshot, spec)) is not spec:
        return SenseReading(state, read=tuple(range(len((state.over or state).measures))))
    if spec.over is not None and spec.time_sense != "unstated":
        return _over_inner(snapshot, spec)
    if _listed_as_asked(snapshot, spec):
        return SenseReading(spec.model_copy(update={"time_sense": "unstated"}))
    valid = {m.id: m for m in snapshot.metrics if m.status == "valid"}
    measures, notes, read = [], [], []
    by_conditions = _dated_by_conditions(snapshot, spec)
    happened: list[int] = []  # figures of what happened, read beside the state asked for
    dated_as = _as_dated(snapshot, spec) if spec.time_sense == "day_state" else None
    for index, measure in enumerate(spec.measures):
        chosen = valid.get(measure.metric or "")
        if chosen is None:
            own = _own_sense(snapshot, measure.table) if not measure.metric else None
            entries = own == "day_state" and _reads_entries(spec, measure)
            if entries:
                # Its entries are the events of each day (query/sticky.py): over a
                # period, what happened then.
                own = "period"
            a_day = (
                own == "period"
                and spec.time_sense == "day_state"
                and _a_day_of_events(snapshot, spec, measure, entries)
            )
            if a_day and (apart := _apart_from_its_day(snapshot, spec, measure)):
                return _refused(spec, "sense.state_newest", measure=measure.label, table=apart)
            if own is not None and (
                spec.time_sense == own
                or a_day
                or (
                    own == "day_state"
                    and spec.time_sense == "period"
                    and _a_period_of_days(snapshot, spec, measure)
                )
            ):
                read.append(index)
            elif (
                own == "period"
                and spec.time_sense == "day_state"
                and (dated_as is None or _of_its_days(snapshot, dated_as, dated_as.measures[index]))
            ):
                read.append(index)
                happened.append(index)
            elif own is not None and spec.time_sense != "unstated":
                code = "sense.snapshot_state" if own == "day_state" else "sense.event_period"
                sense = (_SENSE[spec.time_sense],)
                return _refused(spec, code, {"sense": sense}, measure=measure.label)
            elif own is None and index in by_conditions:
                # Its rows are those its own conditions date, which the answer says.
                read.append(index)
            elif own is None and (dated := _own_date(snapshot, spec, measure)) is not None:
                # A count of a table's own rows (the subjects themselves) over a period the
                # question states on that table's own date (the day a subject enrolled):
                # the rows dated in it.
                read.append(index)
                notes.append(note("sense.own_date", measure=measure.label, column=dated))
            measures.append(measure)
            continue
        read.append(index)
        namesakes = [
            m
            for m in valid.values()
            if m.label == chosen.label and m.time_semantics not in (None, "unknown")
        ]
        kinds = {m.time_semantics for m in namesakes}
        if len(kinds) < 2:
            over = _over_a_period(snapshot, valid, chosen, spec)
            if over is not None:
                measure = measure.model_copy(update={"metric": over.id})
                notes.append(note("measure.namesake_period", metric=chosen.label))
            elif (cover := _covering(snapshot, valid, chosen, spec)) is not None:
                measure = measure.model_copy(update={"metric": cover.id})
                notes.append(
                    note(
                        "measure.covering_period",
                        metric=chosen.label,
                        first=str(table_cover(snapshot.table(chosen.table))[0] or ""),
                        other=cover.label,
                    )
                )
            elif (history := _history(snapshot, valid, chosen, spec)) is not None:
                measure = measure.model_copy(update={"metric": history.id})
                notes.append(
                    note("measure.history_period", metric=chosen.label, other=history.label)
                )
            read_from = valid.get(measure.metric or "", chosen)
            if (as_of := _past_from_current_state(snapshot, read_from, spec)) is not None:
                notes.append(
                    note("measure.last_activity_past", metric=read_from.label, as_of=str(as_of))
                )
            measures.append(measure)
            continue
        if spec.time_sense != "unstated":
            wanted = _SENSE[spec.time_sense]
            if wanted not in kinds:
                have = tuple(k for k in DEFAULT_ORDER if k in kinds)
                senses = {"sense": (wanted,), "have": have}
                return _refused(spec, "metric.sense_missing", senses, metric=chosen.label)
        else:
            wanted = next(k for k in DEFAULT_ORDER if k in kinds)
        if chosen.time_semantics != wanted:
            same = [m for m in namesakes if m.time_semantics == wanted]
            # The model's table first, when it has one of that sense; then the id's order.
            same.sort(key=lambda m: (m.table != chosen.table, m.id))
            chosen = same[0]
            measure = measure.model_copy(update={"metric": chosen.id})
        others = ", ".join(_SAID[k] for k in DEFAULT_ORDER if k in kinds and k != wanted)
        notes.append(
            note("metric.read_as", metric=chosen.label, sense=_SAID[wanted], others=others)
        )
        measures.append(measure)
    if happened:
        others = [m for i, m in enumerate(measures) if i not in happened]
        states = {_state_of_a_day(snapshot, dated_as or spec, m) for m in others} - {None}
        if not states or (False in states and dated_as is not None):
            # None of the figures is the state asked for, or one adds it up over days: the
            # question would be answered with what happened.
            sense = (_SENSE["day_state"],)
            label = spec.measures[happened[0]].label
            return _refused(spec, "sense.event_period", {"sense": sense}, measure=label)
    if spec.time_sense == "day_state" and spec.measures and not read:
        # A day's state asked of figures of no time (the subjects themselves): their rows as they
        # are now, the current state, said; not a refusal. Over a period or to date it stays one:
        # all of it would be answered as what happened then. Of a table kept by date (a row for
        # each tank and day) those are the rows of every day: which days are counted is said.
        figures = [i for i, m in enumerate(measures) if not m.derive] or [0]
        by_date = {i for i in figures if _by_date(snapshot, measures[i])}
        if as_now := [measures[i].label for i in figures if i not in by_date]:
            notes.append(note("sense.current_rows", measure=", ".join(as_now)))
        apart = [
            i
            for i in figures
            if any(days and any(days) for days in _days_kept(snapshot, spec, measures[i]).values())
            or (i in by_date and not _parted(snapshot, measures[i]))
        ]
        current = spec.model_copy(update={"time_sense": "unstated", "measures": measures})
        return SenseReading(current, tuple(notes), read=tuple(read), apart=tuple(apart))
    # A measure naming a metric the knowledge does not hold is no figure of no time: the
    # plan says the metric is unknown (a repair reads the question again), never refused
    # here for a sense of time.
    held = {m.id for m in snapshot.metrics}
    named_none = any(m.metric and m.metric not in held for m in spec.measures)
    if spec.time_sense != "unstated" and spec.measures and not read and not named_none:
        # A sense of time stated, and no figure has a time to read it by (a count of a table of no
        # time, figures made of others): read as all of it, "over the period" would be answered with
        # everything. Refused before either compiler; the plan's I1 is never reached by a question.
        # A spec of no figure at all (its breakdowns listed) has none to name: the plan says it does
        # not plan a sense of time there yet (plan.unplanned time_sense), a later path tries.
        named = [m.label for m in spec.measures if not m.derive] or [spec.measures[0].label]
        return _refused(spec, NO_TIME, measure=", ".join(named))
    apart = [
        i
        for i, m in enumerate(measures)
        if happened and (i in happened or not _parted(snapshot, m))
    ]
    return SenseReading(
        spec.model_copy(update={"measures": measures}),
        tuple(notes),
        read=tuple(read),
        apart=tuple(apart),
    )
