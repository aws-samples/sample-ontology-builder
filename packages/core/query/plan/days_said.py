"""The days a question says by its conditions (definition table days.said).

A question of no period is of the newest partition of a table that has one for each day: the state
now, or what happened on the latest day (D4). Of a table of what happened its conditions may say the
days all the same: June's, those from 1 June on, any but the 15th. On the newest partition alone
those rows are mostly none, and the answer a silent 0. So they are read where a row of those days
can be, as over a period of the same days (knowledge.sql.partition_pin): the partitions of the days
themselves, those a date's measured distance from its partition widens them to, or every one where
none was measured. Days of no first, or of no last, are cut at neither, and a condition that reads
anything beside the dates of its row cuts none.

Each figure says its days, the question's conditions for all of them. One that says none is of the
newest partition still, and is not read at once with one that does: another path's. A table that is
kept whole in each partition would be counted once for each of them: it stays on the newest.

Days its data has none of, after its newest or before its first, hold nothing that was counted: a
period of such days says so, and a 0 of them would say that nothing happened (past_the_data). They
are left to another path. Of days it holds some of, what was counted ends with its newest, which the
answer says as it does of a period.

Another table's rows may be asked of the question's days too ("the regulars of March among March's
rides"). A period is laid on their own date. Days said by conditions are the counted rows' alone,
whatever partitions either table has, and to read the others of every day would answer another
question (beside_days).
"""

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from functools import reduce

from core.knowledge.sql import _shifted, partition_pin
from core.query.plan.bound import (
    BoundColumn,
    BoundCompared,
    BoundCondition,
    BoundMeasure,
    BoundPredicate,
    BoundRowsIn,
    BoundSpec,
    BoundTable,
    BoundTree,
    SpecPath,
)
from core.query.plan.conditions import required
from core.query.plan.date_parts import (
    _chosen_by,
    _conditions_of,
    _dates_of,
    _leaves,
    _told,
    asks_days,
)
from core.query.plan.errors import Unsupported
from core.query.plan.expression import condition_columns
from core.query.plan.moments import moment_text, names_times
from core.query.plan.nodes import EveryPartition, Lagged, PartitionWindow
from core.query.plan.periods import (
    EVERY_DAY,
    Days,
    days_kept,
    join_days,
    meet_days,
    shifted_bucket,
)
from core.query.plan.resolve_fields import _of_one_day, _own_dates
from core.query.plan.resolve_tables import _is_time, bound_column
from core.query.spec import ColumnRef


@dataclass(frozen=True)
class Asked:
    """What a figure counts its rows by: its conditions, and those its number is chosen by."""

    source: SpecPath
    conditions: tuple[BoundCondition, ...]
    chosen: tuple[BoundCondition, ...] = ()


@dataclass(frozen=True)
class DaysSaid:
    """`partitions`: those the rows of the days said can be in. `ranges`: where the question's
    conditions say none, each figure's that do and read nothing else. The groups of a breakdown are
    of the rows any of them keeps (§2.3 rule 1's exception)."""

    partitions: PartitionWindow | EveryPartition
    ranges: tuple[tuple[BoundCondition, ...], ...] = ()


def asked_of(measures: Iterable[BoundMeasure]) -> tuple[Asked, ...]:
    """The figures, and the denominators they are divided by."""
    return tuple(
        Asked(
            m.source,
            _conditions_of(x),
            tuple(_chosen_by(x.expression)) if x.expression is not None else (),
        )
        for m in measures
        for x in (m, m.divided_by)
        if x is not None
    )


def days_said(spec: BoundSpec, figures: Sequence[Asked], *, bucketed: bool) -> DaysSaid | None:
    """The days the rows of a question of no period are said to be of; None: no condition says
    one, its table has no partitions of days of their own, or every one is read anyway (`bucketed`:
    a time bucket of its dates lays them out; one asked of the days by a part of them)."""
    table = spec.tables[0]
    if spec.period is not None or table.role != "event":
        return None
    asked = tuple(c for _, c in spec.filters)
    labels = tuple(c for d in spec.dimensions if d.labels for c, _ in d.labels.branches)
    own = tuple((*f.conditions, *f.chosen) for f in figures)
    _met_whole(
        [x for c in (*asked, *labels, *(c for f in own for c in f)) for x in _said(c, table)]
    )
    if not table.partition_keys or bucketed or asks_days(spec):
        return None
    if any(_says(c, table) for c in (*asked, *labels)):
        return DaysSaid(_partitions(table, [asked]))
    saying = [any(_says(c, table) for c in f) for f in own]
    if not any(saying):
        return None
    if not all(saying):
        raise Unsupported("plan.unplanned", field=figures[saying.index(False)].source)
    ranges = tuple(tuple(_of_days(f.conditions, table)) for f in figures)
    partitions = _partitions(table, [f.conditions for f in figures])
    return DaysSaid(partitions, ranges if all(ranges) else ())


def past_the_data(spec: BoundSpec, figures: Sequence[Asked]) -> SpecPath | None:
    """The first of the figures of a question of no period (of a list, the condition) whose days,
    as conditions say them, are all ones its table's data has none of; None: there is no such."""
    table = spec.tables[0]
    if spec.period is not None or table.role != "event" or not table.partition_keys:
        return None
    asked = tuple(c for _, c in spec.filters)
    listed = [Asked(at, ()) for at, _ in spec.filters[:1]]
    for f in figures or listed:
        kept = (*asked, *f.conditions)
        if any(_none_held(table, (*kept, *more)) for more in ((), *((c,) for c in f.chosen))):
            return f.source
    return None


def _none_held(table: BoundTable, conditions: Iterable[BoundCondition]) -> bool:
    """Whether days are said of a date of the table, and its data holds none of them."""
    of_days = _of_days(conditions, table)
    said = ((name, _days_of(of_days, name)) for name in _dates_of(table))
    return any(days and not meet_days(days, (_days_held(table, name),)) for name, days in said)


def _days_held(table: BoundTable, name: str) -> tuple[date, date]:
    """The first and the last day of a date its table's data can hold (date.min, date.max: not
    known): those of its partitions, as far before and after them as the date was measured to be.
    One never measured is taken for the day of its partition."""
    lag = None if name == table.partition_keys[0] else table.knowledge.partition_lag.get(name)
    before, after = (lag.min_days, lag.max_days) if lag is not None else (0, 0)
    first, last = table.earliest, table.newest
    return (
        date.min if first is None else _shifted(first, before),
        date.max if last is None else _shifted(last, after),
    )


def _counted_to(
    table: BoundTable, figures: Iterable[Iterable[BoundCondition]]
) -> tuple[date, date] | None:
    """Where the days said go on after the last the data holds: from the first of them to that
    one, which is what was counted. None: they do not, or have no last."""
    cut = []
    for f in figures:
        of_days = _of_days(f, table)
        for name in _dates_of(table):
            days, (first, last) = _days_of(of_days, name), _days_held(table, name)
            if days and last < days[-1][1] < date.max:
                cut.append((max(days[0][0], first), last))
    if not cut:
        return None
    start, end = min(c[0] for c in cut), max(c[1] for c in cut)
    return None if start == date.min else (start, end)


def beside_days(spec: BoundSpec, r: BoundRowsIn, own: BoundSpec, figures: Sequence[Asked]) -> bool:
    """Whether rows elsewhere are asked of the days of a question whose conditions say them of the
    rows it counts: what happened, or a state of each day, read of the question's days
    (RowsIn.within) and of none said of its own (`own` its rows, `figures` what they come to). Of
    things kept whole (a member, a code) it is asked which they are, and none of their days."""
    if spec.period is not None or r.period is not None or r.every_row or not r.mine:
        return False
    if r.other.role in ("dimension", "dictionary"):
        return False
    if not (_own_dates(r.other.knowledge) or r.other.partition_keys):
        return False
    return _days_named(spec, asked_of(spec.measures)) and not _days_named(own, figures)


def _days_named(spec: BoundSpec, figures: Iterable[Asked]) -> bool:
    """Whether a condition of the rows a table of what happened counts names their days: one of them
    all, of a breakdown's labels or of a figure."""
    table = spec.tables[0]
    labels = (c for d in spec.dimensions if d.labels for c, _ in d.labels.branches)
    own = (c for f in figures for c in (*f.conditions, *f.chosen))
    asked = (*(c for _, c in spec.filters), *labels, *own)
    return table.role == "event" and any(_says(c, table) for c in asked)


def _met_whole(dates: Iterable[BoundColumn]) -> None:
    """A date of what a row is a part of that is met on its newest partition alone is of that
    partition's rows, whichever days are asked: refused, as a period on it is."""
    for x in dates:
        if any(_of_one_day(j, ColumnRef(table=x.table.id, column=x.name)) for j in x.via):
            raise Unsupported("plan.unplanned", field=f"{x.table.id}.{x.name}")


def dates_said(conditions: Iterable[BoundCondition], table: BoundTable) -> list[BoundColumn]:
    """The dates of a table that conditions on its rows say days of, each once."""
    each = {x.name: x for c in conditions for x in _said(c, table) if x.table.id == table.id}
    return list(each.values())


def _says(c: BoundCondition, table: BoundTable) -> bool:
    """Whether a condition, or one in it, says a day."""
    return any(True for _ in _said(c, table))


def _said(c: BoundCondition, table: BoundTable) -> Iterator[BoundColumn]:
    """The dates whose days a condition, or one in it, says: each it compares with what is written,
    or parts of which it does that tell its days apart. A condition of two dates says something of
    the row, and one that asks only whether there is a date (null, or a blank text) no day."""
    for x in _leaves(c):
        written = isinstance(x, BoundPredicate) and any(v.strip() for v in x.values)
        read = list(condition_columns(x)) if written or isinstance(x, BoundCompared) else []
        if len({_date(y) for y in read}) == 1 and all(_when(y, table) for y in read):
            yield read[0]


def _date(x: BoundColumn) -> tuple[tuple[str, ...], str, str]:
    """The date a column is, or is a part of."""
    return tuple(j.id for j in x.via), x.table.id, _told(x) or x.name


def _when(x: BoundColumn, table: BoundTable) -> bool:
    """Whether a column is a date that says when a row of `table` happened: its own, or that of
    what happened that it is a part of (the order a line is of). The day a member joined is no
    time of what the member did."""
    if x.table.id != table.id and x.table.role != "event":
        return False
    name = _told(x) or x.name
    known = x.table.knowledge.columns
    return name in x.table.partition_keys or any(c.name == name and _is_time(c) for c in known)


def _of_days(conditions: Iterable[BoundCondition], table: BoundTable) -> list[BoundCondition]:
    """The conditions every row holds that say a day and read nothing but such dates."""
    return [
        c
        for c in required(conditions)
        if _says(c, table) and all(_when(x, table) for x in condition_columns(c))
    ]


# ======================================================================================
# The partitions a row of those days can be in
# ======================================================================================


@dataclass(frozen=True)
class _Read:
    """The partitions one figure's rows can be in (date.min, date.max: no first, no last)."""

    start: date = date.min
    end: date = date.max
    dates: tuple[Lagged, ...] = ()
    late: int = 0
    unmeasured: bool = False


def _partitions(
    table: BoundTable, figures: Iterable[Iterable[BoundCondition]]
) -> PartitionWindow | EveryPartition:
    """Those the rows any of these lists of conditions keeps can be in; every one where no day
    holds what each of them asks (its rows are none in whichever are read)."""
    figures = [tuple(f) for f in figures]
    reads = [r for f in figures if (r := _read(table, _of_days(f, table))) is not None] or [_Read()]
    counted = _counted_to(table, figures)
    start, end = min(r.start for r in reads), max(r.end for r in reads)
    if start == date.min and end == date.max:
        unmeasured = any(r.unmeasured for r in reads)
        return EveryPartition(table, "lag_unmeasured" if unmeasured else "series", counted)
    return PartitionWindow(
        bound_column(table.knowledge, table.partition_keys[0]),
        None if start == date.min else start,
        None if end == date.max else end,
        tuple({d.column.name: d for r in reads for d in r.dates}.values()),
        late=max(r.late for r in reads),
        counted=counted,
    )


def _read(table: BoundTable, conditions: list[BoundCondition]) -> _Read | None:
    """Those of the rows that hold every one of the conditions, each its own date's days met;
    None: no day is left of one."""
    key, found = table.partition_keys[0], _Read()
    for name in sorted(_dates_of(table)):
        days = _days_of(conditions, name)
        if not days:
            return None
        first, last = days[0][0], days[-1][1]
        if ((first, last),) == EVERY_DAY:
            continue
        pin = partition_pin(table.knowledge, key, [name], (first, last))
        if pin.start is None or pin.end is None:
            found = replace(found, unmeasured=True)
            continue
        lag = table.knowledge.partition_lag.get(name)
        found = _Read(
            max(found.start, pin.start),
            min(found.end, pin.end),
            found.dates
            if name == key
            else (*found.dates, Lagged(bound_column(table.knowledge, name), lag)),
            max(found.late, pin.late),
            found.unmeasured,
        )
    return found if found.start <= found.end else None


def _days_of(conditions: Iterable[BoundCondition], name: str) -> Days:
    """The days of a date that every one of some conditions keeps."""
    return reduce(meet_days, (_days_on(c, name) for c in conditions), EVERY_DAY)


def _days_on(c: BoundCondition, name: str) -> Days:
    """The days of a date of its own that a row a condition keeps can be on. (A complement's are
    mostly all: none is worked out.)"""
    if isinstance(c, BoundTree):
        each = [_days_on(x, name) for x in c.items]
        if c.kind == "all_of":
            return reduce(meet_days, each, EVERY_DAY)
        nothing: Days = ()
        return reduce(join_days, each, nothing) if c.kind == "any_of" else EVERY_DAY
    if (
        not isinstance(c, BoundPredicate)
        or c.column.via
        or name
        not in (
            c.column.name,
            _told(c.column),
        )
    ):
        return EVERY_DAY
    return _days_written(c) if c.column.name == name else _days_of_months(c)


def _days_of_months(p: BoundPredicate) -> Days:
    """The days a condition on the year and month of a date keeps: every one of any other part."""
    if not p.column.name.endswith(".year_month") or p.op not in ("=", "in", "between"):
        return EVERY_DAY
    firsts = [date.fromisoformat(f"{v.strip()}-01") for v in p.values]
    spans = [(d, shifted_bucket(d, "month", 1) - timedelta(days=1)) for d in firsts]
    if p.op == "between":
        spans = [(spans[0][0], spans[-1][1])] if firsts[0] <= firsts[-1] else []
    nothing: Days = ()
    return reduce(join_days, ((s,) for s in spans), nothing)


_BOUNDS = frozenset({"=", "in", "between", "<", "<=", ">", ">="})


def _days_written(p: BoundPredicate) -> Days:
    """The days a condition on a date keeps, a time of day as some of its day: every one where its
    values are no days as the column writes them, or it names none (like)."""
    moments = [_moment(p.column, v) for v in p.values]
    written = [m for m in moments if m is not None]
    if p.op not in _BOUNDS or len(written) != len(moments):
        return EVERY_DAY
    op = p.op
    if names_times(op, p.values) and (op == ">" or (op == "<" and written[0].time() != time.min)):
        op += "="  # some of the day is before its time, and some after
    kept = days_kept(op, [m.date() for m in written])
    return EVERY_DAY if kept is None else kept


def _moment(column: BoundColumn, value: str) -> datetime | None:
    """A day or a time written in a condition, as the column is compared with it; None where that
    is as a text, of a column that writes no days (a partition of each month)."""
    if column.text and column.form is None:
        return None
    try:
        return datetime.fromisoformat(moment_text(value))
    except ValueError:
        return None
