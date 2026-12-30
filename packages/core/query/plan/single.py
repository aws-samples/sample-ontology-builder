"""The single-table shape: BoundSpec -> LogicalPlan, a pure function.

One counted table and the parents its columns are read through (N:1 joins); its rules,
the question's conditions and its period; the measures by the breakdown; ranked, cut and
shown. What the rows are read over is decided here once:

- the partitions: a period on the partition key is its own pruning; a period on another
  date reads every partition (a value is never changed by pruning); no period reads the
  newest partition, unless a time bucket of the table reads its series in full, or the
  conditions say the days its rows happened on (days_said.py), read as a period's are;
- a snapshot's days: newest, within the period, or each; a count reads one day per
  bucket (LastPer), never adds its days up;
- each figure's period is on its own time dimension: one row filter when they share it,
  each inside its own aggregate when they do not.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from itertools import pairwise
from typing import Literal

from core.knowledge.model import RowIdentity
from core.knowledge.row_identity import row_identity_of
from core.knowledge.sql import partition_pin
from core.query.plan.bound import (
    BoundApplied,
    BoundArithmetic,
    BoundBetween,
    BoundCase,
    BoundColumn,
    BoundComing,
    BoundCondition,
    BoundDerived,
    BoundDimension,
    BoundElapsed,
    BoundGroupLabel,
    BoundHaving,
    BoundJoin,
    BoundLabels,
    BoundMeasure,
    BoundOneRow,
    BoundPeriod,
    BoundPoint,
    BoundPredicate,
    BoundRounded,
    BoundRowsIn,
    BoundRule,
    BoundSpec,
    BoundSquareRoot,
    BoundTable,
    BoundWindow,
    SpecPath,
    TimedMeasure,
    keeps_its_own,
)
from core.query.plan.conditions import required
from core.query.plan.date_parts import asks_days, day_conditions, elsewhere_asks_days
from core.query.plan.days_said import (
    Asked,
    DaysSaid,
    asked_of,
    beside_days,
    days_said,
    past_the_data,
)
from core.query.plan.errors import PlanBug, ResolveError, Unsupported
from core.query.plan.expression import (
    as_given,
    columns_of,
    condition_columns,
    expression_one_rows,
    number_of,
    one_rows_in,
    sql_type_of,
)
from core.query.plan.median import median_type
from core.query.plan.near import nearby
from core.query.plan.nodes import (
    NOT_SNAPSHOT,
    AggMeasure,
    Aggregate,
    AnyFigure,
    AnyInPeriod,
    DaySelection,
    Each,
    Elapsed,
    Empty,
    EveryPartition,
    Filter,
    Gaps,
    GrainKey,
    InnerRows,
    InPeriod,
    InRanges,
    InWindow,
    JoinN1,
    JoinPeriods,
    Lagged,
    LastPer,
    Limit,
    Newest,
    Output,
    PartitionWindow,
    Pick,
    Pin,
    Plan,
    PointAt,
    Project,
    Ratio,
    RowMarks,
    Scan,
    SemiJoin,
    Sort,
    SortKey,
    TimedAgg,
    TimelessAgg,
    TotalOrder,
    Within,
    walk,
)
from core.query.plan.periods import bucket_start
from core.query.plan.resolve_fields import _states_of_the_rows_days
from core.query.plan.resolve_tables import bound_column, other_identifier
from core.query.plan.thing_rows import asked_of_things, with_things
from core.query.spec import ROWS_SHOWN, SPREADS

_ADDING = frozenset({"sum", "count", "count_distinct"})
_SQL_TYPES = {
    "string": "VARCHAR",
    "varchar": "VARCHAR",
    "char": "VARCHAR",
    "double": "DOUBLE",
    "float": "REAL",
    "real": "REAL",
    "bigint": "BIGINT",
    "int": "INTEGER",
    "integer": "INTEGER",
    "smallint": "SMALLINT",
    "tinyint": "TINYINT",
    "boolean": "BOOLEAN",
    "date": "DATE",
    "timestamp": "TIMESTAMP",
}


def who_type(column: BoundColumn) -> str:
    """The type of who a row is by `column` (id.per_group): the column's, where the other
    identifier is of it too, else text."""
    found = row_identity_of(column.table.knowledge, column.name)
    other = next(
        (c.type for c in column.table.knowledge.columns if found and c.name == found.instead), None
    )
    mine = sql_type(column.type)
    return mine if other is not None and sql_type(other) == mine else "VARCHAR"


def sql_type(knowledge_type: str) -> str:
    kind = knowledge_type.lower()
    base = kind.split("(")[0].strip()
    if base in _SQL_TYPES:
        return _SQL_TYPES[base]
    if base.startswith(("varchar", "char")):
        return "VARCHAR"
    return knowledge_type.upper()


def _measure_type(m: BoundMeasure) -> str:
    if m.divided_by is not None or m.agg == "avg" or m.agg in SPREADS:
        return "DOUBLE"
    if m.agg in ("count", "count_distinct"):
        return "BIGINT"
    if m.agg == "list":
        return "VARCHAR"
    if m.agg == "median":
        typed = median_type(_value_type(m))
        assert typed is not None, m.label  # refused before planning (median.scale)
        return typed
    target = _value_type(m)
    if m.agg == "sum":
        if target in ("INTEGER", "SMALLINT", "TINYINT"):
            return "BIGINT"
        decimal = re.fullmatch(r"DECIMAL\s*\(\s*\d+\s*,\s*(\d+)\s*\)", target)
        if decimal:
            # SUM keeps the scale, but its total can outgrow any one input value.
            return f"DECIMAL(38,{decimal[1]})"
        if re.fullmatch(r"DECIMAL(?:\s*\(\s*\d+\s*\))?", target):
            return "DECIMAL(38,0)"
    return target


def _value_type(m: BoundMeasure) -> str:
    """The SQL type of what the measure reads of each row."""
    if m.gap is not None:
        return "DOUBLE"
    if m.between is not None:
        return "BIGINT"  # whole days, hours or minutes
    if (made := number_of(m)) is not None:
        return sql_type_of(made, m.label)
    if m.target is None:  # every other figure reads a column (resolve: measure.needs_column)
        raise PlanBug("bug.no_target", measure=m.label)
    return sql_type(m.target.type)


def _figures(spec: BoundSpec) -> list[BoundMeasure]:
    """The measures and the denominators they are divided by."""
    return [x for m in spec.measures for x in (m, m.divided_by) if x is not None]


def _bucket_column(d: BoundDimension, figures: list[BoundMeasure]) -> BoundColumn:
    """The date a time bucket of the counted table reads its figures along: a metric's
    own date (§2.3), else the bucket's own column. Figures of different own dates meet
    on the bucket only apart (drill-across)."""
    if not d.axis or not figures:
        return d.column
    along = {(m.own_date or d.column).name: (m.own_date or d.column) for m in figures}
    if len(along) > 1:
        raise Unsupported("plan.unplanned", field=f"dimensions[{d.index}]")
    return next(iter(along.values()))


def _chains(
    spec: BoundSpec, keys: list[GrainKey], beside: Sequence[BoundColumn] = ()
) -> list[tuple[BoundJoin, ...]]:
    """Each chain of joins the plan reads through (that of the columns `beside` too), and every
    chain before it, in the order they are first needed; one a reference is read by for several
    (JoinEvidence.one_of) as that reference has it, whichever of those of one chain comes
    first."""
    columns: list[BoundColumn] = [k.column for k in keys if k.labels is None] + [*beside]
    for k in keys:
        if k.labels is not None:
            columns += [x for c, _ in k.labels.branches for x in condition_columns(c)]
    for _, p in spec.filters:
        columns += condition_columns(p)
    presences = [
        *spec.rows_in,
        *(r for m in _figures(spec) for r in m.rows_in),
        *(d.rows_in for d in spec.dimensions if d.rows_in is not None),
    ]
    for r in presences:
        # Whose the row is, where the one it belongs to says it (rows_in.made).
        columns += r.mine
        # The row's date a period later or a range of days is read from.
        for step in (r.later, r.span):
            if step is not None:
                columns.append(step.of)
    windows = [*spec.windows, *(m.window for m in _figures(spec) if m.window is not None)]
    points = [w.anchor for w in windows]
    for m in _figures(spec):
        columns += [x for p in (*m.metric_filters, *m.filters) for x in condition_columns(p)]
        if m.target is not None:
            columns.append(m.target)
        if m.expression is not None:
            columns += columns_of(m.expression)
        if m.between is not None:
            points += [m.between.start, m.between.end]
    columns += [w.column for w in windows]
    # A date the row reaches N:1 (one picked is read in its own subquery).
    columns += [p.column for p in points if p.rows is None]
    if spec.during is not None:
        # The row's own date a period holds it by (its column, or one it reaches N:1).
        columns.append(spec.during.inside.own)
    # The date the question's period is on, when of the row each belongs to (period.parent).
    columns += _period_times(spec)
    found: list[tuple[BoundJoin, ...]] = []
    for c in columns:
        if c.via and c.via[0].id == "during":
            continue  # a period's column, reached through its JoinPeriods (during)
        for n in range(1, len(c.via) + 1):
            chain = c.via[:n]
            if chain not in found:
                found.append(chain)
            elif chain[-1].evidence.one_of is not None:
                found[found.index(chain)] = chain
    return found


# Which rows of a table are the one kept of their thing, by the joins it is reached through.
type _Picked = dict[tuple[str, ...], tuple[BoundOneRow, ...]]


def _picked(spec: BoundSpec, keys: list[GrainKey], figures: Sequence[BoundMeasure] = ()) -> _Picked:
    """The rows kept one of each thing (definition table cond.one_row) that a condition of the
    question, a label of `keys`, or a figure of it (or of `figures`) asks of its rows: each once
    however often it is asked."""
    asked = [x for _, c in spec.filters for x in one_rows_in(c)]
    for k in keys:
        if k.labels is not None:
            asked += [x for c, _ in k.labels.branches for x in one_rows_in(c)]
    for m in (*_figures(spec), *figures):
        asked += [x for c in (*m.metric_filters, *m.filters) for x in one_rows_in(c)]
        if m.expression is not None:
            asked += expression_one_rows(m.expression)
    found: _Picked = {}
    for x in (x for x in asked if not x.every):
        there = tuple(j.id for j in x.via)
        found[there] = tuple(dict.fromkeys((*found.get(there, ()), x.mark())))
    return found


def _joined(rows: Plan, chain: tuple[BoundJoin, ...], picked: _Picked) -> JoinN1:
    if chain[-1].of_one_day:
        # The rows of every other day would be of no parent, and nothing would say so.
        raise Unsupported("plan.unplanned", field=chain[-1].parent.id)
    picks = picked.get(tuple(j.id for j in chain), ())
    return JoinN1(input=rows, via=chain, picks=picks, rules=picks[0].rules if picks else ())


def _ruled(rows: Plan, rules: Sequence[BoundRule]) -> Plan:
    for rule in rules:
        rows = Filter(input=rows, predicate=rule, scope="rule", hidden=rule.hidden)
    return rows


def _period_times(spec: BoundSpec) -> list[BoundColumn]:
    """The distinct time dimensions the period is read on."""
    period = spec.period
    if period is None:
        return []
    figures = _figures(spec)
    if not figures:
        assert period.column is not None
        return [period.column]
    times: dict[str, BoundColumn] = {}
    for m in figures:
        assert isinstance(m, TimedMeasure)
        times.setdefault(m.time.name, m.time)
    return list(times.values())


def as_of(m: BoundMeasure) -> bool:
    """Definition table snap.as_of: a count of a daily snapshot's rows along another of its own
    dates (the day a subject first did something) reads one day of the snapshot."""
    day = m.table.day_key
    return (
        isinstance(m, TimedMeasure)
        and day is not None
        and m.agg in ("count", "count_distinct")
        and m.time.name != day
        and not m.time.via
        and m.gap is None
    )


def _days(spec: BoundSpec, times: list[BoundColumn], keys: list[GrainKey]) -> DaySelection:
    table = spec.tables[0]
    day = table.day_key
    if day is None:
        return NOT_SNAPSHOT
    if spec.period is not None:
        if {t.name for t in times} == {day}:
            return Within(spec.period.start, spec.period.end)
        off = [m for m in _figures(spec) if isinstance(m, TimedMeasure) and m.time.name != day]
        if off and all(as_of(m) for m in off):
            # Each counted on one day in the period (snap.as_of): the period's days.
            return Within(spec.period.start, spec.period.end)
        return Each()
    if any(k.grain and k.column.name == day and not k.column.via for k in keys):
        return Each()
    if asks_days(spec):
        return Each()  # of the days a part of its day says, never of the newest alone
    return Newest()


def _window(
    spec: BoundSpec, key: str, times: list[BoundColumn]
) -> PartitionWindow | EveryPartition:
    """The partitions a period on dates other than the key can be in, as knowledge.sql's
    partition_pin chooses them for every path: widened by each date's measured lag, or
    every partition when a date was never measured (a number read on the period's own
    days could be low)."""
    period = spec.period
    assert period is not None
    table = spec.tables[0]
    lagged = tuple(
        Lagged(t, table.knowledge.partition_lag.get(t.name)) for t in times if t.name != key
    )
    read = partition_pin(table.knowledge, key, [t.name for t in times], (period.start, period.end))
    if read.start is None or read.end is None:
        return EveryPartition(table, "lag_unmeasured")
    return PartitionWindow(
        bound_column(table.knowledge, key), read.start, read.end, lagged, late=read.late
    )


def _days_said(spec: BoundSpec, more: Sequence[Asked] = ()) -> DaysSaid | None:
    """The days the conditions of a question of no period say its rows are of (definition table
    days.said), `more` figures read of those rows among them."""
    figures = _figures(spec)
    bucketed = any(d.grain and not _bucket_column(d, figures).via for d in spec.dimensions)
    return days_said(spec, (*asked_of(spec.measures), *more), bucketed=bucketed)


def _partition(
    spec: BoundSpec,
    rows: Plan,
    days: DaySelection,
    times: list[BoundColumn],
    keys: list[GrainKey],
    more: Sequence[Asked] = (),
) -> tuple[Plan, bool]:
    """The partitions read, said by a node over `rows`: pinned, ranged by the period (on
    the key, or widened by the lag of the dates it is on) or by the days the conditions say,
    or all (the date of the row each belongs to bounds none: period.parent); and whether that
    range is the period itself. `more`: figures read of these rows beside the spec's."""
    table = spec.tables[0]
    if not table.partition_keys:
        return rows, False
    key = table.partition_keys[0]
    period = spec.period
    reason: Literal["series", "period_elsewhere", "no_newest"]
    source = frozenset({"period"})
    own = not any(t.via for t in times)
    on_key = own and [t.name for t in times] == [key]
    if isinstance(days, Within) or (period is not None and on_key):
        assert period is not None
        ranged = InPeriod(bound_column(table.knowledge, key), period.start, period.end)
        # The period itself, unless the days are those a count along another date is
        # read on one of (snap.as_of): its date takes the period then.
        itself = {t.name for t in times} == {key}
        return Filter(input=rows, predicate=ranged, scope="partition", source=source), itself
    if own and period is not None and table.day_key is None:
        window = _window(spec, key, times)
        return Filter(input=rows, predicate=window, scope="partition", source=source), False
    if period is not None:
        reason = "period_elsewhere"
    elif isinstance(days, Each) or (
        table.day_key is None
        and (any(k.grain and not k.column.via for k in keys) or asks_days(spec))
    ):
        reason = "series"
    elif (said := _days_said(spec, more)) is not None:
        return Filter(input=rows, predicate=said.partitions, scope="partition"), False
    elif table.latest:
        values = tuple((bound_column(table.knowledge, k), v) for k, v in table.latest)
        return Filter(input=rows, predicate=Pin(table, values), scope="partition"), False
    else:
        reason = "no_newest"
    every = EveryPartition(table, reason)
    return Filter(input=rows, predicate=every, scope="partition"), False


def _empty(
    m: BoundMeasure, period: BoundPeriod | None, keys: list[GrainKey], axis: GrainKey | None
) -> Empty:
    """§2.3 empty values and 0, for an adding figure: 0 where the data covers its group,
    NULL where it does not. Over a period on the date of the row each belongs to
    (period.parent) both tables' data covers it: the counted rows' own is said where it holds
    no day of the period, and is a bucket's of their own date."""
    until, since = period.rows_held if period is not None else (None, None)
    of = None
    if (
        period is not None
        and period.on_parent
        and axis is None
        and _holds_a_day(period, until, since)
    ):
        assert period.column is not None
        of, until, since = period.column.table, period.covered_until, period.covered_from
    past = until if period is not None and until is not None and until < period.end else None
    before = since if period is not None and since is not None and period.start < since else None
    if m.agg not in _ADDING:
        # Empty in a group of none of its rows whatever covers it: only its notes.
        return Empty(past_data=past, before_data=before, of=of)
    # By another date of its rows than the one the period is on, a bucket is a group like any
    # other: the period's rows are all there, whichever bucket they are of (D6).
    of_the_period = (
        period is not None
        and not period.on_parent
        and isinstance(m, TimedMeasure)
        and axis is not None
        and axis.column.name != m.time.name
    )
    if axis is not None and not of_the_period:
        snapshot_day = m.table.day_key is not None and axis.column.name == m.table.day_key
        assert axis.grain is not None
        first = bucket_start(since, axis.grain) if since is not None and before else None
        return Empty(
            bucket=axis.name,
            covered_until=None if snapshot_day else until,
            covered_from=None if snapshot_day else first,
            dated=(axis.name,),
            past_data=past,
            before_data=before,
        )
    dated = tuple(k.name for k in keys if k.grain)
    if period is not None and (until is not None or since is not None):
        covered = _holds_a_day(period, until, since)
        return Empty(covered=covered, dated=dated, past_data=past, before_data=before, of=of)
    return Empty(dated=dated)


def _holds_a_day(period: BoundPeriod, until: date | None, since: date | None) -> bool:
    """Whether data from `since` to `until` (None: not known) holds a day of the period."""
    return (until is None or period.start <= until) and (since is None or period.end >= since)


def _alone(spec: BoundSpec) -> bool:
    """One figure with no conditions of its own in the spec, where no group can be lost
    by reading only its rows: its metric's filters are then a row filter (§2.3 rule 1;
    elsewhere they stay inside its aggregate, a group of none of its rows 0)."""
    return (
        len(spec.measures) == 1
        and spec.measures[0].divided_by is None
        and not spec.measures[0].filters
        and not spec.measures[0].rows_in
        and _prefilter_keeps_groups(spec)
    )


def _prefilter_keeps_groups(spec: BoundSpec) -> bool:
    """Whether every group is a row whatever rows are read: no breakdown, or a time bucket
    alone on the figures' own date, laid on the calendar of the question's period on it. With
    no such period a row may be of a bucket outside the days its data was measured to hold
    (definition table spine.beyond), or the calendar be of the rows: a group of the question's
    rows either way, never of those a figure's own condition keeps (fig.own)."""
    if not spec.dimensions:
        return True
    [dimension, *more] = spec.dimensions
    if more or dimension.grain is None or spec.inner is not None or dimension.observed:
        return False
    return spec.period is not None and dimension.axis


def _partition_ranges(spec: BoundSpec) -> tuple[tuple[BoundCondition, ...], ...]:
    """§2.3 rule 1's exception, by a breakdown: when every figure holds a condition on a
    partition key (and none is a ratio), each figure's such conditions, its period; none
    otherwise (and where no group can be lost by reading the figures' rows alone). So too
    when every one says the days of its rows (definition table days.said)."""
    if _prefilter_keeps_groups(spec) or not spec.measures:
        return ()
    if (said := _days_said(spec)) is not None:
        return said.ranges
    partitions = {(t.id, k) for t in spec.tables for k in t.partition_keys}
    ranges = tuple(
        tuple(
            p
            for p in (*m.metric_filters, *required(m.filters))
            if isinstance(p, BoundPredicate) and (p.column.table.id, p.column.name) in partitions
        )
        for m in spec.measures
    )
    if all(ranges) and all(m.divided_by is None for m in spec.measures):
        return ranges
    return ()


def _agg(
    name: str,
    m: BoundMeasure,
    spec: BoundSpec,
    apart: bool,
    days: DaySelection,
    keys: list[GrainKey],
    axis: GrainKey | None,
    *,
    shown: bool = True,
    rows_kept: bool = False,
    apart_filters: bool = False,
) -> AggMeasure:
    """`rows_kept`: its conditions keep the rows read (part); `apart_filters`: they keep
    none, each counted within the aggregate (beside_parts)."""
    source = frozenset({m.source, *m.read_with})
    empty = _empty(m, spec.period, keys, axis)
    presence = tuple(semi_join(spec, r, "measure", m.label, keys) for r in m.rows_in)
    if rows_kept:
        own: tuple[BoundCondition, ...] = ()
    elif apart_filters:
        own = (*m.metric_filters, *m.filters)
    else:
        own = m.filters if _alone(own_figures(spec)) else (*m.metric_filters, *m.filters)
    window = in_window(spec, m.window) if m.window is not None else None
    elapsed = _elapsed(spec, m.between, m.source) if m.between is not None else None
    if m.gap is not None and not _gap_apart(spec):
        presence, own, window = (), (), None  # read before its gaps, on the rows (_gaps)
    if not isinstance(m, TimedMeasure):
        return TimelessAgg(
            name=name,
            measure=m,
            own=own,
            empty=empty,
            shown=shown,
            presence=presence,
            window=window,
            elapsed=elapsed,
            source=source,
        )
    period = spec.period
    own_period = InPeriod(m.time, period.start, period.end) if period and apart else None
    pick = None
    day = m.table.day_key
    if (
        m.agg == "count"
        and day is not None
        and m.time.name == day
        and isinstance(days, Within | Each)
    ):
        per = axis if axis is not None and axis.column.name == day else None
        pick = LastPer(
            day=m.time,
            grain=per.grain if per else None,
            bucket=per.name if per else None,
            start=period.start if period else None,
            end=period.end if period else None,
            kept=day_conditions(spec, m, daily=per is not None and per.grain == "day"),
        )
    elif as_of(m) and period is not None and day is not None:
        # One day for the whole period, whatever its buckets of the other date.
        taken = bound_column(m.table.knowledge, day)
        pick = LastPer(
            day=taken,
            grain=None,
            bucket=None,
            start=period.start,
            end=period.end,
            kept=day_conditions(spec, m),
        )
    return TimedAgg(
        name=name,
        measure=m,
        time_dim=m.time,
        own=own,
        period=own_period,
        pick=pick,
        empty=empty,
        shown=shown,
        presence=presence,
        window=window,
        elapsed=elapsed,
        source=source | ({"period"} if own_period else set()),
    )


def plan_single(spec: BoundSpec) -> Plan:
    shown, keys = part(spec)
    return ordered(spec, shown, keys)


def identity_of(d: BoundDimension) -> RowIdentity | None:
    """Definition table id.per_group: the identity a breakdown is by, where its column's values as
    they are say who the rows are. A bucket, a range, a label or a presence is a group of its own,
    whatever column it is read from."""
    return other_identifier(d.column) if d.plain else None


def grain_keys(spec: BoundSpec) -> list[GrainKey]:
    """The grain: each dimension's key (a time bucket on the date its figures are read
    along), and the name shown beside a code."""
    figures = _figures(spec)
    keys: list[GrainKey] = []
    for d in spec.dimensions:
        if d.rows_in is not None:
            continue  # read beside the others, below
        column = _bucket_column(d, figures)
        # Definition table id.per_group: a breakdown by who the rows are is two keys, never the
        # placeholder as one group.
        who = identity_of(d)
        keys.append(
            GrainKey(
                name=f"d{d.index}",
                label=d.label,
                column=column,
                grain=d.grain,
                dimension=d.index,
                bins=d.bins,
                labels=d.labels,
                given=d.given,
                source=frozenset({d.source}),
                who="value" if who else None,
            )
        )
        if who is not None:
            keys.append(
                GrainKey(
                    name=f"d{d.index}_kind",
                    label=d.label,
                    column=column,
                    grain=None,
                    dimension=d.index,
                    source=frozenset({d.source}),
                    who="kind",
                    output_role="dimension_kind",
                )
            )
        if d.name is not None:
            keys.append(
                GrainKey(
                    name=f"d{d.index}_name",
                    label=d.label,
                    column=d.name,
                    grain=None,
                    dimension=d.index,
                    source=frozenset({d.source}),
                    unless=column if who else None,
                    output_role="dimension_label",
                )
            )
    for d in spec.dimensions:
        if d.rows_in is None:
            continue
        found = semi_join(spec, d.rows_in, "breakdown", d.label, keys)
        keys.append(
            GrainKey(
                name=f"d{d.index}",
                label=d.label,
                column=d.column,
                grain=None,
                dimension=d.index,
                presence=found,
                source=frozenset({d.source}),
            )
        )
    order = {d.index: n for n, d in enumerate(spec.dimensions)}
    return sorted(keys, key=lambda k: (order[k.dimension], k.name))


def axis_of(spec: BoundSpec, keys: list[GrainKey]) -> GrainKey | None:
    """The time bucket of the counted table's own date: the axis figures are read along."""
    axes = [k for k, d in zip(keys, _key_dimensions(spec, keys), strict=True) if d.axis]
    return axes[0] if axes else None


def rows_of(
    spec: BoundSpec,
    keys: list[GrainKey],
    *,
    every: bool = False,
    gap: bool = False,
    figures: Sequence[BoundMeasure] = (),
    steps: Sequence[Asked] = (),
) -> tuple[Plan, DaySelection, list[BoundColumn], bool]:
    """The rows of the spec's table as it counts them: its partitions and days, the joins
    its columns are read through, its rules, the question's conditions (the spec's own
    period filter apart: see part). `every`: every row of every day (a rows_in's other
    table read in full). `figures`: more of them read of these rows (what a rows_in's come to);
    `steps`: a funnel's, each of rows of conditions of its own."""
    table = spec.tables[0]
    if spec.inner is not None:
        # A question over an inner one: its rows are the inner query's (no partitions,
        # no rules of their own: the inner query's are applied inside it).
        share = spec.top_share
        rows: Plan = InnerRows(
            query=_inner_part(spec.inner),
            table=table,
            shares=share,
            source=frozenset(
                {
                    "over",
                    *(["period"] if spec.inner.period else []),
                    *([share.source] if share is not None else []),
                }
            ),
        )
        for path, predicate in spec.filters:
            rows = Filter(input=rows, predicate=predicate, scope="row", source=frozenset({path}))
        return rows, NOT_SNAPSHOT, [], False
    told = (*asked_of(spec.measures), *asked_of(figures), *steps)
    if (at := past_the_data(spec, told)) is not None:
        raise Unsupported("plan.unplanned", field=at)
    times = _period_times(spec)
    if every or gap:
        days: DaySelection = Each() if table.day_key is not None else NOT_SNAPSHOT
    else:
        days = _days(spec, times, keys)
    plan: Plan = Scan(
        table=table,
        days=days,
        source=(frozenset({"period"}) if isinstance(days, Within) else frozenset())
        | (frozenset({"records_from"}) if "records_from.table" in spec.set_fields else frozenset()),
    )
    rules = spec.rules_of(table.id)
    picked = _picked(spec, keys, figures)
    if own := picked.get(()):
        # Which row is the one of its thing is told among those the rules keep, and of nothing
        # else the question asks: before a join, a condition or its period.
        plan, rules = RowMarks(input=_ruled(plan, rules), picks=own), ()
    count_all = next((m for m in _figures(spec) if m.count_all_inputs), None)
    for chain in _chains(spec, keys):
        if count_all and chain[-1].evidence.parent_unique is not True:
            # A joined row cannot stand for one denominator record if a parent may repeat.
            raise Unsupported("plan.unplanned", field=f"{count_all.source}.denominator_scope")
        plan = _joined(plan, chain, picked)
    if (every or gap) and table.partition_keys:
        reason: Literal["elsewhere", "gap"] = "gap" if gap else "elsewhere"
        plan = Filter(input=plan, predicate=EveryPartition(table, reason), scope="partition")
        partition_period = False
    else:
        more = (*asked_of(figures), *steps)
        plan, partition_period = _partition(spec, plan, days, times, keys, more)
    plan = _ruled(plan, rules)
    asked = asked_of_things([c for _, c in spec.filters], spec.dimensions, spec.measures)
    plan = with_things(plan, asked, lambda r: semi_join(spec, r, "condition", "", keys))
    for path, predicate in spec.filters:
        plan = Filter(input=plan, predicate=predicate, scope="row", source=frozenset({path}))
    if spec.during is not None:
        plan = _during(spec, plan, keys)
    return plan, days, times, partition_period


def _during(spec: BoundSpec, rows: Plan, keys: list[GrainKey]) -> Plan:
    """Definition table during: the rows inside the periods of the same subject. Read beside each
    period they are in when the answer breaks down by a period's column (each), else kept
    once if any period holds them (once)."""
    during = spec.during
    assert during is not None
    source = frozenset({during.source, *during.conditions})
    other = elsewhere_rows(spec, during.rows)
    if during.each:
        return JoinPeriods(
            input=rows,
            other=other,
            subject=during.rows.subject,
            mine=during.rows.mine,
            theirs=during.rows.theirs,
            inside=during.inside,
            join=during.join,
            source=source,
        )
    found = replace(semi_join(spec, during.rows, "rows", "", keys), inside=during.inside)
    return Filter(input=rows, predicate=found, scope="row", source=source)


def _gap_of(spec: BoundSpec) -> BoundMeasure | None:
    """The figure of gaps, when there is one, nothing made after it yet."""
    gaps = [m for m in spec.measures if m.gap is not None]
    if not gaps:
        return None
    [m, *more] = gaps
    if more or spec.derived or spec.parts:
        raise Unsupported("plan.unplanned", field=f"{m.source}.gap")
    return m


def _gap_apart(spec: BoundSpec) -> bool:
    """Whether a row that a figure of gaps' own conditions leave out is still one of the
    question's: another figure's, or its group's, which stays a group (fig.own)."""
    return len(spec.measures) > 1 or not _prefilter_keeps_groups(spec)


def _gaps(
    spec: BoundSpec, rows: Plan, keys: list[GrainKey], m: BoundMeasure, times: list[BoundColumn]
) -> tuple[Plan, bool]:
    """The rows of a figure of gaps: its own conditions before the gaps (a row they leave
    out is no row before), each row's gap, then the rows reported: the question's
    partitions (the newest, or those of its period)."""
    assert m.gap is not None
    source = frozenset({m.source})
    found = tuple(semi_join(spec, r, "measure", m.label, keys) for r in m.rows_in)
    within = (in_window(spec, m.window),) if m.window is not None else ()
    own = (*m.metric_filters, *m.filters, *found, *within)
    apart = _gap_apart(spec)
    for predicate in () if apart else own:
        rows = Filter(input=rows, predicate=predicate, scope="row", source=source)
    rows = Gaps(input=rows, gap=m.gap, among=own if apart else (), source=source)
    days = _days(spec, times, keys)
    return _partition(spec, rows, days, times, keys)


def _inner_part(inner: BoundSpec) -> Project | Limit:
    """The inner query of an over (definition table over.inner, over.inner_cut): a question
    of its own, each row one subject the question over it counts. Figures of several
    tables met on the subjects, figures made of two of a subject's or a share among the
    subjects, the subjects compare keeps; of those the first n by a figure, ties by the
    subjects themselves in order, so that the n are always the same."""
    # Its rows are the subjects of the statistic over them: those its figure counts, its
    # conditions a row filter (post.prefilter_keeps_groups, inner); of several figures each
    # of conditions of their own, those any of them counts (part: AnyFigure), each table's
    # by its own figures (derived._across). Not beside a figure's rows elsewhere, window,
    # denominator or gaps yet.
    conditioned = [m for m in inner.measures if m.filters or m.metric_filters]
    if conditioned and any(m.rows_in or m.window or m.divided_by or m.gap for m in inner.measures):
        raise Unsupported("plan.unplanned", field=f"{conditioned[0].source}.filters")
    # The inner query is a question of its own, planned by derived.py where it makes
    # figures after aggregating, which plans an outer question's rows through this
    # module: the one recursion between the two.
    from core.query.plan import derived

    # Its time bucket walks the calendar of each group (D9 by over.inner, Q1), an empty bucket
    # a row the question over it counts.
    rows = derived.derived_rows if derived.made_after(inner) else part
    shown, keys = rows(inner, inner=True)
    if inner.top is None:
        return shown
    grain = tuple(k.name for k in keys)
    rank = SortKey(f"m{inner.ranked}", desc=not inner.lowest, nulls_first=False)
    first = Sort(input=shown, keys=TotalOrder((rank, *(SortKey(n) for n in grain)), grain))
    return Limit(input=first, n=inner.top, source=frozenset({"top"}))


def semi_join(
    spec: BoundSpec,
    r: BoundRowsIn,
    use: Literal["rows", "measure", "breakdown", "condition"],
    label: str,
    keys: list[GrainKey],
) -> SemiJoin:
    """Whether the subject has rows in r.other, those rows as that table counts them: its
    rules (I10), the rows_in's conditions, the question's period on its own date (or
    every row); with no period, the question's own scope (its newest partition, or the
    counted table's reading when it is that table)."""
    other = elsewhere_rows(spec, r)
    added = [a for a in _comes_by(r.having) if a not in _ANY_DAY]
    # Of one day of the subject's at a time (thing_rows.bucket) however many are read.
    each_day = r.later is not None and (r.later.grain, r.later.date.name) == (
        "day",
        r.other.day_key,
    )
    if added and not each_day and _several_days(other, r.other):
        raise ResolveError(
            "rows_in.having_days",
            table=r.other.id,
            table_label=r.other.label or r.other.name,
            aggregation=added[0],
        )
    return SemiJoin(
        other=other,
        table=r.other,
        subject=r.subject,
        mine=r.mine,
        theirs=r.theirs,
        present=r.present,
        use=use,
        label=label,
        later=r.later,
        span=r.span,
        period=r.period,
        days_said=r.days_said,
        having=r.having,
        followed=r.followed,
        naming=r.naming,
        source=frozenset({r.source}),
    )


# What a subject's rows come to that is the same however many of a snapshot's days are read. Any
# other figure adds them up again (I8): the same state written each day counted, summed or
# averaged once a day it is read.
_ANY_DAY = frozenset({"min", "max", "count_distinct"})


def _comes_by(having: BoundHaving | BoundComing | None) -> list[str]:
    """The aggregations of what a subject's rows come to."""
    if isinstance(having, BoundComing):
        return [m.agg for m in having.figures]
    return [having.agg] if having is not None else []


def _several_days(rows: Plan, table: BoundTable) -> bool:
    """Whether the rows read of a daily snapshot are of more than one of its days."""
    if table.day_key is None:
        return False
    days = next(n.days for n in walk(rows) if isinstance(n, Scan) and n.table.id == table.id)
    return isinstance(days, Each) or (isinstance(days, Within) and days.start < days.end)


def elsewhere_rows(spec: BoundSpec, r: BoundRowsIn) -> Plan:
    """Another table's rows as it counts them: its rules (I10), the conditions, the
    question's period on its own date (or every row); with no period, the question's own
    scope (its newest partition, or the counted table's reading when it is that
    table), or the days its own conditions say (definition table days.said)."""
    other = r.other
    period = None
    # The day before each of the counted rows', of every day where they are (entries).
    before_each = r.day_before and spec.period is None and _of_each_day(spec)
    if r.day_before and r.time is not None and not before_each:
        # The counted rows' days, each moved one back: the question's period, or with
        # none the day before the newest it reads (entries, query/sticky.py).
        back = timedelta(days=1)
        if spec.period is not None:
            start, end = spec.period.start - back, spec.period.end - back
        elif other.newest is not None:
            start = end = other.newest - back
        else:
            raise ResolveError("condition.entries_where", column=r.time.name)
        period = BoundPeriod(
            start=start,
            end=end,
            asked=None,
            clock=end,
            covered_until=other.newest,
            column=r.time,
        )
    elif r.period is not None:
        # Definition table rows_in.period: its own days, whatever the question's period.
        period = r.period
    elif spec.period is not None and r.time is not None and not r.every_row:
        period = replace(spec.period, column=r.time, covered_until=other.newest)
    own = BoundSpec(
        tables=(other,),
        measures=(),
        dimensions=(),
        filters=(
            *((f"{r.source}.filters[{i}]", p) for i, p in enumerate(r.filters)),
            *r.kept,
            *([(f"{r.source}.naming", r.naming)] if r.naming is not None else []),
        ),
        period=period,
        rules=((other.id, r.rules),),
        top=None,
        lowest=False,
        offset=0,
        set_fields=frozenset(),
    )
    figures = r.having.figures if isinstance(r.having, BoundComing) else ()
    if beside_days(spec, r, own, asked_of(figures)):
        raise Unsupported("plan.unplanned", field=r.source)
    every = r.every_row or r.series or before_each
    every = every or (period is None and elsewhere_asks_days(own, r.having))
    rows, _, times, partition_period = rows_of(own, [], every=every, figures=figures)
    # The rows each belongs to that say whose it is, or that what they come to reads.
    joined, picked = _chains(own, []), _picked(own, [], figures)
    for chain in _chains(replace(own, measures=figures, period=None), [], beside=r.theirs):
        if chain not in joined:
            rows = _joined(rows, chain, picked)
    if (said := None if every else _days_said(own, asked_of(figures))) is not None:
        _states_of_the_rows_days(r.theirs, figures, (), own.filters)
        if said.ranges:
            # A subject has rows there where one is of the days any of what they come to says.
            within = InRanges(said.ranges)
            rows = Filter(input=rows, predicate=within, scope="row", source=frozenset({r.source}))
    elif not every and period is None and r.mine and _of_one_day_alone(other):
        # Of the newest day alone, beside rows of the days the question's conditions say. (Those
        # of no subject are the places near by, as they are now.)
        if _days_said(spec) is not None:
            raise Unsupported("plan.unplanned", field=r.source)
    if period is not None and not partition_period:
        rows = Filter(
            input=rows,
            predicate=InPeriod(times[0], period.start, period.end),
            scope="row",
            source=frozenset({"period"}),
        )
    return rows


def _of_each_day(spec: BoundSpec) -> bool:
    """Whether a question of no period reads its rows of every day (D4): along a date of theirs (of
    a daily snapshot, its day), or of the days a part of one says."""
    day, figures = spec.tables[0].day_key, _figures(spec)
    along = [_bucket_column(d, figures) for d in spec.dimensions if d.grain]
    return asks_days(spec) or any(not c.via and day in (None, c.name) for c in along)


def _of_one_day_alone(table: BoundTable) -> bool:
    """Whether the newest partition of a table is one day's rows of many: what happened on it, or a
    state taken each day, and not things kept whole in each."""
    kept_whole = table.role in ("dimension", "dictionary")
    return bool(table.partition_keys and table.latest) and not kept_whole


def point_at(spec: BoundSpec, p: BoundPoint, source: SpecPath) -> PointAt:
    """A date of each counted row: reached N:1, or picked among the other table's rows
    of its subject as that table counts them (definition table point.pick)."""
    if p.rows is None:
        return PointAt(column=p.column, moment=p.moment, source=frozenset({source}))
    assert p.pick is not None
    r = p.rows
    picked = Pick(
        other=elsewhere_rows(spec, r),
        table=r.other,
        subject=r.subject,
        mine=r.mine,
        theirs=r.theirs,
        column=p.column,
        pick=p.pick,
        moment=p.moment,
        source=frozenset({source}),
    )
    return PointAt(column=p.column, picked=picked, moment=p.moment, source=frozenset({source}))


def in_window(spec: BoundSpec, w: BoundWindow) -> InWindow:
    return InWindow(
        column=w.column,
        anchor=point_at(spec, w.anchor, w.source),
        start_days=w.start_days,
        end_days=w.end_days,
        source=frozenset({w.source}),
    )


def _elapsed(spec: BoundSpec, b: BoundBetween, source: SpecPath) -> Elapsed:
    return Elapsed(
        start=point_at(spec, b.start, source),
        end=point_at(spec, b.end, source),
        unit=b.unit,
        source=frozenset({source}),
    )


def own_figures(spec: BoundSpec) -> BoundSpec:
    """The spec with only its groups' own figures: those counted over every row of the
    question (definition table measure.overall) are aggregated apart (beside_parts)."""
    if not any(m.overall for m in spec.measures):
        return spec
    return replace(spec, measures=tuple(m for m in spec.measures if m.overall is None))


def _read(
    spec: BoundSpec, keys: list[GrainKey], gap: BoundMeasure | None, *, inner: bool, measured: bool
) -> tuple[Plan, DaySelection, list[BoundColumn], bool]:
    """The rows the spec's figures are aggregated over: its table's as it counts them
    (rows_of), within its rows_in, near, windows and period, a breakdown's subject held.
    `measured`: also by the conditions its own figures keep the rows by where no group is
    lost by them (§2.3 rule 1's exceptions) or that make an inner query's subjects; else
    the question's rows, every figure over them counted by its own conditions (beside)."""
    own = own_figures(spec)
    ranges = _partition_ranges(own) if measured else ()
    if _days_said(spec) is not None:
        # Rows of days of their own, as over a period (join.snapshot_day).
        _states_of_the_rows_days((), _figures(spec), spec.dimensions, spec.filters)
    plan, days, times, partition_period = rows_of(spec, keys, gap=gap is not None)
    if ranges:
        # Every figure's condition on a partition key is its period: the rows inside any
        # of them, and the groups of those rows (§2.3 rule 1, phase 1's and prune.read's).
        plan = Filter(
            input=plan,
            predicate=InRanges(ranges),
            scope="row",
            source=frozenset(m.source for m in own.measures),
        )
    for r in spec.rows_in:
        found = semi_join(spec, r, "rows", "", keys)
        plan = Filter(input=plan, predicate=found, scope="row", source=frozenset({r.source}))
    for n in spec.near:
        near = nearby(spec, n, elsewhere_rows)
        plan = Filter(input=plan, predicate=near, scope="row", source=frozenset({n.source}))
    for w in spec.windows:
        plan = Filter(
            input=plan, predicate=in_window(spec, w), scope="row", source=frozenset({w.source})
        )
    for k in keys:
        if k.presence is not None:
            # A row of no subject, or of no date to count from, is in neither group (D8).
            steps = [x.of for x in (k.presence.later, k.presence.span) if x is not None]
            for c in (*k.presence.mine, *steps):
                plan = Filter(
                    input=plan,
                    predicate=BoundPredicate(c, "is not null", ()),
                    scope="row",
                    source=k.source,
                )
    if gap is not None:
        plan, partition_period = _gaps(spec, plan, keys, gap, times)
    elif not measured:
        pass
    elif inner and len(own.measures) == 1:
        alone = own.measures[0]
        for predicate in (*alone.metric_filters, *alone.filters):
            plan = Filter(
                input=plan, predicate=predicate, scope="row", source=frozenset({alone.source})
            )
    elif inner and all(map(keeps_its_own, own.measures)):
        # Several figures, each of conditions of its own: the rows any of them counts
        # (definition table over.inner, over.population); each counts its own within them.
        figures = tuple((*m.metric_filters, *m.filters) for m in own.measures)
        plan = Filter(
            input=plan,
            predicate=AnyFigure(figures),
            scope="row",
            source=frozenset(m.source for m in own.measures),
        )
    elif _alone(own):
        alone = own.measures[0]
        for predicate in alone.metric_filters:
            plan = Filter(
                input=plan, predicate=predicate, scope="row", source=frozenset({alone.source})
            )
    if spec.period is not None and not partition_period:
        period = spec.period
        parts = tuple(InPeriod(t, period.start, period.end) for t in times)
        ranged: InPeriod | AnyInPeriod = parts[0] if len(parts) == 1 else AnyInPeriod(parts)
        plan = Filter(input=plan, predicate=ranged, scope="row", source=frozenset({"period"}))
    return plan, days, times, partition_period


def _key_outputs(keys: list[GrainKey]) -> list[Output]:
    outputs = []
    for k in keys:
        kind = (
            "DATE"
            if k.grain
            else "VARCHAR"
            if k.presence or k.bins or k.labels or k.who == "kind"
            else who_type(k.column)
            if k.who == "value"
            else sql_type_of(as_given(k.column, (k.given,)), k.label)
            if k.given is not None
            else sql_type(k.column.type)
        )
        outputs.append(
            Output(
                name=k.name,
                label=k.label,
                sql_type=kind,
                value=k.name,
                source=k.source,
                role=k.output_role,
                of=f"d{k.dimension}" if k.output_role != "dimension" else None,
            )
        )
    return outputs


@dataclass(frozen=True)
class _Read:
    """How the rows below an aggregate were read, which each figure of it is counted by."""

    apart: bool
    days: DaySelection
    keys: list[GrainKey]
    axis: GrainKey | None


def _figure_outputs(
    spec: BoundSpec,
    measures: tuple[BoundMeasure, ...],
    read: _Read,
    *,
    rows_kept: bool = False,
    apart_filters: bool = False,
) -> tuple[list[AggMeasure], list[Output]]:
    """Each figure aggregated (a ratio's two sides, divided), and its typed output."""
    aggregated: list[AggMeasure] = []
    outputs: list[Output] = []
    apart, days, keys, axis = read.apart, read.days, read.keys, read.axis
    for m in measures:
        name = spec.output_of(m)
        aggregated.append(
            _agg(
                name,
                m,
                spec,
                apart,
                days,
                keys,
                axis,
                rows_kept=rows_kept,
                apart_filters=apart_filters,
            )
        )
        value: str | Ratio = name
        if m.divided_by is not None:
            below = f"{name}_below"
            aggregated.append(_agg(below, m.divided_by, spec, apart, days, keys, axis, shown=False))
            value = Ratio(name, below)
        outputs.append(
            Output(
                name=name,
                label=m.label,
                sql_type=_measure_type(m),
                value=value,
                source=frozenset({m.source}),
                role="measure",
            )
        )
    return aggregated, outputs


def part(spec: BoundSpec, *, inner: bool = False) -> tuple[Project, list[GrainKey]]:
    """The measures aggregated by the grain over the spec's period, typed: every figure
    made after aggregating is made from this. `inner`: an inner query's (over), whose
    one figure's conditions keep the rows read (_inner_part). A figure counted over every
    row of the question is not of it (beside_parts)."""
    own = own_figures(spec)
    keys = grain_keys(spec)
    gap = _gap_of(own)
    if gap is not None and (
        (spec.period is None and asks_days(spec)) or _days_said(spec) is not None
    ):
        # The rows a gap is reported of are the newest day's; every one is read before them.
        raise Unsupported("plan.unplanned", field=f"{gap.source}.gap")
    plan, days, times, _ = _read(spec, keys, gap, inner=inner, measured=True)
    kept = inner and len(own.measures) == 1 and gap is None
    read = _Read(len(times) > 1, days, keys, axis_of(spec, keys))
    measures, outputs = _figure_outputs(own, own.measures, read, rows_kept=kept)
    grouped = Aggregate(input=plan, grain=tuple(keys), measures=tuple(measures))
    return Project(input=grouped, outputs=(*_key_outputs(keys), *outputs)), keys


def beside_parts(spec: BoundSpec, keys: list[GrainKey]) -> list[Project]:
    """Definition table measure.overall: the figures counted over every row of the question
    (or over each group of the dimensions they keep), aggregated over the rows the groups
    are made of by the keys of those dimensions only, one part for each set kept. A
    figure's own conditions count within those rows, never only within the groups the
    answer keeps. The rows are the groups' own: a figure of another date is not planned."""
    beside = [m for m in spec.measures if m.overall is not None]
    if not beside:
        return []
    own = own_figures(spec)
    times = {m.time.name if isinstance(m, TimedMeasure) else None for m in _figures(own)}
    for m in beside:
        assert m.overall is not None
        mine = {
            x.time.name if isinstance(x, TimedMeasure) else None
            for x in (m, m.divided_by)
            if x is not None
        }
        if len(times) > 1 or (times and mine != times) or len(mine) > 1 or _gap_of(own):
            raise Unsupported("plan.unplanned", field=m.overall.source)
    axis = axis_of(spec, keys)
    rows, days, read_on, _ = _read(spec, keys, None, inner=False, measured=False)
    found: list[Project] = []
    for kept in dict.fromkeys(m.overall.keeps for m in beside if m.overall is not None):
        on = [k for k in keys if k.dimension in kept]
        figures = tuple(m for m in beside if m.overall is not None and m.overall.keeps == kept)
        read = _Read(len(read_on) > 1, days, on, axis if axis is not None and axis in on else None)
        measures, outputs = _figure_outputs(spec, figures, read, apart_filters=True)
        grouped = Aggregate(
            input=rows,
            grain=tuple(on),
            measures=tuple(measures),
            source=frozenset(m.overall.source for m in figures if m.overall is not None),
        )
        found.append(Project(input=grouped, outputs=(*_key_outputs(on), *outputs)))
    return found


def _key_dimensions(spec: BoundSpec, keys: list[GrainKey]) -> list[BoundDimension]:
    by_index = {d.index: d for d in spec.dimensions}
    return [by_index[k.dimension] for k in keys]


def bin_labels(edges: tuple[float, ...]) -> tuple[str, ...]:
    """The ranges of a number among the edges, in order: '< e1', 'e1~e2', …, '≥ en'."""
    names = [f"{e:g}" for e in edges]
    return (
        f"< {names[0]}",
        *(f"{a}~{b}" for a, b in pairwise(names)),
        f"≥ {names[-1]}",
    )


def among(k: GrainKey) -> tuple[str, ...]:
    """A key's values in their own order: a number's ranges (dim.bins), or the labels in the
    order their branches are written, `otherwise` last (dim.labels), each once."""
    return bin_labels(k.bins) if k.labels is None else _as_written(k.labels)


def _as_written(labels: BoundLabels | BoundGroupLabel) -> tuple[str, ...]:
    """Labels in the order their branches are written, `otherwise` last, each once."""
    written = [label for _, label in labels.branches]
    written += [labels.otherwise] if labels.otherwise is not None else []
    return tuple(dict.fromkeys(written))


def within_keys(spec: BoundSpec, d: BoundDerived) -> tuple[str, ...]:
    """The keys of the breakdown a derived figure is made within (derive.within): none
    when it is made over every row."""
    if d.within is None:
        return ()
    dimension: BoundDimension = spec.dimensions[d.within]
    if identity_of(dimension) is not None:
        # Definition table id.per_group: which identifier the value is, a group of its own with it.
        return (f"d{dimension.index}", f"d{dimension.index}_kind")
    return (f"d{dimension.index}",)


def asked_order(spec: BoundSpec, keys: list[GrainKey]) -> list[SortKey]:
    """Definition table order.asked: what the question asks the rows in order by, the first
    first, each once and no value last. A breakdown is ordered by its values, one of ranges or
    labels by their places, and so are the groups by the labels their figures give them
    (measure.labels). A figure another key follows is compared as it is shown, so that rows
    showing one value are in the next key's order."""
    named = {k.name: k for k in keys}
    labelled = {g.index: g for g in spec.labels}
    breakdowns = {f"d{k.dimension}" for k in spec.sort if k.dimension is not None}
    found: dict[str, SortKey] = {}
    for i, asked in enumerate(spec.sort, start=1):
        if asked.measure in labelled:
            firsts = []
            by = SortKey(
                f"m{asked.measure}", desc=asked.turned, among=_as_written(labelled[asked.measure])
            )
        elif asked.measure is not None:
            firsts = [
                k for k in _within_first(spec, keys, asked.measure) if k.output not in breakdowns
            ]
            by = SortKey(
                f"m{asked.measure}",
                desc=not asked.turned,
                as_shown=i < len(spec.sort),
            )
        else:
            key = named.get(f"d{asked.dimension}")
            if key is None:
                raise Unsupported("plan.unplanned", field="sort")
            firsts = []
            by = SortKey(
                key.name,
                desc=asked.turned,
                among=among(key) if key.bins or key.labels else (),
            )
        for k in (*firsts, by):
            found.setdefault(k.output, k)
    return list(found.values())


def asked_ties(
    spec: BoundSpec, keys: list[GrainKey], measure: int, lowest: bool
) -> tuple[SortKey, ...]:
    """Definition table order.asked: what orders the rows tied where the first n by a figure
    are picked: what the question asks them in order by after that figure, the same way; nothing
    where it does not. By the values themselves: none is shown yet."""
    order = asked_order(spec, keys)
    at = next(
        (i for i, k in enumerate(order) if k.output == f"m{measure}" and k.desc is not lowest),
        len(order),
    )
    return tuple(replace(k, as_shown=False) for k in order[at + 1 :])


def _within_first(spec: BoundSpec, keys: list[GrainKey], measure: int) -> tuple[SortKey, ...]:
    """Definition table order.asked: rows asked in the order of a place counted within a
    breakdown (derive.rank within) are in that breakdown's order first, each group's places
    together as they were counted; by the places alone the groups interleave (every group's
    first, then every group's second), which is what a question naming the breakdown after the
    place asks (asked_order). A breakdown of ranges or labels in their order."""
    place = next((d for d in spec.derived if d.index == measure and d.ranks), None)
    if place is None:
        return ()
    named = {k.name: k for k in keys}
    return tuple(
        SortKey(n, among=among(named[n])) if named[n].bins or named[n].labels else SortKey(n)
        for n in within_keys(spec, place)
        if n in named
    )


def ordered(spec: BoundSpec, shown: Project, keys: list[GrainKey]) -> Plan:
    """§D11 (T3): the first n asked are the first n by the ranked measure (top.measure),
    shown in the order asked (sort), else in time order when the rows have a time bucket;
    without them the rows are in the order asked, else a series keeps its newest rows,
    anything else its first by the figure the others make, or that a list works out of its rows
    (unranked), else by the first measure. Rows after the first n (offset, no top) are after
    the first n of that order, a series' after its first n by the measure. ROWS_SHOWN at most,
    one row more read so that the answer knows it was cut (definition table order.asked)."""
    shown = _keys_unshown(spec, shown, keys)
    grain = tuple(k.name for k in keys)
    ordered_by = next((k for k in keys if k.grain), None)
    rest = [k.name for k in keys if k is not ordered_by]
    read = ROWS_SHOWN + 1
    made = unranked(spec)
    ranked = made if spec.top is None and made is not None else spec.ranked
    rank = SortKey(f"m{ranked}", desc=not spec.lowest, nulls_first=False) if spec.measures else None
    order = asked_order(spec, keys)
    asked = (
        Sort(
            input=shown,
            keys=TotalOrder((*order, *_rest_of(grain, order)), grain),
            source=frozenset({"sort"}),
        )
        if order
        else None
    )
    if spec.dimension_order is not None:
        name = f"d{spec.dimension_order.dimension}"
        key = next((k for k in keys if k.name == name), None)
        if key is None:
            raise Unsupported("plan.unplanned", field="dimension_order")
        first_key = SortKey(
            name,
            desc=spec.dimension_order.descending,
            nulls_first=False,
            among=among(key) if key.bins or key.labels else (),
        )
        asked = Sort(
            input=shown,
            keys=TotalOrder((first_key, *(SortKey(n) for n in grain if n != name)), grain),
            source=frozenset({"dimension_order"}),
        )
    cut_source = frozenset({*(["top"] if spec.top else []), *(["offset"] if spec.offset else [])})
    if asked is not None and spec.top is None and spec.offset:
        return Limit(input=asked, n=read, offset=spec.offset, source=cut_source)
    if spec.top or spec.offset:
        assert rank is not None
        by_rank = Sort(input=shown, keys=TotalOrder((rank, *tie_breaks(spec, keys)), grain))
        cut = Limit(input=by_rank, n=spec.top or read, offset=spec.offset, source=cut_source)
        if asked is not None:
            return replace(asked, input=cut)
        if ordered_by is None:
            return cut
        in_time = (SortKey(ordered_by.name), *(SortKey(n) for n in rest))
        return Sort(input=cut, keys=TotalOrder(in_time, grain))
    if asked is not None:
        return Limit(input=asked, n=read)
    if ordered_by is not None:
        names = [ordered_by.name, *rest]
        # The newest buckets, in the oldest kept the groups in their order, the rows of no
        # date only after every bucket's (§2.3 rule 1); shown in time order.
        newest = Sort(
            input=shown,
            keys=TotalOrder(
                (SortKey(ordered_by.name, desc=True), *(SortKey(n) for n in rest)), grain
            ),
        )
        if spec.newest_period_first:
            return Limit(input=replace(newest, source=frozenset({"newest_period_first"})), n=read)
        cut = Limit(input=newest, n=read)
        return Sort(
            input=cut, keys=TotalOrder(tuple(SortKey(n) for n in names), grain), beyond_first=True
        )
    top = spec.top_per_group
    if top is not None:
        # Each group's first n together, best first (§D11: the order within is not fixed).
        per = f"d{top.dimension}"
        best = SortKey(f"m{top.measure}", desc=True, nulls_first=False)
        others = [n for n in grain if n != per]
        return Limit(
            input=Sort(
                input=shown,
                keys=TotalOrder((SortKey(per), best, *(SortKey(n) for n in others)), grain),
            ),
            n=read,
        )
    binned = next((k for k in keys if k.bins or k.labels), None)
    if binned is not None:
        # In the ranges' order (definition table dim.bins), the labels' (dim.labels).
        ranges = SortKey(binned.name, among=among(binned))
        others = [n for n in grain if n != binned.name]
        return Limit(
            input=Sort(
                input=shown,
                keys=TotalOrder(
                    (ranges, *(SortKey(n) for n in others), SortKey(binned.name)), grain
                ),
            ),
            n=read,
        )
    first = (rank,) if rank is not None else ()
    return Limit(
        input=Sort(input=shown, keys=TotalOrder((*first, *(SortKey(n) for n in grain)), grain)),
        n=read,
    )


def _keys_unshown(spec: BoundSpec, shown: Project, keys: list[GrainKey]) -> Project:
    """Definition table top.rows: the keys added to make each group one row order and cut the
    rows, carried after the answer's own columns, never shown (answer_rows takes them off):
    the answer's columns are the question's."""
    added = set(spec.rows.added) if spec.rows is not None else set()
    hidden = tuple(k.name for k in keys if k.dimension in added)
    if not hidden:
        return shown
    visible = tuple(o for o in shown.outputs if o.name not in hidden)
    if not isinstance(shown.input, Aggregate):
        return replace(shown, outputs=visible, carried=(*shown.carried, *hidden))
    # Over an aggregate, its outputs read as the columns of its relation.
    return Project(
        input=shown,
        outputs=tuple(replace(o, value=o.name) for o in visible),
        carried=hidden,
        source=shown.source,
    )


def _rest_of(grain: tuple[str, ...], order: Sequence[SortKey]) -> tuple[SortKey, ...]:
    """The keys of the grain `order` does not name, ascending: with them it is total."""
    named = {k.output for k in order}
    return tuple(SortKey(n) for n in grain if n not in named)


def tie_breaks(spec: BoundSpec, keys: list[GrainKey]) -> tuple[SortKey, ...]:
    """What orders the groups a top or an offset finds tied on the ranked figure (D11): what
    the question orders them by next (asked_ties), then the whole grain ascending; when they are
    rows (definition table top.rows, D41), what makes each one row before the rest of it, in the
    ranking's direction (the latest of rows at one time is the one of the highest key), no value
    last."""
    grain = tuple(k.name for k in keys)
    order = list(asked_ties(spec, keys, spec.ranked, spec.lowest))
    if spec.rows is not None:
        named = {k.output for k in order}
        down = not spec.lowest
        order += [SortKey(f"d{i}", desc=down) for i in spec.rows.keys if f"d{i}" not in named]
    return (*order, *_rest_of(grain, order))


def unranked(spec: BoundSpec) -> int | None:
    """With no order asked, the figure the rows are first by when the others make it: the
    first derived figure made of two measures in the answer's own buckets (a ratio, a
    difference; never one read along time, nor a share, which orders as its one measure
    or within its groups) or by a formula of them, else the number computed on each row that a
    list shows beside its values (_computed), its place among the measures. None: the
    first measure ranks (ordered). A figure made of the measures is the answer's final one,
    the others its inputs (2026-12-05: a ratio's rows were shown by its numerator's order), and
    so is not one that another of those is made of in its turn (definition table derive.chain)."""
    made = [d for d in spec.derived if d.of_two and not d.along_time]
    inputs = {place for d in made for place in d.reads}
    final = next((d.index for d in made if d.index not in inputs), None)
    return final if final is not None else _computed(spec)


def _computed(spec: BoundSpec) -> int | None:
    """Definition table order.computed: where the first measure is a column's greatest or least
    value, as a list of records shows a value of each, the first number computed on each row
    and taken the same way. What a list works out of its records is what it was asked for, the
    values beside it what that is made of (2026-12-29: a list with a ratio of two values of each
    record was in the order of the first of the two)."""
    plain = [m for m in spec.measures if _of_every_row(m)]
    first = next((m for m in plain if m.index == spec.ranked), None)
    if first is None or first.agg not in ("max", "min") or first.target is None:
        return None
    computed = (m for m in plain if m.agg == first.agg and isinstance(m.expression, _WORKED_OUT))
    return next((m.index for m in computed), None)


# A number worked out on a row; a column, a number and a column's values read as numbers are not.
_WORKED_OUT = (
    BoundApplied,
    BoundArithmetic,
    BoundCase,
    BoundElapsed,
    BoundRounded,
    BoundSquareRoot,
)


def _of_every_row(m: BoundMeasure) -> bool:
    """A figure of a column or of a number of each row, over every row its group holds."""
    return not (keeps_its_own(m) or m.rows_in or m.window or m.divided_by or m.overall)
