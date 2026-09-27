"""The spec interpreter: a QuerySpec's answer counted by definition, with no plan and no SQL.

COMPILER-DESIGN.md §5.1. It reads the QuerySpec contract (query/spec.py), the knowledge
MODEL fields (roles, keys, joins, exclusion columns, partitions) and the rows, and counts:
rows are enumerated per group, table rules and row conditions are applied first, the
calendar is walked bucket by bucket, gaps are taken per subject by sorting, funnel chains
are followed per subject, snapshot days are chosen per definition and N:1 parents are
looked up in dictionaries.

Independence: pure standard library. Nothing from knoria_core.query.compiler, from
knoria_core.knowledge.sql or from any other helper that computes rules, paths or dates is
imported; only the pydantic models are. Where the doc defines a meaning (`!=` keeps NULL
rows, rules before gaps) this module follows the doc even where the compiler differs.
Where neither the doc nor spec.py says, the choice is made once, in DEFINITIONS below.

M0 reads QuerySpec + KnowledgeSnapshot; M1 moves it onto BoundSpec (the rules stay).
"""

import itertools
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

import knoria_core.query.spec as contract
from knoria_core.analysis.interpret import Filter
from knoria_core.knowledge.model import (
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from knoria_core.query.spec import Condition, Dimension, Measure, QuerySpec, RowsIn

# ======================================================================================
# DEFINITIONS: what the doc and spec.py leave open, chosen once and only here.
# ======================================================================================

# D1 (§2.1 note) A week starts on Monday: a week bucket is its Monday.
WEEK_START = 0
# D2 (§2.3) The predicates whose complement keeps the NULL rows.
NULL_KEPT = frozenset({"!=", "not in", "not like"})
# D3 (§2.3.1) Table rules: a row holding a column's `excludes_rows_when` value is out; a
# NULL is not that value. A rule is inherited through N:1 joins, transitively: a row whose
# parent row is out is out. A row with no parent row (an orphan) keeps.
# D4 A table with temporal partition keys is read on its newest partition
# (`latest_partition`, else the newest value present) unless the question has a period
# (on whichever date: pruning partitions is an optimisation and never changes a value,
# §2.3.3), a time bucket groups by the key, or (event tables) any time bucket groups
# the table's rows: a series of events is read in full. A snapshot bucketed by another
# date (a signup month) describes its newest day (1단계).
# D5 (§2.2 DaySelection, I8, §3) A snapshot measure whose time is the snapshot's day:
#   count reads ONE day per bucket (the newest day the table has rows in bucket ∩ period,
#   the same day for every group): a count is not added over days (I8). sum, avg, min,
#   max and count_distinct read every day of the range: a sum adds up over days while
#   carry-over is unknown (§3's default), a subject of any day counts once.
LAST_DAY_AGGREGATIONS = frozenset({"count"})
# D6 Empty cells (§2.3 "빈 값과 0": missing data is not zero). A calendar bucket (spine,
# lookback) with no rows of any figure: count, count_distinct and sum are 0 when the
# table's data covers the bucket, NULL when it does not; avg, min, max are NULL. Coverage
# ends at the knowledge's newest day (`latest_partition`, else `newest_date`); the model
# has no first day, so coverage has no start in M0. A snapshot bucket holding none of its
# days (no partition) is NULL. A moving average is NULL unless all its buckets are
# covered. A group that has rows of another figure but none of this one (the other table
# of a drill-across, a figure's own filter): count, count_distinct and sum are EMPTY, 0 or
# NULL (the doc does not fix it; a full outer join gives NULL). A total with no
# breakdown over no rows: count 0, sum EMPTY. A derived figure over an EMPTY cell is
# computed both ways (EMPTY read as 0, and as SQL's NULL) and either is accepted.
# D7 (§2.3 "퍼널 단계와 행") A funnel step is reached by the first row, at or after (>=)
# the time of the row that reached the step before, that no step before picked; rows are
# ordered by time, then by row identity (the verified key, else all columns in order).
# Rows with a NULL subject or time take no step.
# D8 rows_in: the counted row and the other table's rows are tied by the key of their
# common N:1 parent (the subject). A counted row whose key has a NULL is neither present
# nor absent: `present=false` does not keep it; as a breakdown it is its own (NULL) group.
# D9 Spine: a time bucket dimension shows every calendar bucket of the period (no period:
# from the first to the last bucket with rows) when fill is set or a derived figure reads
# along time (previous, moving_average, change_rate with no other). With other dimensions
# beside it, the added rows are optional (the doc does not fix which groups get a spine).
SPINE_OPS = frozenset({"previous", "moving_average"})
# D10 Lookback (§2.3.2): previous, moving_average and change_rate (no other) read calendar
# buckets before the period in full; a bucket inside the period reads bucket ∩ period.
# running_total starts at the period's first bucket (1단계 test: "starts with February").
# D11 Ranking: by measures[0], highest first (lowest with top.lowest), NULL last; offset
# skips by rank. Rows are shown in time order when there is a time bucket dimension,
# otherwise in rank order. Without top, at most ROWS_SHOWN rows: the newest buckets for a
# series, the first by rank otherwise. share totals every group before top cuts.
# D12 A time bucket dimension on a column of the measure's own table groups by that
# column. On another measure table's time column (drill-across) it is the time axis: the
# measure is grouped by its own time column. On a parent table it is that column, joined.
# D13 A gap measure's time is resolved as any figure's (§2.1), its `by` column standing in
# for "the table's only time column"; the previous row is the subject's previous
# row among the rows the conditions keep, before the period (lookback) and before the
# breakdown. count counts the gaps (rows with a previous row).
# D14 Period.column must name a time column of a table the measures read, and some
# measure must take its time from it; otherwise the spec is refused (I1, M6).
# D15 A question condition on a table a measure cannot reach through N:1 joins: not
# covered (the doc does not say whether it applies to the other measures only).

# DIAGNOSIS ONLY. Named departures from the definitions above, each the reading of a
# known compiler defect. Empty in every verdict; causes.py switches one on at a time to
# name the root cause of a difference (the difference vanishes under that reading).
VARIANTS: set[str] = set()


class Loose:
    """A value two readings give (D6): an empty cell read as 0 or as NULL."""

    def __init__(self, options: tuple):
        self.options = options

    def __repr__(self) -> str:
        return "EMPTY" if self is EMPTY else f"Loose{self.options}"


EMPTY = Loose((0, None))
# A bucket before the first one with rows, with no period (nothing was asked of it): 0 or
# NULL, and a time-ordered figure over it may read it either way.
BEFORE = Loose((0, None))


class Undefined(Exception):
    """The interpreter gives no answer.

    strict: the spec is wrong or asks what the definitions refuse; the compiler must refuse
    it too (a coded refusal). not strict: the interpreter does not cover it yet.
    """

    def __init__(self, code: str, detail: str = "", *, strict: bool = True):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.strict = strict


def uncovered(code: str, detail: str = "") -> Undefined:
    return Undefined(code, detail, strict=False)


@dataclass
class Row:
    values: tuple
    required: bool = True


@dataclass
class Answer:
    labels: list[str]
    keys: int  # leading key columns (the breakdown, or the funnel's step)
    rows: list[Row]
    order: str | None = None  # "time" | "rank" | "steps" | None
    time_key: int | None = None  # which key column is the time order
    descending: bool = True
    # A top/offset/per-group cut falls inside tied values: several row sets are right.
    tied_cut: bool = False
    # The ranked values the cut kept, and every row it chose among (for a tied cut).
    candidates: list[Row] = field(default_factory=list)
    count_bounds: tuple[int, int] | None = None
    shape: str = ""


# ======================================================================================
# Knowledge and rows (model fields only)
# ======================================================================================


_NUMERIC = ("double", "bigint", "int", "integer", "decimal", "float", "real", "smallint")


def _numeric(type_: str) -> bool:
    return type_.lower().startswith(_NUMERIC)


class Data:
    """The rows of each table as dicts, and N:1 parents by dictionary."""

    def __init__(self, snapshot: KnowledgeSnapshot, rows: dict[str, list[tuple]]):
        self.snapshot = snapshot
        self.tables: dict[str, TableKnowledge] = {t.id: t for t in snapshot.tables}
        self.rows: dict[str, list[dict]] = {}
        for t in snapshot.tables:
            names = [c.name for c in t.columns]
            self.rows[t.id] = [dict(zip(names, r, strict=True)) for r in rows.get(t.id, [])]
        self.joins = [j for j in snapshot.joins if j.cardinality in ("N:1", "1:1")]
        self._index: dict[str, dict[tuple, dict]] = {}
        for j in self.joins:
            index: dict[tuple, dict] = {}
            for parent in self.rows.get(j.parent_table, []):
                key = tuple(parent[p] for _, p in j.pairs)
                if None not in key:
                    index.setdefault(key, parent)
            self._index[j.id] = index

    def table(self, table_id: str) -> TableKnowledge:
        if table_id not in self.tables:
            raise Undefined("table.unknown", table_id)
        return self.tables[table_id]

    def column(self, table_id: str, name: str) -> ColumnKnowledge:
        for c in self.table(table_id).columns:
            if c.name == name:
                return c
        raise Undefined("column.unknown", f"{table_id}.{name}")

    def parent_row(self, join: JoinKnowledge, row: dict) -> dict | None:
        key = tuple(row.get(c) for c, _ in join.pairs)
        if None in key:
            return None
        return self._index[join.id].get(key)

    def parents(self, table_id: str) -> list[JoinKnowledge]:
        return [j for j in self.joins if j.child_table == table_id]

    def path(self, start: str, goal: str) -> list[JoinKnowledge] | None:
        """The N:1 chain from start to goal: the shortest; two shortest ones are
        ambiguous (§2.1, I6)."""
        if start == goal:
            return []
        frontier: list[list[JoinKnowledge]] = [[]]
        seen = {start}
        while frontier:
            found = []
            nxt = []
            for chain in frontier:
                here = chain[-1].parent_table if chain else start
                for j in self.parents(here):
                    if j.parent_table == goal:
                        found.append([*chain, j])
                    elif j.parent_table not in seen:
                        nxt.append([*chain, j])
            if found:
                if len(found) > 1:
                    raise uncovered("path.ambiguous", f"{start} -> {goal}")
                return found[0]
            for chain in nxt:
                seen.add(chain[-1].parent_table)
            frontier = nxt
        return None

    def value(self, table_id: str, row: dict, target: str, column: str) -> Any:
        """A column of the row's table or of a parent reached through N:1 joins; an
        orphan's parent columns are NULL."""
        if target == table_id:
            return row.get(column)
        chain = self.path(table_id, target)
        if chain is None:
            raise uncovered("condition.unreachable", f"{table_id} -> {target}")
        here: dict | None = row
        for j in chain:
            here = self.parent_row(j, here)
            if here is None:
                return None
        return here.get(column)

    def reaches(self, table_id: str, target: str) -> bool:
        try:
            return self.path(table_id, target) is not None
        except Undefined:
            return False


# ======================================================================================
# §2.3 order 1: table rules (scope="rule")
# ======================================================================================


def kept_by_rules(data: Data, table_id: str, row: dict, seen: frozenset = frozenset()) -> bool:
    """§2.3 order 1 and D3: the table's exclusion columns, then its parents' (inherited)."""
    for c in data.table(table_id).columns:
        when = c.excludes_rows_when
        if when is not None and row.get(c.name) is not None and str(row[c.name]) == when:
            return False
    own_rule = any(c.excludes_rows_when is not None for c in data.table(table_id).columns)
    for j in data.parents(table_id):
        if j.parent_table in seen or j.parent_table == table_id:
            continue
        if own_rule and "own_rule_hides_inherited" in VARIANTS:
            continue
        parent = data.parent_row(j, row)
        if parent is not None and not kept_by_rules(
            data, j.parent_table, parent, seen | {table_id}
        ):
            return False
    return True


# ======================================================================================
# Dates (§2.1): text forms iso/compact, buckets, the calendar
# ======================================================================================

_ISO_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2}(\.\d+)?)?$")
_COMPACT_DAY = re.compile(r"^\d{8}$")
_COMPACT_TIME = re.compile(r"^\d{14}$")


def instant(value: Any) -> datetime | None:
    """A time value as an instant: DATE, TIMESTAMP, or text in the four forms of §3
    (iso_date, iso_time, compact_date, compact_time)."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    text = str(value).strip()
    try:
        if _ISO_DAY.match(text):
            return datetime.fromisoformat(text)
        if _ISO_TIME.match(text):
            return datetime.fromisoformat(text.replace(" ", "T"))
        if _COMPACT_DAY.match(text):
            return datetime(int(text[:4]), int(text[4:6]), int(text[6:]))
        if _COMPACT_TIME.match(text):
            return datetime.strptime(text, "%Y%m%d%H%M%S")
    except ValueError:
        return None
    return None


def day(value: Any) -> date | None:
    moment = instant(value)
    return moment.date() if moment else None


def bucket(d: date, grain: str) -> date:
    """§2.1 grains: day, week (Monday, D1), month (its 1st), year (Jan 1)."""
    if grain == "day":
        return d
    if grain == "week":
        return d - timedelta(days=(d.weekday() - WEEK_START) % 7)
    if grain == "month":
        return d.replace(day=1)
    if grain == "year":
        return d.replace(month=1, day=1)
    raise Undefined("time.grain", grain)


def shift(b: date, grain: str, n: int) -> date:
    """The bucket n buckets after b (n < 0: before)."""
    if grain == "day":
        return b + timedelta(days=n)
    if grain == "week":
        return b + timedelta(days=7 * n)
    if grain == "month":
        months = b.year * 12 + (b.month - 1) + n
        return date(months // 12, months % 12 + 1, 1)
    if grain == "year":
        return date(b.year + n, 1, 1)
    raise Undefined("time.grain", grain)


def bucket_end(b: date, grain: str) -> date:
    return shift(b, grain, 1) - timedelta(days=1)


def buckets(start: date, end: date, grain: str) -> list[date]:
    out, b = [], bucket(start, grain)
    while b <= end:
        out.append(b)
        b = shift(b, grain, 1)
    return out


@dataclass(frozen=True)
class Range:
    start: date | None
    end: date | None

    def holds(self, d: date | None) -> bool:
        if self.start is None and self.end is None:
            return True
        if d is None:
            return False
        return (self.start is None or d >= self.start) and (self.end is None or d <= self.end)

    def meet(self, other: Range) -> Range:
        start = max((d for d in (self.start, other.start) if d), default=None)
        end = min((d for d in (self.end, other.end) if d), default=None)
        return Range(start, end)


EVERYTHING = Range(None, None)


# ======================================================================================
# §2.3: predicates
# ======================================================================================


def _literal(col: ColumnKnowledge, text: Any) -> Any:
    if isinstance(text, list):
        raise Undefined("filter.value", "a list where one value is asked")
    try:
        if _numeric(col.type):
            return float(text)
        if col.type == "date":
            return date.fromisoformat(str(text))
        if col.type.startswith("timestamp"):
            return datetime.fromisoformat(str(text))
    except ValueError as error:
        raise Undefined("filter.literal", f"{col.name}={text!r}") from error
    return str(text)


def _comparable(col: ColumnKnowledge, value: Any) -> Any:
    if value is None:
        return None
    if _numeric(col.type):
        return float(value)
    if col.type == "date":
        return day(value)
    if col.type.startswith("timestamp"):
        return instant(value)
    return str(value)


def _like(pattern: str) -> re.Pattern:
    out = []
    for ch in pattern:
        out.append(".*" if ch == "%" else "." if ch == "_" else re.escape(ch))
    return re.compile("^" + "".join(out) + "$", re.DOTALL)


def holds(op: str, col: ColumnKnowledge, value: Any, literal: Any) -> bool:
    """§2.3 table. `=`, in, like and comparisons are SQL's (a NULL row is out); `!=`,
    `not in` and `not like` are their complements (a NULL row is IN, D2); is null as is."""
    if op in NULL_KEPT:
        if value is None and "sql_null_complement" in VARIANTS:
            return False
        positive = {"!=": "=", "not in": "in", "not like": "like"}[op]
        return not holds(positive, col, value, literal)
    if op == "is null":
        return value is None
    if op == "is not null":
        return value is not None
    if op in ("=", "in"):
        values = literal if isinstance(literal, list) else [literal]
        if value is None:
            return False
        v = _comparable(col, value)
        return any(v == _literal(col, x) for x in values)
    if value is None:
        return False
    v = _comparable(col, value)
    if op == "between":
        if not isinstance(literal, list) or len(literal) != 2:
            raise Undefined("filter.between", "between takes [low, high]")
        return _literal(col, literal[0]) <= v <= _literal(col, literal[1])
    if op == "like":
        if isinstance(literal, list):
            raise Undefined("filter.value", "like takes one pattern")
        return bool(_like(str(literal)).match(str(value)))
    target = _literal(col, literal)
    if op == ">":
        return v > target
    if op == ">=":
        return v >= target
    if op == "<":
        return v < target
    if op == "<=":
        return v <= target
    raise Undefined("filter.op", op)


def condition_holds(data: Data, table_id: str, row: dict, cond: Condition) -> bool:
    col = data.column(cond.table, cond.column)
    if cond.op in ("is null", "is not null"):
        literal: Any = None
    else:
        literal = cond.value
        if isinstance(literal, list) and cond.op not in ("=", "!=", "in", "not in", "between"):
            raise Undefined("filter.value", f"{cond.op} takes one value")
        if cond.op in (">", ">=", "<", "<=", "like", "not like") and literal == "":
            raise Undefined("filter.value", "empty")
    return holds(cond.op, col, data.value(table_id, row, cond.table, cond.column), literal)


# ======================================================================================
# Measures and their time (§2.1 resolve) and additivity (§3)
# ======================================================================================


@dataclass
class Figure:
    """A base measure as the definitions read it."""

    index: int
    label: str
    table: str
    agg: str
    column: str | None
    conditions: list[Condition]
    rows_in: list[RowsIn]
    time: str | None  # the aggregation time column (§2.1), None: timeless
    time_ambiguous: list[str] = field(default_factory=list)
    divide_by: Figure | None = None
    gap: contract.Gap | None = None
    key_target: bool = False  # count_distinct over a verified one-column key


@dataclass
class DerivedFigure:
    index: int
    label: str
    derive: contract.Derived
    figure_of: Figure | None = None


def _metric(snapshot: KnowledgeSnapshot, metric_id: str) -> MetricKnowledge:
    for m in snapshot.metrics:
        if m.id == metric_id and m.status == "valid":
            return m
    raise Undefined("metric.unknown", metric_id)


def time_columns(t: TableKnowledge) -> list[str]:
    return [c.name for c in t.columns if c.role == "time"]


def snapshot_day(t: TableKnowledge) -> str | None:
    if t.role == "snapshot" and t.temporal_partition_keys:
        return t.temporal_partition_keys[0]
    return None


def _as_conditions(table: str, filters: Iterable[Filter]) -> list[Condition]:
    return [Condition(table=table, column=f.column, op=f.op, value=f.value) for f in filters]


def resolve_time(
    data: Data, spec: QuerySpec, table_id: str, *, metric_time: str | None, gap_by: str | None
) -> tuple[str | None, list[str]]:
    """§2.1: metric time_column -> Period.column -> the time bucket dimension of the same
    table -> the snapshot's day -> the table's only time column (a gap's `by`, D13).
    Returns (column, candidates when ambiguous)."""
    t = data.table(table_id)
    if metric_time:
        data.column(table_id, metric_time)
        return metric_time, []
    period = spec.period
    if period is not None and period.column is not None and period.column.table == table_id:
        return period.column.column, []
    own = sorted(
        {d.column for d in spec.dimensions if d.time_grain and d.table == table_id and d.column}
        & set(time_columns(t))
    )
    if len(own) == 1:
        return own[0], []
    if len(own) > 1:
        return None, own
    if snapshot_day(t):
        return snapshot_day(t), []
    if gap_by:
        return gap_by, []
    times = time_columns(t)
    if len(times) == 1:
        return times[0], []
    return None, times


def additive(data: Data, f: Figure, *, along_time: bool, periodised: bool) -> bool:
    """§3: sum and count add up; count_distinct only over a verified one-column key (on a
    snapshot: the key without its day, on one day); ratios and averages never.
    A snapshot count is semi-additive: it does not add up along its days (I8). A snapshot
    sum adds up (carry-over unknown: the doc's default adds and notes)."""
    t = data.table(f.table)
    if f.divide_by is not None or f.gap is not None:
        return False
    snap = snapshot_day(t) is not None
    if f.agg == "sum":
        return True
    if f.agg == "count":
        return not (snap and along_time)
    if f.agg == "count_distinct":
        if not f.key_target:
            return False
        if snap:
            return not along_time and not periodised
        return True
    return False


def _key_target(t: TableKnowledge, column: str | None) -> bool:
    if column is None or not t.key_verified:
        return False
    entity = [c for c in t.key_columns if c not in t.temporal_partition_keys]
    return entity == [column]


def resolve_measures(data: Data, spec: QuerySpec) -> list[Figure | DerivedFigure]:
    out: list[Figure | DerivedFigure] = []
    for i, m in enumerate(spec.measures):
        if m.derive is not None:
            if m.metric or m.aggregation or m.period_shift or m.gap or m.between:
                raise Undefined("derive.fields", "a derived figure with a metric or shift")
            out.append(DerivedFigure(i, m.label, m.derive))
            continue
        out.append(_figure(data, spec, i, m))
    for d in out:
        if isinstance(d, DerivedFigure) and 0 <= d.derive.of < len(out):
            target = out[d.derive.of]
            d.figure_of = target if isinstance(target, Figure) else None
    return out


def _figure(data: Data, spec: QuerySpec, i: int, m: Measure) -> Figure:
    if m.window is not None or m.between is not None or m.period_shift is not None:
        if m.gap is not None and m.between is not None:
            raise Undefined("gap.between", "a gap and a between at once")
        raise uncovered("measure.window_between_shift")
    if m.metric:
        if m.gap is not None:
            raise Undefined("gap.metric", "a gap on a metric")
        metric = _metric(data.snapshot, m.metric)
        table = metric.table
        agg, column = metric.aggregation, metric.target_column
        conditions = _as_conditions(table, metric.filters) + list(m.filters)
        metric_time = metric.time_column
        divide = m.divide_by or metric.divide_by
    else:
        if not m.table or not m.aggregation:
            raise Undefined("measure.incomplete", "an ad-hoc figure without table/aggregation")
        table, agg, column = m.table, m.aggregation, m.column
        conditions, metric_time, divide = list(m.filters), None, m.divide_by
        data.table(table)
        if column:
            data.column(table, column)
        elif agg not in ("count",) and m.gap is None:
            raise Undefined("measure.column", f"{agg} needs a column")
    if agg in ("first", "last", "median", "p90", "p95", "p99"):
        raise uncovered("measure.aggregation", agg)
    if m.gap is not None:
        data.column(table, m.gap.by)
        data.column(table, m.gap.per)
        column = None
    time, candidates = resolve_time(
        data, spec, table, metric_time=metric_time, gap_by=m.gap.by if m.gap else None
    )
    figure = Figure(
        index=i,
        label=m.label,
        table=table,
        agg=agg,
        column=column,
        conditions=conditions,
        rows_in=list(m.rows_in),
        time=time,
        time_ambiguous=candidates,
        gap=m.gap,
        key_target=agg == "count_distinct" and _key_target(data.table(table), column),
    )
    if divide:
        other = _metric(data.snapshot, divide)
        figure.divide_by = _figure(
            data,
            spec,
            i,
            Measure(metric=other.id, label=f"{m.label}/", filters=[]),
        )
    return figure


def need_time(f: Figure) -> str:
    if f.time is None:
        if f.time_ambiguous:
            raise Undefined("time.ambiguous", f"{f.table}: {f.time_ambiguous}")
        raise Undefined("period.no_time", f.table)
    return f.time


# ======================================================================================
# §2.3 order and §2.2 DaySelection: the rows a figure reads
# ======================================================================================


def coverage_end(t: TableKnowledge) -> date | None:
    """D6: the newest day the knowledge says the table holds."""
    if t.temporal_partition_keys and t.latest_partition.get(t.temporal_partition_keys[0]):
        return day(t.latest_partition[t.temporal_partition_keys[0]])
    return day(t.newest_date) if t.newest_date else None


def pinned_rows(
    data: Data, table_id: str, period_on: str | None, bucketed: frozenset = frozenset()
) -> list[dict]:
    """D4: the newest partition unless the question has a period or a time bucket
    dimension groups by the key."""
    t = data.table(table_id)
    rows = data.rows[table_id]
    if not t.temporal_partition_keys:
        return rows
    key = t.temporal_partition_keys[0]
    if period_on is not None or key in bucketed:
        return rows
    newest = t.latest_partition.get(key)
    if newest is None:
        present = [day(r.get(key)) for r in rows if day(r.get(key))]
        if not present:
            return []
        newest_day = max(present)
    else:
        newest_day = day(newest)
    return [r for r in rows if day(r.get(key)) == newest_day]


@dataclass
class Context:
    data: Data
    spec: QuerySpec
    period: Range | None
    figure_tables: frozenset = frozenset()


def _any_parent_excluded(data: Data, table_id: str) -> bool:
    """h1_alias reading: a parent rule's NOT EXISTS correlated to itself is false as soon as
    any parent row is excluded, whatever the child row."""
    for j in data.parents(table_id):
        for c in data.table(j.parent_table).columns:
            if c.excludes_rows_when is None:
                continue
            for r in data.rows[j.parent_table]:
                if None not in (r.get(p) for _, p in j.pairs) and (
                    str(r.get(c.name)) == c.excludes_rows_when
                ):
                    return True
    return False


class Presence:
    """rows_in (D8): whether a counted row's subject has rows in another table."""

    def __init__(self, ctx: Context, counted: str, rows_in: RowsIn):
        data = ctx.data
        self.data, self.counted, self.rows_in = data, counted, rows_in
        other = rows_in.table
        data.table(other)
        subject = rows_in.subject or self._subject(counted, other)
        self.mine = self._tie(counted, subject)
        theirs = self._tie(other, subject)
        for c in rows_in.filters:
            if not data.reaches(other, c.table):
                raise Undefined("rows_in.filter_table", c.table)
        kept = [
            r
            for r in self._target_rows(ctx, other)
            if kept_by_rules(data, other, r)
            and all(condition_holds(data, other, r, c) for c in rows_in.filters)
        ]
        if "h1_alias" in VARIANTS and _any_parent_excluded(data, other):
            kept = []
        if rows_in.date:
            if rows_in.of is None:
                raise Undefined("rows_in.of", "date without of")
            if rows_in.of.table != counted:
                raise uncovered("rows_in.of_elsewhere")
            data.column(other, rows_in.date)
            data.column(counted, rows_in.of.column)
            self.later: set | None = set()
            for r in kept:
                k, d = theirs(r), day(r.get(rows_in.date))
                if None not in k and d is not None:
                    self.later.add((k, bucket(d, rows_in.grain)))
            self.keys: set = set()
        else:
            self.later = None
            self.keys = {k for k in (theirs(r) for r in kept) if None not in k}

    def _subject(self, counted: str, other: str) -> str:
        data = self.data
        mine = {j.parent_table for j in data.parents(counted)}
        theirs = {j.parent_table for j in data.parents(other)}
        if counted == other:
            candidates = mine
        else:
            candidates = mine & theirs
            if any(j.parent_table == counted for j in data.parents(other)):
                candidates |= {counted}
            if any(j.parent_table == other for j in data.parents(counted)):
                candidates |= {other}
        if len(candidates) != 1:
            raise uncovered("rows_in.subject", f"{counted} ~ {other}: {sorted(candidates)}")
        return next(iter(candidates))

    def _tie(self, table_id: str, subject: str) -> Callable[[dict], tuple]:
        data = self.data
        if table_id == subject:
            joins = [j for j in data.joins if j.parent_table == subject]
            if not joins:
                raise uncovered("rows_in.tie", subject)
            columns = [p for _, p in joins[0].pairs]
            return lambda r: tuple(r.get(c) for c in columns)
        found = [j for j in data.parents(table_id) if j.parent_table == subject]
        if len(found) != 1:
            raise uncovered("rows_in.tie", f"{table_id} -> {subject}")
        pairs = sorted(found[0].pairs, key=lambda p: p[1])
        return lambda r: tuple(r.get(c) for c, _ in pairs)

    def _target_rows(self, ctx: Context, other: str) -> list[dict]:
        """within='ever': every row of every day. 'question': the question's period on the
        table's own time (none: its newest partition, D4). A next period reads all."""
        data = self.data
        if self.rows_in.date or self.rows_in.within == "ever":
            if "ever_newest" in VARIANTS and not self.rows_in.date:
                return pinned_rows(data, other, None)
            return data.rows[other]
        if ctx.period is None and "target_all_partitions" in VARIANTS:
            return data.rows[other]
        if ctx.period is None:
            # No period: the newest partition, unless the question reads every one (D4).
            own = frozenset(
                d.column for d in ctx.spec.dimensions if d.time_grain and d.table == other
            )
            return pinned_rows(data, other, None, own)
        t = data.table(other)
        on = snapshot_day(t)
        if on is None:
            times = time_columns(t)
            if len(times) != 1:
                raise uncovered("rows_in.time", f"{other}: {times}")
            on = times[0]
        return [r for r in pinned_rows(data, other, on) if ctx.period.holds(day(r.get(on)))]

    def of(self, row: dict) -> bool | None:
        if (
            "rows_in_self_dropped" in VARIANTS
            and self.rows_in.table == self.counted
            and not self.rows_in.date
            and not self.rows_in.filters
        ):
            return True
        k = self.mine(row)
        if None in k:
            return False if "null_key_absent" in VARIANTS else None
        if self.later is not None:
            d = day(row.get(self.rows_in.of.column))
            if d is None:
                return None
            wanted = shift(bucket(d, self.rows_in.grain), self.rows_in.grain, self.rows_in.after)
            return (k, wanted) in self.later
        return k in self.keys


def _bucketed(ctx: Context, table_id: str, time: str | None) -> frozenset:
    """The columns of a table the question's time buckets group by (D4, D12)."""
    t = ctx.data.table(table_id)
    if (
        t.temporal_partition_keys
        and t.role != "snapshot"
        and any(d.time_grain and d.table == table_id for d in ctx.spec.dimensions)
    ):
        # A series of events over one partition is not a series: any time bucket of an
        # event table reads every partition (D4). A snapshot's other date (a signup
        # month) describes its newest day and stays pinned (1단계).
        return frozenset(t.temporal_partition_keys)
    return frozenset(
        time if d.table != table_id else d.column
        for d in ctx.spec.dimensions
        if d.time_grain and d.column and (d.table == table_id or d.table in ctx.figure_tables)
    )


@dataclass
class Counted:
    """A row a figure reads, with its day and (gap figures) its gap."""

    row: dict
    day: date | None
    gap: float | None = None
    # It meets the figure's own conditions (metric and measure filters, measure rows_in);
    # a row of the question that does not still makes its group a group (an optional row).
    own: bool = True


def figure_rows(ctx: Context, f: Figure) -> list[Counted]:
    """§2.3 order: partition (D4) -> rules (1) -> question and figure conditions ->
    rows_in -> gaps over what is left (D13). The period (the reporting range, 2) is applied
    later, bucket by bucket, so lookbacks can read before it."""
    data, spec = ctx.data, ctx.spec
    period_on = f.time if ctx.period is not None else None
    bucketed = _bucketed(ctx, f.table, f.time)
    rows = pinned_rows(data, f.table, period_on, bucketed)
    if f.gap is not None:
        # §2.3.2: a gap reads the rows before the reporting range; the newest partition
        # is that range here (D4), so every partition is read and the pin applied after.
        report = {id(r) for r in rows}
        rows = data.rows[f.table]
    rows = [r for r in rows if kept_by_rules(data, f.table, r)]
    for c in spec.filters:
        if not data.reaches(f.table, c.table):
            raise uncovered("condition.unreachable", f"{f.table} -> {c.table}")  # D15
    for c in f.conditions:
        if not data.reaches(f.table, c.table):
            raise Undefined("measure.filter_table", c.table)
    rows = [r for r in rows if all(condition_holds(data, f.table, r, c) for c in spec.filters)]
    for ri in spec.rows_in:
        presence = Presence(ctx, f.table, ri)
        rows = [r for r in rows if presence.of(r) is ri.present]
    own = [all(condition_holds(data, f.table, r, c) for c in f.conditions) for r in rows]
    for ri in f.rows_in:
        presence = Presence(ctx, f.table, ri)
        own = [o and presence.of(r) is ri.present for o, r in zip(own, rows, strict=True)]
    if "period_on_every_date" in VARIANTS and ctx.period is not None:
        dates = time_columns(data.table(f.table))
        keep = [all(ctx.period.holds(day(r.get(c))) for c in dates) for r in rows]
        own = [o and k for o, k in zip(own, keep, strict=True)]
    time = f.time
    counted = [
        Counted(r, day(r.get(time)) if time else None, own=o)
        for r, o in zip(rows, own, strict=True)
    ]
    if f.gap is not None:
        if "rules_after_gap" in VARIANTS:
            every = [Counted(r, None) for r in data.rows[f.table]]
            _gaps(f.gap, every)
            gaps = {id(c.row): c.gap for c in every}
            for c in counted:
                c.gap = gaps.get(id(c.row))
        else:
            _gaps(f.gap, [c for c in counted if c.own])
        counted = [c for c in counted if id(c.row) in report]
    return counted


_UNIT_SECONDS = {"day": 86400, "hour": 3600, "minute": 60}


def _gaps(gap: contract.Gap, counted: list[Counted]) -> None:
    """D13: each row's time to its subject's previous row, sorted by time."""
    per_subject: dict[Any, list[tuple[datetime, int]]] = {}
    for i, c in enumerate(counted):
        moment, subject = instant(c.row.get(gap.by)), c.row.get(gap.per)
        if moment is None or (subject is None and "gap_null_subject" not in VARIANTS):
            continue
        per_subject.setdefault(subject, []).append((moment, i))
    unit = _UNIT_SECONDS[gap.unit]
    for seq in per_subject.values():
        seq.sort()
        for (before, _), (now, i) in itertools.pairwise(seq):
            counted[i].gap = (now - before).total_seconds() / unit


def select_days(
    data: Data, f: Figure, counted: list[Counted], within: Range, *, own: bool = True
) -> list[Counted]:
    """§2.2 DaySelection for one bucket or the whole period (D5)."""
    inside = [c for c in counted if within.holds(c.day) and (c.own or not own)]
    t = data.table(f.table)
    day_col = snapshot_day(t)
    if day_col is None or f.time != day_col or f.agg not in LAST_DAY_AGGREGATIONS:
        return inside
    table_days = [d for d in (day(r.get(day_col)) for r in data.rows[f.table]) if within.holds(d)]
    if not table_days:
        return []
    newest = max(table_days)
    return [c for c in inside if c.day == newest]


def aggregate(f: Figure, counted: list[Counted]) -> Any:
    """The figure over its rows. D6 for the empty cases."""
    if f.gap is not None:
        values = [c.gap for c in counted if c.gap is not None]
    elif f.column is None:
        values = [1 for _ in counted]
    else:
        values = [c.row.get(f.column) for c in counted if c.row.get(f.column) is not None]
    agg = f.agg
    if not counted:
        return EMPTY if agg in ("count", "count_distinct", "sum") else None
    if agg == "count":
        return len(values)
    if agg == "count_distinct":
        return len(set(values))
    if not values:
        # D6: rows whose values are all NULL sum to NULL, or 0 where a series fills.
        return Loose((None, 0.0)) if agg == "sum" else None
    nums = [float(v) for v in values] if agg in ("sum", "avg") else values
    if agg == "sum":
        return sum(nums)
    if agg == "avg":
        return sum(nums) / len(nums)
    if agg == "min":
        return min(nums)
    if agg == "max":
        return max(nums)
    raise uncovered("measure.aggregation", agg)


def number(v: Any, zero: bool = True) -> float | None:
    """A cell as a number; an empty one (D6) read as 0 or as NULL."""
    if isinstance(v, Loose):
        v = v.options[0] if zero else v.options[1]
    if v is None:
        return None
    return float(v)


# ======================================================================================
# Breakdowns
# ======================================================================================


@dataclass
class DimRead:
    dim: Dimension
    kind: str  # plain | bucket | axis | own_time | rows_in
    grain: str | None = None


def read_dims(data: Data, spec: QuerySpec, figures: list[Figure]) -> list[DimRead]:
    tables = {f.table for f in figures}
    out = []
    for d in spec.dimensions:
        if d.bins is not None:
            raise uncovered("dimension.bins")
        if d.rows_in is not None:
            out.append(DimRead(d, "rows_in"))
            continue
        data.column(d.table, d.column)
        if d.time_grain:
            col = data.column(d.table, d.column)
            is_time = col.role == "time" or col.type in ("date", "timestamp")
            if not is_time:
                raise Undefined("time.not_time", f"{d.table}.{d.column}")
            if d.table in tables and d.column in time_columns(data.table(d.table)):
                out.append(DimRead(d, "own_time", d.time_grain))
            else:
                out.append(DimRead(d, "bucket", d.time_grain))
        else:
            if d.fill:
                raise Undefined("dimension.fill", "fill without a time grain")
            out.append(DimRead(d, "plain"))
    return out


def dim_value(ctx: Context, f: Figure, dr: DimRead, c: Counted, presence: dict) -> Any:
    data, d = ctx.data, dr.dim
    if dr.kind == "rows_in":
        p = presence[id(dr)].of(c.row)
        return None if p is None else ("있음" if p else "없음")
    if dr.kind == "own_time":
        if d.table == f.table and not ("axis_own_time" in VARIANTS and f.time):
            v = day(c.row.get(d.column))
        else:  # D12: the axis where two tables' figures meet
            need_time(f)
            v = c.day
            if "axis_ignores_period_column" in VARIANTS:
                v = day(c.row.get(time_columns(ctx.data.table(f.table))[0]))
        return None if v is None else bucket(v, dr.grain)
    raw = data.value(f.table, c.row, d.table, d.column)
    if dr.kind == "bucket":
        v = day(raw)
        return None if v is None else bucket(v, dr.grain)
    return raw


def time_dim(dims: list[DimRead]) -> int | None:
    """The time axis: the first bucket of a figure table's time column (ranges, lookback
    and spine walk it). A parent's date bucketed (a signup month) is not an axis."""
    for i, dr in enumerate(dims):
        if dr.kind == "own_time":
            return i
    return None


def order_dim(dims: list[DimRead]) -> int | None:
    """D11: the first time bucket of any kind orders the rows shown."""
    for i, dr in enumerate(dims):
        if dr.kind in ("own_time", "bucket"):
            return i
    return None


# ======================================================================================
# The answer
# ======================================================================================


def interpret(snapshot: KnowledgeSnapshot, spec: QuerySpec, rows: dict[str, list[tuple]]) -> Answer:
    """The spec's answer by definition, or Undefined."""
    _refuse_unread(spec)
    data = Data(snapshot, rows)
    period = None
    if spec.period is not None:
        if spec.period.start > spec.period.end:
            raise Undefined("period.order", "start after end")
        period = Range(spec.period.start, spec.period.end)
    ctx = Context(data, spec, period)
    if spec.funnel is not None:
        return funnel_answer(ctx)
    if not spec.measures:
        raise Undefined("measures.none")
    return aggregated_answer(ctx)


def _refuse_unread(spec: QuerySpec) -> None:
    """Fields this M0 interpreter does not read yet: not covered, never guessed."""
    if spec.over is not None:
        raise uncovered("over")
    if spec.during is not None:
        raise uncovered("during")
    if spec.windows:
        raise uncovered("windows")
    if not spec.answerable:
        raise Undefined("unanswerable")


def _check_period_column(ctx: Context, figures: list[Figure]) -> None:
    """D14 (M6): Period.column names a time column a figure takes its time from."""
    period = ctx.spec.period
    if period is None or period.column is None:
        return
    ref = period.column
    col = ctx.data.column(ref.table, ref.column)
    if not (col.role == "time" or col.type in ("date", "timestamp")):
        raise Undefined("period.column_not_time", f"{ref.table}.{ref.column}")
    if not any(f.table == ref.table and f.time == ref.column for f in figures):
        raise Undefined("period.column_unused", f"{ref.table}.{ref.column}")


def aggregated_answer(ctx: Context) -> Answer:
    """Single-table and drill-across answers are one definition: each figure's rows are
    grouped by the breakdown on their own (D12), and the groups of all figures are met."""
    data, spec = ctx.data, ctx.spec
    resolved = resolve_measures(data, spec)
    base = [f for f in resolved if isinstance(f, Figure)]
    if not base:
        raise Undefined("measures.none", "only derived figures")
    everything = [*base, *(f.divide_by for f in base if f.divide_by)]
    _check_period_column(ctx, everything)
    if ctx.period is not None:
        for f in everything:
            need_time(f)
    dims = read_dims(data, spec, base)
    t_i = time_dim(dims)
    derived = [f for f in resolved if isinstance(f, DerivedFigure)]
    for d in derived:
        _check_derived(data, spec, resolved, dims, t_i, d)
    spine = t_i is not None and (
        any(d.dim.fill for d in dims)
        or any(
            x.derive.op in SPINE_OPS or (x.derive.op == "change_rate" and x.derive.other is None)
            for x in derived
        )
    )
    if any(d.dim.fill for d in dims) and len(dims) != 1:
        raise uncovered("dimension.fill_many")
    if spine and sum(d.kind in ("own_time", "bucket") for d in dims) > 1:
        raise uncovered("spine.two_time_buckets")
    for f in everything:
        if t_i is not None and dims[t_i].kind == "own_time":
            need_time(f)
        if spine and _bucket_column(dims[t_i], f) != need_time(f):
            raise uncovered("spine.other_column", f.table)
    for dr in dims:
        if dr.kind == "rows_in" and dr.dim.column and dr.dim.table not in {f.table for f in base}:
            raise uncovered("dimension.rows_in_table")
    grain = dims[t_i].grain if t_i is not None else None
    cache: dict[tuple, dict[tuple, list[Counted]]] = {}

    def grouped(f: Figure, asked: Range | None) -> dict[tuple, list[Counted]]:
        """A figure's rows by group, the question asked over `asked` (D10: a lookback
        bucket is the same question asked of that bucket)."""
        slot = (id(f), asked)
        if slot not in cache:
            here = Context(data, spec, asked, frozenset(g.table for g in everything))
            presence = {
                id(dr): Presence(here, f.table, dr.dim.rows_in)
                for dr in dims
                if dr.kind == "rows_in"
            }
            groups: dict[tuple, list[Counted]] = {}
            for c in figure_rows(here, f):
                key = tuple(dim_value(here, f, dr, c, presence) for dr in dims)
                groups.setdefault(key, []).append(c)
            cache[slot] = groups
        return cache[slot]

    def on_time(f: Figure) -> bool:
        """The time bucket groups this figure by its own time column."""
        return t_i is not None and _bucket_column(dims[t_i], f) == f.time

    def lookback(key: tuple, f: Figure) -> bool:
        if not spine or not on_time(f) or ctx.period is None or key[t_i] is None:
            return False
        return bucket_end(key[t_i], grain) < ctx.period.start

    def chosen(f: Figure, key: tuple, own: bool = True) -> list[Counted]:
        """The rows of the figure in the group: the reporting range is the period (∩ the
        key's bucket when it buckets the figure's time); a lookback bucket reads in full
        as the same question asked of that bucket (D10)."""
        b = key[t_i] if t_i is not None else None
        if lookback(key, f):
            asked = Range(b, bucket_end(b, grain))
            within = asked
        else:
            asked = ctx.period
            within = ctx.period or EVERYTHING
            if b is not None and on_time(f):
                within = within.meet(Range(b, bucket_end(b, grain)))
        return select_days(data, f, grouped(f, asked).get(key, []), within, own=own)

    def has_rows(key: tuple) -> bool:
        return any(chosen(g, key, own=False) for g in everything)

    def covered(f: Figure, key: tuple) -> bool:
        """D6: the figure's table has data for the key's bucket."""
        if "missing_as_zero" in VARIANTS:
            return True
        if t_i is None or key[t_i] is None or not on_time(f):
            return True
        b = key[t_i]
        within = Range(b, bucket_end(b, grain))
        if ctx.period is not None and not lookback(key, f):
            within = within.meet(ctx.period)
        t = data.table(f.table)
        day_col = snapshot_day(t)
        if day_col is not None and _bucket_column(dims[t_i], f) == day_col:
            return any(within.holds(day(r.get(day_col))) for r in data.rows[f.table])
        end = coverage_end(t)
        return end is None or b <= end

    def cell(f: Figure, key: tuple) -> Any:
        value = aggregate(f, chosen(f, key))
        if f.gap is None and snapshot_day(data.table(f.table)) and not covered(f, key):
            value = None  # D6: a snapshot bucket with none of its days
        if value is EMPTY:
            # D6: a group with rows elsewhere is 0 or NULL; a bucket of the calendar with
            # no rows at all is 0; a total over nothing counts 0 and sums to 0 or NULL.
            if not dims:
                value = 0 if f.agg != "sum" else EMPTY
            elif not has_rows(key) and not covered(f, key):
                value = None
            elif not has_rows(key):
                before_data = (
                    ctx.period is None
                    and t_i is not None
                    and first is not None
                    and key[t_i] is not None
                    and key[t_i] < first
                )
                value = BEFORE if before_data else 0
        if f.divide_by is not None:
            num, den = number(value), number(cell(f.divide_by, key))
            return None if num is None or not den else num / den
        return value

    keys: dict[tuple, bool] = {}
    if not dims:
        keys[()] = True
    else:
        for f in everything:
            for key in grouped(f, ctx.period):
                if not lookback(key, f) and chosen(f, key):
                    keys[key] = True
        for f in everything:
            for key in grouped(f, ctx.period):
                if key not in keys and not lookback(key, f) and chosen(f, key, own=False):
                    keys[key] = False  # a group of the question, no figure's rows
        if "groups_outside_period" in VARIANTS:
            for f in everything:
                for key, members in grouped(f, ctx.period).items():
                    if key not in keys and members:
                        keys[key] = False
    if spine:
        if ctx.period is not None:
            calendar = buckets(ctx.period.start, ctx.period.end, grain)
        else:
            # D9: from the first to the last bucket with a figure's rows; the buckets out
            # to the question's rows beside them are optional.
            seen = sorted(k[t_i] for k, req in keys.items() if req and k[t_i] is not None)
            every = sorted(k[t_i] for k in keys if k[t_i] is not None)
            calendar = buckets(seen[0], seen[-1], grain) if seen else []
            wider = buckets(every[0], every[-1], grain) if every else []
            for b in wider:
                if b not in calendar and len(dims) == 1 and (b,) not in keys:
                    keys[(b,)] = False
        others = {k[:t_i] + k[t_i + 1 :] for k in keys}
        if not others and len(dims) == 1:
            others = {()}
        for other in others:
            for b in calendar:
                key = (*other[:t_i], b, *other[t_i:])
                if key not in keys:
                    keys[key] = len(dims) == 1
    first = (
        min((k[t_i] for k, r in keys.items() if r and k[t_i] is not None), default=None)
        if t_i is not None
        else None
    )
    values: dict[tuple, list[Any]] = {}
    for key in keys:
        values[key] = [None] * len(resolved)
        for f in base:
            values[key][f.index] = cell(f, key)

    def series(f: Figure, key: tuple, b: date) -> Any:
        return cell(f, (*key[:t_i], b, *key[t_i + 1 :]))

    required = [k for k, req in keys.items() if req]
    for d in derived:
        for key in keys:
            readings = [
                _derived_value(d, values, key, required, t_i, grain, series, ctx, zero)
                for zero in (True, False)
            ]
            values[key][d.index] = _either(*readings)

    rows = [Row(tuple(key) + tuple(values[key]), req) for key, req in keys.items()]
    labels = [d.label for d in spec.dimensions] + [m.label for m in spec.measures]
    shape = "across" if len({f.table for f in base}) > 1 else "single"
    return _cut(Answer(labels, len(dims), rows, shape=shape), spec, dims, order_dim(dims))


def _loosened(value: Any, raw: list) -> Any:
    """Along time: when every cell read is empty (D6) the figure may be 0 or NULL."""
    if raw and all(isinstance(r, Loose) for r in raw):
        return Loose((value, None))
    return value


def _either(a: Any, b: Any) -> Any:
    """One value of two readings; Loose when they differ (flattened)."""
    if _same_reading(a, b):
        return a
    options = []
    for x in (a, b):
        options += list(x.options) if isinstance(x, Loose) else [x]
    return Loose(tuple(options))


def _same_reading(a: Any, b: Any) -> bool:
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, Loose) or isinstance(b, Loose):
        return a is b
    return abs(float(a) - float(b)) < 1e-12


def _bucket_column(dr: DimRead, f: Figure) -> str | None:
    """The column a time bucket dimension groups the figure by (D12)."""
    if dr.kind == "own_time" and "axis_own_time" in VARIANTS and f.time:
        return f.time
    if dr.kind == "own_time" and dr.dim.table == f.table:
        return dr.dim.column
    if dr.kind == "own_time":
        return f.time
    return None


def _along_days(data: Data, dims: list[DimRead], summed: Iterable[int], f: Figure) -> bool:
    """Whether adding up over `summed` dimensions adds a snapshot's days together."""
    day_col = snapshot_day(data.table(f.table))
    return day_col is not None and any(_bucket_column(dims[i], f) == day_col for i in summed)


def _check_derived(
    data: Data,
    spec: QuerySpec,
    resolved: list,
    dims: list[DimRead],
    t_i: int | None,
    d: DerivedFigure,
) -> None:
    """§2.4 I5 with §3: what may be added up again."""
    op, of, other = d.derive.op, d.derive.of, d.derive.other
    for ref in (of, other):
        if ref is not None and not (0 <= ref < len(resolved)):
            raise Undefined("derive.index", str(ref))
    if not isinstance(resolved[of], Figure):
        raise uncovered("derive.of_derived")
    if other is not None and not isinstance(resolved[other], Figure):
        raise uncovered("derive.of_derived")
    if op in ("difference", "sum", "ratio") and other is None:
        raise Undefined("derive.other", op)
    periodised = spec.period is not None
    f = resolved[of]
    if op == "share":
        within = d.derive.within
        if within is not None and not (0 <= within < len(dims)):
            raise Undefined("derive.within", str(within))
        summed = [i for i in range(len(dims)) if i != within]
        along = _along_days(data, dims, summed, f)
        if not additive(data, f, along_time=along, periodised=periodised):
            raise Undefined("derive.not_additive", f"share of {f.label}")
    if op == "running_total":
        if t_i is None:
            raise uncovered("running_total.no_time")
        along = _along_days(data, dims, [t_i], f)
        if not additive(data, f, along_time=along, periodised=periodised):
            raise Undefined("derive.not_additive", f"running total of {f.label}")
    if op == "sum":
        for g in (f, resolved[other]):
            if not additive(data, g, along_time=False, periodised=periodised):
                raise Undefined("derive.not_additive", f"sum of {g.label}")
    if op in ("previous", "moving_average") or (op == "change_rate" and other is None):
        if t_i is None:
            raise uncovered("derive.no_time", op)
        if op == "moving_average" and not d.derive.periods:
            raise uncovered("moving_average.periods")


def _derived_value(d, values, key, required, t_i, grain, series, ctx, zero: bool):
    """A derived figure in one group, with an empty cell read as 0 (zero) or NULL."""
    op, of, other = d.derive.op, d.derive.of, d.derive.other

    def num(v):
        return number(v, zero)

    here = values[key]
    v = here[of]
    if op in ("difference", "sum", "ratio") or (op == "change_rate" and other is not None):
        a, b = num(v), num(here[other])
        if a is None or b is None:
            return None
        if op == "difference":
            return a - b
        if op == "sum":
            return a + b
        return None if b == 0 else (a / b if op == "ratio" else (a - b) / b)
    if op == "share":
        within = d.derive.within
        peers = [k for k in required if within is None or k[within] == key[within]]
        total = sum(x for x in (num(values[k][of]) for k in peers) if x is not None)
        a = num(v)
        return None if a is None or total == 0 else a / total
    b = key[t_i]
    if b is None:
        return None
    # Along time a bucket with no rows of this figure is 0, whatever the other figures
    # hold (1단계: the refunds' 2-month average over a month with none is 2.5); a bucket
    # before all rows (BEFORE) may be read either way.
    reading = zero

    def num(v):
        return number(v, True if v is EMPTY else reading)

    f_index = of
    if op == "running_total":
        start = bucket(ctx.period.start, grain) if ctx.period else None
        rest = key[:t_i] + key[t_i + 1 :]
        raw = [
            values[k][f_index]
            for k in values
            if k[t_i] is not None
            and k[:t_i] + k[t_i + 1 :] == rest
            and k[t_i] <= b
            and (start is None or k[t_i] >= start)
        ]
        parts = [x for x in (num(r) for r in raw) if x is not None]
        return _loosened(sum(parts) if parts else None, raw)
    figure = d.figure_of
    if op == "previous":
        before = series(figure, key, shift(b, grain, -1))
        return before if isinstance(before, Loose) else num(before)
    if op == "change_rate":
        raw = [v, series(figure, key, shift(b, grain, -1))]
        now, before = num(raw[0]), num(raw[1])
        return _loosened(None if now is None or not before else (now - before) / before, raw)
    if op == "moving_average":
        raw = [
            v if n == 0 else series(figure, key, shift(b, grain, -n))
            for n in range(d.derive.periods)
        ]
        if (
            any(r is None for r in raw)
            and figure.agg in ("count", "count_distinct", "sum")
            and "missing_as_zero" not in VARIANTS
        ):
            return None  # D6: a bucket the data does not cover
        window = [x for x in (num(r) for r in raw) if x is not None]
        return _loosened(sum(window) / len(window) if window else None, raw)
    raise uncovered("derive.op", op)


# ======================================================================================
# D11: compare, per-group n, rank, top/offset, rows shown
# ======================================================================================


def _rank_key(value: Any, descending: bool) -> tuple:
    v = number(value)
    if v is None:
        return (1, 0.0)
    return (0, -v if descending else v)


def _cut(answer: Answer, spec: QuerySpec, dims: list[DimRead], t_i: int | None) -> Answer:
    """D11: compare, n per group, rank and top/offset, the rows shown. A cut inside tied
    values, or among optional rows (D6, D9), can keep several row sets; the answer then
    carries every candidate and the bounds of how many rows are kept."""
    k = answer.keys
    rows = answer.rows
    for mc in spec.compare:
        kept = []
        for r in rows:
            both = {_compares(r.values[k:], mc, zero) for zero in (True, False)}
            if both == {True}:
                kept.append(r)
            elif both == {True, False}:  # an empty cell (D6): the row may or may not stay
                kept.append(Row(r.values, False))
        rows = kept
    answer.candidates = list(rows)
    loose = False
    lo = hi = None
    if spec.top_per_group is not None:
        tpg = spec.top_per_group
        if not (0 <= tpg.dimension < len(dims)) or not (0 <= tpg.measure < len(spec.measures)):
            raise Undefined("top_per_group.index")
        groups: dict[Any, list[Row]] = {}
        for r in rows:
            groups.setdefault(r.values[tpg.dimension], []).append(r)
        kept: list[Row] = []
        lo = hi = 0
        for members in groups.values():
            req = sorted(
                (r for r in members if r.required),
                key=lambda r: _rank_key(r.values[k + tpg.measure], True),
            )
            kept += req[: tpg.n]
            lo += min(tpg.n, len(req))
            hi += min(tpg.n, len(members))
            if len(req) > tpg.n and _rank_key(req[tpg.n - 1].values[k + tpg.measure], True) == (
                _rank_key(req[tpg.n].values[k + tpg.measure], True)
            ):
                loose = True
            if len(members) > len(req) and len(req) < tpg.n:
                loose = True
        rows = kept
        answer.candidates = [r for r in answer.candidates]
    descending = not (spec.top and spec.top.lowest)
    answer.descending = descending
    ranked = sorted(
        [r for r in rows if r.required], key=lambda r: _rank_key(r.values[k], descending)
    )
    optional = [r for r in rows if not r.required]
    limit = spec.limit if spec.top else contract.ROWS_SHOWN
    if spec.top or spec.offset:
        start, stop = spec.offset, spec.offset + limit
        chosen = ranked[start:stop]
        for edge in (start, stop):
            if 0 < edge < len(ranked) and _rank_key(ranked[edge - 1].values[k], descending) == (
                _rank_key(ranked[edge].values[k], descending)
            ):
                loose = True
        if optional:
            loose = True
        lo = len(chosen)
        hi = len((ranked + optional)[start:stop])
        rows = chosen
    elif len(ranked) > limit:
        if t_i is not None:
            by_time = sorted(ranked, key=lambda r: (r.values[t_i] is None, r.values[t_i]))
            rows = by_time[-limit:]
        else:
            rows = ranked[:limit]
            if _rank_key(ranked[limit - 1].values[k], descending) == _rank_key(
                ranked[limit].values[k], descending
            ):
                loose = True
        lo = hi = len(rows)
    else:
        if spec.top_per_group is not None and loose:
            rows = ranked + optional
        else:
            rows = ranked + optional
            lo = hi = None
    answer.tied_cut = loose
    answer.count_bounds = (lo, hi) if lo is not None else None
    if t_i is not None:
        answer.order, answer.time_key = "time", t_i
    elif dims and spec.top_per_group is None:  # n per group: the order within is not fixed
        answer.order = "rank"
    answer.rows = rows
    return answer


def _compares(values: tuple, mc: contract.MeasureCompare, zero: bool = True) -> bool:
    if not (0 <= mc.measure < len(values)):
        raise Undefined("compare.index")
    a = number(values[mc.measure], zero)
    if mc.other is not None:
        if not (0 <= mc.other < len(values)):
            raise Undefined("compare.index")
        b = number(values[mc.other], zero)
    elif mc.value is not None:
        b = mc.value
    else:
        raise Undefined("compare.value")
    if a is None or b is None:
        return False
    return {
        "=": a == b,
        "!=": a != b,
        ">": a > b,
        ">=": a >= b,
        "<": a < b,
        "<=": a <= b,
    }[mc.op]


# ======================================================================================
# Funnel (D7)
# ======================================================================================


def funnel_answer(ctx: Context) -> Answer:
    """Per subject, step by step: the first row matching the step after the row that
    reached the step before (§5.1, D7). Rules first; the period keeps the steps' rows."""
    data, spec, fun = ctx.data, ctx.spec, ctx.spec.funnel
    if spec.measures or spec.dimensions:
        raise Undefined("funnel.fields", "measures or dimensions beside a funnel")
    if spec.filters or spec.rows_in or spec.top or spec.top_per_group or spec.compare:
        raise Undefined("funnel.fields", "conditions a funnel does not read")
    if spec.offset:
        raise Undefined("funnel.fields", "offset")
    if spec.period is not None and spec.period.column is not None:
        ref = spec.period.column
        if (ref.table, ref.column) != (fun.table, fun.time):
            raise Undefined("period.column_unused", f"{ref.table}.{ref.column}")
    data.column(fun.table, fun.subject)
    data.column(fun.table, fun.time)
    for s in fun.steps:
        if s.table is not None and s.table != fun.table:
            raise uncovered("funnel.step_table")
        for c in s.filters:
            if not data.reaches(fun.table, c.table):
                raise Undefined("funnel.step_filter", c.table)
    rows = pinned_rows(data, fun.table, fun.time if ctx.period else None)
    rows = [r for r in rows if kept_by_rules(data, fun.table, r)]
    if ctx.period is not None:
        rows = [r for r in rows if ctx.period.holds(day(r.get(fun.time)))]
    per: dict[Any, list[tuple[datetime, int, dict]]] = {}
    for i, r in enumerate(rows):
        subject, moment = r.get(fun.subject), instant(r.get(fun.time))
        if subject is None or moment is None:
            continue
        per.setdefault(subject, []).append((moment, i, r))
    t = data.table(fun.table)
    identity = t.key_columns if t.key_verified and t.key_columns else [c.name for c in t.columns]

    def order(item):
        moment, _, r = item
        return (moment, tuple((r.get(c) is None, str(r.get(c))) for c in identity))

    reached = [0] * len(fun.steps)
    for seq in per.values():
        seq.sort(key=order)
        after: datetime | None = None
        used: set[int] = set()
        for n, step in enumerate(fun.steps):
            if "funnel_reuse" in VARIANTS:
                # The compiler's reading: strictly after for a step written like the one
                # before, at or after otherwise, and a row may take two steps.
                strict = n > 0 and step.filters == fun.steps[n - 1].filters
                candidates = [
                    (m, i, r)
                    for m, i, r in seq
                    if after is None or m > after or (not strict and m == after)
                ]
            else:
                candidates = [
                    (m, i, r) for m, i, r in seq if (after is None or m >= after) and i not in used
                ]
            hit = next(
                (
                    (m, i)
                    for m, i, r in candidates
                    if all(condition_holds(data, fun.table, r, c) for c in step.filters)
                ),
                None,
            )
            if hit is None:
                break
            reached[n] += 1
            after = hit[0]
            used.add(hit[1])
    first = reached[0]
    out = [
        Row((n + 1, s.label, reached[n], (reached[n] / first) if first else None))
        for n, s in enumerate(fun.steps)
    ]
    return Answer(["단계", "이름", "대상", "비율"], 1, out, order="steps", shape="funnel")
