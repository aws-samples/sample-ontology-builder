"""SQL over one table's knowledge, as sqlglot expressions (core.sqltree): typed
values, conditions, the newest partition, the rows no figure counts, and a single
metric over its own table, enough to prove it compiles and runs.

The query engine builds richer SQL (dimensions, joins, periods) from QuerySpecs out of
these; the analysis runs the metric's SQL before publishing it.
"""

import hashlib
import re
import threading
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlglot import exp

from core.knowledge.model import (
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from core.sqltree import Names, all_of, any_of, cast, fragment, number, render, string
from core.sqltree import column as col
from core.sqltree import table as table_ref

_NUMERIC = re.compile(r"^(tinyint|smallint|int|integer|bigint|float|real|double|decimal)")
_NUMBER = re.compile(r"^-?\d+(\.\d+)?$")


class LiteralError(ValueError):
    """A value that does not fit its column's type; it is reported, never coerced."""


class NoValueError(LiteralError):
    """A condition on a list of no values: it would compare with nothing."""


class ManyValuesError(LiteralError):
    """A condition of one pattern or one bound given a list: which one it is is not said."""


def typed(column_type: str, value: str) -> exp.Expression:
    """`value` as a literal of the column's type, or LiteralError."""
    kind = column_type.lower()
    if _NUMERIC.match(kind):
        if not _NUMBER.match(value.strip()):
            raise LiteralError(f"{value!r} is not a number for a {column_type} column")
        return number(value.strip())
    if kind.startswith("boolean"):
        if value.lower() not in {"true", "false"}:
            raise LiteralError(f"{value!r} is not a boolean")
        return exp.Boolean(this=value.lower() == "true")
    if kind.startswith("date"):
        return cast(string(value), "DATE")
    if kind.startswith("timestamp"):
        return cast(string(value), "TIMESTAMP")
    return string(value)


def column_type(table: TableKnowledge, column: str) -> str:
    return next((c.type for c in table.columns if c.name == column), "string")


# Percentiles: Athena's default accuracy drifts between runs and can be far off on skewed
# values; at 0.0001 (weight 1 each) it gives the rank's own value. A median is exact, a metric's
# as a plan's: a query of its own (plan/median.median_query), never one aggregate.
_PERCENTILES = {"p90": 0.9, "p95": 0.95, "p99": 0.99}
AGGREGATIONS = ("sum", "avg", "min", "max", "count", "count_distinct", "median", *_PERCENTILES)
# The aggregations of numbers only: Trino has no sum, average or percentile of text, a
# date or a boolean (FUNCTION_NOT_FOUND; tests/conformance/trino.json), and a median halves its
# middle values.
NUMBER_AGGREGATIONS = frozenset({"sum", "avg", "median", *_PERCENTILES})


def is_number(column_type: str) -> bool:
    return bool(_NUMERIC.match(column_type.lower()))


def aggregate(kind: str, target: exp.Expression | None) -> exp.Expression:
    """The aggregate `kind` of `target`; None: every row (count(*))."""
    if target is None:
        if kind != "count":
            raise LiteralError(f"{kind} needs a column")
        return fragment("count(*)")
    if kind == "count_distinct":
        return exp.Count(this=exp.Distinct(expressions=[target.copy()]))
    if kind == "median":
        raise ValueError("a median is a query of its own (plan/median.median_query)")
    if kind in _PERCENTILES:
        return fragment(
            "approx_percentile(:x, 1, :p, 0.0001)", x=target, p=number(_PERCENTILES[kind])
        )
    return fragment(f"{kind}(:x)", x=target)


def condition(
    table: TableKnowledge,
    column: str,
    op: str,
    value: str | list[str],
    ref: exp.Expression | None = None,
    known: ColumnKnowledge | None = None,
) -> exp.Expression:
    """`ref` is how the query names the column (t0."guid"); default its bare name.
    `known`: the column itself, when the table as the person sees it leaves it out.

    `!=`, `not in` and `not like` are the rows `=`, `in` and `like` leave: a row without
    a value is not the value, so it is kept, and a condition with its opposite is every
    row (as a table's rule keeps its unmarked rows)."""
    kind = known.type if known is not None else column_type(table, column)
    target = (ref or col(None, column)).copy()
    values = value if isinstance(value, list) else [value]
    if op == "is null":
        return exp.Is(this=target, expression=exp.Null())
    if op == "is not null":
        return exp.not_(exp.Is(this=target, expression=exp.Null()))
    if not values:
        raise NoValueError(f"{op} {column} needs a value")
    if op in NEGATIVE:
        found = condition(table, column, NEGATIVE[op], value, ref, known)
        left = (
            exp.NEQ(this=found.this, expression=found.expression)
            if isinstance(found, exp.EQ)
            else exp.not_(found)
        )
        return exp.paren(exp.or_(exp.Is(this=target, expression=exp.Null()), left))
    if op == "between":
        if len(values) != 2:
            raise LiteralError("between needs two values, low and high")
        low, high = (typed(kind, v) for v in values)
        return exp.Between(this=target, low=low, high=high)
    if op in {"like", ">", ">=", "<", "<="} and len(values) > 1:
        # One pattern, one bound: a list of them says no one condition.
        raise ManyValuesError(f"{op} {column}: {', '.join(values)}")
    if op == "like":
        return exp.Like(this=cast(target, "VARCHAR"), expression=string(values[0]))
    if op in {"=", "in"} and (op == "in" or len(values) > 1):
        # Equal to one of several values: the values listed, all of them.
        return exp.In(this=target, expressions=[typed(kind, v) for v in values])
    compare = {"=": exp.EQ, ">": exp.GT, ">=": exp.GTE, "<": exp.LT, "<=": exp.LTE}
    if op not in compare:
        raise LiteralError(f"unknown operator {op!r}")
    return compare[op](this=target, expression=typed(kind, values[0]))


# The conditions that are the rows another leaves, a row without a value among them.
NEGATIVE = {"!=": "=", "not in": "in", "not like": "like"}


@dataclass(frozen=True)
class PartitionDays:
    """The days of a partition key a period on some dates of the rows can be in."""

    start: date
    end: date
    # Every date other than the key had its distance from the partition measured.
    measured: bool

    def widened(self, period_start: date, period_end: date) -> tuple[int, int]:
        """(days read before the period, after it)."""
        return (period_start - self.start).days, (self.end - period_end).days


def partition_days(
    table: TableKnowledge, key: str, dates: list[str], start: date, end: date
) -> PartitionDays:
    """The partitions of `key` a period [start, end] on `dates` can be in. A date measured
    to be [min, max] days from its partition (date - partition, partition_lag) is in the
    partitions from start - max to end - min; the key itself is 0 days from itself; a date
    not measured reads the period's own days (and the answer says so). The pin only
    prunes: the filter on the date decides what is counted."""
    starts, ends, measured = [start], [end], True
    for column in dict.fromkeys(dates):
        if column == key:
            continue
        lag = table.partition_lag.get(column)
        if lag is None:
            measured = False
            continue
        starts.append(_shifted(start, -lag.max_days))
        ends.append(_shifted(end, -lag.min_days))
    low, high = min(starts), max(ends)
    # No wider than the partitions the table holds: a lag past them (a date of another
    # meaning, thousands of years off) widens to all of them, and says no more.
    first, last = _day(table.earliest_partition.get(key)), _day(table.latest_partition.get(key))
    if first is not None and low < first:
        low = min(first, start)
    if last is not None and high > last:
        high = max(last, end)
    return PartitionDays(low, high, measured)


@dataclass(frozen=True)
class PartitionRead:
    """The partitions of a key a query reads: from `start` to `end`, or (None) every one;
    `note`, the note code the answer says it with (None: nothing to say)."""

    start: date | None
    end: date | None
    note: str | None
    # Days read before and after the period (a measured lag widening it).
    before: int = 0
    after: int = 0
    # The period's last days whose rows can still arrive in a partition not loaded yet
    # (late_days): the figure there may still change, and the answer says so.
    late: int = 0


def late_days(table: TableKnowledge, key: str, dates: list[str], start: date, end: date) -> int:
    """How many of the period's last days, up to the table's newest partition, have rows
    that can still arrive: a date measured to be [min, max] days from its partition (date -
    partition) is in partitions up to date - min, so a date after newest + min can sit in a
    partition not loaded yet. 0 when none can, or the lag or the newest is not known."""
    newest = _day(table.latest_partition.get(key))
    lows = [table.partition_lag[d].min_days for d in dates if d != key and d in table.partition_lag]
    if newest is None or not lows:
        return 0
    first = max(start, _shifted(newest, min(lows) + 1))
    last = min(end, newest)
    return max((last - first).days + 1, 0)


def partition_pin(
    table: TableKnowledge,
    key: str,
    dates: list[str],
    period: tuple[date, date] | None,
    grain: bool = False,
) -> PartitionRead:
    """The one place a table's dated partitions are chosen for a query, and what the
    answer says of it. A period [start, end] on `dates` reads the partitions those dates
    can be in (partition_days); a date never measured from its partition, of a table
    not a snapshot, reads every partition (the question's scan limit bounds it), for a
    number read on the period's own days can be low. No period: the snapshot's newest
    day, the latest day, or every day by `grain`, as the compilers do today, to be moved
    here (the Ontop rows views read it through here; Direct's prompt says it)."""
    if period is None:
        # No period: a trend over every partition
        # (period.whole); anything else the newest partition, a state now or the latest
        # day's events (period.latest); a table whose newest is not known is not pinned.
        # `grain`: a time grain the table's partitions carry (a snapshot's on its own
        # partition key: a trend over another date of its rows reads its newest day).
        if grain:
            return PartitionRead(None, None, "period.whole")
        newest = _day(table.latest_partition.get(key))
        if newest is None:
            return PartitionRead(None, None, None)
        return PartitionRead(newest, newest, "period.latest")
    start, end = period
    if not [d for d in dates if d != key]:
        return PartitionRead(start, end, None)
    days = partition_days(table, key, dates, start, end)
    if not days.measured and table.role != "snapshot":
        return PartitionRead(None, None, "period.lag_unmeasured")
    before, after = days.widened(start, end)
    late = late_days(table, key, dates, start, end)
    if before or after:
        return PartitionRead(days.start, days.end, "period.partition_lag", before, after, late)
    if not days.measured:
        return PartitionRead(days.start, days.end, "period.partition_other")
    return PartitionRead(days.start, days.end, None, late=late)


@dataclass(frozen=True)
class SpineRange:
    """The days a calendar of a time-bucketed answer spans (compiler_semantics.ko.txt), the
    compilers taking the bucket each end is in whole: the question's period, a period
    its data does not cover being a row of no value with its note (compiler/empty.py);
    without one, what the tables' data covers. None at an end: not known here, the rows'
    own. `measured` False: a table's first day was never measured, and the answer says
    so (period.spine_from_rows)."""

    start: date | None
    end: date | None
    measured: bool


def table_cover(table: TableKnowledge) -> tuple[date | None, date | None]:
    """The days a table's data covers: its first dated partition to its latest, or its
    time column's oldest day to its newest (measured with it); None where not known."""
    if table._month_clock_hidden:
        return None, None
    firsts = [_day(table.earliest_partition.get(k)) for k in table.temporal_partition_keys]
    lasts = [_day(table.latest_partition.get(k)) for k in table.temporal_partition_keys]
    first = next((d for d in firsts if d), None) or _day(table.earliest_date)
    last = next((d for d in lasts if d), None) or _day(table.newest_date)
    return first, last


def coverage(
    start: date, end: date, until: date | None, since: date | None = None
) -> tuple[str, dict[str, str]] | None:
    """What an answer over the days [start, end] says of the data's newest day `until`
    and its first day `since`: that it holds none of them, the period wholly before its
    first day (period.no_data_before) or after its newest (period.no_data), or only up to
    its newest (period.covered_until); None when it holds every one, or neither end is
    known. The one rule the compiler's period and the other paths' both say it by."""
    if since is not None and end < since:
        return "period.no_data_before", {
            "earliest": str(since),
            "start": str(start),
            "end": str(end),
        }
    if until is None:
        return None
    if until < start:
        return "period.no_data", {"newest": str(until), "start": str(start), "end": str(end)}
    if until < end:
        return "period.covered_until", {"start": str(start), "newest": str(until)}
    return None


def spine_range(tables: list[TableKnowledge], period: tuple[date, date] | None) -> SpineRange:
    """The one place a time-bucketed answer's calendar is bounded:
    the period on the date it is bucketed by, as asked; without one, what the tables'
    data covers together (a figure outside its own table's cover is NULL either way)."""
    covers = [table_cover(t) for t in tables]
    firsts, lasts = [c[0] for c in covers], [c[1] for c in covers]
    first = min(firsts) if firsts and None not in firsts else None  # type: ignore[type-var]
    last = max(lasts) if lasts and None not in lasts else None  # type: ignore[type-var]
    measured = first is not None and last is not None
    if period is None:
        return SpineRange(first, last, measured)
    return SpineRange(period[0], period[1], measured)


def _shifted(day: date, days: int) -> date:
    """`day` moved by `days`, held at the calendar's ends."""
    try:
        return day + timedelta(days=days)
    except OverflowError:
        return date.max if days > 0 else date.min


def _day(value: str | None) -> date | None:
    """A partition value as the day it names (2026-07-29 or 20260729), else None."""
    if not value:
        return None
    digits = value.replace("-", "")[:8]
    try:
        return date(int(digits[:4]), int(digits[4:6]), int(digits[6:8]))
    except ValueError:
        return None


def newest_partition(table: TableKnowledge, alias: str | None = None) -> list[exp.Expression]:
    """The table's newest partition, pinned."""
    return [
        exp.EQ(this=col(alias, k), expression=typed(column_type(table, k), v))
        for k, v in table.latest_partition.items()
    ]


# How a text column writes days, as its sampled values show (the plan compiler's forms).
_ISO_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}")
_COMPACT_DAY = re.compile(r"^\d{8}$")
_COMPACT_TIME = re.compile(r"^\d{14}$")


def is_time(column: ColumnKnowledge) -> bool:
    return column.role == "time" or column.type.lower().startswith(("date", "timestamp"))


def date_form(table: TableKnowledge, column: ColumnKnowledge) -> str | None:
    """How a text date writes days: its partition's newest value, else its sampled
    values, else not measured ("iso_or_compact": read as either). None: not a text date,
    or a partition of another form (months)."""
    if column.type.lower().startswith(("date", "timestamp")) or not is_time(column):
        return None
    samples = [table.latest_partition[column.name]] if column.name in table.latest_partition else []
    samples = samples or [v for v in column.values if v]
    for form, pattern in (
        ("iso_date", _ISO_DAY),
        ("iso_time", _ISO_TIME),
        ("compact_date", _COMPACT_DAY),
        ("compact_time", _COMPACT_TIME),
    ):
        if samples and all(pattern.match(v) for v in samples):
            return form
    if column.name in table.latest_partition:
        return None
    return "iso_or_compact"


def day_format(table: TableKnowledge, column: str) -> str | None:
    """How the column writes a day when cast to text: "iso_date" for a DATE (CAST AS
    VARCHAR writes 2026-07-01) or a text measured so; another measured form; None when it
    cannot be told (a TIMESTAMP, a text whose form was not measured, not a date)."""
    found = next((c for c in table.columns if c.name == column), None)
    if found is None:
        return None
    if found.type.lower().startswith("date"):
        return "iso_date"
    form = date_form(table, found)
    return None if form == "iso_or_compact" else form


class DenominatorMissing(ValueError):
    """A ratio metric whose denominator the knowledge does not hold: no figure, rather
    than its numerator alone or a failure without a name."""

    code = "metric.denominator_missing"

    def __init__(self, metric: str, denominator: str) -> None:
        self.metric, self.denominator = metric, denominator
        super().__init__(f"지표 {metric}의 분모 지표 {denominator}가 지식에 없습니다.")


class RuleOnly(ValueError):
    """A metric whose own filter keeps only the rows a rule of its table leaves out of
    every figure (the value its column `excludes_rows_when`): 0 by construction, whatever
    the data. Said by its code wherever the metric's SQL is written, never a figure."""

    code = "metric.rule_only"

    def __init__(self, metric: MetricKnowledge, column: str, value: str) -> None:
        self.metric, self.column, self.value = metric, column, value
        super().__init__(
            f"지표 {metric.label}은(는) 규칙({column} = '{value}'인 행을 모든 수치에서 뺌)이 "
            "빼는 행만 세므로 규칙 아래에서는 늘 0입니다. 이 행을 세려면 지식에서 규칙의 적용 "
            "범위를 고쳐야 합니다."
        )


def rule_only(snapshot: KnowledgeSnapshot, metric: MetricKnowledge) -> RuleOnly | None:
    """Whether a filter of the metric keeps only the value its column's row rule leaves
    out: `=` that value, or `in` a list of it alone. Decided on the filter and the column
    alone (a NULL row the rule keeps is not one `=` keeps either)."""
    columns = {c.name: c for c in snapshot.table(metric.table).columns}
    for f in metric.filters:
        found = columns.get(f.column)
        ruled = found.excludes_rows_when if found else None
        if ruled is None:
            continue
        values = f.value if isinstance(f.value, list) else [f.value]
        if f.op in ("=", "in") and values and {str(v) for v in values} == {ruled}:
            return RuleOnly(metric, f.column, ruled)
    return None


def denominator_of(snapshot: KnowledgeSnapshot, metric: MetricKnowledge) -> MetricKnowledge | None:
    """The metric `metric` is divided by, as the knowledge holds it (DenominatorMissing
    when it does not)."""
    if metric.divide_by is None:
        return None
    found = next((m for m in snapshot.metrics if m.id == metric.divide_by), None)
    if found is None:
        raise DenominatorMissing(metric.id, metric.divide_by)
    return found


class JoinDayMismatch(ValueError):
    """A join aligned by date whose two days are not written alike: compared as text they
    would meet no row (a DATE against 20260701), and the rows would silently go unjoined."""

    code = "join.day_form"

    def __init__(self, join: JoinKnowledge, child: str | None, parent: str | None) -> None:
        self.join, self.child, self.parent = join, child, parent
        super().__init__(
            f"{join.id}: 자식 날짜({child or '형식 모름'})와 부모 날짜({parent or '형식 모름'})의 "
            "형식이 달라 같은 날로 맞출 수 없습니다."
        )


def aligned_days(
    join: JoinKnowledge, child: TableKnowledge, parent: TableKnowledge
) -> tuple[str, str]:
    """The (child, parent) day columns of a join aligned by date, which every join of
    one (the compiler's, a rule's, the plan's, the Ontop mapping's) compares as text; or
    JoinDayMismatch when their forms differ or either cannot be told."""
    assert join.aligned_on is not None
    day_child, day_parent = join.aligned_on
    forms = day_format(child, day_child), day_format(parent, day_parent)
    if forms[0] is None or forms[0] != forms[1]:
        raise JoinDayMismatch(join, *forms)
    return day_child, day_parent


@dataclass(frozen=True)
class Inherited:
    """The rows of a table that belong to what an ancestor excludes: `parent`, reached
    along `chain` (the N:1 joins from the table, `join` the first), with the tables one
    to one with it (`partners`, joined both ways: one entity) read beside it. The rows
    any of them marks (`marking`) are excluded, by one check."""

    join: JoinKnowledge
    parent: TableKnowledge
    hidden: bool = False  # a table, a key or a marking it reads is kept from the person
    chain: tuple[JoinKnowledge, ...] = ()
    partners: tuple[JoinKnowledge, ...] = ()
    marking: tuple[TableKnowledge, ...] = ()
    # Every table the check reads: the chain's parents and the partners.
    read: tuple[TableKnowledge, ...] = ()

    @property
    def joins(self) -> tuple[JoinKnowledge, ...]:
        return self.chain or (self.join,)

    @property
    def marks(self) -> tuple[TableKnowledge, ...]:
        return self.marking or (self.parent,)

    def table(self, table_id: str) -> TableKnowledge:
        return next(t for t in (*self.read, *self.marks, self.parent) if t.id == table_id)


@dataclass(frozen=True)
class TableRules:
    """The rows no figure of a table counts: those it marks itself, and those belonging
    to what an ancestor table excludes. `own`: (the marking column, hidden from the
    person)."""

    own: tuple[tuple[ColumnKnowledge, bool], ...] = ()
    inherited: tuple[Inherited, ...] = ()

    @property
    def hidden(self) -> bool:
        return any(h for _, h in self.own) or any(i.hidden for i in self.inherited)

    def shown(self) -> TableRules:
        """Only what the person may see: what a query of theirs is checked against."""
        return TableRules(
            tuple(o for o in self.own if not o[1]), tuple(i for i in self.inherited if not i.hidden)
        )


def row_rules(snapshot: KnowledgeSnapshot, table: TableKnowledge) -> TableRules:
    """The table's row rules: as worked out on the whole knowledge when `snapshot` is one
    person's view of it (or with_row_rules worked them out once), else from `snapshot`
    itself."""
    kept = snapshot._row_rules
    if kept is not None and table.id in kept:
        return kept[table.id]
    return _rules_in(_graph_rules(snapshot), table)


def _rules_in(inherited: dict[str, tuple[Inherited, ...]], table: TableKnowledge) -> TableRules:
    own = tuple((c, False) for c in table.columns if c.excludes_rows_when is not None)
    return TableRules(own, inherited.get(table.id, ()))


def with_row_rules(snapshot: KnowledgeSnapshot) -> KnowledgeSnapshot:
    """`snapshot` with every table's row rules worked out once, over one entity graph:
    for writing the SQL of many metrics (a catalog, a publish's checks), each of which
    reads its table's rules. Without it each walks every table and join again, so that
    writing them all grows as metrics x tables x joins. A person's view keeps the rules
    worked out on the whole knowledge. The copy is for reading SQL from: one whose
    tables change (a key verified) is not it, and the rules are not carried to it."""
    if snapshot._row_rules is not None:
        return snapshot
    inherited = _graph_rules(snapshot)
    ruled = snapshot.model_copy()
    ruled._row_rules = {t.id: _rules_in(inherited, t) for t in snapshot.tables}
    return ruled


# The inherited rules of a snapshot's tables, by what decides them (_rules_inputs): one
# question reads them in its prompt, its compile, its probes and its guard, each on a copy
# of the same knowledge (a document's labels added, a person's pick), and a walk takes
# 0.15-0.45 s on a 233-table project with 164 key-to-key joins. Kept as positions (tables
# by id, joins by place), bound again to the copy read.
_RULES_KEPT: OrderedDict[str, dict[str, tuple[tuple, ...]]] = OrderedDict()
_RULES_KEPT_MOST = 8
_RULES_LOCK = threading.Lock()


def _rules_inputs(snapshot: KnowledgeSnapshot) -> str:
    """A digest of all the walk reads: each table's id, role, keys and row rules, each
    join's place, ends, columns, cardinality and coverage."""
    digest = hashlib.blake2b(digest_size=20)
    for t in snapshot.tables:
        excluding = tuple(
            (c.name, c.excludes_rows_when, c.exclusion_scope)
            for c in t.columns
            if c.excludes_rows_when is not None
        )
        digest.update(
            repr(
                (
                    t.id,
                    t.role,
                    tuple(t.key_columns),
                    tuple(t.temporal_partition_keys),
                    tuple(tuple(u) for u in t.unique_sets),
                    excluding,
                )
            ).encode()
        )
    for j in snapshot.joins:
        digest.update(
            repr(
                (
                    j.child_table,
                    j.parent_table,
                    tuple(tuple(p) for p in j.pairs),
                    j.cardinality,
                    j.coverage,
                    j.id,
                )
            ).encode()
        )
    return digest.hexdigest()


def _graph_rules(snapshot: KnowledgeSnapshot) -> dict[str, tuple[Inherited, ...]]:
    """Table id -> the rules it inherits, over the snapshot's own tables and joins: worked
    out once for what decides them, then bound to this snapshot's objects."""
    if not any(entity_rules(t) for t in snapshot.tables):
        return {}  # no entity excludes anything: no table inherits a rule
    key = _rules_inputs(snapshot)
    with _RULES_LOCK:
        kept = _RULES_KEPT.get(key)
        if kept is not None:
            _RULES_KEPT.move_to_end(key)
    if kept is None:
        graph = _EntityGraph.of(snapshot)
        place = {id(j): i for i, j in enumerate(snapshot.joins)}
        kept = {
            t.id: tuple(_placed(r, place) for r in found)
            for t in snapshot.tables
            if (found := _inherited(graph, t))
        }
        with _RULES_LOCK:
            _RULES_KEPT[key] = kept
            while len(_RULES_KEPT) > _RULES_KEPT_MOST:
                _RULES_KEPT.popitem(last=False)
    tables = {t.id: t for t in snapshot.tables}
    joins = list(snapshot.joins)
    return {table: tuple(_bound(r, tables, joins) for r in rules) for table, rules in kept.items()}


def _placed(rule: Inherited, place: dict[int, int]) -> tuple:
    return (
        place[id(rule.join)],
        rule.parent.id,
        rule.hidden,
        tuple(place[id(j)] for j in rule.chain),
        tuple(place[id(j)] for j in rule.partners),
        tuple(t.id for t in rule.marking),
        tuple(t.id for t in rule.read),
    )


def _bound(
    placed: tuple, tables: dict[str, TableKnowledge], joins: list[JoinKnowledge]
) -> Inherited:
    join, parent, hidden, chain, partners, marking, read = placed
    return Inherited(
        joins[join],
        tables[parent],
        hidden=hidden,
        chain=tuple(joins[j] for j in chain),
        partners=tuple(joins[j] for j in partners),
        marking=tuple(tables[t] for t in marking),
        read=tuple(tables[t] for t in read),
    )


def hidden_rule_reads(snapshot: KnowledgeSnapshot) -> dict[str, tuple[str, set[str]]]:
    """Table -> (its source, the columns the row rules read that the person may not see, and those
    of a default filter of the project's that they may not: query/withheld_defaults): what a
    compiled query may read for its rules alone."""
    reads: dict[str, tuple[str, set[str]]] = {}

    def of(table: TableKnowledge) -> set[str]:
        return reads.setdefault(table.id, (table.source_id, set()))[1]

    # Every table's rules over one entity graph, not one graph a table (with_row_rules).
    ruled = with_row_rules(snapshot)
    for table in snapshot.tables:
        rules = row_rules(ruled, table)
        for c, hidden in rules.own:
            if hidden:
                of(table).add(c.name)
        for i in rules.inherited:
            if not i.hidden:
                continue
            # The tables a person may not see are in the rule, not in their view.
            tables = {t.id: t for t in (table, *i.read, *i.marks, i.parent)}
            for join in (*i.joins, *i.partners):
                child, parent = of(tables[join.child_table]), of(tables[join.parent_table])
                child |= {c for c, _ in join.pairs}
                parent |= {p for _, p in join.pairs}
                parent |= {c for c, _ in join.parent_conditions}
                if join.aligned_on:
                    child.add(join.aligned_on[0])
                    parent.add(join.aligned_on[1])
                else:
                    parent |= set(tables[join.parent_table].latest_partition)
            for marked in i.marks:
                of(marked).update(c.name for c in entity_rules(marked))
    for held in snapshot._withheld_defaults:
        for table_id, column in held.columns:
            of(snapshot.table(table_id)).add(column.name)
    return reads


def execution_tables(snapshot: KnowledgeSnapshot) -> dict[str, TableKnowledge]:
    """Physical descriptors for compilation, including private inherited rules.

    This map is only for execution; its hidden tables must not enter a user's catalog.
    """
    tables = {table.id: table for table in snapshot.tables}
    # Every table's rules over one entity graph, not one graph a table: a compile's check
    # (check_i11) read them so for 3 s on a 233-table project.
    ruled = with_row_rules(snapshot)
    for table in snapshot.tables:
        for inherited in row_rules(ruled, table).inherited:
            for other in (*inherited.read, *inherited.marks, inherited.parent):
                tables.setdefault(other.id, other)
    return tables


def without_hidden_rules(snapshot: KnowledgeSnapshot) -> KnowledgeSnapshot:
    """The same view with the rules the person cannot see left out: a query compiled on
    it reads only what they may, which is what their scope is checked against."""
    ruled = with_row_rules(snapshot)
    shown = snapshot.model_copy()
    shown._row_rules = {t.id: row_rules(ruled, t).shown() for t in snapshot.tables}
    return shown


def exclusions(
    snapshot: KnowledgeSnapshot, table: TableKnowledge, alias: str | None = None
) -> list[exp.Expression]:
    """The table's rule for rows that no figure counts. Unmarked (NULL) rows stay in, as
    they do for any `!=`."""
    return [
        condition(table, c.name, "!=", c.excludes_rows_when, ref=col(alias, c.name), known=c)
        for c, _ in row_rules(snapshot, table).own
    ]


def _excludes(table: TableKnowledge) -> bool:
    return any(c.excludes_rows_when is not None for c in table.columns)


def inherited_exclusions(snapshot: KnowledgeSnapshot, table: TableKnowledge) -> list[JoinKnowledge]:
    """Joins through which the table's rows belong to what another table excludes."""
    return [i.join for i in row_rules(snapshot, table).inherited]


def _strongest(joins: list[JoinKnowledge]) -> list[JoinKnowledge]:
    """Joins in the order they are walked: the most child rows found first, then by id."""
    return sorted(joins, key=lambda j: (-(j.coverage or 0), j.id))


def own_keys(table: TableKnowledge) -> list[set[str]]:
    """The column sets naming one row of the table (on a day, for a daily table): its key
    without its dated partition, and the sets counted unique."""
    key = set(table.key_columns) - set(table.temporal_partition_keys)
    return [s for s in [key, *(set(u) for u in table.unique_sets)] if s]


def _names_row(table: TableKnowledge, columns: list[str]) -> bool:
    held = set(columns)
    return any(key <= held for key in own_keys(table))


def rule_scope(table: TableKnowledge, column: ColumnKnowledge) -> str:
    """Whom a table's exclusion is about. "entity": the thing the table's rows are (a
    test account, an internal user), so rows referring to it are left out too; "row":
    those rows alone (a refund, a cancelled order), which rows referring to them keep.
    As a person confirmed it, else proposed: a master (no event table: what its rows
    refer to it by names one of its rows) excludes by an attribute of its own an entity;
    an event table's rule, or one on its key, is of its rows."""
    if column.exclusion_scope is not None:
        return column.exclusion_scope
    if table.role == "event" or any(column.name in k for k in own_keys(table)):
        return "row"
    return "entity"


def entity_rules(table: TableKnowledge) -> list[ColumnKnowledge]:
    """The table's exclusions that pass down to the rows referring to it."""
    return [
        c
        for c in table.columns
        if c.excludes_rows_when is not None and rule_scope(table, c) == "entity"
    ]


# Chains longer than this, or more of them, are not walked: beyond them the knowledge is
# too tangled for a rule to reach a row by (the rules applied are named in the answer).
_MOST_HOPS = 6
_MOST_CHAINS = 256


@dataclass(frozen=True)
class _EntityGraph:
    """The joins a rule is walked along, sorted once for every table of a snapshot:
    `within` key to key (one entity), `refers` many to one (a reference to an entity)."""

    tables: dict[str, TableKnowledge]
    within: dict[str, list[JoinKnowledge]]
    refers: dict[str, list[JoinKnowledge]]
    # Each entity as reached from one of its tables with nothing taken before (_inherited's
    # members): its tables with the joins from the entry, and the joins within it. Walked
    # once a graph, not once for every reference that reaches it.
    entities: dict[str, tuple[tuple[tuple[str, tuple], ...], tuple]] = field(
        default_factory=dict, compare=False
    )
    # Whether each table holds a rule passed down to what refers to it (entity_rules),
    # looked at once a table: a check reads it for every table of every entity reached.
    marking: dict[str, bool] = field(default_factory=dict, compare=False)

    def marks(self, table_id: str) -> bool:
        if table_id not in self.marking:
            self.marking[table_id] = bool(entity_rules(self.tables[table_id]))
        return self.marking[table_id]

    @staticmethod
    def of(snapshot: KnowledgeSnapshot) -> _EntityGraph:
        tables = {t.id: t for t in snapshot.tables}
        joins = [
            j
            for j in _strongest(list(snapshot.joins))
            if {j.child_table, j.parent_table} <= set(tables)
        ]

        def same(j: JoinKnowledge) -> bool:
            return _names_row(tables[j.child_table], [c for c, _ in j.pairs]) and _names_row(
                tables[j.parent_table], [p for _, p in j.pairs]
            )

        def backwards(j: JoinKnowledge) -> bool:
            """Not a reference to the parent: its columns are not what names a parent
            row (a character to the user whose top character it is), where that is
            known."""
            parent = tables[j.parent_table]
            return bool(own_keys(parent)) and not _names_row(parent, [p for _, p in j.pairs])

        within: dict[str, list[JoinKnowledge]] = {}
        refers: dict[str, list[JoinKnowledge]] = {}
        for j in joins:
            if same(j):
                within.setdefault(j.child_table, []).append(j)
            elif not backwards(j) and j.cardinality == "N:1":
                # Only rows that belong to the entity inherit its rules: many of them to
                # one. A reference unique on both sides (measured 1:1: a user's top
                # character) is an attribute pointing at another entity, and carries no
                # rule.
                refers.setdefault(j.child_table, []).append(j)
        return _EntityGraph(tables, within, refers)


def _inherited(graph: _EntityGraph, table: TableKnowledge) -> tuple[Inherited, ...]:
    """Every rule an entity the table's rows refer to holds for itself, whatever rule the
    table has of its own (a purchase marked a refund and a test player's purchase are
    both left out); a row rule stays with its table.

    Tables joined key to key (a user and its business record) are one entity: read in one
    check, their rules together; the counted table's own entity too. A join from a
    table to what is not the other's key (a character to the user whose top character it
    is) is no reference to it, the other way round of one, and not walked; nor is a
    reference unique on both sides (the user's top character: an attribute). Each
    distinct reference to an entity is a path of its own (a buyer and a seller both
    users): a row is left out when any path reaches an excluded one. An entity that
    excludes nothing is walked through to what it refers to."""
    tables, within, refers = graph.tables, graph.within, graph.refers

    def members(entry: str, path: tuple, taken: set[str]):
        """The entity of `entry`: each table joined key to key, with the joins reaching it."""
        if not taken:
            if entry not in graph.entities:
                found, partners = reach(entry, (), set())
                graph.entities[entry] = (tuple(found), tuple(partners))
            found, partners = graph.entities[entry]
            return [(t, (*path, *joins)) for t, joins in found], list(partners)
        return reach(entry, path, taken)

    def reach(entry: str, path: tuple, taken: set[str]):
        # Each table's path kept beside the list: looked up, never rebuilt per step.
        paths = {entry: path}
        found, partners, queue = [(entry, path)], [], deque([entry])
        taken = taken | {entry}
        while queue:
            here = queue.popleft()
            for j in within.get(here, []):
                if j.parent_table in taken:
                    continue
                taken.add(j.parent_table)
                partners.append(j)
                paths[j.parent_table] = (*paths[here], j)
                found.append((j.parent_table, paths[j.parent_table]))
                queue.append(j.parent_table)
        return found, partners

    def check(chain: tuple, partners: list, entity: list) -> Inherited | None:
        marking = tuple(tables[t] for t, _ in entity if graph.marks(t))
        if not marking:
            return None
        read = [
            tables[id]
            for id in dict.fromkeys(
                side for j in (*chain, *partners) for side in (j.child_table, j.parent_table)
            )
        ]
        return Inherited(
            chain[0],
            tables[chain[-1].parent_table],
            chain=chain,
            partners=tuple(partners),
            marking=marking,
            read=tuple(read),
        )

    found: list[Inherited] = []
    # The counted table's own entity: each table joined to it key to key, and beyond.
    own, _ = members(table.id, (), set())
    taken = {table.id}
    for j in within.get(table.id, []):
        if j.parent_table in taken:
            continue
        entity, partners = members(j.parent_table, (j,), taken)
        taken |= {t for t, _ in entity}
        rule = check((j,), partners, entity)
        if rule:
            found.append(rule)
    names = frozenset(t for t, _ in own)
    frontier = [(own, frozenset({names}))]
    chains = 0
    while frontier and chains < _MOST_CHAINS:
        reached = []
        for entity, passed in frontier:
            walked: set[tuple] = set()
            for member, path in entity:
                if len(path) >= _MOST_HOPS:
                    continue
                for j in refers.get(member, []):
                    target, partners = members(j.parent_table, (*path, j), set())
                    whole = frozenset(t for t, _ in target)
                    reference = (member, tuple(c for c, _ in j.pairs), whole)
                    if whole in passed or reference in walked:
                        continue
                    walked.add(reference)
                    chains += 1
                    rule = check((*path, j), partners, target)
                    if rule:
                        found.append(rule)
                    reached.append((target, passed | {whole}))
        frontier = reached
    return tuple(found)


def inherited_exclusion_conditions(
    snapshot: KnowledgeSnapshot, table: TableKnowledge, alias: str, names: Names
) -> list[exp.Expression]:
    """One NOT EXISTS per ancestor entity whose rule the table inherits; `alias` names
    the table in the outer query, `names` the query's aliases, which each table read
    inside takes one of.

    A daily parent is read on the child row's own day when the join is aligned by date,
    otherwise on its newest partition, as the join itself would be.
    """
    rules = row_rules(snapshot, table).inherited
    return [exp.not_(_excluded_by(rule, table, alias, names)) for rule in rules]


def _joined(
    join: JoinKnowledge, child_table: TableKnowledge, parent: TableKnowledge, child: str, inner: str
) -> list:
    """What joins the parent row `inner` to the child row `child`."""
    from core.query.join_contract import equalities

    on = equalities([(p, c) for c, p in join.pairs], inner, child)
    on += [
        exp.EQ(this=col(inner, c), expression=typed(column_type(parent, c), v))
        for c, v in join.parent_conditions
    ]
    if join.aligned_on:
        day_child, day_parent = aligned_days(join, child_table, parent)
        on.append(
            exp.EQ(
                this=cast(col(inner, day_parent), "VARCHAR"),
                expression=cast(col(child, day_child), "VARCHAR"),
            )
        )
    else:
        on += newest_partition(parent, inner)
    return on


def _excluded_by(
    rule: Inherited, table: TableKnowledge, alias: str, names: Names
) -> exp.Expression:
    """Whether the row `alias` names belongs to an ancestor row the rule excludes: the
    chain's tables joined in one read, the ancestor's partners beside it, any of their
    markings."""
    at: dict[str, str] = {}
    rows: exp.Select | None = None
    where: list[exp.Expression] = []
    child, child_table = alias, table
    for join in rule.joins:
        parent = rule.table(join.parent_table)
        inner = at[join.parent_table] = names("x")
        on = _joined(join, child_table, parent, child, inner)
        source = table_ref(parent.database, parent.name, inner)
        if rows is None:
            rows, where = exp.select("1").from_(source), on
        else:
            rows = rows.join(source, on=all_of(on))
        child, child_table = inner, parent
    assert rows is not None
    for pair in rule.partners:
        parent = rule.table(pair.parent_table)
        inner = at[pair.parent_table] = names("x")
        partner_of = table if pair.child_table == table.id else rule.table(pair.child_table)
        on = _joined(pair, partner_of, parent, at[pair.child_table], inner)
        rows = rows.join(
            table_ref(parent.database, parent.name, inner), on=all_of(on), join_type="LEFT"
        )
    flags = [
        condition(marked, c.name, "=", c.excludes_rows_when, ref=col(at[marked.id], c.name))
        for marked in rule.marks
        for c in entity_rules(marked)
    ]
    return exp.Exists(this=rows.where(all_of([*where, exp.paren(any_of(flags))])))


def counted(table: TableKnowledge, metric: MetricKnowledge) -> exp.Expression | None:
    """What a metric aggregates: its column, or for a count of distinct values, who each
    row is where the table knows another identifier says so (row_identity.person_key)."""
    from core.knowledge.row_identity import who

    if metric.target_column is None:
        return None
    if metric.aggregation != "count_distinct":
        return col(None, metric.target_column)
    return who(table, metric.target_column, lambda c: col(None, c))


def _aggregate(table: TableKnowledge, metric: MetricKnowledge) -> exp.Expression:
    """The metric's value with its filters inside the aggregate, so each side of a ratio
    keeps its own."""
    target = counted(table, metric)
    if not metric.filters:
        return aggregate(metric.aggregation, target)
    kept = all_of([condition(table, f.column, f.op, f.value) for f in metric.filters])
    value = target or number(1)
    return aggregate(metric.aggregation, exp.Case(ifs=[exp.If(this=kept, true=value)]))


def _ratio(above: exp.Expression, below: exp.Expression) -> exp.Expression:
    return fragment("CAST(:a AS DOUBLE) / nullif(:b, 0)", a=above, b=below)


def metric_query(
    snapshot: KnowledgeSnapshot, metric: MetricKnowledge, names: Names | None = None
) -> exp.Query:
    names = names or Names()
    table = snapshot.table(metric.table)
    if (only := rule_only(snapshot, metric)) is not None:
        raise only
    denominator = denominator_of(snapshot, metric)
    if denominator and (
        denominator.table != metric.table
        or "median" in (metric.aggregation, denominator.aggregation)
    ):
        # A ratio of two tables' figures (revenue over ad spend), or of a median, which is a query
        # of its own: each read on its own.
        above = metric_query(snapshot, metric.model_copy(update={"divide_by": None}), names)
        below = metric_query(snapshot, denominator, names)
        return exp.select(
            exp.alias_(_ratio(exp.paren(above.subquery()), exp.paren(below.subquery())), "value")
        )
    if denominator:
        where: list[exp.Expression] = []
    else:
        where = [condition(table, f.column, f.op, f.value) for f in metric.filters]
    where += [*exclusions(snapshot, table), *newest_partition(table)]
    # Named only when a subquery must tell the table's columns from its parent's.
    alias = names("t") if row_rules(snapshot, table).inherited else None
    if alias:
        where += inherited_exclusion_conditions(snapshot, table, alias, names)
    kept = all_of(where)

    def of(*shown: exp.Expression) -> exp.Select:
        rows = exp.select(*shown).from_(table_ref(table.database, table.name, alias))
        return rows.where(kept) if kept is not None else rows

    if denominator:
        value = _ratio(_aggregate(table, metric), _aggregate(table, denominator))
    elif metric.aggregation == "median":
        from core.query.plan.median import median_query

        target = counted(table, metric)
        if target is None:
            raise LiteralError("median needs a column")
        kind = column_type(table, metric.target_column or "")
        return median_query(of(), target, names, kind, name="value")
    else:
        value = aggregate(metric.aggregation, counted(table, metric))
    return of(exp.alias_(value, "value"))


def metric_sql(snapshot: KnowledgeSnapshot, metric: MetricKnowledge) -> str:
    return render(metric_query(snapshot, metric))
