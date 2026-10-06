"""After aggregating: figures made from the aggregated ones, and what is kept of them.

The measures a question aggregates (on one table or several) are computed first, over
the question's period and, for a measure moved in time, over the period before it or a
year before; the groups meet on the breakdown. Over them come the figures that read the
periods before their own (the previous row, a change from it, a moving average), over
what was read back before the question's start; then the rows are cut to the question's
periods (and, unless the calendar is asked for, to those of rows), and only over those
come the other derived figures (a difference, a share of the total, a running total), the
first n within each group, the groups compared as asked, then the ranking and the rows
kept. A period of no rows counts 0 only where the data covers it (empty.py); the groups
only the periods read back hold are left out, and named beside the answer.
"""

from collections.abc import Callable
from datetime import timedelta

from sqlglot import exp

from knoria_core.knowledge.labels import labelled
from knoria_core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, TableKnowledge
from knoria_core.knowledge.row_identity import met_on_who
from knoria_core.knowledge.sql import SpineRange, column_type, is_number, spine_range
from knoria_core.query.compiler.across import read_along
from knoria_core.query.compiler.dates import grain_start, shifted
from knoria_core.query.compiler.empty import (
    Covered,
    absent,
    counts,
    marked,
    period_covered,
    when_empty,
)
from knoria_core.query.compiler.knowledge import (
    denominator,
    metric_by_id,
    metric_of,
    period_column,
    table_label,
)
from knoria_core.query.compiler.meet import meet, merged
from knoria_core.query.compiler.order import finished
from knoria_core.query.compiler.result import (
    COMPARED_UNKNOWN,
    LOOKBACK_ONLY,
    Compiled,
    CompileError,
    distinct_points,
)
from knoria_core.query.compiler.single import ratio
from knoria_core.query.notes import Note, note
from knoria_core.query.readding import readds_snapshot_days
from knoria_core.query.snapshot_taken import (
    Taken,
    held_days,
    taken_columns,
    taken_counts,
    taken_flag,
)
from knoria_core.query.spec import Derived, Dimension, Measure, Period, QuerySpec
from knoria_core.sqltree import Names, aliased, all_of, cast, fragment, number, string, subquery
from knoria_core.sqltree import column as col

# Derived figures read along time: they need a dimension grained by day, week, month.
_ALONG_TIME = {"running_total", "moving_average", "previous"}
_STEPS = {
    "day": "INTERVAL '1' DAY",
    "week": "INTERVAL '7' DAY",
    "month": "INTERVAL '1' MONTH",
    "year": "INTERVAL '1' YEAR",
}
# A compare is over values known (ruled 2026-10-03): an unknown figure (a sum of values all
# NULL) is compared with nothing, so `=` and `<>` as SQL has them, never IS [NOT] DISTINCT
# FROM; a group's additive figure with no rows is 0 already (D6), compared as 0.
_COMPARE = {
    "=": exp.EQ,
    "!=": exp.NEQ,
    ">": exp.GT,
    ">=": exp.GTE,
    "<": exp.LT,
    "<=": exp.LTE,
}

# (spec, names) -> the aggregated query and what it says: the parts figures are made from.
Inner = Callable[[QuerySpec], tuple[exp.Select, Compiled]]


# Derived figures that add a figure across groups, and what they are called.
_ADDING = {"running_total": "누적", "share": "비중", "sum": "합"}


def _aggregation(snapshot: KnowledgeSnapshot, measure) -> tuple[str | None, bool]:
    """(the measure's aggregation, whether it is a ratio)."""
    metric = metric_of(snapshot, measure)
    if metric:
        return metric.aggregation, bool(metric.divide_by or measure.divide_by)
    return measure.aggregation, bool(measure.divide_by)


def additive(snapshot: KnowledgeSnapshot, spec: QuerySpec, measure) -> bool:
    """Whether the measure's values of groups add up to the value of their union: a sum
    or a count of rows, or distinct subjects each on one row (players by channel on the
    player table); not distinct subjects of many rows, an average, a percentile or a
    ratio."""
    aggregation, ratio_of = _aggregation(snapshot, measure)
    if ratio_of:
        return False
    if aggregation in {"sum", "count"}:
        return True
    return aggregation == "count_distinct" and _one_row_each(snapshot, spec, measure)


def _counted_on(snapshot: KnowledgeSnapshot, measure) -> str | None:
    metric = metric_of(snapshot, measure)
    return metric.table if metric else measure.table


def _own_date(snapshot: KnowledgeSnapshot, spec: QuerySpec, measure, table_id: str) -> str | None:
    """The date a figure is counted by in the period, or None where it is not decided
    (a table of several dates, none named; or two of its dates as buckets, which is the
    figure's is not the breakdown's order): then no bucket is its own (§2.1)."""
    metric = metric_of(snapshot, measure)
    named = spec.period.column if spec.period else None
    if not (metric and metric.time_column) and not (named and named.table == table_id):
        grained = {d.column for d in spec.dimensions if d.time_grain and d.table == table_id}
        if len(grained) > 1:
            return None
    try:
        return period_column(snapshot, snapshot.table(table_id), metric, spec)
    except CompileError:
        return None


def _denominator(snapshot: KnowledgeSnapshot, measure) -> MetricKnowledge | None:
    """A ratio's denominator, when it is counted on another table than its own."""
    metric = metric_of(snapshot, measure)
    below = denominator(measure, metric)
    if below is None:
        return None
    found = metric_by_id(snapshot, below)
    return None if found.table == _counted_on(snapshot, measure) else found


def _along(snapshot: KnowledgeSnapshot, spec: QuerySpec, measure, time_at: int) -> Dimension:
    """The time bucket as the figure's own part reads it: along its own date when the
    trend is over another date of its table or over a table it does not reach."""
    dimension = spec.dimensions[time_at]
    table = _counted_on(snapshot, measure)
    if spec.over is not None or table is None:
        return dimension
    return read_along(snapshot, spec, table, metric_of(snapshot, measure), dimension)


def _one_row_each(snapshot: KnowledgeSnapshot, spec: QuerySpec, measure) -> bool:
    """Whether each subject the measure counts is one row of what it is counted on, so
    that the groups of any breakdown hold it once between them."""
    metric = metric_of(snapshot, measure)
    table_id = _counted_on(snapshot, measure)
    column = metric.target_column if metric else measure.column
    if not column:
        return False
    if table_id == "over" and spec.over is not None:
        # The inner rows are one per their breakdown: a subject among it is one row per
        # value of the rest, when the outer breakdown keeps the rest.
        inner = [f"d{i}" for i in range(len(spec.over.dimensions))]
        outer = {d.column for d in spec.dimensions if d.table == "over"}
        return column in inner and set(inner) - {column} <= outer
    table = snapshot.table(table_id)
    day = _snapshot_day(table)
    if day is not None and not _one_day_each(spec, table, day):
        # A snapshot's subject is one row of each day: of several days, several rows.
        return False
    key = [k for k in table.key_columns if k not in table.temporal_partition_keys]
    return (table.key_verified and key == [column]) or [column] in table.unique_sets


def _snapshot_day(table: TableKnowledge) -> str | None:
    """A snapshot's day (its partition key): its subjects are its rows again each day."""
    if table.role != "snapshot" or not table.temporal_partition_keys:
        return None
    return table.temporal_partition_keys[0]


def _by_day(
    spec: QuerySpec,
    table: TableKnowledge,
    day: str,
    snapshot: KnowledgeSnapshot | None = None,
    measure: Measure | None = None,
) -> list[int]:
    """The dimensions that break a snapshot's rows down by the day they were taken: its
    own day, or (given the figure) a trend over another table's date its part reads along
    its day (a drill-across's shared time, read_along)."""
    found = []
    for i, d in enumerate(spec.dimensions):
        if not d.time_grain:
            continue
        if d.table == table.id and d.column == day:
            found.append(i)
        elif snapshot is not None and measure is not None:
            read = _along(snapshot, spec, measure, i)
            if read.table == table.id and read.column == day:
                found.append(i)
    return found


def _one_day_each(
    spec: QuerySpec,
    table: TableKnowledge,
    day: str,
    snapshot: KnowledgeSnapshot | None = None,
    measure: Measure | None = None,
) -> bool:
    """Whether each group of a snapshot's distinct subjects is of one of its days: the
    newest (no period, no trend by its day), the one day a period is, or a day of a daily
    trend."""
    along = _by_day(spec, table, day, snapshot, measure)
    if along:
        return spec.dimensions[along[0]].time_grain == "day"
    return spec.period is None or spec.period.start == spec.period.end


def _adds_days(snapshot: KnowledgeSnapshot, spec: QuerySpec, measure, derived: Derived) -> bool:
    """Whether a running total, a share or a sum adds up a snapshot's counts of different
    days (I5, query/readding.py, the plan's rule): each day's count is a state of that
    day, its subjects counted again the next. A sum of a snapshot's values is added over
    its days, and said so (`period.snapshot`)."""
    aggregation, ratio_of = _aggregation(snapshot, measure)
    table_id = _counted_on(snapshot, measure)
    if ratio_of or aggregation not in {"count", "count_distinct"} or table_id in {None, "over"}:
        return False
    table = snapshot.table(table_id)
    day = _snapshot_day(table)
    if day is None or derived.op not in {"running_total", "share", "sum"}:
        return False
    by_day = _by_day(spec, table, day, snapshot, measure)
    if derived.op == "running_total":
        time_at = next((i for i, d in enumerate(spec.dimensions) if d.time_grain), None)
        sums = time_at in by_day
    else:
        sums = derived.op == "share" and any(i != derived.within for i in by_day)
    return readds_snapshot_days(
        aggregation,
        one_day_each=_one_day_each(spec, table, day, snapshot, measure),
        sums_its_day=sums,
    )


def _one_day_share(snapshot: KnowledgeSnapshot, spec: QuerySpec, measure) -> str:
    """The two ways a snapshot's share is asked of one day at a time: of the period's last
    day, or of each day, the share within it."""
    table = snapshot.table(_counted_on(snapshot, measure) or "")
    day = _snapshot_day(table) or ""
    by = [
        d.label
        for i, d in enumerate(spec.dimensions)
        if i not in _by_day(spec, table, day, snapshot, measure) and not d.time_grain
    ]
    last = (
        f"기간의 마지막 날({spec.period.end}) 하루로" if spec.period else "기간 없이 최신일 하루로"
    )
    return (
        f"대신 (1) {last} 물어 그날의 {', '.join(by) or '전체'}별 비중을 구하거나, "
        f"(2) {labelled(snapshot, table.id, day)}을(를) 일 단위 기준으로도 넣어 날마다 그날 "
        "안의 비중(within)을 구하세요."
    )


def figure_kind(snapshot: KnowledgeSnapshot, spec: QuerySpec, measure: Measure) -> str:
    """`number`, or the type of the row's value a first, last, minimum or maximum picks
    (an inner query's output typed as its column)."""
    if measure.derive is not None or measure.gap or measure.between or measure.divide_by:
        return "number"
    agg, table, column = measure.aggregation, measure.table, measure.column
    metric = metric_of(snapshot, measure)
    if metric is not None:
        agg, table, column = metric.aggregation, metric.table, metric.target_column
    if agg not in ("min", "max", "first", "last") or not table or not column:
        return "number"
    if table == "over":
        from knoria_core.query.compiler.over import inner_kind

        if spec.over is None:
            return "number"
        kind = inner_kind(snapshot, spec.over, column)
    else:
        kind = column_type(snapshot.table(table), column)
    return "number" if is_number(kind) else kind.lower()


def _reads_back(derived: Derived) -> bool:
    """Whether a figure reads the periods before its own: the period before, the change
    from it, a moving average."""
    return derived.op in {"previous", "moving_average"} or (
        derived.op == "change_rate" and derived.other is None
    )


def needs_post(spec: QuerySpec) -> bool:
    return bool(
        spec.compare
        or spec.top_per_group
        or spec.offset
        or any(m.derive or m.period_shift for m in spec.measures)
        # A time-bucketed answer is read over a calendar of its periods (§2.3); a bucket of
        # an inner query's value is a breakdown of its rows, of no calendar (D9's own time).
        or any(d.fill or (d.time_grain and d.table != "over") for d in spec.dimensions)
    )


# Beside the question's rows over a calendar: 1 on each of them, NULL on a period of none.
PRESENT = "present"


def _calendar(
    grain: str,
    period: Period | None,
    rows: exp.Select,
    names: Names,
    time: str = "d0",
    before: int = 0,
) -> exp.Select:
    """Every period of the grain from the question's start to its end, or from the rows'
    first to their last (`before` periods before the rows' first too, read back only): one
    row `d` (a DATE) each."""
    step = _STEPS[grain]
    unnested = names("u")
    if period:
        first, last = (
            fragment(
                "CAST(date_trunc(:g, CAST(:d AS DATE)) AS DATE)",
                g=string(grain),
                d=string(str(day)),
            )
            for day in (period.start, period.end)
        )
        return fragment(
            f"SELECT {unnested}.d FROM UNNEST(sequence(:lo, :hi, {step})) AS {unnested}(d)",
            lo=first,
            hi=last,
        )
    alias = names("r")
    bounds = exp.select(
        exp.alias_(fragment("min(CAST(:d AS DATE))", d=col(alias, time)), "low"),
        exp.alias_(fragment("max(CAST(:d AS DATE))", d=col(alias, time)), "high"),
    ).from_(subquery(rows, alias))
    ends = names("b")
    low = f"date_add('{grain}', {-before}, {ends}.low)" if before else f"{ends}.low"
    days = fragment(
        f"SELECT {unnested}.d FROM {ends} CROSS JOIN "
        f"UNNEST(sequence({low}, {ends}.high, {step})) AS {unnested}(d)"
    )
    table = days.find(exp.Table)
    table.replace(subquery(bounds, ends))
    return days


def _flag(covered: exp.Expression | None) -> exp.Expression:
    """1 where `covered` holds (None: everywhere), else 0."""
    if covered is None:
        return number(1)
    return exp.Case(ifs=[exp.If(this=covered, true=number(1))], default=number(0))


def _own_grouped(snapshot: KnowledgeSnapshot, spec: QuerySpec, time_at: int) -> bool:
    """A breakdown beside the time bucket on the column it buckets a figure by, its raw
    value: each figure on its own date (§2.3 rule 1), so any figure's (oracle 4302)."""
    raw = {
        (d.table, d.column)
        for i, d in enumerate(spec.dimensions)
        if i != time_at and not d.time_grain and not d.bins and d.rows_in is None
    }
    timed = spec.dimensions[time_at]
    bucketed = set()
    for m in spec.measures:
        if _counted_on(snapshot, m) is None:
            continue  # a figure made of others: its rows are theirs
        on = _along(snapshot, spec, m, time_at)
        bucketed.add((on.table, on.column))
        if (below := _denominator(snapshot, m)) is not None and spec.over is None:
            under = read_along(snapshot, spec, below.table, below, timed)
            bucketed.add((under.table, under.column))
    return bool(raw & bucketed)


def on_own_time(snapshot: KnowledgeSnapshot, spec: QuerySpec, time_at: int) -> bool:
    """Whether the time bucket buckets each figure by its own date (§2.3 rule 1: then
    the answer is a calendar, every bucket a row). Figures of an inner query's rows
    (over) have none: its result has no dated columns (D9), so no calendar of their own
    (2026-10-05, oracle 7994: a ratio of two outer counts by a month of an inner date
    walked one, a row for a month no inner row was of)."""
    counted = [(m, t) for m in spec.measures if (t := _counted_on(snapshot, m)) and t != "over"]
    return bool(counted) and all(
        _own_date(snapshot, spec, m, t) == _along(snapshot, spec, m, time_at).column
        for m, t in counted
    )


def calendar_bounds(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, time_at: int, own_time: bool
) -> SpineRange:
    """The calendar's first and last day (knowledge.sql.spine_range, both compilers); no
    days (None) where the rows' own bound it."""
    counted = sorted({t for m in spec.measures if (t := _counted_on(snapshot, m)) and t != "over"})
    if not counted:
        # Figures of an inner question's rows (over): its rows bound the calendar.
        return SpineRange(None, None, measured=True)
    # The period bounds the calendar where each figure counts it by the date it is
    # bucketed by; a period on another date leaves the buckets to the data's cover.
    if spec.period and own_time:
        return spine_range(
            [snapshot.table(t) for t in counted], (spec.period.start, spec.period.end)
        )
    # With no period, a figure's data bounds the calendar where the bucket is its table's
    # partition key or an event table's own time; another date's range is not measured,
    # and is the rows' own.
    dated = all(
        (bucket := _along(snapshot, spec, m, time_at).column)
        == (snapshot.table(t).temporal_partition_keys or [None])[0]
        or (snapshot.table(t).role == "event" and bucket == _own_date(snapshot, spec, m, t))
        for m in spec.measures
        if (t := _counted_on(snapshot, m)) and t != "over"
    )
    if dated:
        return spine_range([snapshot.table(t) for t in counted], None)
    return SpineRange(None, None, measured=True)  # the rows' own, by definition


def prefilter_keeps_groups(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, *, inner: bool = False
) -> bool:
    """Whether the figures' own conditions may keep the rows read (WHERE) without losing
    a group of the question's rows (§2.3 rule 1): with no breakdown, or a time bucket
    alone whose calendar the knowledge bounds, every bucket a row whatever rows are read.
    Elsewhere a figure's conditions stay inside its aggregate. One rule for a metric's
    filters and a measure's own conditions (single.OneTable).

    `inner`: an inner query (over). Its rows are not shown: they are the subjects of the
    statistic over them, those its figures count (review session ruling 2026-10-01); a
    subject of no counted row would silently change the statistic, so its figures'
    conditions keep the rows read, and the answer says whom it counts (over.population)."""
    if inner or not spec.dimensions:
        return True
    [dimension, *more] = spec.dimensions
    if more or not dimension.time_grain or spec.over is not None:
        return False
    own = on_own_time(snapshot, spec, 0)
    if not (own or dimension.fill):
        return False
    bounded = calendar_bounds(snapshot, spec, 0, own)
    return bounded.start is not None and bounded.end is not None


def post_query(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, names: Names, inner: Inner
) -> tuple[exp.Select, Compiled]:
    measures = spec.measures
    base = [i for i, m in enumerate(measures) if m.derive is None]
    if not base:
        raise CompileError("derive.no_base")
    for m in measures:
        d = m.derive
        if d is None:
            continue
        for ref in (d.of, d.other):
            if ref is not None and (not 0 <= ref < len(measures) or measures[ref].derive):
                raise CompileError("derive.of", measure=m.label, ref=ref)
        # A figure that does not add up across groups (distinct subjects, an average, a
        # ratio) is not added up again: its running total, share or sum is another figure.
        if d.op in _ADDING:
            for ref in (d.of, d.other):
                if ref is not None and _adds_days(snapshot, spec, measures[ref], d):
                    tail = (
                        "지금까지의 대상 수는 대상마다 첫 날을 구한 뒤(over) 그 날로 세세요."
                        if d.op == "running_total"
                        else _one_day_share(snapshot, spec, measures[ref])
                    )
                    counted = _counted_on(snapshot, measures[ref])
                    raise CompileError(
                        "derive.snapshot_days",
                        measure=m.label,
                        table=counted,
                        table_label=table_label(snapshot, counted),
                        of=measures[ref].label,
                        what=_ADDING[d.op],
                        hint=f" {tail}",
                    )
                if ref is not None and not additive(snapshot, spec, measures[ref]):
                    raise CompileError(
                        "derive.not_additive",
                        measure=m.label,
                        of=measures[ref].label,
                        what=_ADDING[d.op],
                    )
        if d.op in {"difference", "sum", "ratio"} and d.other is None:
            raise CompileError("derive.two", measure=m.label, op=d.op)
    time_at = next((i for i, d in enumerate(spec.dimensions) if d.time_grain), None)
    along = [
        m
        for m in measures
        if m.derive
        and (
            m.derive.op in _ALONG_TIME or (m.derive.op == "change_rate" and m.derive.other is None)
        )
    ]
    if along and time_at is None:
        raise CompileError("derive.no_time", measure=along[0].label)
    # Figures read along time are read over a calendar (a time spine): every period is a
    # row, an empty one too, and a moving average or the period before reads back past
    # the question's start as far as it needs, cut to the question's period after.
    grain = spec.dimensions[time_at].time_grain if time_at is not None else None
    # A time-bucketed answer on each figure's own time has a row for every period of the
    # question's, or of what its data covers (COMPILER-DESIGN §2.3): an empty one too,
    # 0 for a count or a sum; a bucket on another date is a calendar of no figure's data
    # (only fill asks for every period of it). A figure reading periods before its own
    # walks a calendar to compute (a period of no rows adds no row then).
    own_time = time_at is not None and on_own_time(snapshot, spec, time_at)
    # Over an inner query's rows a bucket is of no figure's own time; a figure read along
    # it (a running total of new subjects by their first day) walks the calendar its rows
    # bound, every day a row.
    filled = (
        any(d.fill for d in spec.dimensions) or own_time or (spec.over is not None and bool(along))
    )
    reads_back = [m for m in along if _reads_back(m.derive)]
    # A breakdown on the bucketed column itself (its raw value) decides the bucket: no
    # calendar crossed with it (§2.3; oracle 5319, 2026-10-05), and none to read along.
    if time_at is not None and _own_grouped(snapshot, spec, time_at):
        if along or any(d.fill for d in spec.dimensions):
            timed = spec.dimensions[time_at]
            raise CompileError("time.own_grouped", column=timed.column, grain=grain)
        filled = False
    spine = grain is not None and (bool(reads_back) or filled)
    lookback = max(
        [
            (m.derive.periods or 1) - 1 if m.derive.op == "moving_average" else 1
            for m in along
            if m.derive.op in {"moving_average", "previous", "change_rate"}
        ],
        default=0,
    )
    shifts = sorted({measures[i].period_shift for i in base if measures[i].period_shift})
    if shifts and spec.over is not None:
        raise CompileError("shift.over_unsupported")
    # Before the period's check: a retry that adds a period is refused again here.
    if shifts and time_at is not None:
        raise CompileError("shift.time_dimension")
    if shifts and spec.period is None:
        raise CompileError("shift.period")

    notes: list[Note] = []
    # One aggregation per period: the question's, and each shifted one.
    parts: list[tuple[str | None, list[int], exp.Select, Compiled]] = []
    # The question's own rows, without what is read back before it.
    asked: list[exp.Select] = []
    for shift in [None, *shifts]:
        indices = [i for i in base if measures[i].period_shift == shift]
        if not indices:
            continue
        period = shifted(spec.period, shift) if shift and spec.period else spec.period
        side = spec.model_copy(
            update={
                "measures": [
                    measures[i].model_copy(update={"period_shift": None}) for i in indices
                ],
                "period": period,
                "compare": [],
                "top_per_group": None,
                "offset": 0,
            }
        )
        query, said = inner(side)
        asked.append(query)
        if spine and lookback and period and grain:
            # The periods before the question's, aggregated on their own and set before
            # it: the question's periods are computed as they would be alone.
            first_bucket = grain_start(period.start, grain, 0)
            before = period.model_copy(
                update={
                    "start": grain_start(period.start, grain, -lookback),
                    "end": first_bucket - timedelta(days=1),
                }
            )
            earlier, _ = inner(side.model_copy(update={"period": before}))
            query = exp.union(query, earlier, distinct=False)
        parts.append((shift, indices, query, said))
        notes.extend(n for n in said.notes if n not in notes)
        if shift and period:
            notes.append(note(f"shift.{shift}", start=str(period.start), end=str(period.end)))

    count = len(spec.dimensions)
    aliases = [names("s") for _ in parts]
    first = parts[0]
    name_columns = {d: c for *_, p in parts for d, c in p.name_columns.items()}
    code_columns = {d: c for *_, p in reversed(parts) for d, c in p.code_columns.items()}
    kind_columns = {d: c for *_, p in parts for d, c in p.kind_columns.items()}

    def group_of(i: int) -> list[exp.Expression]:
        """A breakdown's group: its value, and which identifier it is (id.per_group)."""
        return [col(None, f"d{i}"), *([col(None, f"d{i}_kind")] if f"d{i}" in kind_columns else [])]

    dims: list[str] = []
    for i in range(count):
        dims.append(f"d{i}")
        if f"d{i}" in kind_columns:
            dims.append(f"d{i}_kind")
        if f"d{i}" in name_columns:
            dims.append(f"d{i}_name")
    # Shown as its column's type, a time bucket of several dates as text (B2).
    timed = {f"d{i}" for i, d in enumerate(spec.dimensions) if d.time_grain}
    level1: list[exp.Expression] = [
        aliased(merged(d, aliases, len(parts), d not in timed), d) for d in dims
    ]
    # The groups the lookback alone holds, carried after the answer's columns.
    side: list[str] = []
    covered: Covered | None = None
    periods = ""
    question_start: exp.Expression | None = None
    if spine and grain is not None:
        if len(parts) != 1:
            # A shift beside a time breakdown was refused above (shift.time_dimension).
            raise AssertionError("a time spine beside a period shift")
        rows, time = aliases[0], f"d{time_at}"
        # The calendar's days: the question's period where the figures' data covers it,
        # or the whole cover (knowledge.sql.spine_range, both compilers); the rows' own
        # where a first day was never measured, and said.
        counted = sorted({t for m in measures if (t := _counted_on(snapshot, m)) and t != "over"})
        on_axis = spec.period is not None and own_time
        bounded = calendar_bounds(snapshot, spec, time_at, own_time)
        if not bounded.measured:
            said = note(
                "period.spine_from_rows",
                tables=", ".join(table_label(snapshot, t) for t in counted),
            )
            if said not in notes:
                notes.append(said)
        calendar_period = (
            Period(start=bounded.start, end=bounded.end)
            if bounded.start is not None and bounded.end is not None
            else None
        )
        # Periods before the question's are read for its first ones; with no period, the
        # calendar is the data's cover and nothing is before it.
        extended = bool(spec.period and lookback)
        read = (
            calendar_period.model_copy(
                update={"start": grain_start(calendar_period.start, grain, -lookback)}
            )
            if calendar_period and extended
            else calendar_period
        )
        if extended and spec.period:
            # The first period of the question's, where what was read back before it ends.
            question_start = fragment(
                "CAST(date_trunc(:g, CAST(:d AS DATE)) AS DATE)",
                g=string(grain),
                d=string(str(spec.period.start)),
            )
        # A calendar of the rows (no first day measured): a figure read back from its
        # first period reads the periods before it, which no row holds and a figure's data
        # may cover (§2.3 rule 3), laid first and cut away from the rows' first.
        from_rows = lookback if read is None and not spec.period else 0
        if from_rows:
            question_start = exp.Subquery(
                this=exp.select(fragment("min(CAST(:d AS DATE))", d=col(None, time))).from_(
                    subquery(first[2], names("f"))
                )
            )
        calendar = _calendar(grain, read, first[2], names, time, before=from_rows)
        # Unless the period is on the date it is bucketed by, rows of no such date are a
        # group of their own (after the dated ones): the calendar holds one bucket of
        # none, a row only where rows have none.
        undated = not on_axis
        if undated:
            calendar = exp.union(
                calendar,
                exp.select(aliased(cast(exp.Null(), "DATE"), "d")),
                distinct=False,
            )
        others = [d for d in dims if d != time]
        groups = ""
        periods = names("c")
        source = exp.Select().from_(subquery(calendar, periods))
        joined = exp.NullSafeEQ if undated else exp.EQ
        on: list[exp.Expression] = [
            joined(this=cast(col(rows, time), "DATE"), expression=col(periods, "d"))
        ]
        if others:
            # Every group of the rest of the breakdown has every period: the groups of the
            # question's rows, not of the periods read back before them.
            groups = names("o")
            if question_start is not None and extended:
                values = _asked_groups(first[2], others, time, question_start, names)
                side = LOOKBACK_ONLY
            else:
                values = (
                    exp.select(*(col(None, d) for d in others))
                    .distinct()
                    .from_(subquery(asked[0], names("q")))
                )
            source = source.join(subquery(values, groups), join_type="CROSS")
            on += [exp.NullSafeEQ(this=col(rows, d), expression=col(groups, d)) for d in others]
        # Each row of the question's marked: a period of none is told apart from a row of
        # no date.
        present = exp.select(exp.Star(), aliased(number(1), PRESENT)).from_(
            subquery(first[2], names("p"))
        )
        source = source.join(subquery(present, rows), on=exp.and_(*on), join_type="LEFT")
        if undated:
            source = source.where(
                exp.or_(
                    exp.not_(exp.Is(this=col(periods, "d"), expression=exp.Null())),
                    exp.EQ(this=col(rows, PRESENT), expression=number(1)),
                )
            )
        level1 = [aliased(col(periods, "d") if d == time else col(groups, d), d) for d in dims]
        if not filled:
            # A period of no rows of the question's is read for the figures before it, and
            # shown only when the calendar is its figures' own (or asked for: fill).
            had = exp.Case(
                ifs=[
                    exp.If(
                        this=exp.Is(this=col(rows, PRESENT), expression=exp.Null()), true=number(0)
                    )
                ],
                default=number(1),
            )
            level1.append(aliased(had, "had"))
        level1 += [aliased(col(groups, c), c) for c in side]
        covered = Covered(
            snapshot,
            names,
            grain,
            spec.period,
            counted=True,
            before=read.start if extended and read else None,
            beside=frozenset(t for m in measures if (t := _counted_on(snapshot, m))),
            from_rows=question_start if from_rows else None,
        )
    else:
        # Each period's groups marked, when they meet: a group one lacks is of no rows.
        apart = count and len(parts) > 1
        if apart and (who := met_on_who(snapshot, spec.dimensions)) is not None:
            raise CompileError("meet.row_identity", column=who)
        source = meet(
            [(aliases[k], marked(p[2]) if apart else p[2]) for k, p in enumerate(parts)], count
        )
    # The figures a moving average is of: it has a value only where the data covers each
    # of its periods, whatever the figure is.
    averaged = {m.derive.of for m in measures if m.derive and m.derive.op == "moving_average"}
    for k, (shift, indices, _, _) in enumerate(parts):
        for j, i in enumerate(indices):
            value: exp.Expression = col(aliases[k], f"m{j}")
            if covered is not None and time_at is not None:
                # A period without rows counts nothing where the data covers it; its
                # average or ratio is not zero.
                within = covered.of(
                    _counted_on(snapshot, measures[i]),
                    _along(snapshot, spec, measures[i], time_at),
                    col(periods, "d"),
                )
                none = exp.Is(this=col(aliases[0], PRESENT), expression=exp.Null())
                value = when_empty(value, counts(snapshot, measures[i]), within, none)
                if counts(snapshot, measures[i]) or i in averaged:
                    # Whether the data covers the period, told apart from a sum not known:
                    # what a moving average of whole windows counts. A ratio's period is
                    # covered by the data of both its sides.
                    below = _denominator(snapshot, measures[i])
                    both = all_of(
                        [
                            within,
                            covered.of(
                                below.table,
                                _along(snapshot, spec, Measure(metric=below.id, label=""), time_at),
                                col(periods, "d"),
                            )
                            if below
                            else None,
                        ]
                    )
                    seen = exp.Case(
                        ifs=[exp.If(this=none.copy(), true=_flag(both))], default=number(1)
                    )
                    level1.append(aliased(seen, f"cv{i}"))
            elif apart:
                period = shifted(spec.period, shift) if shift and spec.period else spec.period
                seen = period_covered(snapshot, _counted_on(snapshot, measures[i]), period)
                value = when_empty(
                    value,
                    counts(snapshot, measures[i]),
                    None if seen else exp.false(),
                    absent(aliases[k]),
                )
            level1.append(aliased(value, f"b{i}"))
    # The snapshots read along their days: whether each period was taken, counted over the
    # calendar and carried after the answer's columns.
    taken: list[Taken] = []
    if covered is not None and grain is not None:
        for j, (table_id, alias) in enumerate(covered.taken.items()):
            since, until = held_days(snapshot.table(table_id))
            was = taken_flag(
                col(periods, "d"),
                col(alias, "d"),
                grain_start(since, grain, 0) if since else None,
                grain_start(until, grain, 0) if until else None,
            )
            level1.append(aliased(was, f"tk{j}"))
            averages = [
                (len(dims) + i, m.label, m.derive.periods or 1)
                for i, m in enumerate(measures)
                if m.derive
                and m.derive.op == "moving_average"
                and _counted_on(snapshot, measures[m.derive.of]) == table_id
            ]
            label = table_label(snapshot, table_id)
            taken.append(Taken(table=label, grain=grain, averages=tuple(averages)))
        # A part's own note of a snapshot's days is said from the rows instead.
        labels = {t.table for t in taken}
        notes = [n for n in notes if n.code != "empty.snapshot" or n.params["table"] not in labels]
    days = list(taken_columns(len(taken)))
    if covered is not None:
        source = covered.join(source)
        notes.extend(n for n in covered.notes if n not in notes)

    def b(i: int) -> exp.Column:
        return col(None, f"b{i}")

    def over(
        along_time: bool = False, within: int | None = None, frame: exp.Expression | None = None
    ):
        """OVER the groups: along time for time-ordered figures, else the whole."""
        if along_time:
            others = [c for i in range(count) if i != time_at for c in group_of(i)]
            return {
                "partition_by": others,
                "order": exp.Order(expressions=[exp.Ordered(this=col(None, f"d{time_at}"))]),
                **({"spec": frame} if frame is not None else {}),
            }
        if within is not None:
            return {"partition_by": group_of(within)}
        return {}

    def windowed(value: exp.Expression, **how) -> exp.Window:
        return exp.Window(this=value, **how)

    def rows_frame(start: exp.Expression | str, end: str) -> exp.WindowSpec:
        return exp.WindowSpec(kind="ROWS", start=start, start_side="PRECEDING", end=end)

    # Figures that read periods before their own (level 2) are computed over what was read
    # back; the rows are then cut to the question's periods, and every other figure (a
    # share of the total, a running total, each group's first) is of those rows only.
    carried = [*(["had"] if spine and not filled else []), *side]
    level2: list[exp.Expression] = [
        *(col(None, d) for d in dims),
        *(b(i) for i in base),
        *(col(None, c) for c in carried),
    ]
    if taken and time_at is not None:
        # Over every period read, before the rows are cut to the question's.
        whole = {"partition_by": [col(None, f"d{i}") for i in range(count) if i != time_at]}
        read_at = col(None, f"d{time_at}")
        tallies = [
            windowed(c, **whole)
            for j in range(len(taken))
            for c in taken_counts(col(None, f"tk{j}"), read_at)
        ]
        level2 += [aliased(c, n) for c, n in zip(tallies, taken_columns(len(taken)), strict=True)]
    level3: list[exp.Expression] = [col(None, d) for d in dims]
    for index, m in enumerate(measures):
        d = m.derive
        if d is None:
            level3.append(aliased(b(index), f"m{index}"))
            continue
        of = b(d.of)
        other = b(d.other) if d.other is not None else None
        if d.op == "difference":
            value = exp.Sub(this=of, expression=other)
        elif d.op == "sum":
            value = exp.Add(this=of, expression=other)
        elif d.op == "ratio":
            value = ratio(of, other)
        elif d.op == "change_rate" and other is not None:
            value = fragment("(CAST(:a AS DOUBLE) - :b) / nullif(:b, 0)", a=of, b=other)
        elif d.op == "change_rate":
            before = windowed(fragment("lag(:a)", a=of), **over(along_time=True))
            value = fragment("(CAST(:a AS DOUBLE) - :b) / nullif(:b, 0)", a=of, b=before)
        elif d.op == "share":
            if d.within is not None and not 0 <= d.within < count:
                raise CompileError("derive.within", measure=m.label, within=d.within)
            if d.within is not None and count < 2:
                # Each group of the only breakdown holds one row: every share is 100%.
                raise CompileError("derive.within_whole", measure=m.label)
            total = windowed(fragment("sum(:a)", a=of), **over(within=d.within))
            value = ratio(of, total)
        elif d.op == "running_total":
            frame = rows_frame("UNBOUNDED", "CURRENT ROW")
            value = windowed(fragment("sum(:a)", a=of), **over(along_time=True, frame=frame))
        elif d.op == "moving_average":
            if not d.periods or d.periods < 1:
                raise CompileError("derive.periods", measure=m.label)
            average = windowed(
                fragment("avg(:a)", a=of),
                **over(along_time=True, frame=rows_frame(number(d.periods - 1), "CURRENT ROW")),
            )
            # Of as many periods as it says, or none: a calendar's first periods have fewer
            # before them, as its first has no period before; a period the data does not
            # cover is none either, whatever the figure, and nor is a period of no value (an
            # average's empty one): the window is strict (§2.3).
            held = windowed(
                fragment("sum(:a)", a=col(None, f"cv{d.of}")),
                **over(along_time=True, frame=rows_frame(number(d.periods - 1), "CURRENT ROW")),
            )
            valued = windowed(
                fragment("count(:a)", a=of.copy()),
                **over(along_time=True, frame=rows_frame(number(d.periods - 1), "CURRENT ROW")),
            )
            whole = exp.and_(
                exp.EQ(this=held, expression=number(d.periods)),
                exp.EQ(this=valued, expression=number(d.periods)),
            )
            value = exp.Case(ifs=[exp.If(this=whole, true=average)])
        else:  # previous
            value = windowed(fragment("lag(:a)", a=of), **over(along_time=True))
        if time_at is not None and (
            d.op in _ALONG_TIME or (d.op == "change_rate" and other is None)
        ):
            # A figure read along time is of a dated row only: rows of no date have none.
            undated_row = exp.Is(this=col(None, f"d{time_at}"), expression=exp.Null())
            value = exp.Case(ifs=[exp.If(this=undated_row, true=exp.Null())], default=value)
        if _reads_back(d):
            level2.append(aliased(value, f"m{index}"))
            level3.append(col(None, f"m{index}"))
        else:
            level3.append(aliased(value, f"m{index}"))

    level3 += [col(None, c) for c in [*side, *days]]
    outputs = [*dims, *(f"m{i}" for i in range(len(measures)))]
    # Columns named, never *: a person kept from some columns is refused any *.
    level4: list[exp.Expression] = [col(None, o) for o in [*outputs, *side, *days]]
    top = spec.top_per_group
    if top:
        if not 0 <= top.dimension < count or not 0 <= top.measure < len(measures):
            raise CompileError("top_per_group.index", dimension=top.dimension, measure=top.measure)
        # Ties within a group by the other columns in order (the plan's TotalOrder): the
        # same rows are kept every time.
        ties = [exp.Ordered(this=col(None, f"d{i}")) for i in range(count) if i != top.dimension]
        rank = exp.Window(
            this=exp.RowNumber(),
            partition_by=group_of(top.dimension),
            order=exp.Order(
                expressions=[
                    exp.Ordered(this=col(None, f"m{top.measure}"), desc=True, nulls_first=False),
                    *ties,
                ]
            ),
        )
        level4.append(aliased(rank, "rn"))
        notes.append(
            note(
                "top.per_group",
                dimension=spec.dimensions[top.dimension].label,
                measure=measures[top.measure].label,
                n=top.n,
            )
        )
    # D11: compare keeps groups (in level 4's WHERE, before its rank is numbered), then
    # the first n of each group.
    kept: list[exp.Expression] = []
    for c in spec.compare:
        if not 0 <= c.measure < len(measures) or (
            c.other is not None and not 0 <= c.other < len(measures)
        ):
            raise CompileError("compare.index", measure=c.measure)
        if (c.other is None) == (c.value is None):
            raise CompileError("compare.value")
        mine = figure_kind(snapshot, spec, spec.measures[c.measure])
        theirs = (
            figure_kind(snapshot, spec, spec.measures[c.other]) if c.other is not None else "number"
        )
        if mine != theirs:
            # Trino compares no date, text or boolean with a number (TYPE_MISMATCH).
            raise CompileError(
                "compare.unlike",
                measure=spec.measures[c.measure].label,
                kind=mine,
                other=spec.measures[c.other].label if c.other is not None else "숫자",
            )
        right = col(None, f"m{c.other}") if c.other is not None else number(c.value)
        kept.append(_COMPARE[c.op](this=col(None, f"m{c.measure}"), expression=right))
        said = measures[c.other].label if c.other is not None else f"{c.value:g}"
        notes.append(note("compare.kept", measure=measures[c.measure].label, op=c.op, other=said))

    level1_query = source.select(*level1)
    level2_query = exp.Select(expressions=level2).from_(subquery(level1_query, names("b")))
    level3_query = exp.Select(expressions=level3).from_(subquery(level2_query, names("v")))
    cut: list[exp.Expression] = []
    if question_start is not None and time_at is not None:
        # The periods read before the question's were for the figures of level 2 only; the
        # bucket of rows of no date is none of them, a group of its own (kept).
        bucket = col(None, f"d{time_at}")
        cut.append(
            exp.or_(
                exp.Is(this=bucket, expression=exp.Null()),
                exp.GTE(this=bucket.copy(), expression=question_start),
            )
        )
    if "had" in carried:
        cut.append(exp.EQ(this=col(None, "had"), expression=number(1)))
    if cut:
        level3_query = level3_query.where(exp.and_(*cut))
    compared: list[str] = []
    after: list[str] = []
    if kept:
        # How many groups have a compared figure of no value known, counted over every
        # group before the compare keeps any (its WHERE), carried last.
        asked = sorted(
            {c.measure for c in spec.compare}
            | {c.other for c in spec.compare if c.other is not None}
        )
        unknown = exp.or_(*(exp.Is(this=col(None, f"m{i}"), expression=exp.Null()) for i in asked))
        counted = exp.Window(this=exp.func("count_if", unknown), over="OVER")
        level3_query = exp.Select(
            expressions=[
                *(col(None, o) for o in [*outputs, *side, *days]),
                aliased(counted, COMPARED_UNKNOWN),
            ]
        ).from_(subquery(level3_query, names("u")))
        level4.append(col(None, COMPARED_UNKNOWN))
        compared = [measures[i].label for i in asked]
        after = [COMPARED_UNKNOWN]
    level4_query = exp.Select(expressions=level4).from_(subquery(level3_query, names("a")))
    if kept:
        level4_query = level4_query.where(exp.and_(*kept))
    query = exp.Select(expressions=[col(None, o) for o in [*outputs, *side, *days, *after]]).from_(
        subquery(level4_query, names("w"))
    )
    if top:
        query = query.where(exp.LTE(this=col(None, "rn"), expression=number(top.n)))
    query = finished(
        query,
        spec,
        names,
        rank=len(dims) + 1 if count else None,
        time=dims.index(f"d{time_at}") + 1 if time_at is not None else None,
        fallback=(
            # Each group's first n together, best first.
            [
                exp.Ordered(this=number(dims.index(f"d{top.dimension}") + 1)),
                exp.Ordered(this=number(len(dims) + top.measure + 1), desc=True, nulls_first=False),
            ]
            if top
            else None
        ),
    )
    return query, Compiled(
        sql="",
        base_table=first[3].base_table,
        notes=notes,
        code_columns={d: c for d, c in code_columns.items() if d not in name_columns},
        name_columns=name_columns,
        kind_columns=kind_columns,
        lookback_only=str(read.start) if side and read else "",
        taken=taken,
        points=distinct_points(p for *_, said in parts for p in said.points),
        compared=compared,
    )


def _asked_groups(
    rows: exp.Select, others: list[str], time: str, start: exp.Expression, names: Names
) -> exp.Select:
    """The groups of the rest of the breakdown the question's periods hold (from `start`),
    each with the first three the periods read back before them alone hold, by name, and
    how many those are: what the answer leaves out, said beside it (LOOKBACK_ONLY)."""
    shown = [f"{d}_name" if f"{d}_name" in others else d for d in others if not d.endswith("_name")]
    asked = fragment(
        "max(CASE WHEN :t IS NULL OR CAST(:t AS DATE) >= :s THEN 1 ELSE 0 END)",
        t=col(None, time),
        s=start,
    )
    flagged = (
        exp.select(*(col(None, d) for d in others), aliased(asked, "asked"))
        .from_(subquery(rows, names("q")))
        .group_by(*(number(p) for p in range(1, len(others) + 1)))
    )
    labels = [
        exp.Coalesce(this=cast(col(None, d), "VARCHAR"), expressions=[string("NULL")])
        for d in shown
    ]
    label = labels[0] if len(labels) == 1 else exp.ConcatWs(expressions=[string(" / "), *labels])
    ranked = exp.select(
        *(col(None, d) for d in others),
        col(None, "asked"),
        aliased(label, "g"),
        aliased(
            exp.Window(
                this=exp.RowNumber(),
                partition_by=[col(None, "asked")],
                order=exp.Order(expressions=[exp.Ordered(this=label.copy())]),
            ),
            "rk",
        ),
    ).from_(subquery(flagged, names("q")))
    *first, many = LOOKBACK_ONLY
    named = exp.select(
        *(col(None, d) for d in others),
        col(None, "asked"),
        *(
            aliased(
                exp.Window(
                    this=fragment(
                        "max(CASE WHEN asked = 0 AND rk = :n THEN g END)", n=number(n + 1)
                    )
                ),
                c,
            )
            for n, c in enumerate(first)
        ),
        aliased(exp.Window(this=fragment("sum(1 - asked)")), many),
    ).from_(subquery(ranked, names("q")))
    return (
        exp.select(*(col(None, d) for d in [*others, *LOOKBACK_ONLY]))
        .from_(subquery(named, names("q")))
        .where(exp.EQ(this=col(None, "asked"), expression=number(1)))
    )
