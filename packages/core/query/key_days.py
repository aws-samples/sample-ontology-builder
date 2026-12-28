"""A condition that fixes a table's dated partition key to its days is the figures' day (D4a): read
as the question's period on the key, never ANDed with the newest partition a table is read on when
no period is asked. ANDed, the two literals contradict and the figure is 0, silently. Of a daily
snapshot (the day's state) or of an event table (the day's events) alike.

One decision, read at the plan compiler's entry (compile_plan): `=` or
`between` on a dated partition key, in a question of no period, becomes the period of
those days on the key; the condition goes. A condition of one figure is lifted only when
every figure of the question carries it (each figure's day is then the question's). With
a period asked, an event table's key condition narrows the period's rows as any does; a
snapshot's would meet the one day the period's figure reads (D5): refused. Any other key
condition with no period (a list of days, a day for some figures) cannot be said as a
period. Of what happened it is left to the plan, which reads each figure on the days its
conditions say (plan/days_said.py); a snapshot's would meet the newest pin: refused, with
what to write.

So are the days from one to another that the question's conditions keep of one date of the rows
it counts, however they are written (`>= 1 June` and `< 1 July`). A period says more than which
rows are kept, and all of it was lost, silently: the month before the first is read for its
change, a day the data does not hold is no 0, a calendar runs to the days' end, a snapshot is
read on its days, and the rows of another table asked of the question's days are read on them
(_spanned).
"""

import re
from collections.abc import Iterable, Iterator, Mapping
from datetime import date
from typing import TYPE_CHECKING

from pydantic import BaseModel

from core.knowledge.days import clock_column, day_of
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.knowledge.sql import date_form
from core.query.spec import (
    ColumnRef,
    Condition,
    ConditionTree,
    InnerQuery,
    Measure,
    OneRow,
    Period,
    QuerySpec,
)

if TYPE_CHECKING:
    from core.query.plan.periods import Days

CODE = "period.key_condition"


class KeyConditionRefused(ValueError):
    """A dated partition key fixed by a condition no period can say."""

    code = CODE


def _on_key(snapshot: KnowledgeSnapshot, c: Condition) -> TableKnowledge | None:
    table = next((t for t in snapshot.tables if t.id == c.table), None)
    if table is None or not table.temporal_partition_keys:
        return None
    return table if c.column == table.temporal_partition_keys[0] else None


def _fixing(c: Condition) -> bool:
    """A condition that fixes the key to days: no other partition can meet it."""
    return c.op in ("=", "in", "between")


def _days(c: Condition) -> tuple[date, date] | None:
    """The days a key condition fixes, as a period's start and end (None: no period)."""
    values = c.value if isinstance(c.value, list) else [c.value]
    days = [day_of(str(v)) for v in values]
    if any(d is None for d in days):
        return None
    if c.op in ("=", "in") and len(days) == 1:
        return days[0], days[0]  # type: ignore[return-value]
    if c.op == "between" and len(days) == 2 and days[0] <= days[1]:  # type: ignore[operator]
        return days[0], days[1]  # type: ignore[return-value]
    return None


def _refuse(c: Condition, why: str) -> KeyConditionRefused:
    return KeyConditionRefused(
        f"{c.table}.{c.column}은(는) 날짜로 나뉜 파티션의 기준일입니다: {why}"
        " 기준일은 조건이 아니라 period(start·end, column은 그 기준일)로 적으세요."
    )


def _refuse_text(c: Condition, why: str) -> KeyConditionRefused:
    return KeyConditionRefused(
        f"{c.table}.{c.column}은(는) 문자로 저장된 시각 컬럼입니다: {why}"
        " 날짜는 조건이 아니라 period(start·end, column은 이 컬럼)로 적으세요."
    )


def as_period(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> QuerySpec:
    """The spec with a dated partition key's day written as a condition read as its
    period (the question asks no period); so too of the inner query it is over, which
    reads its own rows by its own period. And the days written as a condition on a
    time column stored as text (_text_days), or by any of its conditions, from one to
    another (_spanned)."""
    if spec.over is None:
        return _spanned(snapshot, _dated(snapshot, spec))
    inner = _dated(snapshot, spec.over)
    if not _asks_days(spec):  # its period is that of the rows it is over too
        inner = _spanned(snapshot, inner)
    return _dated(snapshot, spec.model_copy(update={"over": inner}))


def days_read(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> QuerySpec:
    """The spec as the plan reads its days (as_period); as it is written where the plan refuses
    them, which is the plan's to say."""
    try:
        return as_period(snapshot, spec)
    except KeyConditionRefused:
        return spec


def _dated[Q: (QuerySpec, InnerQuery)](snapshot: KnowledgeSnapshot, spec: Q) -> Q:
    """One question, asked itself or asked over, with the days its conditions fix as its period."""
    fixed = [c for c in _own(_flat(spec).filters) if _on_key(snapshot, c) and _fixing(c)]
    if fixed and all(c in _asked(spec.filters) for c in fixed):
        spec = _spanned(snapshot, spec)  # all it says of the key, where several conditions do
    flat = _flat(spec)
    read = _text_days(snapshot, _lifted(snapshot, flat))
    return spec if read is flat else read  # written as it was, where nothing was read so


def _flat[Q: (QuerySpec, InnerQuery)](spec: Q) -> Q:
    """The spec with each all_of at the top of its conditions (the question's, a figure's
    own) written as its conditions, each its own: the same rows kept (every row holds each),
    so that a key's day or a text time's days written inside one is read as one written
    alone. Alternatives (any_of) and complements (none_of) stay as they are: no row is held
    to a condition inside them."""

    def flat(items: list[Condition | ConditionTree]) -> list[Condition | ConditionTree]:
        found: list[Condition | ConditionTree] = []
        for c in items:
            found += flat(c.all_of) if isinstance(c, ConditionTree) and c.all_of else [c]
        return found

    def nested(items: list[Condition | ConditionTree]) -> bool:
        return any(isinstance(c, ConditionTree) and c.all_of for c in items)

    if not nested(spec.filters) and not any(nested(m.filters) for m in spec.measures):
        return spec
    measures = [
        m.model_copy(update={"filters": flat(m.filters)}) if nested(m.filters) else m
        for m in spec.measures
    ]
    return spec.model_copy(update={"filters": flat(spec.filters), "measures": measures})


def _own(items: list[Condition | ConditionTree] | list[Condition]) -> list[Condition]:
    """A list's conditions on a column itself (none inside a tree: no row is held to one
    inside an alternative or a complement)."""
    return [c for c in items if isinstance(c, Condition)]


# A literal's time of day: after the date, by a space or a T; its seconds, their
# fraction, and its zone (Z, an offset, or none).
_TIME = re.compile(
    r"^\d{4}-\d{2}-\d{2}([ T])(\d{2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?(Z|[+-]\d{2}:?\d{2})?$"
)


def _text_time(snapshot: KnowledgeSnapshot, c: Condition) -> ColumnKnowledge | None:
    """The column of a condition when it is a time column (role time) held as text: its
    values compared as strings, not as instants (2026-07-31T04:58:44.921Z)."""
    table = next((t for t in snapshot.tables if t.id == c.table), None)
    column = next((x for x in table.columns if x.name == c.column), None) if table else None
    if column is None or column.role != "time":
        return None
    kind = column.type.lower()
    return column if kind.startswith(("string", "varchar", "char")) else None


def _whole_days(c: Condition) -> tuple[date, date] | None:
    """The days a condition on such a column holds whole, exactly: a day, a day's list of
    one, or days between, written as dates or from the first moment of the first day
    (00:00, 00:00:00) to the last moment of the last (23:59:59, 23:59:59.999); None
    otherwise: a time of day is the instant it says, never widened to its day
    (00:00:30 .. 23:59:00 read as the day would count rows outside it)."""
    values = [str(v) for v in (c.value if isinstance(c.value, list) else [c.value])]
    days = _days(c)
    if days is None:
        return None
    times = [_TIME.match(v) for v in values]
    if c.op in ("=", "in"):
        return days if times[0] is None else None
    if any(m is None and len(v) not in (8, 10) for m, v in zip(times, values, strict=True)):
        return None  # a time without marks (20260731220000) is no day alone: the plan compares it
    start, end = times
    return days if _first_moment(start) and _last_moment(end) else None


def _first_moment(m: re.Match[str] | None) -> bool:
    if m is None:
        return True
    hour, minute, second, fraction = m.group(2), m.group(3), m.group(4), m.group(5)
    zero = not (fraction or "").strip("0")
    return (hour, minute) == ("00", "00") and (second or "00") == "00" and zero


def _last_moment(m: re.Match[str] | None) -> bool:
    if m is None:
        return True
    hour, minute, second, fraction = m.group(2), m.group(3), m.group(4), m.group(5)
    return (hour, minute, second) == ("23", "59", "59") and not (fraction or "").strip("9")


def _values(c: Condition) -> list[str]:
    return [str(v) for v in (c.value if isinstance(c.value, list) else [c.value])]


def _offset(value: object) -> bool:
    """Whether a literal or a stored value writes its time with an offset from UTC."""
    m = _TIME.match(str(value))
    return m is not None and bool(m.group(6)) and m.group(6) != "Z"


def _text_days[Q: (QuerySpec, InnerQuery)](snapshot: KnowledgeSnapshot, spec: Q) -> Q:
    """A question of no period whose days a condition writes on a time column held as text
    (createtime between '2026-07-31 00:00:00' and '… 23:59:59' over values written
    2026-07-31T04:58:44.921Z; as strings, ' ' < 'T', no row): those days are its period on that
    column, which the plan reads by its dates. Only whole days are, written in UTC: a time of day
    keeps its exact bounds and a day given with an offset is that zone's, both compared by the plan
    as instants moved to UTC (lower_values._text_instants), never widened nor its zone dropped. A
    condition over values stored with an offset is refused with what to write."""
    texts = [
        (c, column)
        for c in _own(spec.filters)
        if c.op in ("=", "in", "between", ">", ">=", "<", "<=")
        and (column := _text_time(snapshot, c)) is not None
        and all(day_of(str(v)) for v in (c.value if isinstance(c.value, list) else [c.value]))
    ]
    if not texts:
        return spec
    fixing = [(c, column) for c, column in texts if _fixing(c)]
    # A day written as a date alone the plan reads by its rows' days already (and an ISO
    # day's text as the text it is, so a partition prunes): only one written with its
    # times of day, the whole of each day, is lifted.
    timed = [
        (c, column)
        for c, column in fixing
        if any(_TIME.match(str(v)) for v in (c.value if isinstance(c.value, list) else [c.value]))
    ]
    # A day given with an offset from UTC is that zone's day, not UTC's: left to the
    # plan, which compares its instants moved to UTC.
    if (
        len(timed) == 1
        and spec.period is None
        and not any(_offset(v) for v in _values(timed[0][0]))
        and (days := _whole_days(timed[0][0]))
    ):
        c = timed[0][0]
        start, end = days
        return spec.model_copy(
            update={
                "filters": [f for f in spec.filters if f != c],
                "period": Period(
                    start=start,
                    end=end,
                    column=ColumnRef(table=c.table, column=c.column, via=c.via),
                ),
            }
        )
    for c, column in texts:
        if any(_offset(v) for v in column.values):
            raise _refuse_text(
                c,
                "이 컬럼의 시각은 UTC가 아닌 시차로 저장되어 시각끼리 견줄 수 없습니다. 하루 "
                "단위 period로 적으세요.",
            )
    # Any other time of day stays as written: the plan compares it as an instant
    # (lower_values._text_instants), its bounds exact.
    return spec


def _happened(snapshot: KnowledgeSnapshot, c: Condition) -> bool:
    """Whether a key condition fixes the days of what happened, which the plan reads it on."""
    table = _on_key(snapshot, c)
    return table is not None and table.role == "event" and all(day_of(v) for v in _values(c))


def _said_by_all(
    keyed: list[Condition], own: list[list[Condition]]
) -> tuple[Condition, tuple[date, date]]:
    """The one condition that fixes the key for every figure, and its days."""
    if any(own):
        # A figure's own day is the question's only when every figure says the same day.
        said = {tuple(c.model_dump_json() for c in cs) for cs in own}
        if any(not cs for cs in own) or len(said) > 1:
            first = next(c for cs in own for c in cs)
            raise _refuse(first, "한 수치에만 붙은 기준일은 다른 수치의 기준일과 섞입니다.")
        keyed = keyed + own[0]
    if len(keyed) != 1:
        raise _refuse(keyed[0], "기준일 조건이 여럿입니다.")
    days = _days(keyed[0])
    if days is None:
        raise _refuse(keyed[0], "하루(=) 또는 이어진 날들(between)이 아닙니다.")
    return keyed[0], days


def _lifted[Q: (QuerySpec, InnerQuery)](snapshot: KnowledgeSnapshot, spec: Q) -> Q:
    keyed = [c for c in _own(spec.filters) if _on_key(snapshot, c) and _fixing(c)]
    own = [
        [c for c in _own(m.filters) if _on_key(snapshot, c) and _fixing(c)]
        for m in spec.measures
        if m.labels is None  # a group's label is no figure of a day
    ]
    if not keyed and not any(own):
        return spec
    if spec.period is not None:
        first = (keyed or [c for cs in own for c in cs])[0]
        table = _on_key(snapshot, first)
        if table is not None and table.role == "snapshot":
            raise _refuse(first, "질문의 기간이 고른 하루와 이 기준일이 서로 맞지 않습니다.")
        return spec
    try:
        c, (start, end) = _said_by_all(keyed, own)
    except KeyConditionRefused:
        if all(_happened(snapshot, c) for c in (*keyed, *(c for cs in own for c in cs))):
            return spec
        raise
    measures: list[Measure] = [
        m.model_copy(update={"filters": [f for f in m.filters if f != c]}) for m in spec.measures
    ]
    return spec.model_copy(
        update={
            "filters": [f for f in spec.filters if f != c],
            "measures": measures,
            "period": Period(
                start=start, end=end, column=ColumnRef(table=c.table, column=c.column, via=c.via)
            ),
        }
    )


# ======================================================================================
# The days from one to another a question's conditions keep of one date (definition table
# days.period)
# ======================================================================================

# Whether each value of a condition is its day's first moment, or its last, where it keeps whole
# days: from 1 June 00:00 on is all of the 1st, and before 1 July 00:00 all of 30 June.
_FROM_FIRST = {">=": (True,), "<": (True,), "between": (True, False), "<=": (False,), ">": (False,)}


def _spanned[Q: (QuerySpec, InnerQuery)](snapshot: KnowledgeSnapshot, spec: Q) -> Q:
    """A question that says its days by its conditions alone, from one to another of one date of
    the rows it counts, as of the period of those days on that date.

    The date is the rows' own, the only one a condition of the question says a day of, and the one
    their table's data is of (clock_column): no member was born in 1950, and that the data begins
    in 2026 makes the 0 no less one. Of a daily snapshot it is its day alone: those who joined in
    June, of the members there are now, are no members of June (D4). So it is of any table kept
    whole in each partition, but what happened. A figure of another table is no part of it, whose
    own date the period would be laid on too; nor is one of a metric of another date. What one
    figure alone is held to is its own (§2.3 rule 1), and so are days with no first or no last.
    One row of each thing, the last by that date, is of the days once it is picked: a period of
    them has another reading beside (cond.one_row). And the days a definition placed says are no
    days of the question: they tell whose rows are counted, before the first of its days too."""
    if _asks_days(spec) or (counted := _rows_of(snapshot, spec)) is None:
        return spec
    table, of_metrics = counted
    dates = {c.name: c for c in table.columns if _is_date(c)}
    asked = _asked(spec.filters)
    said = [c for c in _each(asked, placed=False) if _says_a_day(c, table, dates)]
    names = {c.column for c in said}
    alone = [c for c in _own(asked) if c in said]
    if len(names) != 1 or not of_metrics <= names or len(alone) != len(said):
        return spec  # another date, or a day inside an any_of
    column = dates[said[0].column]
    keys = table.temporal_partition_keys
    if column.name not in (*keys[:1], clock_column(snapshot.metrics, table)):
        return spec
    if (table.id, column.name) in _picked_by(spec):
        return spec
    if keys and column.name != keys[0] and table.role != "event":
        return spec
    if (
        keys
        and table.role != "event"
        and any(_says_a_day(c, table, dates) for m in spec.measures for c in _each(m.filters))
    ):
        return spec  # one figure's day beside the question's: neither is the other's
    calendars = {(d.table, d.column) for d in spec.dimensions if d.time_grain and d.fill}
    if isinstance(spec, InnerQuery) and calendars - {(table.id, column.name)}:
        return spec  # a calendar of another date is not laid out in an inner question of a period
    if (days := _from_to(_kept(table, column, c) for c in said)) is None:
        return spec
    on = ColumnRef(table=table.id, column=column.name)
    return spec.model_copy(
        update={
            "filters": [f for f in asked if f not in said],
            "period": Period(start=days[0], end=days[1], column=on),
        }
    )


def _asked(items: Iterable[Condition | ConditionTree]) -> list[Condition | ConditionTree]:
    """The conditions every row is held to, those of an all_of each its own (_flat), but the ones a
    definition was placed as: they stay together, as the definition's."""
    found: list[Condition | ConditionTree] = []
    for c in items:
        if isinstance(c, ConditionTree) and c.all_of and c.held is None:
            found += _asked(c.all_of)
        else:
            found.append(c)
    return found


def _asks_days(spec: QuerySpec | InnerQuery) -> bool:
    """Whether a question says its days otherwise than by conditions: a period, one found later,
    or days that stand to each row's, to another table's rows or to a step before."""
    said = ("period", "period_relative", "windows", "during", "funnel")
    return any(getattr(spec, name, None) for name in said) or any(m.window for m in spec.measures)


def _rows_of(
    snapshot: KnowledgeSnapshot, spec: QuerySpec | InnerQuery
) -> tuple[TableKnowledge, set[str]] | None:
    """The one table whose rows a question counts, what each figure is divided by too, and the
    dates its metrics are of; of no figure, the one whose rows it lists. None: several, or one the
    knowledge does not hold."""
    metrics = {m.id: m for m in snapshot.metrics}
    figures = [m for m in spec.measures if m.derive is None and m.labels is None]
    tables, dates = {m.table for m in figures if not m.metric}, set[str]()
    named = {i for m in figures for i in (m.metric, m.divide_by) if i}
    named |= {d for i in named if i in metrics and (d := metrics[i].divide_by)}
    for name in named:
        if (metric := metrics.get(name)) is None:
            return None
        tables.add(metric.table)
        dates |= {metric.time_column} if metric.time_column else set()
    if not spec.measures:
        source = getattr(spec, "records_from", None)
        tables = {source.table} if source is not None else {d.table for d in spec.dimensions}
    found = [t for t in snapshot.tables if t.id in tables]
    return (found[0], dates) if len(tables) == len(found) == 1 else None


def _picked_by(node: object) -> Iterator[tuple[str, str]]:
    """The dates (table and name) a question keeps the last row of each thing by, wherever it does,
    but those of its state at the end of the period."""
    if isinstance(node, OneRow) and node.by is not None and not node.as_of:
        yield from ((node.table, name) for name in (node.by, *(o.column for o in node.then)))
    if isinstance(node, BaseModel):
        for name in type(node).model_fields:
            yield from _picked_by(getattr(node, name))
    elif isinstance(node, list):
        for one in node:
            yield from _picked_by(one)


def _is_date(column: ColumnKnowledge) -> bool:
    """Whether a column holds days or times: a DATE, a TIMESTAMP, or a text the knowledge says is
    one."""
    kind = column.type.lower()
    if kind.startswith(("date", "timestamp")):
        return True
    return column.role == "time" and kind.startswith(("string", "varchar", "char"))


def _each(
    items: Iterable[Condition | ConditionTree], *, placed: bool = True
) -> Iterator[Condition]:
    """The conditions on a column, those inside a tree too; and those a definition was placed as,
    where `placed`."""
    for c in items:
        if isinstance(c, Condition):
            yield c
        elif placed or c.held is None:
            yield from _each([*c.all_of, *c.any_of, *c.none_of], placed=placed)


def _says_a_day(c: Condition, table: TableKnowledge, dates: Mapping[str, ColumnKnowledge]) -> bool:
    """Whether a condition compares a date of the table's own with a day that is written."""
    own = c.table == table.id and c.column in dates and not c.via
    return own and any(day_of(v) is not None for v in _values(c))


def _kept(table: TableKnowledge, column: ColumnKnowledge, c: Condition) -> Days | None:
    """The days a condition keeps every row of; None: it keeps some of a day (one from 9 o'clock
    on; one through 23:59:59 of times that say less than a second), days named one by one, or no
    days that can be told (a pattern, a text whose form is not known, another zone's day)."""
    from core.query.plan.periods import days_kept

    values = _values(c)
    days = [d for v in values if (d := day_of(v)) is not None]
    if len(days) != len(values) or any(map(_offset, values)):
        return None
    if c.op not in (*_FROM_FIRST, "=", "in") or (c.op == "in" and len(set(days)) > 1):
        return None
    dated = column.type.lower().startswith(("date", "timestamp"))
    form = None if dated else date_form(table, column)
    if not dated and (form is None or (form == "iso_or_compact" and any(column.values))):
        return None
    times = [_TIME.match(v) for v in values]
    alone = [m is None and len(v) in (8, 10) for m, v in zip(times, values, strict=True)]
    if not all(alone):
        ends = _FROM_FIRST.get(c.op, ())
        if len(ends) != len(values):
            return None
        for day_alone, m, first in zip(alone, times, ends, strict=True):
            through = not column.type.lower().startswith("timestamp") and m and _last_moment(m)
            if not (day_alone or (m and _first_moment(m) if first else through)):
                return None
    return days_kept(c.op, days)


def _from_to(kept: Iterable[Days | None]) -> tuple[date, date] | None:
    """The first and the last of the days each of them keeps, where those are all the days from
    one to the other."""
    from core.query.plan.periods import EVERY_DAY, meet_days

    days = EVERY_DAY
    for one in kept:
        if one is None:
            return None
        days = meet_days(days, one)
    if len(days) != 1 or days[0][0] == date.min or days[0][1] == date.max:
        return None
    return days[0]
