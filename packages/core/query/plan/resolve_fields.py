"""What a spec's fields bind to, once its tables are bound (plan/resolve_tables.py): each
measure with the date it is counted by (§2.1), the breakdowns, the period, whether a
subject has rows elsewhere (§2.3 D8), the figures made after aggregating, and a spec of
one table bound whole (`one`).

A measure's time dimension is its metric's own date, else the date the period is named
on, else the time bucket of its table, else a snapshot's day, else the table's one date:
a dated partition is the meaning of a period only when the table has no other date. The
date a period is named on is the counted rows' own, or that of the row each belongs to
(definition table period.parent: the lines of the orders paid in June).
"""

import re
from collections.abc import Iterable, Iterator, Mapping, Sequence, Set
from dataclasses import dataclass, fields, replace
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel

from core.knowledge.chosen_dates import ChosenColumn
from core.knowledge.counted import counts_rows
from core.knowledge.days import earliest_day, newest_day
from core.knowledge.forms import unknown_words
from core.knowledge.labels import labelled
from core.knowledge.model import (
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from core.knowledge.sql import (
    NUMBER_AGGREGATIONS,
    is_number,
    rule_only,
)
from core.knowledge.time_sense import record_keeping
from core.query.asked_outputs import requests_entity
from core.query.asked_words import READER
from core.query.plan.any_row import things_counted, things_counted_there
from core.query.plan.bound import (
    Additivity,
    Aggregation,
    BoundBetween,
    BoundColumn,
    BoundComing,
    BoundCompare,
    BoundCompared,
    BoundCondition,
    BoundDerived,
    BoundDimension,
    BoundDuring,
    BoundExpression,
    BoundFigure,
    BoundFormula,
    BoundGap,
    BoundGiven,
    BoundHaving,
    BoundInside,
    BoundJoin,
    BoundLater,
    BoundMeasure,
    BoundNumber,
    BoundOrder,
    BoundOverall,
    BoundPeriod,
    BoundPoint,
    BoundPredicate,
    BoundRowsIn,
    BoundRule,
    BoundSpan,
    BoundSpec,
    BoundTable,
    BoundThingRows,
    BoundTopPerGroup,
    BoundWindow,
    FigureOperand,
    JoinEvidence,
    OneOf,
    Shift,
    SpecPath,
    TimedMeasure,
    TimelessMeasure,
    followed_for,
    ways,
)
from core.query.plan.conditions import (
    columns_written,
    figure_compared,
    group_labels,
    row_conditions,
    row_labels,
)
from core.query.plan.errors import PlanRefusal, ResolveError, Unsupported
from core.query.plan.expression import (
    EXPRESSION_AGGREGATIONS,
    MOST_SCALE,
    Things,
    apart_from_time,
    as_given,
    bound_expression,
    columns_compared,
    columns_of,
    condition_columns,
    exact,
    expression_one_rows,
    kind_of,
    numbers_read,
    one_rows_in,
    sql_type_of,
)
from core.query.plan.graded import one_row_of_each
from core.query.plan.last_row import one_row_each
from core.query.plan.median import median_type
from core.query.plan.near import bound_near
from core.query.plan.periods import (
    bucket_start,
    check_quote,
    clock_from,
    relative_days,
    shifted_bucket,
    shifted_period,
)
from core.query.plan.resolve_tables import (
    _NUMERIC,
    ANSWER_FIELDS,
    MEASURE_ANSWER_FIELDS,
    Reading,
    _bound_join,
    _condition,
    _followed,
    _is_time,
    _reached,
    _reaches,
    _table,
    bound_column,
    bound_table,
    join_path,
    read_by,
    relationships,
    table_rules,
)
from core.query.plan.roster import bound_roster
from core.query.plan.row_pick import picked_rows
from core.query.plan.same_rows import standing_for, together, told_of
from core.query.plan.thing_rows import asked_of_things, of_figures
from core.query.requested_entity import document_name_permitted, requested_in_words
from core.query.spec import (
    DERIVE_STEPS,
    RANK_OPS,
    SPREADS,
    Between,
    ColumnRef,
    ColumnsCompared,
    Condition,
    ConditionTree,
    Derived,
    Dimension,
    Expression,
    FigureFormula,
    GivenIn,
    Measure,
    Overall,
    Period,
    QuerySpec,
    RelativePeriod,
    RowsHaving,
    RowsIn,
    Window,
    column_leaves,
    comes_to,
    made_from,
    required,
)
from core.query.spec import condition_columns as columns_read
from core.query.sticky import conditions as sticky_conditions
from core.query.sticky import sticky_values
from core.query.subjects import (
    Own,
    Untied,
    breakdown_columns,
    counted_columns,
    figures_columns,
    named_apart,
    names_another,
    own_key,
    own_rows_ask_nothing,
    tie,
    untied_hint,
    whose_own,
)
from core.query.windows import degenerate, said


def set_fields(spec: QuerySpec) -> frozenset[SpecPath]:
    """The paths of every field the spec sets to other than its default, down to the
    leaves: what the plan's nodes must consume."""
    found: set[SpecPath] = set()

    def walk(model: BaseModel, prefix: str) -> None:
        for name, info in type(model).model_fields.items():
            if not prefix and name in ANSWER_FIELDS:
                continue
            if isinstance(model, Measure) and name in MEASURE_ANSWER_FIELDS:
                continue
            if isinstance(model, Condition | RowsIn) and name == "defined":
                # Which definition the code placed it for: words, the condition is the plan's.
                continue
            if isinstance(model, Expression | ConditionTree) and name == "held":
                # Which held definition the code expanded it from (plan/held.py): a tag, the
                # figure or the condition under it is the plan's.
                continue
            if isinstance(model, ConditionTree | Dimension) and name == "within":
                # Which days the rows of each thing are of, said beside its reference: what it
                # was placed as says so (RowsIn.within), and that is the plan's.
                continue
            value = getattr(model, name)
            if value == info.get_default(call_default_factory=True):
                continue
            path = f"{prefix}{name}"
            if isinstance(value, Overall) and not value.within:
                found.add(path)  # set with its defaults (over every row): set all the same
            elif isinstance(value, BaseModel):
                walk(value, f"{path}.")
            elif isinstance(value, list) and value and isinstance(value[0], BaseModel):
                for i, inner in enumerate(value):
                    walk(inner, f"{path}[{i}].")
            else:
                found.add(path)

    walk(spec, "")
    return frozenset(found)


@dataclass(frozen=True)
class Placed:
    """A base measure as a part asks it: its place in the whole spec, its output's name
    (not m{index}: a ratio's side), and whether its denominator is read in the part."""

    index: int
    measure: Measure
    name: str = ""
    divide: bool = True


def _denominator(
    snapshot: KnowledgeSnapshot, m: Measure, metric: MetricKnowledge | None
) -> str | None:
    """The id a measure is divided by: the question's (a metric it must name, _metric), or
    the metric's own, which the knowledge must hold (metric.denominator_missing)."""
    if m.divide_by:
        return m.divide_by
    if metric is None or metric.divide_by is None:
        return None
    if not any(other.id == metric.divide_by for other in snapshot.metrics):
        raise ResolveError(
            "metric.denominator_missing", metric=metric.label, denominator=metric.divide_by
        )
    return metric.divide_by


# Comparisons of a measure's value: a row holding none (NULL) is in no side of them.
_COMPARED = frozenset({">", ">=", "<", "<=", "between"})


def _whole_defined(denominator: MetricKnowledge) -> bool:
    """Whether the denominator's registered definition counts every row, those of no
    measured value among them: as the analysis read its definition (MetricKnowledge.
    denominator_scope), never its words read here. A question's population is explicit in
    Measure.denominator_scope."""
    return denominator.denominator_scope == "all_rows"


def _defined_rows(
    table: TableKnowledge,
    numerator: list[Condition],
    denominator: MetricKnowledge,
    scope: Literal["all_rows", "defined_rows"] | None = None,
    summed: str | None = None,
) -> list[Condition]:
    """What a count dividing a share of compared measures counts besides its own: the
    rows where each such measure holds a value. A row with no value (a cancelled flight's
    arrival delay) is in neither side of `delay > 0`, so a share of them over every row is
    no share of the rows it could be read on (39.49% where it was 40.63%). Only
    a measure column (its interpreted role) compared on the counted table, and a
    denominator that counts rows, conditions nothing on it, and is no whole count said:
    an explicit all_rows scope, or the denominator's definition saying it (_whole_defined),
    keeps it whole. An explicit defined_rows scope counts only defined values. A sum of
    a measure (`summed`) over a count of the table's rows
    (counts_rows: one a row, never of an entity such as payers or players) on its time
    column (the caller's) is so too: its rows are those holding a value of it, an
    average of them ("운항당 평균 출발 지연" read as the delays' sum over every flight
    counted cancelled ones as no delay). An implicit sum over distinct
    users (ARPU) keeps every user. Explicit defined_rows counts only rows holding the
    summed or compared values, including equality/membership and entity denominators;
    without such a value, that explicit population is unsupported rather than ignored.
    A sum is divided by as it is, every row's value of it, but for that explicit population:
    what was carried on the trips whose leftover is known, for a share of it left over."""
    explicit = scope == "defined_rows"
    counts = denominator.aggregation in ("count", "count_distinct")
    if (
        scope == "all_rows"
        or not (counts or explicit)
        or (scope is None and _whole_defined(denominator))
    ):
        return []
    roles = {c.name: c.role for c in table.columns}
    own = {f.column for f in denominator.filters}
    found: dict[str, Condition] = {}
    if (
        summed is not None
        and (explicit or roles.get(summed) == "measure")
        and (explicit or summed not in own)
        and (explicit or counts_rows(table, denominator))
    ):
        found[summed] = Condition(table=table.id, column=summed, op="is not null")
    for c in numerator:
        compared = c.op not in ("is null", "is not null") if explicit else c.op in _COMPARED
        if explicit and compared and c.table != table.id:
            # Another table's population needs an explicit population expression;
            # silently skipping that comparison would change the requested meaning.
            raise Unsupported("plan.unplanned", field="denominator_scope")
        if (
            c.table != table.id
            or not compared
            or (not explicit and roles.get(c.column) != "measure")
        ):
            continue
        if explicit or c.column not in own:
            found.setdefault(c.column, Condition(table=table.id, column=c.column, op="is not null"))
    if explicit and not found:
        raise Unsupported("plan.unplanned", field="denominator_scope")
    return list(found.values())


def incomplete(snapshot: KnowledgeSnapshot, spec: QuerySpec, m: Measure) -> ResolveError:
    """measure.incomplete: a measure of no metric, and no table or aggregation. With no
    table, which to write where one is plain: the tables of the question's breakdown that
    hold the measure's column."""
    held = sorted(
        {
            d.table
            for d in spec.dimensions
            if m.column
            and not m.table
            and any(
                t.id == d.table and any(c.name == m.column for c in t.columns)
                for t in snapshot.tables
            )
        }
    )
    hint = f" column {m.column}이(가) 있는 테이블: {', '.join(held)}." if held else ""
    return ResolveError("measure.incomplete", measure=m.label, hint=hint)


def _metric(snapshot: KnowledgeSnapshot, metric_id: str) -> MetricKnowledge:
    for metric in snapshot.metrics:
        if metric.id == metric_id:
            if metric.status != "valid":
                raise ResolveError(
                    "metric.invalid", metric=metric.label, problems="; ".join(metric.problems)
                )
            if (only := rule_only(snapshot, metric)) is not None:
                raise ResolveError(
                    only.code, metric=metric.label, column=only.column, value=only.value
                )
            return metric
    raise ResolveError("metric.unknown", metric=metric_id)


def _own_dates(table: TableKnowledge) -> list[str]:
    """A table's dates, its dated partition apart: those it holds, none a spec chooses among them
    (definition table date.chosen)."""
    return [
        c.name
        for c in table.columns
        if _is_time(c)
        and not isinstance(c, ChosenColumn)
        and not c.partition_key
        and c.name not in table.temporal_partition_keys
    ]


def _time_columns(table: TableKnowledge) -> set[str]:
    return {c.name for c in table.columns if _is_time(c)}


def _period_column(spec: QuerySpec) -> ColumnRef | None:
    return spec.period.column if spec.period is not None else None


def time_of(
    spec: QuerySpec, table: TableKnowledge, metric_time: str | None
) -> tuple[str | None, list[str]]:
    """The time dimension a figure of `table` is aggregated along, or (None, the
    candidates) when the knowledge leaves it open."""
    if metric_time and not record_keeping(table, metric_time):
        return metric_time, []
    named = _period_column(spec)
    if named is not None and named.table == table.id:
        return named.column, []
    grained = sorted(
        {
            d.column
            for d in spec.dimensions
            if d.time_grain and d.table == table.id and d.column and not d.via
        }
        & _time_columns(table)
    )
    if len(grained) == 1:
        return grained[0], []
    if grained:
        return None, grained
    partitions = [key for key in table.temporal_partition_keys if not record_keeping(table, key)]
    if table.role == "snapshot" and partitions:
        return partitions[0], []
    dates = [name for name in _own_dates(table) if not record_keeping(table, name)]
    if len(dates) == 1:
        return dates[0], []
    if not dates:
        return (partitions[0] if partitions else None), []
    return None, dates


def _key_target(table: TableKnowledge, column: str | None) -> bool:
    if column is None or not table.key_verified:
        return False
    return [c for c in table.key_columns if c not in table.temporal_partition_keys] == [column]


def additivity(table: TableKnowledge, agg: str, column: str | None, ratio: bool) -> Additivity:
    """§3, measured from the aggregation: sum and count add up; count_distinct only over
    a verified one-column key; ratios and the rest never. A snapshot's counts do not add
    up along its day."""
    # A snapshot's day is its dated partition; one of none has no day to count once (as
    # phase 1 reads it: single.OneTable).
    keys = table.temporal_partition_keys
    day = keys[0] if table.role == "snapshot" and keys else None
    if ratio:
        return Additivity("non_additive")
    if agg == "sum":
        return Additivity("additive")
    if agg == "count" or (agg == "count_distinct" and _key_target(table, column)):
        return Additivity("semi_additive", day) if day else Additivity("additive")
    return Additivity("non_additive")


def _measure(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    index: int,
    m: Measure,
    period: bool,
    *,
    metric: MetricKnowledge | None = None,
    source: SpecPath | None = None,
    name: str = "",
    divide: bool = True,
    reading: Reading | None = None,
    things: Things | None = None,
) -> BoundMeasure:
    """`name`: its output's, when not m{index}; `divide`: False, its metric's denominator
    is another part's (read apart and divided after they meet); `things`: what binds a condition
    of its own on the thing a row is of."""
    source = source or f"measures[{index}]"
    if m.repeats is not None and m.repeats.count == "once":
        # Two aggregations, of a question's own figures alone (plan/repeats.py).
        raise Unsupported("plan.unplanned", field=f"{source}.repeats")
    agg: Aggregation
    metric = metric or (_metric(snapshot, m.metric) if m.metric else None)
    if metric is not None:
        table = _table(snapshot, metric.table)
        agg, column, metric_time = metric.aggregation, metric.target_column, metric.time_column
        metric_conditions = [
            # Read by the measure's reading (query/sticky.py): its entries or its holders.
            Condition(
                table=table.id,
                column=f.column,
                op=f.op,
                value=f.value,
                reading=m.reading if sticky_values(snapshot, _bare(table.id, f)) else None,
            )
            for f in metric.filters
        ]
        conditions = list(m.filters)
        below = _denominator(snapshot, m, metric) if divide else None
        # Said in the reader's language (its forms), as the note they are shown by.
        caveats = tuple(unknown_words(metric, READER.get()))
    else:
        if not m.table or not m.aggregation:
            raise incomplete(snapshot, spec, m)
        table = _table(snapshot, m.table)
        aggregation = m.aggregation
        agg, column, metric_time = aggregation, m.column, None
        conditions, below, caveats = list(m.filters), m.divide_by if divide else None, ()
        metric_conditions = []
        if (
            column is None
            and agg != "count"
            and m.gap is None
            and m.between is None
            and m.expression is None
        ):
            raise ResolveError("measure.needs_column", measure=m.label, aggregation=agg)
    expression = _expression(snapshot, table.id, m, source, metric is not None, column, agg)
    # The different values of one column (definition table expression.distinct): the column's.
    held = expression if agg == "count_distinct" and isinstance(expression, BoundColumn) else None
    if held is not None:
        expression, column = None, None if held.via else held.name
    gap = None
    if m.gap is not None:
        if metric is not None:
            raise ResolveError("gap.metric", measure=m.label)
        if m.between is not None:
            raise ResolveError("gap.between", measure=m.label)
        if column is not None:
            raise ResolveError("gap.column", measure=m.label)
        gap = BoundGap(bound_column(table, m.gap.by), bound_column(table, m.gap.per), m.gap.unit)
    between = None
    if m.between is not None:
        if metric is not None:
            raise ResolveError("between.metric", measure=m.label)
        if column is not None:
            raise ResolveError("between.column", measure=m.label)
        between = _between(
            snapshot, table.id, m.between, frozenset(counted_columns(snapshot, spec, table.id))
        )
    window = (
        _window(
            snapshot,
            table.id,
            m.window,
            f"{source}.window",
            frozenset(counted_columns(snapshot, spec, table.id)),
        )
        if m.window is not None
        else None
    )
    target = held or (bound_column(table, column) if column else None)
    of_numbers = agg in NUMBER_AGGREGATIONS or agg in SPREADS
    if of_numbers and target is not None and not is_number(target.type):
        raise ResolveError(
            "measure.not_number",
            measure=m.label,
            aggregation=agg,
            column=target.name,
            column_label=target.label,
        )
    if agg == "median" and target is not None and median_type(target.type) is None:
        # Definition table agg.median: the mean of two middle values has one decimal place more
        # than they hold, which no DECIMAL of 38 places has: never rounded to fit.
        raise ResolveError(
            "median.scale", measure=m.label, column=target.name, column_label=target.label
        )
    given = _given(m, source, expression if expression is not None else target, agg)
    by = None
    if agg in ("first", "last"):
        # The value on the row of the smallest (largest) `by` (definition table agg.first_last).
        if not m.by or target is None:
            raise ResolveError("measure.by", measure=m.label, aggregation=agg)
        by = bound_column(table, m.by)
    if agg == "list":
        # Each row's value joined in one text (definition table agg.list): a column's value,
        # in the order said, else its own.
        if target is None:
            raise ResolveError("measure.needs_column", measure=m.label, aggregation=agg)
        if not listed(target.type):
            raise Unsupported("plan.unplanned", field=f"{source}.column")
        by = bound_column(table, m.by) if m.by else None
    elif m.descending or m.separator != ", ":
        # A list's own fields on another figure: nothing reads them (I1).
        field = "descending" if m.descending else "separator"
        raise Unsupported("plan.unplanned", field=f"{source}.{field}")
    written = [
        (j, c, bound)
        for j, w in enumerate(conditions)
        for c, bound, _ in row_conditions(
            snapshot,
            table.id,
            w,
            m.label,
            f"{source}.filters.{j}",
            f"{source}.filters[{j}]",
            things,
        )
    ]
    filters = tuple(bound for _, _, bound in written)
    presences = (
        tuple(
            rows_in(snapshot, spec, table.id, r, f"{source}.rows_in[{j}]", reading)
            for j, r in enumerate(m.rows_in)
        )
        + tuple(
            _entered(snapshot, table.id, c, f"{source}.filters[{j}]")
            for j, c, _ in written
            if isinstance(c, Condition) and c.reading == "entries"
        )
        + tuple(
            _entered(snapshot, table.id, c, f"{source}.metric")
            for c in metric_conditions
            if c.reading == "entries"
        )
    )
    metric_filters = tuple(_condition(snapshot, table.id, c) for c in metric_conditions)
    divided = None
    if below:
        other = _metric(snapshot, below)
        if other.table != table.id:
            raise Unsupported("plan.unplanned", field=f"{source}.divide_by")
        defined = _defined_rows(
            table,
            [*required(conditions), *metric_conditions],
            other,
            m.denominator_scope,
            # A sum over the rows the count counts (one time column): their average.
            column if agg == "sum" and metric_time == other.time_column else None,
        )
        divided = _measure(
            snapshot,
            spec,
            index,
            Measure(label=f"{m.label}/", filters=list[Condition | ConditionTree](defined)),
            period,
            metric=other,
            source=source,
        )
        if defined:
            divided = replace(
                divided, defined_on=tuple(bound_column(table, c.column) for c in defined)
            )
    whole = _whole(m, source, agg, target is not None or expression is not None, divided)
    dated, candidates = time_of(spec, table, metric_time)
    time = bound_column(table, dated) if dated is not None else None
    own_date = time if metric_time and dated == metric_time else None
    named = _period_column(spec)
    if named is not None and (not metric_time or record_keeping(table, metric_time)):
        # Of no date of its own: counted by the one the period is named on, its own rows'
        # or that of the row each belongs to (definition table period.parent).
        time, own_date = _named_column(snapshot, spec, [table.id]), None
    common: dict[str, Any] = dict(
        index=index,
        name=name,
        rows_in=presences,
        label=m.label,
        agg=agg,
        target=target,
        filters=filters,
        table=bound_table(table),
        additivity=Additivity("non_additive")
        if gap or between
        else additivity(table, agg, column, divided is not None),
        gap=gap,
        by=by,
        descending=agg == "list" and m.descending,
        separator=m.separator,
        between=between,
        window=window,
        expression=expression,
        count_all_inputs=agg == "avg"
        and expression is not None
        and m.denominator_scope == "all_rows",
        source=source,
        metric=metric.id if metric else None,
        metric_filters=metric_filters,
        own_date=own_date,
        caveats=caveats,
        divided_by=divided,
        whole=whole,
        read_with=tuple(
            f"{source}.{name}"
            for name in ("denominator_scope", "when_missing")
            if getattr(m, name) is not None
        ),
        overall=BoundOverall(tuple(m.overall.within), f"{source}.overall")
        if m.overall is not None
        else None,
        weighed=m.repeats is not None,
        given=given,
    )
    if time is not None:
        return TimedMeasure(time=time, **common)
    if period:
        if candidates:
            raise ResolveError(
                "time.ambiguous",
                table=table.id,
                table_label=table.label or table.id,
                candidates=", ".join(candidates),
            )
        raise ResolveError("period.no_time", measure=m.label, table=table.label or table.id)
    return TimelessMeasure(**common)


# The figures a row of no value can leave unknown (definition table measure.when_missing):
# those that read a value of every row they count.
_READS_EVERY_VALUE = (
    frozenset({"sum", "avg", "min", "max", "median", "p90", "p95", "p99"}) | SPREADS
)


def _whole(
    m: Measure, source: SpecPath, agg: str, valued: bool, divided: BoundMeasure | None
) -> bool:
    """Whether the measure has no value where a row it counts has none (definition table
    measure.when_missing): of one column or one number of each row. A count of rows reads no
    value of them, so none is missing: it is the count it is. One of a column's values, or of
    the different ones, may be, and which rows it is asked of is not said; a ratio's two
    sides, an average over every row and a weight given to repeated rows say what a row of no
    value is in another way: not planned with it."""
    if m.when_missing is None:
        return False
    another = divided is not None or m.denominator_scope is not None or m.repeats is not None
    if agg == "count" and not valued and not another:
        return False
    if agg not in _READS_EVERY_VALUE or not valued or another:
        raise Unsupported("plan.unplanned", field=f"{source}.when_missing")
    return True


def _given(
    m: Measure, source: SpecPath, value: BoundExpression | None, agg: str
) -> tuple[BoundGiven, ...]:
    """Definition table measure.given_in: the columns whose values the figure reads each in the
    unit they are given in. Every one is a column of numbers its number of each row is made of,
    said once: a count reads none of them, and a list is their text."""
    given = tuple(BoundGiven(c.table, c.column, g.op, g.by) for g in m.given_in for c in g.columns)
    if not given:
        return ()
    named = [(g.table, g.column) for g in given]
    read = {(c.table.id, c.name) for c in numbers_read(value) if is_number(c.type)} if value else ()
    none = agg in ("count", "count_distinct", "list")
    if value is None or none or len({*named}) < len(named) or not {*named} <= {*read}:
        raise Unsupported("plan.unplanned", field=f"{source}.given_in")
    kind, scale = kind_of(as_given(value, given), m.label)  # refused past what a decimal holds
    if agg == "median" and kind == "decimal" and scale == MOST_SCALE:
        raise ResolveError("expression.too_precise", measure=m.label, scale=str(scale + 1))
    return given


def _expression(
    snapshot: KnowledgeSnapshot,
    counted: str,
    m: Measure,
    source: SpecPath,
    of_metric: bool,
    column: str | None,
    agg: str,
) -> BoundExpression | None:
    """Definition table measure.expression: a number computed on each row, the measure's own
    (no metric's), aggregated as numbers are, in place of a column and of any other value
    of each row (a gap, a between) or a denominator. Of the different values there are of one
    column alone, that column, of whatever type it is (expression.distinct)."""
    if m.expression is None:
        return None
    if of_metric:
        raise ResolveError("expression.metric", measure=m.label)
    beside = {
        "column": column,
        "by": m.by,
        "gap": m.gap,
        "between": m.between,
        "divide_by": m.divide_by,
    }
    taken = [name for name, value in beside.items() if value]
    if taken:
        raise ResolveError("expression.fields", measure=m.label, fields=", ".join(taken))
    if agg == "count_distinct" and (of := m.expression.column) is not None:
        field = f"{source}.expression"
        return _reached(snapshot, counted, of.table, of.column, via=of.via, field=field)
    if agg not in EXPRESSION_AGGREGATIONS:
        raise ResolveError("expression.aggregation", measure=m.label, aggregation=agg)
    bound = bound_expression(snapshot, counted, m.expression, m.label, f"{source}.expression")
    _, scale = kind_of(bound, m.label)  # refused here when past what a decimal holds
    if agg == "median" and median_type(sql_type_of(bound, m.label)) is None:
        # Definition table agg.median: of one decimal place more than the number has.
        raise ResolveError("expression.too_precise", measure=m.label, scale=str(scale + 1))
    return bound


def _requested_parent_name(
    snapshot: KnowledgeSnapshot, dimension: Dimension, column: BoundColumn, question: str | None
) -> BoundColumn | None:
    """One requested associated entity, bound to a measured unique parent and name."""
    from core.query.requested_entity import current_display_words

    if not question or snapshot._hidden or snapshot._scoped:
        return None
    words = current_display_words(question)
    if not words:
        return None
    from core.query.previous_answer import previous_answer
    from core.query.shown_values import label_name

    previous = previous_answer()
    carried = bool(
        previous
        and previous.spec
        and len(words) == 1
        and re.fullmatch(
            r"(?:also show|also include|additionally,? (?:show|include)|add) [^.!?]+[.!]?",
            words[0].strip(),
            re.I,
        )
        and not re.search(r"\b(?:only|instead|except|omit|exclude|without)\b", words[0], re.I)
        and label_name(dimension.label) in previous.columns
        and any(
            d.table == dimension.table
            and d.column == dimension.column
            and d.label == dimension.label
            and d.via == dimension.via
            for d in previous.spec.dimensions
        )
    )
    if not carried and not any(re.search(r"\bassociated\b", w, re.I) for w in words):
        return None
    found = []
    for join in snapshot.joins:
        if (
            join.child_table != dimension.table
            or len(join.pairs) != 1
            or join.pairs[0][0] != dimension.column
            or join.parent_conditions
            or not join.parent_unique
            or join.coverage != 1.0
            or not join.verification
            or join.verification.child_sampled
            or not join.verification.parent_complete
        ):
            continue
        parent = _table(snapshot, join.parent_table)
        if parent.key_columns != [join.pairs[0][1]] or not parent.key_verified:
            continue
        labels = {n.casefold() for n in (parent.name, parent.label) if n}
        forms = labels | {n[:-1] for n in labels if n.endswith("s") and not n.endswith("ss")}
        target = "(?:" + "|".join(re.escape(n) for n in forms) + ")"
        said = re.compile(
            rf"\bassociated {target}\b(?![- ]?(?:id|ids|code|key|identifier|registry)\b)", re.I
        )
        latest = next((w for w in reversed(words) if re.search(rf"\b{target}\b", w, re.I)), "")
        if re.search(
            r"\b(?:instead|rather than|ignore|disregard|scratch that|never mind|without a name)\b",
            words[-1],
            re.I,
        ):
            continue
        if (not said.search(latest) and not (carried and not latest)) or re.search(
            rf"\b(?:not|without|except|omit|exclude) (?:the )?associated {target}\b|"
            rf"\b{target} (?:id|code|key|identifier) only\b",
            latest,
            re.I,
        ):
            continue
        name = parent.names.get(join.pairs[0][1])
        if not name:
            matches = [
                c.name
                for c in parent.columns
                if c.type.lower().startswith(("char", "varchar", "string"))
                and re.match(
                    r"^(?:a |the )?descriptive name or label for\b", c.description or "", re.I
                )
            ]
            if len(matches) != 1:
                continue
            name = matches[0]
        found.append((parent, name, join))
    if len(found) != 1:
        return None
    parent, name, join = found[0]
    try:
        proven = _bound_join(snapshot, join)
    except PlanRefusal:
        # A presentation-only companion cannot expand an unverified join.
        return None
    return bound_column(parent, name, (*column.via, proven), via_selected=True)


def _name_beside(
    snapshot: KnowledgeSnapshot, d: Dimension, column: BoundColumn, grouped: set[str]
) -> BoundColumn | None:
    """The name shown beside a code: that of a table of names its column joins (through
    a composite key only when the rows are grouped by every part of it: `grouped`, the
    table's columns the rows are grouped by), else the row's own name of its key."""
    table = _table(snapshot, d.table)
    for join in snapshot.joins:
        if join.child_table != d.table or join.parent_conditions or not _followed(join):
            continue
        keys = dict(join.pairs)
        if d.column not in keys or not set(keys) - {d.column} <= grouped:
            continue
        parent = _table(snapshot, join.parent_table)
        if parent.role not in ("dictionary", "dimension") or join.parent_unique is False:
            continue
        name = parent.names.get(keys[d.column])
        if name:
            # Of the relationship the code's own column is, whichever another reference of the
            # table is read by (check.check_i6): the payer's name beside the payer.
            path = (*column.via, _bound_join(snapshot, join))
            return bound_column(parent, name, path, via_selected=True)
    # A key of the table's rows: its own, or one another table joins to plainly (a join
    # within a group of the table keys a group's rows, not the column alone: no row's
    # name is its group's).
    keyed = d.column in table.key_columns or any(
        j.parent_table == d.table
        and not j.parent_conditions
        and j.parent_unique is not False
        and d.column in dict(j.pairs).values()
        for j in snapshot.joins
    )
    own = table.names.get(d.column) if keyed else None
    return bound_column(table, own, column.via, via_selected=column.via_selected) if own else None


def _dimension(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    counted: str,
    i: int,
    d: Dimension,
    reading: Reading | None = None,
    question: str | None = None,
    things: Things | None = None,
) -> BoundDimension:
    if d.given_in is not None:
        return _dimension_given(snapshot, counted, i, d, d.given_in)
    if d.rows_in is not None:
        if d.via:
            raise Unsupported("plan.unplanned", field=f"dimensions[{i}].via")
        if d.time_grain or d.fill or d.bins:
            # (A column written beside it is the subject's, read by the rows_in's tie.)
            raise ResolveError("rows_in.dimension_fields", dimension=d.label)
        found = rows_in(
            snapshot,
            spec,
            counted,
            d.rows_in.model_copy(update={"present": True}),
            f"dimensions[{i}].rows_in",
            reading,
        )
        return BoundDimension(
            i, d.label, found.mine[0], None, False, f"dimensions[{i}]", rows_in=found
        )
    if d.labels is not None:
        # A label of each row its conditions choose (definition table dim.labels).
        labels = row_labels(snapshot, counted, i, d, things)
        read = [x for c, _ in labels.branches for x in condition_columns(c)]
        if not read:
            raise Unsupported("plan.unplanned", field=f"dimensions[{i}].labels")
        return BoundDimension(i, d.label, read[0], None, False, f"dimensions[{i}]", labels=labels)
    if not d.column:
        raise ResolveError("column.unknown", table=d.table, column="")
    column = _reached(snapshot, counted, d.table, d.column, via=d.via, field=f"dimensions.{i}")
    table = _table(snapshot, d.table)
    known = next(c for c in table.columns if c.name == d.column)
    source = f"dimensions[{i}]"
    if d.time_grain:
        if d.bins is not None:
            raise ResolveError("dimension.bins", dimension=d.label)
        if not _is_time(known):
            raise ResolveError("time.not_time", column=column.name, column_label=column.label)
        return BoundDimension(
            i,
            d.label,
            column,
            d.time_grain,
            d.table == counted,
            source,
            fill=d.fill,
            # The buckets of rows alone, as GROUP BY keeps them, unless the question asks
            # for every one (fill): 2026-12-08 user ruling, news_7.
            observed=not d.fill,
        )
    if d.fill and (d.bins is not None or _is_time(known)):
        # The days there are: the calendar's, of a time unit; the rows' own days hold no
        # empty one, and those of no period asked.
        raise ResolveError("fill.no_time", dimension=d.label)
    if d.bins is not None:
        # A number's range among the edges (definition table dim.bins).
        if not d.bins or not _NUMERIC.match(known.type.lower()):
            raise ResolveError("dimension.bins", dimension=d.label)
        edges = tuple(sorted(set(d.bins)))
        return BoundDimension(i, d.label, column, None, False, source, bins=edges)
    name = None
    # A code list names its codes only where its code column is a key of its table
    # (naming_domain): a row's own name is never a group's label.
    domain = known.code_domain if naming_domain(snapshot, known.code_domain) else None
    if domain is None:
        grouped = {
            x.column for x in spec.dimensions if x.table == d.table and x.column and x.via == d.via
        }
        name = _name_beside(snapshot, d, column, grouped)
        if name is None:
            name = _requested_parent_name(snapshot, d, column, question)
        if name is not None and name.name in name.table.knowledge._name_declarations:
            output_labels = [d.label for d in spec.dimensions] + [m.label for m in spec.measures]
            if not document_name_permitted(
                name.table.knowledge, name.name, question, output_labels
            ):
                name = None
            elif not requests_entity(spec.outputs, output_labels, i):
                # The source evidence grants the row's name; a duplicated child role
                # still cannot identify which row the user's output words referred to.
                competing = any(
                    other.table == d.table and other.column == d.column and n != i
                    for n, other in enumerate(spec.dimensions)
                )
                if competing or not requested_in_words(
                    spec.outputs, output_labels, i, name.table.knowledge, name.name, question, d
                ):
                    name = None
    return BoundDimension(i, d.label, column, None, False, source, name=name, code_domain=domain)


def _dimension_given(
    snapshot: KnowledgeSnapshot, counted: str, i: int, d: Dimension, said: GivenIn
) -> BoundDimension:
    """Definition table measure.given_in, of a breakdown: by a column of numbers as they are given
    or by ranges of them, whose edges are given so too. Of nothing else is a unit said."""
    made = d.rows_in or d.labels or d.time_grain or d.fill or d.membership
    named = [(c.table, c.column) for c in said.columns]
    if made or named != [(d.table, d.column)]:
        raise Unsupported("plan.unplanned", field=f"dimensions[{i}].given_in")
    column = _reached(snapshot, counted, d.table, d.column, via=d.via, field=f"dimensions.{i}")
    if not is_number(column.type) or d.bins == []:
        raise ResolveError("dimension.bins", dimension=d.label)
    given = BoundGiven(d.table, d.column, said.op, said.by)
    edges = tuple(sorted(set(d.bins or ())))
    return BoundDimension(
        i, d.label, column, None, False, f"dimensions[{i}]", bins=edges, given=given
    )


def naming_domain(snapshot: KnowledgeSnapshot, domain_id: str | None) -> bool:
    """Whether a code list names its codes: its code column, within its conditions, keys
    its table. Not when the table is one of rows of their own (a verified key the code
    column is not in) whose label is a row's own name (the table's name of its key), nor
    when a condition is on a measure: the label is then one row's, not the code's
    (providers' gender within 125 encounters named 'F' by a provider)."""
    if domain_id is None:
        return False
    domain = next((x for x in snapshot.code_domains if x.id == domain_id), None)
    if domain is None:
        return False
    table = next((t for t in snapshot.tables if t.id == domain.table), None)
    if table is None:
        return True
    roles = {c.name: c.role for c in table.columns}
    if any(roles.get(c) == "measure" for c, _ in domain.conditions):
        return False
    keyed = set(table.key_columns) <= {domain.code_column, *(c for c, _ in domain.conditions)}
    row_name = domain.label_column is not None and any(
        k in table.key_columns and n == domain.label_column for k, n in table.names.items()
    )
    return not (table.key_verified and table.key_columns and not keyed and row_name)


def _covered(tables: list[TableKnowledge], today: date) -> tuple[date | None, date | None]:
    """The newest day the tables all hold and the first one (None: not known). A partition
    past today (9999-12-31, a common sentinel) holds no data through that day: coverage is
    said up to today at most."""
    newest = [d for d in (newest_day(t) for t in tables) if d is not None]
    firsts = [d for d in (earliest_day(t) for t in tables) if d is not None]
    return (
        min(*newest, today) if newest else None,
        max(firsts) if firsts and len(firsts) == len(tables) else None,
    )


def _period(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    counted: list[TableKnowledge],
    today: date,
    question: str | None,
) -> BoundPeriod | None:
    asked = spec.period
    if asked is None:
        return None
    clock = today
    if isinstance(asked, RelativePeriod):
        clock = clock_from(asked, today, question)
        start, end = relative_days(asked, clock)
        kind, relative = asked.relative, asked
    else:
        assert isinstance(asked, Period)
        check_quote(asked, question)
        start, end, kind, relative = asked.start, asked.end, None, None
        if start > end:
            raise ResolveError("period.order", start=str(start), end=str(end))
    named = _named_column(snapshot, spec, [t.id for t in counted])
    until, since = _covered(counted, today)
    period = BoundPeriod(
        start=start,
        end=end,
        asked=kind,
        clock=clock,
        relative=relative,
        covered_until=until,
        column=named,
        covered_from=since,
    )
    if named is None or not named.via:
        return period
    theirs = _covered([named.table.knowledge], today)
    return replace(
        period, covered_until=theirs[0], covered_from=theirs[1], rows_until=until, rows_from=since
    )


def _named_column(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, counted: list[str]
) -> BoundColumn | None:
    """The date a period is named on: a date of the counted rows, or of the row each of
    them belongs to (way_to_date)."""
    ref = _period_column(spec)
    if ref is None:
        return None
    # A table the knowledge does not hold is refused by its name (table.unknown) before
    # it is told to be another table's date.
    table = _table(snapshot, ref.table)
    path: tuple[BoundJoin, ...] = ()
    if ref.table not in counted:
        path = way_to_date(snapshot, spec, ref, counted)
    elif ref.via:
        # Said of the rows another table counts beside its own, which are dated so (dated_by).
        rows = dated_by(snapshot, ref)
        if rows not in counted or rows == ref.table:
            raise Unsupported("plan.unplanned", field="period.column.via")
        way_to_date(snapshot, spec, ref, [rows])
    return bound_column(
        table, _a_date(table, ref.column), path, via_selected=bool(path and ref.via)
    )


def dated_by(snapshot: KnowledgeSnapshot, on: ColumnRef) -> str | None:
    """The table whose rows the way named to the date of a period is said of: the one it starts
    from (definition table period.parent). None where none is named."""
    first = next((j for j in snapshot.joins if on.via and j.id == on.via[0]), None)
    return first.child_table if first is not None else None


def _a_date(table: TableKnowledge, name: str) -> str:
    """The column of `table` a period is named on: refused where it is none, or no date."""
    known = next((c for c in table.columns if c.name == name), None)
    if known is None:
        raise ResolveError("column.unknown", table=table.id, column=name)
    if not (_is_time(known) or known.name in table.temporal_partition_keys):
        raise ResolveError(
            "period.column_not_time",
            column=known.name,
            column_label=known.label or known.name,
            dates=", ".join(sorted(_time_columns(table))),
        )
    return known.name


def way_to_date(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, ref: ColumnRef, counted: list[str]
) -> tuple[BoundJoin, ...]:
    """Definition table period.parent: the joins from the counted rows to the one row each
    belongs to, whose date `ref` is their time. The rows of every counted table reach it
    (each part is bound on its own way there, the first's returned). Refused where they do
    not (their rows elsewhere are many: rows_in), of a funnel's steps, each timed by a date
    of its own, of a daily snapshot, whose rows are a day's state and no events of the
    period, and by its own code where a day's rows alone would be met there (_of_one_day)."""
    elsewhere = ResolveError(
        "period.column_elsewhere",
        column=f"{ref.table}.{ref.column}",
        column_label=labelled(snapshot, ref.table, ref.column),
    )
    tables = [bound_table(_table(snapshot, t)) for t in counted]
    if spec.funnel is not None or any(t.day_key is not None for t in tables):
        raise elsewhere
    found: list[tuple[BoundJoin, ...]] = []
    unmet = None
    for table in tables:
        try:
            found.append(join_path(snapshot, table.id, ref.table, via=ref.via))
        except ResolveError as error:
            if error.code == "path.none":
                raise elsewhere from error
            if error.code in {"path.ambiguous", "path.invalid"}:
                raise ResolveError(error.code, **error.params, field="period.column") from error
            unmet = error  # measured of these rows alone: their part's to say (part_unmet)
    if unmet is not None and not found:
        raise unmet
    for join in (j for path in found for j in path):
        if _of_one_day(join, ref):
            raise Unsupported(
                "period.column_one_day",
                column=f"{ref.table}.{ref.column}",
                column_label=labelled(snapshot, ref.table, ref.column),
                table_label=join.parent.label or join.parent.name,
                newest=str(join.parent.newest),
            )
    return found[0]


def _of_one_day(join: BoundJoin, ref: ColumnRef) -> bool:
    """Whether the rows a join meets are one day's of all there are: a table cut by day and not
    joined by it is read on its newest partition where that is known (lower_rows._join_on),
    which holds a registry whole, but only the last day's of what happened, and one value of
    the partition's own date. (A daily snapshot is refused by its name: join.day_unmatched.)"""
    parent = join.parent
    if join.aligned_on is not None or parent.day_key is not None:
        return False
    if not parent.partition_keys or not parent.latest:
        return False
    itself = ref.table == parent.id and ref.column in parent.partition_keys
    return itself or parent.role not in {"dimension", "dictionary"}


def _counted(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[str]:
    """The tables the measures count rows of, in order (a spec of no measures: the
    explicitly declared record source, or its legacy first breakdown)."""
    if spec.records_from is not None and not spec.measures:
        return [spec.records_from.table]
    tables = [
        (_metric(snapshot, m.metric).table if m.metric else m.table) or "" for m in spec.measures
    ]
    found = list(dict.fromkeys(t for t in tables if t))
    if not found and not spec.measures and spec.dimensions:
        return [spec.dimensions[0].table]
    return found


def _period_column_used(period: BoundPeriod, measures: Sequence[BoundMeasure]) -> None:
    """P1 (§2.3): a period named on a date is the time of every figure; a metric counted by
    a date of its own would leave it unused, and is refused, naming that date, rather than
    counted by one and said to be by the other."""
    named = period.column
    if named is None:
        return
    for m in [*measures, *(m.divided_by for m in measures if m.divided_by)]:
        its = m.time if isinstance(m, TimedMeasure) else None
        if its != named:
            raise ResolveError(
                "period.column_unused",
                column=named.name,
                column_label=named.label,
                measure=m.label,
                own=its.label if its is not None else "-",
            )


def _moved(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    tables: list[TableKnowledge],
    today: date,
    shift: Shift,
) -> Period:
    """The question's period moved (definition table shift.period), as the days it is."""
    asked = _period(snapshot, spec, tables, today, None)
    assert asked is not None and spec.period is not None
    start, end = shifted_period(asked.start, asked.end, shift)
    return Period(start=start, end=end, column=spec.period.column)


def _followed_for(column: BoundColumn, one_of: OneOf) -> BoundColumn:
    return replace(column, via=followed_for(column.via, one_of))


def _reads_of(column: BoundColumn) -> set[tuple[str, str, tuple[BoundJoin, ...]]]:
    """The column by each relationship it may be read by (bound.ways)."""
    return {(column.table.id, column.name, way) for way in ways(column.via)}


def _one(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    counted_ids: list[str],
    today: date,
    question: str | None,
    figures: Sequence[Placed] | None = None,
    filter_paths: Sequence[SpecPath] | None = None,
    reading: Reading | None = None,
    followed: Mapping[SpecPath, OneOf] | None = None,
) -> BoundSpec:
    """A spec of one table (and one date its figures are bucketed by). `figures`: the
    part's measures with their places in the whole spec (a part of a drill-across);
    `filter_paths`: each condition's place in it; `followed`: by their places, the
    breakdowns and conditions whose path the part names and the question did not."""
    followed = followed or {}
    period_asked = spec.period is not None
    if figures is None:
        figures = [
            Placed(i, m)
            for i, m in enumerate(spec.measures)
            if m.derive is None and m.labels is None
        ]
    # Figures made of one another alone count no table: refused where those are read (derive.cycle).
    things = (
        _things_of(snapshot, spec, counted_ids[0], reading, [f.measure for f in figures])
        if counted_ids
        else None
    )
    measures = tuple(
        _measure(
            snapshot,
            spec,
            f.index,
            f.measure,
            period_asked,
            name=f.name,
            divide=f.divide,
            reading=reading,
            things=things,
        )
        for f in figures
    )
    kinds = {m.index: figure_kind(m) for m in measures}
    derived = _derived(spec, kinds)
    _decimals_of_numbers(spec, {f.index: f.measure for f in figures}, kinds)
    counted = [_table(snapshot, t) for t in counted_ids]
    base = counted_ids[0]
    paths = filter_paths
    if paths is None:
        paths = [f"filters[{i}]" for i in range(len(spec.filters))]
    during = _during(snapshot, spec, base, paths, reading)
    dimensions = tuple(
        _period_dimension(snapshot, during, i, d)
        if during is not None and d.table == during.rows.other.id
        else _dimension(snapshot, spec, base, i, d, reading, question, things)
        for i, d in enumerate(spec.dimensions)
    )
    dimensions = tuple(
        replace(d, column=_followed_for(d.column, of), name=d.name and _followed_for(d.name, of))
        if (of := followed.get(d.source)) is not None
        else d
        for d in dimensions
    )
    # A name the answer shows as a breakdown of its own (an artifact's name asked beside
    # its id) is shown once, as asked: not again as the key's name.
    broken_down = {
        read
        for d in dimensions
        if d.grain is None and not d.bins and d.labels is None
        for read in _reads_of(d.column)
    }
    dimensions = tuple(
        replace(d, name=None)
        if d.name is not None and not broken_down.isdisjoint(_reads_of(d.name))
        else d
        for d in dimensions
    )
    # A condition on the periods' table chooses the periods (definition table during), not the rows.
    kept = [
        (at, w)
        for at, w in zip(paths, spec.filters, strict=True)
        if during is None or not isinstance(w, Condition) or w.table != during.rows.other.id
    ]
    written = [
        (path, c, bound)
        for at, w in kept
        for c, bound, path in row_conditions(
            snapshot, base, w, "-", at.replace("[", ".").replace("]", ""), at, things
        )
    ]
    filters = tuple(
        (path, replace(bound, column=_followed_for(bound.column, of)))
        if (of := followed.get(path)) is not None and isinstance(bound, BoundPredicate)
        else (path, bound)
        for path, _, bound in written
    )
    filters += one_row_of_each(dimensions, measures)
    period = _period(snapshot, spec, counted, today, question)
    presences = tuple(
        rows_in(snapshot, spec, base, r, f"rows_in[{i}]", reading)
        for i, r in enumerate(spec.rows_in)
    ) + tuple(
        _entered(snapshot, base, c, path)
        for path, c, _ in written
        if isinstance(c, Condition) and c.reading == "entries"
    )
    named = frozenset(counted_columns(snapshot, spec, base))
    windows = tuple(
        _window(snapshot, base, w, f"windows[{i}]", named) for i, w in enumerate(spec.windows)
    )
    near = tuple(bound_near(snapshot, base, n, f"near[{i}]") for i, n in enumerate(spec.near))
    of_things = asked_of_things([bound for _, bound in filters], dimensions, measures)
    elsewhere = [*presences, *(x.rows for x in of_things)]
    rules = dict(_rules_read(snapshot, counted, elsewhere, measures, dimensions, windows))
    for n in near:
        rules.setdefault(n.other.id, n.rules)
    asked = [
        (
            p.other.id,
            p.subject.id,
            p.filters,
            _kept_as(p),
            p.later,
            p.span,
            p.period,
            p.having,
            p.present,
        )
        for p in presences
    ]
    if any((*a[:-1], not a[-1]) in asked for a in asked):
        raise ResolveError("rows_in.opposite")
    for p in [*elsewhere, *(r for m in measures for r in m.rows_in)]:
        _next_period_held(p, period)
    if period is not None:
        _period_column_used(period, measures)
        on = () if period.column is None else (period.column,)
        _states_of_the_rows_days(on, measures, dimensions, filters)
        if not measures and period.column is None:
            time, candidates = time_of(spec, counted[0], None)
            if time is None:
                if candidates:
                    raise ResolveError(
                        "time.ambiguous",
                        table=counted[0].id,
                        table_label=counted[0].label or counted[0].id,
                        candidates=", ".join(candidates),
                    )
                raise ResolveError("period.no_time", measure="-", table=counted[0].id)
            period = replace(period, column=bound_column(counted[0], time))
    _apart_from_order(measures, dimensions, [bound for _, bound in filters], period, windows)
    ranked, shown_in = ranking(spec)
    dimensions, picked = picked_rows(spec, counted[0], dimensions, measures)
    one_row_each(measures, dimensions, [bound for _, bound in filters])
    # Of a question over an inner query, read through it (resolve._over).
    roster = None
    if of_things and any(d.fill and not d.time_grain for d in spec.dimensions):
        raise Unsupported("plan.unplanned", field="fill")  # what is asked of a thing of no row
    if counted_ids != ["over"]:
        roster = bound_roster(snapshot, spec, dimensions, filters, presences)
    if roster is not None:
        if picked is not None:
            raise Unsupported("plan.unplanned", field="top")  # the first rows, of every thing?
        rules.setdefault(roster.table.id, roster.rules)
    bound = BoundSpec(
        tables=tuple(bound_table(t) for t in counted),
        measures=measures,
        dimensions=dimensions,
        filters=filters,
        period=period,
        rules=tuple(rules.items()),
        top=spec.top.n if spec.top else None,
        lowest=bool(spec.top and spec.top.lowest),
        offset=spec.offset,
        set_fields=set_fields(spec),
        ranked=ranked,
        sort=shown_in,
        derived=derived,
        top_per_group=_top_per_group(spec),
        compare=_compare(spec, measures),
        labels=group_labels(spec, {m.index: figure_kind(m) for m in measures}),
        rows_in=presences,
        windows=windows,
        during=during,
        near=near,
        rows=picked,
        roster=roster,
    )
    return things_counted(bound)


def _apart_from_order(
    measures: Sequence[BoundMeasure],
    dimensions: Sequence[BoundDimension],
    filters: Sequence[BoundCondition],
    period: BoundPeriod | None,
    windows: Sequence[BoundWindow],
) -> None:
    """Definition table cond.one_row: no figure of rows kept one of each thing is read in time (its
    period, a time bucket, a window) along what they are put in order by, each figure by its own
    conditions and dates (expression.apart_from_time)."""
    of_the_rows = [x for c in filters for x in one_rows_in(c)]
    for d in dimensions:
        if d.labels is not None:
            of_the_rows += [x for c, _ in d.labels.branches for x in one_rows_in(c)]
    buckets = [d for d in dimensions if d.grain is not None]
    if not measures:
        dates = [d.column for d in buckets] + [w.column for w in windows]
        if period is not None and period.column is not None:
            dates.append(period.column)
        apart_from_time(of_the_rows, dates)
    for m in [x for each in measures for x in (each, each.divided_by) if x is not None]:
        own = [x for c in (*m.metric_filters, *m.filters) for x in one_rows_in(c)]
        if m.expression is not None:
            own += expression_one_rows(m.expression)
        dates = [m.own_date if d.axis and m.own_date is not None else d.column for d in buckets]
        dates += [w.column for w in (*windows, m.window) if w is not None]
        if period is not None and isinstance(m, TimedMeasure):
            dates.append(m.time)
        apart_from_time([*of_the_rows, *own], dates)


def _kept_as(p: BoundRowsIn) -> tuple[BoundCondition, ...]:
    """The conditions the code placed on the other rows, wherever they are written."""
    return tuple(c if isinstance(c, BoundPredicate) else replace(c, source="") for _, c in p.kept)


def _states_of_the_rows_days(
    on: Iterable[BoundColumn],
    measures: Iterable[BoundMeasure],
    dimensions: Iterable[BoundDimension],
    filters: Iterable[tuple[SpecPath, BoundCondition]],
) -> None:
    """Definition table join.snapshot_day: a condition, a breakdown, a figure or the date the
    period is `on` read from a daily snapshot the counted rows reach is its state on each row's
    own day, met by a join aligned by day. Over a period, or on the days conditions say
    (days.said), the rows have days of their own: through a join not aligned it would be read on
    the snapshot's newest day instead (another day's state), refused."""
    columns = [*on]
    columns += [x for _, p in filters for x in condition_columns(p)]
    columns += [d.column for d in dimensions if d.labels is None]
    for d in dimensions:
        if d.labels is not None:
            columns += [x for c, _ in d.labels.branches for x in condition_columns(c)]
    _of_the_rows_days([*columns, *_figure_columns(measures)])


def _figure_columns(measures: Iterable[BoundMeasure]) -> Iterator[BoundColumn]:
    for m in measures:
        yield from (x for p in (*m.metric_filters, *m.filters) for x in condition_columns(p))
        if m.target is not None:
            yield m.target
        if m.expression is not None:
            yield from columns_of(m.expression)


def _of_the_rows_days(columns: Iterable[BoundColumn]) -> None:
    for column in columns:
        for j in column.via:
            if j.on_newest:
                raise Unsupported(
                    "join.day_unmatched",
                    table=j.parent.id,
                    table_label=j.parent.label or j.parent.name,
                    newest=str(j.parent.newest),
                )


def _during(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    counted: str,
    paths: Sequence[SpecPath],
    reading: Reading | None,
) -> BoundDuring | None:
    """Definition table during: the periods the counted rows are inside, tied to them as a rows_in's
    other rows are (its subject, `per` if named), read by their own rules, during.filters
    and the question's conditions on that table, every row; each period's start and end
    read as days. `each` when the answer breaks down by a column of the periods."""
    asked = spec.during
    if asked is None:
        return None
    periods = _table(snapshot, asked.table)
    if any(m.table == periods.id for m in spec.measures):
        raise Unsupported("plan.unplanned", field="during")  # a figure of the periods
    own = [c for c in columns_written(spec.filters, "during") if c.table == periods.id]
    # The subject the periods are of: the one asked (`per`), else the periods' table
    # itself where the counted rows hold its key (orders inside their user's periods: the
    # user), else the subject their rows_in would tie through (phase 1's `tie`, its direct
    # tie first).
    subject = asked.per
    if subject is None and _reaches(snapshot, counted, periods.id):
        subject = periods.id
    rows = rows_in(
        snapshot,
        spec,
        counted,
        RowsIn(
            table=periods.id,
            subject=subject,
            filters=[*asked.filters, *own],
            within="ever",
        ),
        "during",
        reading,
    )
    if rows.followed:
        # Which of several relationships its periods are met by is not said of them yet.
        raise ResolveError("rows_in.tie", table=periods.id, subject=rows.subject.id)
    inside = BoundInside(
        own=_reached(
            snapshot, counted, asked.column.table, asked.column.column, via=asked.column.via
        ),
        start=bound_column(periods, asked.start),
        end=bound_column(periods, asked.end),
    )
    pairs = tuple((m.name, t.name) for m, t in zip(rows.mine, rows.theirs, strict=True))
    each = any(d.table == periods.id for d in spec.dimensions)
    # Only a direct tie to the periods can carry a measurement of these keys.
    # A shared subject's repeated keys say nothing about the periods themselves.
    repeats = 0
    if each and rows.subject.id == periods.id:
        for edge in _joins_n1(snapshot, counted):
            if edge.parent_table == periods.id and sorted(edge.pairs) == sorted(pairs):
                repeats = edge.parent_repeats
                break
    join = BoundJoin(
        id="during",
        child=counted,
        parent=rows.other,
        pairs=pairs,
        parent_conditions=(),
        aligned_on=None,
        evidence=JoinEvidence("1:N", None, False, False, parent_repeats=repeats),
    )
    read = frozenset(at for at, c in zip(paths, spec.filters, strict=True) if c in own)
    return BoundDuring(
        source="during",
        rows=replace(rows, source="during"),
        inside=inside,
        join=join,
        each=each,
        conditions=read,
    )


def _period_dimension(
    snapshot: KnowledgeSnapshot, during: BoundDuring, i: int, d: Dimension
) -> BoundDimension:
    """A breakdown by a column of the period a row is inside (during, each): reached
    through the period join, as an N:1 parent's column is through its chain."""
    if d.rows_in is not None or d.bins or d.fill or d.via:
        raise Unsupported("plan.unplanned", field=f"dimensions[{i}]")
    column = replace(bound_column(during.rows.other.knowledge, d.column), via=(during.join,))
    return BoundDimension(i, d.label, column, d.time_grain, False, f"dimensions[{i}]")


def _rules_read(
    snapshot: KnowledgeSnapshot,
    counted: list[TableKnowledge],
    presences: Sequence[BoundRowsIn],
    measures: Sequence[BoundMeasure],
    dimensions: Sequence[BoundDimension],
    windows: Sequence[BoundWindow] = (),
) -> tuple[tuple[str, tuple[BoundRule, ...]], ...]:
    """The rules of every table the plan counts or reads rows of elsewhere (I10), the
    rows a date is picked among too."""
    found = {t.id: table_rules(snapshot, t) for t in counted}
    points = [
        *(w.anchor for w in windows),
        *(m.window.anchor for m in measures if m.window is not None),
        *(p for m in measures if m.between is not None for p in (m.between.start, m.between.end)),
    ]
    elsewhere = [
        *presences,
        *(r for m in measures for r in m.rows_in),
        *(d.rows_in for d in dimensions if d.rows_in is not None),
        *(p.rows for p in points if p.rows is not None),
    ]
    for r in elsewhere:
        found.setdefault(r.other.id, r.rules)
    return tuple(found.items())


def _bare(table: str, f: Any) -> Condition:
    return Condition(table=table, column=f.column, op=f.op, value=f.value)


def _entries_placed(spec: QuerySpec) -> None:
    """Entries are read of the question's or a measure's own conditions (where a row is
    counted); anywhere else (another table's rows, a window's anchor) they would be the
    entries of rows the question does not count. One in a tree of them is placed (and
    refused there unless every row holds it: condition.entries_alternative)."""
    placed = {id(c) for c in column_leaves(spec.filters)} | {
        id(c) for m in spec.measures for c in column_leaves(m.filters)
    }
    for c in sticky_conditions(spec):
        if c.reading == "entries" and id(c) not in placed:
            raise ResolveError("condition.entries_where", column=c.column)


def _entered(
    snapshot: KnowledgeSnapshot, counted: str, c: Condition, source: SpecPath
) -> BoundRowsIn:
    """A condition's entries (query/sticky.py): the counted row holds the value (the
    condition itself, kept as a filter), and the same entity's row of the day before does
    not; the counted table's own column, followed per entity along its dated partition."""
    table = _table(snapshot, counted)
    key = table.temporal_partition_keys[0] if table.temporal_partition_keys else None
    entity = [k for k in table.key_columns if k != key]
    if c.table != counted or key is None or not entity or not table.key_verified:
        raise ResolveError("condition.entries_where", column=c.column)
    day = bound_column(table, key)
    ties = tuple(bound_column(table, k) for k in entity)
    return BoundRowsIn(
        source=source,
        other=bound_table(table),
        subject=bound_table(table),
        mine=ties,
        theirs=ties,
        filters=(_condition(snapshot, counted, c),),
        rules=table_rules(snapshot, table),
        present=False,
        within="question",
        time=day,
        span=BoundSpan(day, day, -1, 0),
        day_before=True,
    )


def _next_period_held(p: BoundRowsIn, period: BoundPeriod | None) -> None:
    """A period later the data does not hold yet (its first day after the other table's
    newest) could return nothing: refused, not answered as no one. A row is itself one of its own
    table's in its own period."""
    if p.later is None or period is None or p.other.newest is None:
        return
    if p.later.after == 0 and p.later.date == p.later.of:
        return
    start = shifted_bucket(bucket_start(period.start, p.later.grain), p.later.grain, p.later.after)
    if start > p.other.newest:
        hint = " 그 다음 기간은 아직 없습니다. 끝난 기간으로 물어 주세요."
        raise ResolveError(
            "rows_in.not_yet",
            table=p.other.id,
            table_label=p.other.label or p.other.id,
            newest=str(p.other.newest),
            hint=hint if p.later.after else "",
        )


def _things_of(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    counted: str,
    reading: Reading | None,
    figures: Sequence[Measure],
) -> Things | None:
    """What binds a condition on the thing a row of `counted` is of (definition table
    cond.thing_rows), as a rows_in is bound: of its rows elsewhere those it reads by itself. Not
    planned of an inner query's rows, or by a range of days (thing_rows.bucket). `figures`: those
    that count the rows."""
    if counted == "over":
        return None

    def bound(r: RowsIn, at: SpecPath) -> BoundThingRows:
        if r.start_days is not None or r.end_days is not None:
            raise Unsupported("plan.unplanned", field=at)
        asked = of_figures(r)
        if r.date and r.of is None:
            of = _own_day(snapshot, spec, counted, r, at, figures, reading)
            asked = asked.model_copy(update={"of": of})
        return BoundThingRows(rows_in(snapshot, spec, counted, asked, at, reading, of_a_thing=True))

    return bound


def _own_day(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    counted: str,
    r: RowsIn,
    at: SpecPath,
    figures: Sequence[Measure],
    reading: Reading | None,
) -> ColumnRef:
    """Definition table held.anew: the date of a counted row that says which day, week or month of
    its thing is asked, where what asks it (`r`, at `at`) does not. Of the very rows it is told by,
    their own; else the one date the question reads the rows by, its `figures` and its buckets
    alike. Not planned where that is not one, nor of the things themselves, whose dates are of
    another matter."""
    assert r.date is not None
    if r.table == counted:
        return ColumnRef(table=counted, column=r.date)
    if (r.subject or _subject_of(snapshot, counted, r.table)) == counted:
        raise Unsupported("plan.unplanned", field=at)
    table, named = _table(snapshot, counted), _period_column(spec)
    metrics = [_metric(snapshot, m.metric) if m.metric else None for m in figures]
    below = [_denominator(snapshot, m, of) for m, of in zip(figures, metrics, strict=True)]
    metrics += [_metric(snapshot, i) for i in below if i is not None]
    read = []
    for own in [of.time_column if of is not None else None for of in metrics] or [None]:
        if named is not None and (not own or record_keeping(table, own)):
            read.append(named)
        elif (dated := time_of(spec, table, own)[0]) is not None:
            read.append(ColumnRef(table=counted, column=dated))
    counted_too = reading[1] if reading is not None else frozenset({counted})
    read += [
        ColumnRef(table=d.table, column=d.column, via=d.via)
        for d in spec.dimensions
        if d.time_grain and d.column and (d.table == counted or d.table not in counted_too)
    ]
    if len({(c.table, c.column, *c.via) for c in read}) != 1:
        raise Unsupported("plan.unplanned", field=at)
    return read[0]


def _joins_n1(snapshot: KnowledgeSnapshot, child: str) -> list[JoinKnowledge]:
    return [
        j
        for j in snapshot.joins
        if j.child_table == child and j.cardinality in ("N:1", "1:1") and not j.parent_conditions
    ]


def _subject_of(
    snapshot: KnowledgeSnapshot, counted: str, other: str, named: frozenset[str] = frozenset()
) -> str:
    """The subject the counted rows and the other table's rows share, as every compiler
    decides it (query/subjects.py): the one the counted columns `named` name, else the
    nearest by join path; two equally near, or none, are refused."""
    if counted == other:
        return _whose_own(snapshot, _table(snapshot, counted), named, frozenset()).entity

    def distance(start: str, goal: str) -> int | None:
        if start == goal:
            return 0
        try:
            return len(join_path(snapshot, start, goal))
        except PlanRefusal:
            return None

    try:
        found = tie(snapshot, counted, other, None, set(named), "행이 있는지 볼", distance)
    except Untied as error:
        if error.code == "rows_in.tie":
            raise ResolveError(
                "rows_in.tie", table=other, subject=", ".join(error.entities)
            ) from error
        raise ResolveError(
            "rows_in.subject", table=other, candidates=", ".join(error.entities) or "-", hint=""
        ) from error
    if found is None:
        raise ResolveError(
            "rows_in.subject",
            table=other,
            candidates="-",
            hint=untied_hint(snapshot, counted, other),
        )
    return found.entity


def _whose_own(
    snapshot: KnowledgeSnapshot,
    table: TableKnowledge,
    counted: Set[str],
    broken_down_by: Set[str],
    *,
    stated: bool = False,
) -> Own:
    """Whose the counted table's own rows are (subjects.whose_own, definition table rows_in.own);
    where nobody is told, or two, refused."""
    try:
        found = whose_own(snapshot, table, counted, broken_down_by, stated=stated)
    except Untied as error:
        raise ResolveError(
            "rows_in.subject", table=table.id, candidates=", ".join(error.entities), hint=""
        ) from error
    if found is None:
        raise ResolveError("rows_in.tie", table=table.id, subject=table.id)
    return found


def _tied(
    snapshot: KnowledgeSnapshot, table_id: str, subject: str, parents: list[str] | None
) -> tuple[list[str], list[str]]:
    """(the table's columns, the subject's columns they equal), ordered by the subject's:
    its own key when it is the subject (`parents`: the subject's columns another table
    ties to)."""
    if table_id == subject:
        assert parents is not None
        return parents, parents
    found = [j for j in _joins_n1(snapshot, table_id) if j.parent_table == subject]
    if len(found) > 1:
        # Of two ways to the subject, the one to its own key (D8): another (a member's
        # highest character) points at one of its attributes, not at who it is.
        keyed = _by_own_key(snapshot, table_id, subject)
        found = keyed if len(keyed) == 1 else found
    if len(found) != 1:
        raise ResolveError("rows_in.tie", table=table_id, subject=subject)
    pairs = sorted(found[0].pairs, key=lambda p: p[1])
    return [c for c, _ in pairs], [p for _, p in pairs]


def _by_own_key(snapshot: KnowledgeSnapshot, table_id: str, subject: str) -> list[JoinKnowledge]:
    """A table's joins to the subject that hold its own key."""
    key = own_key(snapshot.table(subject))
    joins = _joins_n1(snapshot, table_id)
    return [j for j in joins if j.parent_table == subject and [p for _, p in j.pairs] == [key]]


def _one_of_several(
    snapshot: KnowledgeSnapshot, asked: QuerySpec, table_id: str, subject: str
) -> BoundJoin | None:
    """The relationship a table's rows are tied to their subject by, where several hold its
    own key and the analysis read every one of them to reach one row of it (same_rows.py):
    the one the question (`asked`) names of them anywhere, else the one followed for them
    all. None where it names two of them, which are two roles; and where some row was read to
    reach no subject: a row is of whom its key says, found or not, and what two keys that
    find no one hold was not compared (one may be empty, which is no one's). Nor where whether
    one was is not told (SameRows.all_met), to who may see a part of the data: answered where
    every row reached one and refused where not, they would learn it of rows kept from them."""
    from core.query.join_choice import references  # it reads the tables this one ties

    keyed = _by_own_key(snapshot, table_id, subject) if table_id != subject else []
    groups = together(snapshot, [(j,) for j in keyed])
    if len(keyed) < 2 or len(groups) != 1:
        return None
    [group] = groups
    facts, _ = told_of(snapshot, group)
    said = {ref.via[0] for _, ref in references(asked) if ref.via}
    named = [chain for chain in group if chain[0].id in said]
    if len(named) > 1 or not all(fact.all_met for fact in facts):
        return None
    [join] = read_by(snapshot, group, *(named or [standing_for(snapshot, group)]))
    return join


def _one_value(
    snapshot: KnowledgeSnapshot, counted: str, mine: list[str], other: str, theirs: list[str]
) -> bool:
    """Whether two tables that name their subject by different columns of it, one each, hold
    one value for it all the same: the analysis measured theirs to be the same values, as
    where a code is written as the id is. Not measured, a code is never an id. As the steps of
    a funnel are held to one subject (subjects.named_apart)."""
    if len(mine) != 1 or len(theirs) != 1:
        return False
    return named_apart(snapshot, (counted, mine[0]), (other, theirs[0])) is None


def _rows_time(table: TableKnowledge, spec: QuerySpec, own: ColumnRef | None = None) -> str | None:
    """The date another table's rows are read in a period by (definition table rows_in.time): the
    one a period of their own names (`own`), else a snapshot's day, else the one the question
    (`spec`) reads that table by, so that the same rows are asked of as are counted: its period is
    named on it, its time bucket is of it, or it is the table's one date (a dated partition only
    where it has no other)."""
    day = table.temporal_partition_keys[0] if table.temporal_partition_keys else None
    of_its_day = table.role == "snapshot" and day is not None
    if own is not None:
        if own.table != table.id:
            raise ResolveError("rows_in.filter_table", table=own.table, other=table.id)
        if of_its_day and _a_date(table, own.column) != day:
            raise Unsupported("plan.unplanned", field="rows_in.period.column")
        return _a_date(table, own.column)
    if of_its_day:
        return day
    if (asked := time_of(spec, table, None)[0]) is not None:
        return asked
    dates = _own_dates(table)
    if len(dates) <= 1:
        return dates[0] if dates else day
    raise ResolveError(
        "time.ambiguous",
        table=table.id,
        table_label=table.label or table.id,
        candidates=", ".join(dates),
    )


def _read_as_series(other: TableKnowledge, whole: QuerySpec, figure_tables: frozenset[str]) -> bool:
    """With no period, whether the question reads the other table's every partition
    (D4): an event table the question's figures are counted from, read along a time
    bucket; or one whose dated partition a time bucket groups by. Which of its dates its own
    figures are of is not asked: along another table's bucket, only of a snapshot does it
    matter, and it is of its day."""
    key = other.temporal_partition_keys[0] if other.temporal_partition_keys else None
    if key is None:
        return False
    buckets = [d for d in whole.dimensions if d.time_grain and d.column]
    if any(d.table == other.id and d.column == key for d in buckets):
        return True
    along = [d for d in buckets if d.table in figure_tables] if other.id in figure_tables else []
    return any(other.role != "snapshot" or d.table != other.id for d in along)


def rows_in(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    counted: str,
    r: RowsIn,
    source: SpecPath,
    reading: Reading | None = None,
    *,
    of_a_thing: bool = False,
) -> BoundRowsIn:
    """`reading`: the whole question and the tables its figures count, when `spec` is a
    part of a drill-across (else `spec` and its own table). `of_a_thing`: asked by a condition on a
    row (cond.thing_rows), what its thing's rows come to may be of one bucket of days, and whose
    they are is told by the two tables: never by what the question counts or lists."""
    other = _table(snapshot, r.table)
    for c in r.filters:
        if c.table != other.id:
            raise ResolveError("rows_in.filter_table", table=c.table, other=other.id)
    subject = _table(snapshot, r.subject) if r.subject else None
    figures = frozenset(() if of_a_thing else figures_columns(snapshot, spec))
    broken_down_by = frozenset(() if of_a_thing else breakdown_columns(spec, counted))
    dated = bool(r.date) or r.start_days is not None or r.end_days is not None
    # Its own rows of days of their own, or of what they come to, ask something of each
    # subject (definition table rows_in.own): those on that day, those whose rows come to so much.
    asks = dated or r.period is not None or r.having is not None
    among_its_own = None
    of_itself = subject is None or subject.id == other.id
    naming = _naming(snapshot, other, counted, r) if of_itself and not asks else None
    if naming is not None:
        subject_id = other.id
        # Whether a row was ever named is asked of every row that may name it.
        r = r.model_copy(update={"within": "ever"})
    elif counted == other.id and of_itself:
        stated = subject is not None
        among_its_own = _whose_own(snapshot, other, figures, broken_down_by, stated=stated)
        subject_id = among_its_own.entity
    elif subject is not None:
        subject_id = subject.id
    else:
        subject_id = _subject_of(snapshot, counted, other.id, figures | broken_down_by)
    if naming is None and own_rows_ask_nothing(counted, other.id, subject_id, asks):
        raise ResolveError("rows_in.tie", table=other.id, subject=subject_id)
    followed: list[OneOf] = []
    # Whose each of the other rows is, where the row it belongs to says it (rows_in.made).
    beyond = r.having.by if r.having is not None else None

    def tied(table_id: str, parents: list[str] | None = None) -> tuple[list[str], list[str]]:
        if beyond is not None and table_id == other.id:
            return [beyond.column], [_key_held(snapshot, beyond, subject_id)]
        asked = reading[0] if reading else spec
        join = _one_of_several(snapshot, asked, table_id, subject_id)
        if join is None or join.evidence.one_of is None:
            return _tied(snapshot, table_id, subject_id, parents)
        followed.append(join.evidence.one_of)
        [(own, key)] = join.pairs
        return [own], [key]

    if naming is not None:
        theirs, its = ([column] for column in naming)
        # The counted row, or the row of that table it belongs to: the slip a line is of.
        mine, keys = (its, its) if counted == other.id else tied(counted)
    elif among_its_own is not None and among_its_own.columns:
        # Its own rows, one of a later period (a retention) or what they come to, by who each is
        # of (definition table rows_in.own).
        mine = theirs = keys = its = [*among_its_own.columns]
    elif counted == subject_id:
        theirs, keys = tied(other.id)
        mine, its = tied(counted, keys)
    else:
        mine, keys = tied(counted)
        theirs, its = tied(other.id, keys)
    held_by = other.id if beyond is None else beyond.table
    if its != keys and not _one_value(snapshot, counted, mine, held_by, theirs):
        raise ResolveError("rows_in.tie", table=other.id, subject=subject_id)
    counted_table = _table(snapshot, counted)

    def tie_of(table: TableKnowledge, columns: list[str]) -> tuple[BoundColumn, ...]:
        if beyond is not None and table.id == other.id:
            return (_reached(snapshot, table.id, beyond.table, beyond.column, via=beyond.via),)
        return tuple(bound_column(table, c) for c in columns)

    later = span = None
    ranged = r.start_days is not None or r.end_days is not None
    if r.date or ranged:
        if not r.date or r.of is None:
            raise ResolveError("rows_in.of", table=other.id, table_label=other.label or other.id)
        date_column = bound_column(other, r.date)
        of = _reached(snapshot, counted, r.of.table, r.of.column, via=r.of.via)
        if ranged:
            if r.start_days is None or r.end_days is None or r.start_days >= r.end_days:
                raise ResolveError("rows_in.range", start=r.start_days, end=r.end_days)
            span = BoundSpan(date_column, of, r.start_days, r.end_days)
        else:
            later = BoundLater(date_column, of, r.grain, r.after)
    dated = later is not None or span is not None
    whole, figure_tables = reading or (spec, frozenset(_counted(snapshot, spec)))
    own_period, having = _population(snapshot, other, r, dated, of_a_thing, whole)
    time = own_period.column if own_period is not None else None
    whose = tie_of(other, theirs)
    filters = tuple(_condition(snapshot, other.id, c) for c in r.filters)
    kept = _kept_there(snapshot, other, r, source)
    days_said = False
    if (
        own_period is None
        and spec.period is not None
        and r.within == "question"
        and later is None
        and span is None
    ):
        own_time = _rows_time(other, whole)
        time = bound_column(other, own_time) if own_time else None
        if time is not None and _of_another_date(other, time, (*filters, *(c for _, c in kept))):
            time, days_said = None, True
    series = (
        own_period is None and spec.period is None and _read_as_series(other, whole, figure_tables)
    )
    one_each = [x for _, c in kept for x in one_rows_in(c)]
    if isinstance(having, BoundComing):
        for m in having.figures:
            one_each += [x for c in m.filters for x in one_rows_in(c)]
            one_each += expression_one_rows(m.expression) if m.expression is not None else ()
    dates = [time, later.date if later is not None else None, span.date if span else None]
    apart_from_time(one_each, [c for c in dates if c is not None])
    if isinstance(having, BoundComing) and (time is not None or later is not None):
        # Rows of days of their own, as the counted ones are over a period (join.snapshot_day).
        _of_the_rows_days([*whose, *_figure_columns(having.figures)])
    bound = BoundRowsIn(
        source=source,
        other=bound_table(other),
        subject=_as_named(_table(snapshot, subject_id), counted_table, among_its_own),
        mine=tie_of(counted_table, mine),
        theirs=whose,
        filters=filters,
        rules=table_rules(snapshot, other),
        present=r.present,
        within=r.within,
        kept=kept,
        time=time,
        days_said=days_said,
        later=later,
        span=span,
        series=series,
        period=own_period,
        having=having,
        followed=tuple(dict.fromkeys(followed)),
        naming=_another(snapshot, other, *naming, source) if naming is not None else None,
    )
    return things_counted_there(bound)


def _naming(
    snapshot: KnowledgeSnapshot, table: TableKnowledge, counted: str, r: RowsIn
) -> tuple[str, str] | None:
    """The column by which rows of a table name others of it, and the key they name them by
    (definition table rows_in.naming), where `r` asks which of them name the counted row, or the
    row of that table it belongs to: said to be asked of the row itself; or, of the counted table's
    own, of nobody and nothing of them, which every row's own would answer. A table some of whose
    rows are never counted is not answered: whether one left out still says that another is
    replaced, its rule does not. Nor is a row that belongs to one of a table whose rows name others
    by no one relation: read as whether that one is there, every row would be left out."""
    if r.subject is None and (counted != table.id or r.filters or r.kept):
        return None
    found = names_another(snapshot, table)
    if found is not None and table_rules(snapshot, table):
        raise Unsupported("plan.unplanned", field="rows_in")
    itself = any(j.child_table == j.parent_table == table.id for j in snapshot.joins)
    if found is None and itself and counted != table.id:
        raise ResolveError("rows_in.tie", table=table.id, subject=table.id)
    return found


def _another(
    snapshot: KnowledgeSnapshot, table: TableKnowledge, column: str, key: str, source: SpecPath
) -> BoundCompared:
    """That a row of the table that names one by `column` is another row than it: the first of a
    chain may be written as naming itself, and nothing takes its place by that."""
    named = ColumnRef(table=table.id, column=column)
    own = ColumnRef(table=table.id, column=key)
    asked = ColumnsCompared(column=named, op="!=", other=own)
    return columns_compared(snapshot, table.id, asked, f"{source}.naming")


def _of_another_date(
    table: TableKnowledge, time: BoundColumn, conditions: Iterable[BoundCondition]
) -> bool:
    """Whether the conditions on another table's rows say days of another of its own dates than
    `time`, the one they would be read in the question's period by, and none of that one: which
    rows they are is said by those days, as in a question of no period (definition table
    rows_in.time). A state taken each day is of its day."""
    from core.query.plan.days_said import _date, _said  # it reads on which day a join meets here

    if table.role == "snapshot" and table.temporal_partition_keys:
        return False
    said = {_date(x)[-1] for c in conditions for x in _said(c, time.table)}
    return time.name not in said and not said.isdisjoint(_own_dates(table))


def _as_named(subject: TableKnowledge, counted: TableKnowledge, own: Own | None) -> BoundTable:
    """The subject as an answer names it: by its table; one no table is known of, whom a column of
    the counted rows names, is not one of those rows, and is called by that column."""
    table = bound_table(subject)
    if own is None or subject.id != counted.id or own.columns == (own_key(counted),):
        return table
    return replace(table, label=", ".join(bound_column(counted, c).label for c in own.columns))


def _kept_there(
    snapshot: KnowledgeSnapshot, other: TableKnowledge, r: RowsIn, source: SpecPath
) -> tuple[tuple[SpecPath, BoundCondition], ...]:
    """The conditions the code placed on the other table's rows (RowsIn.kept), each with its
    place: on its own columns, as `filters` are."""
    found = []
    for i, c in enumerate(r.kept):
        if named := [table for table, _ in columns_read(c) if table != other.id]:
            raise ResolveError("rows_in.filter_table", table=named[0], other=other.id)
        at = f"{source}.kept[{i}]"
        for _, bound, path in row_conditions(snapshot, other.id, c, "-", at, at):
            if any(x.via for x in condition_columns(bound)):
                raise ResolveError("rows_in.filter_table", table=other.id, other=other.id)
            found.append((path, bound))
    return tuple(found)


def _key_held(snapshot: KnowledgeSnapshot, by: ColumnRef, subject: str) -> str:
    """The subject's own key, where `by` says whose a row is by it: it is that key, or refers
    to it."""
    key = own_key(_table(snapshot, subject))
    its_own = by.table == subject and by.column == key
    refers = [j for j in _by_own_key(snapshot, by.table, subject) if j.pairs[0][0] == by.column]
    if key is None or not (its_own or refers):
        raise ResolveError("rows_in.tie", table=by.table, subject=subject)
    return key


# A figure of what a subject's rows come to that a number is compared with: of numbers.
_HAVING_NUMBERS = frozenset({"sum", "avg", "min", "max"})


def _population(
    snapshot: KnowledgeSnapshot,
    other: TableKnowledge,
    r: RowsIn,
    dated: bool,
    of_a_thing: bool,
    question: QuerySpec,
) -> tuple[BoundPeriod | None, BoundHaving | BoundComing | None]:
    """Definition table rows_in.period and rows_in.having: the other rows read in days of their own
    (on their own date, whatever the question's period), and what each subject's rows
    there come to. Neither with a period later or a range of days (each subject's own
    days), nor its own period with every row (ever). What a thing's rows come to may be of those
    of one bucket of days (`of_a_thing`: thing_rows.bucket)."""
    named = other.label or other.id
    of_its_days = r.having is not None and dated and not of_a_thing
    if (r.period is not None and (dated or r.within == "ever")) or of_its_days:
        raise ResolveError("rows_in.period_with", table=other.id, table_label=named)
    period = None
    if r.period is not None:
        asked, named_on = r.period, r.period.column
        if named_on is not None and (named_on.via or _of_their_parent(snapshot, other, named_on)):
            raise Unsupported("plan.unplanned", field="rows_in.period.column.via")
        if asked.start > asked.end:
            raise ResolveError("period.order", start=str(asked.start), end=str(asked.end))
        own = _rows_time(other, question, named_on)
        if own is None:
            raise ResolveError("rows_in.period_no_time", table=other.id, table_label=named)
        newest, first = newest_day(other), earliest_day(other)
        after = newest is not None and asked.start > newest
        if after or (first is not None and asked.end < first):
            # Whom the period holds is not known where the data holds none of it: never
            # no one (§2.3, empty values and 0).
            raise ResolveError(
                "rows_in.period_no_data",
                table=other.id,
                table_label=named,
                start=str(asked.start),
                end=str(asked.end),
                held=f"{first or '-'}~{newest or '-'}",
            )
        period = BoundPeriod(
            start=asked.start,
            end=asked.end,
            asked=None,
            clock=asked.end,
            covered_until=newest,
            column=bound_column(other, own),
            covered_from=first,
        )
    return period, _comes_to(snapshot, other, r.having) if r.having is not None else None


def _of_their_parent(snapshot: KnowledgeSnapshot, other: TableKnowledge, named: ColumnRef) -> bool:
    """Whether a date is that of a row each of another table's rows is of (the lines of the orders
    of June): the plan reads those rows by a date of their own alone."""
    return named.table != other.id and bool(relationships(snapshot, other.id, named.table))


def _comes_to(
    snapshot: KnowledgeSnapshot, other: TableKnowledge, h: RowsHaving
) -> BoundHaving | BoundComing:
    """What each subject's rows of the other table come to, bound: one aggregate of a column
    (definition table rows_in.having), or what is made of figures each a measure of that table
    (rows_in.made)."""

    def of(aggregation: str, name: str | None) -> BoundColumn | None:
        column = bound_column(other, name) if name else None
        if column is None and aggregation != "count":
            raise ResolveError(
                "rows_in.having_column",
                aggregation=aggregation,
                table_label=other.label or other.id,
            )
        if column is not None and aggregation in _HAVING_NUMBERS and not is_number(column.type):
            raise ResolveError(
                "rows_in.having_number", aggregation=aggregation, column=column.label
            )
        return column

    if h.aggregation != "made":
        column = of(h.aggregation, h.column)
        return BoundHaving(agg=h.aggregation, column=column, op=h.op, value=h.value)
    figures: list[TimelessMeasure] = []
    for i, f in enumerate(h.figures):
        if f.expression is None:
            of(f.aggregation, f.column)
        figure = _measure(
            snapshot,
            QuerySpec(answerable=True),
            i,
            Measure(
                label=other.label or other.id,
                table=other.id,
                aggregation=f.aggregation,
                column=f.column,
                expression=f.expression,
                filters=f.filters,
            ),
            False,
            source=f"figures[{i}]",  # its place in the limit, whichever rows_in has it
        )
        # Which of the rows are read is the rows_in's to say: no figure has a day of its own.
        figures.append(_timeless(figure))
    made = _formula(h.formula) if h.formula is not None else None
    return BoundComing(tuple(figures), made, h.op, h.value)


def _timeless(m: BoundMeasure) -> TimelessMeasure:
    if isinstance(m, TimelessMeasure):
        return m
    read = {f.name: getattr(m, f.name) for f in fields(TimelessMeasure)}
    return TimelessMeasure(**read)


def _point(
    snapshot: KnowledgeSnapshot,
    counted: str,
    at: tuple[str, str],
    pick: Literal["earliest", "latest"] | None,
    filters: Sequence[Condition],
    per: str | None,
    default: Literal["earliest", "latest"],
    moment: bool,
    source: SpecPath,
    named: frozenset[str] = frozenset(),
    via: Sequence[str] = (),
) -> BoundPoint:
    """A date of each counted row (definition table point.pick): the column it reaches N:1 when
    nothing is picked or kept, else the earliest (latest) among the other table's rows of
    the row's subject, by that table's rules and the conditions, every partition read."""
    table_id, column = at
    table = _table(snapshot, table_id)
    bound_column(table, column)
    if via:
        if pick is not None or filters:
            raise Unsupported("plan.unplanned", field=f"{source}.via")
        return BoundPoint(_reached(snapshot, counted, table.id, column, via=via), moment)
    if pick is None and not filters and _reaches(snapshot, counted, table.id):
        return BoundPoint(_reached(snapshot, counted, table.id, column), moment)
    for c in filters:
        if not _reaches(snapshot, table.id, c.table):
            raise ResolveError("point.filter_table", table=table.id, other=c.table)
    try:
        subject_id = (
            _table(snapshot, per).id if per else _subject_of(snapshot, counted, table.id, named)
        )
        if counted == subject_id and table.id == subject_id:
            raise ResolveError("rows_in.tie", table=table.id, subject=subject_id)
        if counted == subject_id:
            theirs, keys = _tied(snapshot, table.id, subject_id, None)
            mine, its = _tied(snapshot, counted, subject_id, keys)
        else:
            mine, keys = _tied(snapshot, counted, subject_id, None)
            theirs, its = _tied(snapshot, table.id, subject_id, keys)
        if its != keys and not _one_value(snapshot, counted, mine, table.id, theirs):
            raise ResolveError("rows_in.tie", table=table.id, subject=subject_id)
    except ResolveError as error:
        if error.code == "rows_in.subject":
            raise ResolveError("point.subject", **error.params) from error
        if error.code == "rows_in.tie":
            raise ResolveError("point.tie", **error.params) from error
        raise
    rows = BoundRowsIn(
        source=source,
        other=bound_table(table),
        subject=bound_table(_table(snapshot, subject_id)),
        mine=tuple(bound_column(_table(snapshot, counted), c) for c in mine),
        theirs=tuple(bound_column(table, c) for c in theirs),
        filters=tuple(_condition(snapshot, table.id, c) for c in filters),
        rules=table_rules(snapshot, table),
        present=True,
        within="ever",
    )
    return BoundPoint(bound_column(table, column), moment, pick or default, rows)


def _between(
    snapshot: KnowledgeSnapshot, counted: str, b: Between, named: frozenset[str] = frozenset()
) -> BoundBetween:
    """Definition table between: its two dates picked earliest by default."""
    moment = b.unit != "day"
    start, end = (
        _point(
            snapshot,
            counted,
            (p.table, p.column),
            p.pick,
            p.filters,
            p.per,
            "earliest",
            moment,
            f"between.{side}",
            named,
        )
        for side, p in (("start", b.start), ("end", b.end))
    )
    return BoundBetween(start, end, b.unit)


def _window(
    snapshot: KnowledgeSnapshot,
    counted: str,
    w: Window,
    source: SpecPath,
    named: frozenset[str] = frozenset(),
) -> BoundWindow:
    """Definition table window: the row's own date reached N:1, its anchor picked latest by
    default."""
    code = degenerate(w)
    if not code and _of_itself(snapshot, counted, w):
        code = "window.anchor_self"
    if code:
        # Rows it cannot tell apart (windows.py): refused in phase 1's words.
        raise ResolveError(code, text=said(code, w, source))
    if not w.column.via and not _reaches(snapshot, counted, w.column.table):
        raise ResolveError(
            "window.unreachable",
            table=counted,
            table_label=snapshot.table(counted).label or counted,
            column=f"{w.column.table}.{w.column.column}",
            column_label=w.column.column,
        )
    own = _reached(snapshot, counted, w.column.table, w.column.column, via=w.column.via)
    anchor = _point(
        snapshot,
        counted,
        (w.anchor.table, w.anchor.column),
        w.anchor_pick,
        w.anchor_filters,
        w.per,
        "latest",
        False,
        f"{source}.anchor",
        named,
        w.anchor.via,
    )
    return BoundWindow(source, own, anchor, w.start_days, w.end_days)


def _of_itself(snapshot: KnowledgeSnapshot, counted: str, w: Window) -> bool:
    """Whether the window's anchor is the row's own date by another way of naming it: one of
    the two names a relationship (`via`), the other none, and there is no other to the table."""
    named = w.column.via or w.anchor.via
    one = (w.column.table, w.column.column) == (w.anchor.table, w.anchor.column)
    if not one or w.anchor_pick is not None or not named or (w.column.via and w.anchor.via):
        return False
    ways = relationships(snapshot, counted, w.column.table)
    return len(ways) == 1 and named in [[join.id for join in chain] for chain in ways[0]]


def of_its_group(d: Derived) -> bool:
    """A figure made of others of the same group: two's difference, sum, ratio or change
    from one to the other (no reading along time), or a formula of several."""
    return d.op in ("difference", "sum", "ratio", "formula") or (
        d.op == "change_rate" and d.other is not None
    )


def _kind_at(spec: QuerySpec, kinds: Mapping[int, str], place: int) -> str:
    """The kind of the figure at `place`: a base one's own (`kinds`, figure_kind); one made of
    others is a number, but the bucket before, which is its own figure's."""
    while (d := spec.measures[place].derive) is not None and d.op == "previous":
        place = d.of
    return kinds[place] if d is None else "number"


def _made_in_steps(measures: Sequence[Measure]) -> None:
    """Every figure made of others is made of some there are, never of itself by however many of
    them, and in at most DERIVE_STEPS of them one on another (definition table derive.chain)."""
    left = {i: m.derive.reads() for i, m in enumerate(measures) if m.derive is not None}
    for i, reads in left.items():
        if (ref := next((x for x in reads if not 0 <= x < len(measures)), None)) is not None:
            raise ResolveError("derive.of", measure=measures[i].label, ref=ref)
    for _ in range(DERIVE_STEPS):
        left = {i: reads for i, reads in left.items() if not left.keys().isdisjoint(reads)}
    for i, reads in left.items():
        if i in made_from(measures, *reads):
            raise ResolveError("derive.cycle", measure=measures[i].label)
    for i in left:
        raise ResolveError("derive.too_deep", measure=measures[i].label, steps=DERIVE_STEPS)


# The figures made of others that are no arithmetic of theirs: the value before is of its own
# kind, and what adds others up is of figures that add up, numbers all (derive.not_additive).
_OF_ANY_KIND = frozenset({"previous", "sum", "share", "running_total"})


def _derived(spec: QuerySpec, kinds: Mapping[int, str]) -> tuple[BoundDerived, ...]:
    """Each derived figure, of any figures of its row, base ones or made of others in their
    turn (definition table derive.chain; a place, derive.rank: of any but a place): its
    fields checked (a derived figure's own conditions are refused in _unplanned). `kinds`:
    each base figure's (figure_kind)."""
    _made_in_steps(spec.measures)
    found = []
    for i, m in enumerate(spec.measures):
        d = m.derive
        if d is None:
            continue
        if d.op in RANK_OPS:
            found.append(_placed(spec, i, kinds))
            continue
        for ref in d.reads() if d.op not in _OF_ANY_KIND else ():
            if (kind := _kind_at(spec, kinds, ref)) != "number":
                of = spec.measures[ref].label
                raise ResolveError("derive.formula_kind", measure=m.label, of=of, kind=kind)
        if d.op in ("difference", "sum", "ratio") and d.other is None:
            raise ResolveError("derive.two", measure=m.label, op=d.op)
        if d.op == "moving_average" and not (d.periods and d.periods >= 1):
            raise ResolveError("derive.periods", measure=m.label)
        within = d.within if d.op == "share" else None
        if within is not None and not 0 <= within < len(spec.dimensions):
            raise ResolveError("derive.within", measure=m.label, within=within)
        if within is not None and len(spec.dimensions) < 2:
            raise ResolveError("derive.within_whole", measure=m.label)
        steps = [spec.measures[x].derive for x in made_from(spec.measures, d.of)]
        if not (of_its_group(d) or d.op == "share") and any(
            step is not None and not of_its_group(step) for step in steps
        ):
            # Along time a figure of base ones is read, or one computed on each row of them: of
            # one read along time itself, a share or a place, its other buckets are other rows'.
            raise Unsupported("plan.unplanned", field=f"measures[{i}].derive")
        found.append(
            BoundDerived(
                index=i,
                label=m.label,
                op=d.op,
                of=d.of,
                other=d.other,
                within=within,
                periods=d.periods if d.op == "moving_average" else None,
                source=f"measures[{i}]",
                formula=None if d.formula is None else _formula(d.formula),
            )
        )
    return tuple(found)


def _formula(e: FigureFormula) -> FigureOperand:
    """Definition table derive.formula, bound: each figure by its place, each number exact as it
    is written."""
    if e.measure is not None:
        return BoundFigure(e.measure)
    if e.number is not None:
        return BoundNumber(exact(e.number))
    assert e.op is not None and e.left is not None and e.right is not None
    return BoundFormula(e.op, _formula(e.left), _formula(e.right))


def _decimals_of_numbers(
    spec: QuerySpec, figures: Mapping[int, Measure], kinds: Mapping[int, str]
) -> None:
    """Definition table measure.decimals: the places a figure is shown in are a number's; a
    text's, a day's or a time's value is shown as it is. `figures`: the base figures bound
    here, by their places in the whole spec, `kinds` their figure_kind. A figure made of
    others is a number, but the bucket before, which is its own's kind: `spec`'s, by those
    places (a part of a drill-across has none, the whole reads them: resolve._met)."""
    for i, m in figures.items():
        if m.decimals is not None and kinds[i] != "number":
            raise ResolveError("decimals.not_number", measure=m.label, kind=kinds[i])
    for m in spec.measures:
        if m.decimals is None or m.derive is None or m.derive.op != "previous":
            continue
        kind = kinds.get(m.derive.of, "number")
        if kind != "number":
            raise ResolveError("decimals.not_number", measure=m.label, kind=kind)


# The kinds of figure a place is taken by: a number's size or a time's order (a text or a
# truth has no place among others the question could mean).
_PLACED_KINDS = ("number", "date", "timestamp")


def _placed(spec: QuerySpec, i: int, kinds: Mapping[int, str]) -> BoundDerived:
    """Definition table derive.rank: a row's place among the rows (all of them, or those alike
    in one dimension) by one of its figures, base or made of others (not a place again: a
    place of places is the places' own order), in the direction written: never one assumed
    (the highest first is a rank's habit, the lowest a percentile's)."""
    m = spec.measures[i]
    d = m.derive
    assert d is not None
    by = spec.measures[d.of]
    if by.derive is not None and by.derive.op in RANK_OPS:
        raise ResolveError("derive.rank_of_rank", measure=m.label, of=by.label)
    kind = _kind_at(spec, kinds, d.of)
    if not kind.startswith(_PLACED_KINDS):
        raise ResolveError("derive.rank_kind", measure=m.label, of=by.label, kind=kind)
    if d.lowest is None:
        raise ResolveError("derive.rank_order", measure=m.label)
    if (d.op == "ntile") != (d.buckets is not None):
        raise ResolveError("derive.rank_buckets", measure=m.label, op=d.op)
    within = d.within
    if within is not None and not 0 <= within < len(spec.dimensions):
        raise ResolveError("derive.within", measure=m.label, within=within)
    if within is not None and len(spec.dimensions) < 2:
        raise ResolveError("derive.rank_within_whole", measure=m.label)
    return BoundDerived(
        index=i,
        label=m.label,
        op=d.op,
        of=d.of,
        other=None,
        within=within,
        periods=None,
        source=f"measures[{i}]",
        lowest=d.lowest,
        buckets=d.buckets,
    )


def overall_checked(spec: QuerySpec) -> None:
    """Definition table measure.overall: a figure over every row of the question (or over
    each group of the dimensions it keeps) is an aggregate's or a metric's, of the
    question's own period, over fewer groups than the answer's; beside them, never what
    they are ranked or read along by."""
    beside = {i for i, m in enumerate(spec.measures) if m.overall is not None}
    if not beside:
        return
    for i in sorted(beside):
        m = spec.measures[i]
        assert m.overall is not None
        if m.derive is not None:
            raise ResolveError("overall.derived", measure=m.label)
        if m.moved is not None:
            raise ResolveError("overall.shift", measure=m.label)
        within = m.overall.within
        wrong = next((w for w in within if not 0 <= w < len(spec.dimensions)), None)
        if wrong is not None:
            raise ResolveError("overall.within", measure=m.label, within=wrong)
        if len(within) == len(spec.dimensions):
            raise ResolveError("overall.within_all", measure=m.label)
        if m.gap is not None or m.ranked_by is not None or spec.top_share is not None:
            raise Unsupported("plan.unplanned", field=f"measures[{i}].overall")
    ranks = [
        *spec.ordering_measures,
        *([spec.top_per_group.measure] if spec.top_per_group else []),
    ]
    for ref in ranks:
        if ref in beside:
            raise ResolveError("overall.ranked", measure=spec.measures[ref].label)
    for m in spec.measures:
        d = m.derive
        if d is None or of_its_group(d):
            continue
        # A place is by the figure it reads, one of the group's made of it too; a share, or a
        # figure read along time, is of every base one that comes to (derive.chain).
        if beside.intersection([d.of] if d.op in RANK_OPS else comes_to(spec.measures, d.of)):
            # A share of it, or it read along time: a figure of every group is no group's.
            raise Unsupported("overall.along", measure=m.label)


def ranking(spec: QuerySpec) -> tuple[int, tuple[BoundOrder, ...]]:
    """The measure the rows are ranked by for top and offset (top.measure, else the first
    not counted over every row: definition table measure.overall) and the order the
    question asks them shown in (sort), each a measure or a dimension of the spec (definition
    table order.asked)."""
    first = next(
        (i for i, m in enumerate(spec.measures) if m.overall is None and m.labels is None), 0
    )
    ranked = spec.top.measure if spec.top else first
    asked = spec.sort.by if spec.sort else []
    by_measure = spec.sort.by_measures if spec.sort else []
    for measure in (ranked, *by_measure):
        if spec.measures and not 0 <= measure < len(spec.measures):
            raise ResolveError("order.index", measure=measure)
    if by_measure and not spec.measures:
        raise ResolveError("top.no_measure")
    for key in asked:
        if key.dimension is not None and not 0 <= key.dimension < len(spec.dimensions):
            raise ResolveError("order.dimension", dimension=key.dimension)
    return ranked, tuple(BoundOrder(k.measure, k.dimension, k.turned) for k in asked)


def _top_per_group(spec: QuerySpec) -> BoundTopPerGroup | None:
    top = spec.top_per_group
    if top is None:
        return None
    if not 0 <= top.dimension < len(spec.dimensions) or not 0 <= top.measure < len(spec.measures):
        raise ResolveError("top_per_group.index", dimension=top.dimension, measure=top.measure)
    return BoundTopPerGroup(dimension=top.dimension, n=top.n, measure=top.measure)


def listed(kind: str) -> bool:
    """A column type whose values a list joins as each engine writes them alike: text, whole
    numbers, days and true/false (a fraction's, a decimal's or a time's text is the
    engine's own: Trino writes 1.5E0, a decimal's scale and a time's milliseconds)."""
    base = kind.lower().split("(")[0].strip()
    return base.startswith(("varchar", "char")) or base in _LISTED


_LISTED = frozenset(
    {"string", "text", "tinyint", "smallint", "int", "integer", "bigint", "date", "boolean"}
)


def figure_kind(m: BoundMeasure) -> str:
    """`number`, the type of the row's value a first, last, minimum or maximum picks, or
    `list`: values joined, which compare with nothing."""
    if m.agg == "list":
        return "list"
    plain = m.divided_by is None and m.gap is None and m.between is None
    if plain and m.agg in ("min", "max", "first", "last") and m.target is not None:
        return "number" if is_number(m.target.type) else m.target.type.lower()
    return "number"


def _compare(spec: QuerySpec, measures: Iterable[BoundMeasure]) -> tuple[BoundCompare, ...]:
    """Each comparison of a figure with a number or another figure of its kind."""
    kinds = {m.index: figure_kind(m) for m in measures}
    return tuple(
        figure_compared(spec, kinds, c, f"compare[{i}]") for i, c in enumerate(spec.compare)
    )
