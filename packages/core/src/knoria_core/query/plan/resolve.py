"""resolve: QuerySpec + KnowledgeSnapshot -> BoundSpec (COMPILER-DESIGN.md §2.1).

Every name becomes a knowledge object; what the knowledge does not bind to one thing is
a coded ResolveError, never a guess. A measure's time dimension is its metric's own
date, else the date the period is named on, else the time bucket of its table, else a
snapshot's day, else the table's one date: a dated partition is the meaning of a period
only when the table has no other date. Joins are followed by evidence: the shortest
chain whose weakest join found most of its parents; two alike are asked about.

The shapes the plan does not compute yet are refused here, before anything is bound
(`plan.unplanned`, naming the field).
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel

from knoria_core.knowledge.days import earliest_day, newest_day
from knoria_core.knowledge.model import (
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from knoria_core.knowledge.sql import (
    NUMBER_AGGREGATIONS,
    Inherited,
    JoinDayMismatch,
    aligned_days,
    date_form,
    entity_rules,
    is_number,
    row_rules,
    rule_only,
)
from knoria_core.query.over_columns import as_inner_columns
from knoria_core.query.plan.bound import (
    Additivity,
    Aggregation,
    BoundBetween,
    BoundCodeSet,
    BoundColumn,
    BoundCompare,
    BoundDerived,
    BoundDimension,
    BoundGap,
    BoundJoin,
    BoundLater,
    BoundMeasure,
    BoundPeriod,
    BoundPoint,
    BoundPredicate,
    BoundRowsIn,
    BoundRule,
    BoundSpan,
    BoundSpec,
    BoundStep,
    BoundTable,
    BoundTopPerGroup,
    BoundWindow,
    DateForm,
    JoinEvidence,
    OwnRule,
    ParentRule,
    Shift,
    SpecPath,
    TimedMeasure,
    TimelessMeasure,
)
from knoria_core.query.plan.errors import PlanRefusal, ResolveError, Unsupported
from knoria_core.query.plan.periods import (
    bucket_start,
    check_quote,
    relative_days,
    shifted_bucket,
    shifted_period,
)
from knoria_core.query.spec import (
    Between,
    ColumnRef,
    Condition,
    Derived,
    Dimension,
    Measure,
    Period,
    QuerySpec,
    RelativePeriod,
    RowsIn,
    Window,
)
from knoria_core.query.sticky import conditions as sticky_conditions
from knoria_core.query.sticky import problems as reading_problems
from knoria_core.query.sticky import sticky_values
from knoria_core.query.subjects import (
    Untied,
    counted_columns,
    own_key,
    own_rows_ask_nothing,
    tie,
)
from knoria_core.query.windows import degenerate, said

# The fields a QuerySpec carries about its answer, not what it computes: no plan node
# consumes them (I1 leaves them out).
ANSWER_FIELDS = frozenset(
    {"answerable", "reason", "chat", "unsupported", "used_terms", "assumed_terms", "clarify"}
)

# The whole question a part of a drill-across is of, and the tables its figures count.
Reading = tuple[QuerySpec, frozenset[str]]

# Chains of joins looked at, at most, to choose one.
_MOST_CHAINS = 64

_NUMERIC = re.compile(r"^(tinyint|smallint|int|integer|bigint|float|real|double|decimal)")

_VALUE_LISTS = frozenset({"=", "!=", "in", "not in", "between"})
_ONE_VALUE = frozenset({">", ">=", "<", "<=", "like", "not like"})
_EMPTY_LIST = frozenset({"=", "!=", "in", "not in"})


# ======================================================================================
# What a spec sets (I1) and the shapes not planned yet
# ======================================================================================


def set_fields(spec: QuerySpec) -> frozenset[SpecPath]:
    """The paths of every field the spec sets to other than its default, down to the
    leaves: what the plan's nodes must consume."""
    found: set[SpecPath] = set()

    def walk(model: BaseModel, prefix: str) -> None:
        for name, info in type(model).model_fields.items():
            if not prefix and name in ANSWER_FIELDS:
                continue
            value = getattr(model, name)
            if value == info.get_default(call_default_factory=True):
                continue
            path = f"{prefix}{name}"
            if isinstance(value, BaseModel):
                walk(value, f"{path}.")
            elif isinstance(value, list) and value and isinstance(value[0], BaseModel):
                for i, inner in enumerate(value):
                    walk(inner, f"{path}[{i}].")
            else:
                found.add(path)

    walk(spec, "")
    return frozenset(found)


# The fields a derived figure does not take: they are its base measure's (D17).
_NOT_DERIVED = (
    "metric",
    "aggregation",
    "table",
    "column",
    "by",
    "filters",
    "rows_in",
    "gap",
    "between",
    "window",
    "period_shift",
    "divide_by",
)


def _as_counted(snapshot: KnowledgeSnapshot, base: Measure, name: str) -> object:
    """A base measure's field as it is counted: a metric's own table, aggregation and
    column where the measure names the metric and not them."""
    value = getattr(base, name)
    if value or base.metric is None:
        return value
    metric = next((x for x in snapshot.metrics if x.id == base.metric), None)
    if metric is None:
        return value
    own = {"table": metric.table, "aggregation": metric.aggregation, "column": metric.target_column}
    return own.get(name, value)


def _unplanned(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> None:
    if spec.during:
        raise Unsupported("plan.unplanned", field="during")
    for m in spec.measures:
        if m.derive is not None:
            # The base's own fields written again on its derivation are the same words
            # twice (2 pins, phase 1 = gold): read once; any other is a contradiction. Its
            # fields as counted: a metric's own table written on its ratio is its table
            # (2026-10-06, avg_sessions_per_player_by_game, phase 1's reading).
            base = spec.measures[m.derive.of] if 0 <= m.derive.of < len(spec.measures) else None
            extra = [
                name
                for name in _NOT_DERIVED
                if getattr(m, name)
                and (base is None or _as_counted(snapshot, base, name) != getattr(m, name))
            ]
            if extra:
                raise ResolveError("derive.fields", measure=m.label, fields=", ".join(extra))
            continue
        if m.gap is not None and m.between is not None:
            raise ResolveError("gap.between", measure=m.label)


# ======================================================================================
# Tables, columns and joins
# ======================================================================================


def bound_table(table: TableKnowledge) -> BoundTable:
    return BoundTable(
        id=table.id,
        database=table.database,
        name=table.name,
        role=table.role,
        label=table.label,
        partition_keys=tuple(table.temporal_partition_keys),
        latest=tuple(table.latest_partition.items()),
        newest=newest_day(table),
        knowledge=table,
        earliest=earliest_day(table),
    )


def _is_time(column: ColumnKnowledge) -> bool:
    return column.role == "time" or column.type.lower().startswith(("date", "timestamp"))


def _form(table: TableKnowledge, column: ColumnKnowledge) -> DateForm | None:
    """How a text date writes days (knowledge/sql.py date_form, one measurement)."""
    return date_form(table, column)  # type: ignore[return-value]


def _nullable(table: TableKnowledge, column: ColumnKnowledge) -> bool:
    """Rows may hold no value: any column but a dated partition or a verified key's.
    (The knowledge measures no NULL share yet: unknown is nullable.)"""
    if column.partition_key or column.name in table.temporal_partition_keys:
        return False
    return not (table.key_verified and column.name in table.key_columns)


def bound_column(
    table: TableKnowledge,
    name: str,
    via: tuple[BoundJoin, ...] = (),
    known: ColumnKnowledge | None = None,
) -> BoundColumn:
    column = known or next((c for c in table.columns if c.name == name), None)
    if column is None:
        raise ResolveError("column.unknown", table=table.id, column=name)
    return BoundColumn(
        table=via[-1].parent if via else bound_table(table),
        name=column.name,
        type=column.type,
        label=column.label or column.name,
        form=_form(table, column),
        nullable=_nullable(table, column),
        partition_key=column.partition_key or column.name in table.temporal_partition_keys,
        via=via,
    )


def _bound_join(
    snapshot: KnowledgeSnapshot,
    join: JoinKnowledge,
    beaten: Iterable[str] = (),
    parent: TableKnowledge | None = None,
) -> BoundJoin:
    parent_table = parent or snapshot.table(join.parent_table)
    types = {c.name: c.type for c in parent_table.columns}
    if join.aligned_on:
        # Two days not written alike meet no row: refused with a code, never unjoined.
        child_table = next((t for t in snapshot.tables if t.id == join.child_table), None)
        try:
            if child_table is None:
                raise JoinDayMismatch(join, None, None)
            aligned_days(join, child_table, parent_table)
        except JoinDayMismatch as error:
            raise ResolveError(
                "join.day_form", join=join.id, child=error.child or "?", parent=error.parent or "?"
            ) from error
    return BoundJoin(
        id=join.id,
        child=join.child_table,
        parent=bound_table(parent_table),
        pairs=tuple((child, parent_column) for child, parent_column in join.pairs),
        parent_conditions=tuple((c, v, types.get(c, "string")) for c, v in join.parent_conditions),
        aligned_on=(join.aligned_on[0], join.aligned_on[1]) if join.aligned_on else None,
        evidence=JoinEvidence(
            cardinality=join.cardinality,
            coverage=join.coverage,
            parent_unique=join.parent_unique,
            inner_safe=join.inner_safe,
            beaten=tuple(beaten),
        ),
    )


def _followed(join: JoinKnowledge) -> bool:
    """An N:1 join whose parent was not measured to repeat its key."""
    return join.cardinality in ("N:1", "1:1") and join.parent_unique is not False


def _chain_text(start: str, chain: list[JoinKnowledge]) -> str:
    return " → ".join(
        [start, *(f"{j.parent_table}({'+'.join(c for c, _ in j.pairs)})" for j in chain)]
    )


def join_path(snapshot: KnowledgeSnapshot, start: str, goal: str) -> tuple[BoundJoin, ...]:
    """The chain of N:1 joins from `start` to `goal`: the shortest, and among those the
    one whose weakest join was measured strongest. Two alike: path.ambiguous."""
    if start == goal:
        return ()
    outgoing: dict[str, list[JoinKnowledge]] = {}
    for join in snapshot.joins:
        if _followed(join):
            outgoing.setdefault(join.child_table, []).append(join)
    distance = {start: 0}
    arriving: dict[str, list[JoinKnowledge]] = {}
    frontier = [start]
    while frontier and goal not in distance:
        reached: list[str] = []
        for table in frontier:
            for join in outgoing.get(table, []):
                parent = join.parent_table
                if parent not in distance:
                    distance[parent] = distance[table] + 1
                    reached.append(parent)
                if distance[parent] == distance[table] + 1:
                    arriving.setdefault(parent, []).append(join)
        frontier = reached
    if goal not in distance:
        raise ResolveError("path.none", start=start, goal=goal)

    def chains(table: str) -> list[list[JoinKnowledge]]:
        if table == start:
            return [[]]
        found = []
        for join in arriving.get(table, []):
            for chain in chains(join.child_table):
                found.append([*chain, join])
                if len(found) > _MOST_CHAINS:
                    return found
        return found

    def strength(chain: list[JoinKnowledge]) -> float:
        return min((j.coverage or 0.0) for j in chain)

    ranked = sorted(chains(goal), key=strength, reverse=True)
    best = [c for c in ranked if strength(c) == strength(ranked[0])]
    if len(best) > 1:
        raise ResolveError(
            "path.ambiguous",
            start=start,
            goal=goal,
            chains=", ".join(_chain_text(start, c) for c in best[:4]),
            hint="",
        )
    beaten = [_chain_text(start, c) for c in ranked if c is not best[0]]
    return tuple(_bound_join(snapshot, j, beaten if i == 0 else ()) for i, j in enumerate(best[0]))


def _table(snapshot: KnowledgeSnapshot, table_id: str) -> TableKnowledge:
    found = next((t for t in snapshot.tables if t.id == table_id), None)
    if found is None:
        raise ResolveError("table.unknown", table=table_id)
    return found


def _reached(snapshot: KnowledgeSnapshot, counted: str, table_id: str, column: str) -> BoundColumn:
    """`table_id`.`column` as read from a row of `counted`."""
    table = _table(snapshot, table_id)
    return bound_column(table, column, join_path(snapshot, counted, table_id))


# ======================================================================================
# Conditions
# ======================================================================================


def _typed_check(column: BoundColumn, value: str) -> None:
    kind = column.type.lower()
    try:
        if _NUMERIC.match(kind):
            float(value)
        elif kind.startswith("boolean"):
            if value.lower() not in ("true", "false"):
                raise ValueError(value)
        elif kind.startswith("date"):
            date.fromisoformat(value)
        elif kind.startswith("timestamp"):
            from datetime import datetime

            datetime.fromisoformat(value)
    except ValueError as error:
        raise ResolveError(
            "filter.value_type", value=value, column=column.name, type=column.type
        ) from error


def predicate(column: BoundColumn, op: str, value: str | list[str]) -> BoundPredicate:
    """A condition as §2.3 reads it, its values checked against the column's type."""
    if op in ("is null", "is not null"):
        return BoundPredicate(column, op, ())
    if isinstance(value, list):
        if op in _EMPTY_LIST and not value:
            raise ResolveError("filter.empty_list", column=column.name, op=op)
        if op not in _VALUE_LISTS:
            raise ResolveError("filter.one_value", column=column.name, op=op)
        values = tuple(value)
    else:
        values = (value,)
    if op == "between" and len(values) != 2:
        raise ResolveError("filter.between", column=column.name)
    if op in _ONE_VALUE and values == ("",):
        raise ResolveError("filter.no_value", column=column.name, op=op)
    if op not in ("like", "not like"):
        for v in values:
            _typed_check(column, v)
    return BoundPredicate(column, op, values)


def _condition(snapshot: KnowledgeSnapshot, counted: str, c: Condition) -> BoundPredicate:
    column = _reached(snapshot, counted, c.table, c.column)
    if c.code_set is not None:
        return _in_code_set(snapshot, counted, column, c)
    return predicate(column, c.op, c.value)


def _in_code_set(
    snapshot: KnowledgeSnapshot, counted: str, column: BoundColumn, c: Condition
) -> BoundPredicate:
    """The column's code in the code set (not in it), a member on the counted row's own
    day (정의 표 cond.code_set): its dated partition's (a snapshot's day), else its one
    time column's (an event's), else the dictionary's newest."""
    found = next((s for s in snapshot.code_sets if s.id == c.code_set), None)
    if found is None:
        raise ResolveError("filter.code_set_unknown", code_set=c.code_set)
    if c.op not in ("in", "not in") or c.value not in ("", []):
        raise ResolveError("filter.code_set_op", column=column.name, op=c.op)
    if f"{c.table}.{c.column}" not in found.columns:
        raise ResolveError(
            "filter.code_set_column", code_set=found.name, column=f"{c.table}.{c.column}"
        )
    dictionary = _table(snapshot, found.table)
    read = bound_table(dictionary)

    def of(name: str) -> BoundColumn:
        return bound_column(dictionary, name)

    counted_table = _table(snapshot, counted)
    times = [c.name for c in counted_table.columns if c.role == "time"]
    day = next(iter(counted_table.temporal_partition_keys), None) or (
        times[0] if len(times) == 1 else None
    )
    if found.valid is not None and day is None and read.newest is None:
        raise ResolveError("filter.code_set_day", code_set=found.name, table=counted)
    return BoundPredicate(
        column,
        c.op,
        (),
        BoundCodeSet(
            id=found.id,
            dictionary=read,
            code=of(found.code_column),
            key=tuple((of(k), v) for k, v in found.key),
            newest=tuple((of(k), v) for k, v in read.latest),
            rules=table_rules(snapshot, dictionary),
            valid=(of(found.valid[0]), of(found.valid[1])) if found.valid else None,
            day=bound_column(counted_table, day) if day else None,
        ),
    )


# ======================================================================================
# Rules (§2.3): a table's own, and its parents' through N:1 joins, transitively
# ======================================================================================


def table_rules(snapshot: KnowledgeSnapshot, table: TableKnowledge) -> tuple[BoundRule, ...]:
    """The table's rules as knowledge.sql's entity graph reads them for every path (phase
    1, the Direct catalog, Ontop): its own, and each ancestor entity's it inherits along
    a reference to that entity's key, the hidden ones (firewall.visible) worked out on the
    whole knowledge and applied all the same."""
    rules = row_rules(snapshot, table)
    own = tuple(
        OwnRule(bound_column(table, c.name, known=c), c.excludes_rows_when, hidden=hidden)
        for c, hidden in rules.own
        if c.excludes_rows_when is not None
    )
    return own + _inherited_rules(snapshot, rules.inherited)


@dataclass
class _Reached:
    """A parent the inherited rules read, and what is checked on its rows."""

    join: JoinKnowledge
    parent: TableKnowledge
    hidden: bool
    rules: list[BoundRule] = field(default_factory=list)
    further: dict[tuple[str, bool], _Reached] = field(default_factory=dict)


def _inherited_rules(
    snapshot: KnowledgeSnapshot, inherited: tuple[Inherited, ...]
) -> tuple[ParentRule, ...]:
    """Each ancestor entity's rule (Inherited), its chain's joins nested, and the rules
    whose chains begin alike checked under the same parent rows: each parent is read once
    (a subject's own rule and its owner's, one read of the subject)."""
    roots: dict[tuple[str, bool], _Reached] = {}
    for one in inherited:
        level, reached = roots, None
        for j in one.joins:
            reached = level.setdefault(
                (j.id, one.hidden), _Reached(j, one.table(j.parent_table), one.hidden)
            )
            level = reached.further
        assert reached is not None
        reached.rules += [r for r in _entity(snapshot, one, one.parent) if r not in reached.rules]

    def rule(reached: _Reached) -> ParentRule:
        return ParentRule(
            _bound_join(snapshot, reached.join, parent=reached.parent),
            (*reached.rules, *(rule(r) for r in reached.further.values())),
            hidden=reached.hidden,
        )

    return tuple(rule(r) for r in roots.values())


def _entity(
    snapshot: KnowledgeSnapshot, inherited: Inherited, table: TableKnowledge
) -> tuple[BoundRule, ...]:
    """What an ancestor entity checks on `table`'s row: its entity rules where it marks
    rows, and its partners (joined key to key) beside it."""
    hidden = inherited.hidden
    marked = table.id in {t.id for t in inherited.marks}
    flags = tuple(
        OwnRule(bound_column(table, c.name, known=c), c.excludes_rows_when, hidden=hidden)
        for c in (entity_rules(table) if marked else [])
        if c.excludes_rows_when is not None
    )
    partners = tuple(
        ParentRule(
            _bound_join(snapshot, j, parent=inherited.table(j.parent_table)),
            _entity(snapshot, inherited, inherited.table(j.parent_table)),
            hidden=hidden,
        )
        for j in inherited.partners
        if j.child_table == table.id
    )
    return (*flags, *partners)


# ======================================================================================
# Measures and their time (§2.1)
# ======================================================================================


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
    """A table's dates, its dated partition apart."""
    return [
        c.name
        for c in table.columns
        if _is_time(c) and not c.partition_key and c.name not in table.temporal_partition_keys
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
    if metric_time:
        return metric_time, []
    named = _period_column(spec)
    if named is not None and named.table == table.id:
        return named.column, []
    grained = sorted(
        {d.column for d in spec.dimensions if d.time_grain and d.table == table.id and d.column}
        & _time_columns(table)
    )
    if len(grained) == 1:
        return grained[0], []
    if grained:
        return None, grained
    if table.role == "snapshot" and table.temporal_partition_keys:
        return table.temporal_partition_keys[0], []
    dates = _own_dates(table)
    if len(dates) == 1:
        return dates[0], []
    if not dates:
        return (table.temporal_partition_keys[0] if table.temporal_partition_keys else None), []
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
) -> BoundMeasure:
    """`name`: its output's, when not m{index}; `divide`: False, its metric's denominator
    is another part's (read apart and divided after they meet)."""
    source = source or f"measures[{index}]"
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
        caveats = tuple(metric.unknowns)
    else:
        if not m.table or not m.aggregation:
            raise ResolveError("measure.incomplete", measure=m.label, hint="")
        table = _table(snapshot, m.table)
        aggregation = m.aggregation
        agg, column, metric_time = aggregation, m.column, None
        conditions, below, caveats = list(m.filters), m.divide_by if divide else None, ()
        metric_conditions = []
        if column is None and agg != "count" and m.gap is None and m.between is None:
            raise ResolveError("measure.needs_column", measure=m.label, aggregation=agg)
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
    target = bound_column(table, column) if column else None
    if agg in NUMBER_AGGREGATIONS and target is not None and not is_number(target.type):
        raise ResolveError(
            "measure.not_number",
            measure=m.label,
            aggregation=agg,
            column=target.name,
            column_label=target.label,
        )
    by = None
    if agg in ("first", "last"):
        # The value on the row of the smallest (largest) `by` (정의 표 agg.first_last).
        if not m.by or target is None:
            raise ResolveError("measure.by", measure=m.label, aggregation=agg)
        by = bound_column(table, m.by)
    filters = tuple(_condition(snapshot, table.id, c) for c in conditions)
    presences = (
        tuple(
            rows_in(snapshot, spec, table.id, r, f"{source}.rows_in[{j}]", reading)
            for j, r in enumerate(m.rows_in)
        )
        + tuple(
            _entered(snapshot, table.id, c, f"{source}.filters[{j}]")
            for j, c in enumerate(conditions)
            if c.reading == "entries"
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
        divided = _measure(
            snapshot, spec, index, Measure(label=f"{m.label}/"), period, metric=other, source=source
        )
    time, candidates = time_of(spec, table, metric_time)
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
        between=between,
        window=window,
        source=source,
        metric=metric.id if metric else None,
        metric_filters=metric_filters,
        own_date=bound_column(table, metric_time) if metric_time else None,
        caveats=caveats,
        divided_by=divided,
    )
    if time is not None:
        return TimedMeasure(time=bound_column(table, time), **common)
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


# ======================================================================================
# Breakdowns
# ======================================================================================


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
        if parent.role not in ("dictionary", "dimension"):
            continue
        name = parent.names.get(keys[d.column])
        if name:
            return bound_column(parent, name, (*column.via, _bound_join(snapshot, join)))
    keyed = d.column in table.key_columns or any(
        j.parent_table == d.table and d.column in dict(j.pairs).values() for j in snapshot.joins
    )
    own = table.names.get(d.column) if keyed else None
    return bound_column(table, own, column.via) if own else None


def _dimension(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    counted: str,
    i: int,
    d: Dimension,
    reading: Reading | None = None,
) -> BoundDimension:
    if d.rows_in is not None:
        if d.time_grain or d.fill or d.bins:
            # (A column written beside it is the subject's, read by the rows_in's tie.)
            raise ResolveError("rows_in.dimension_fields", dimension=d.label)
        found = rows_in(
            snapshot,
            spec,
            counted,
            d.rows_in.model_copy(update={"present": True}),
            f"dimensions[{i}]",
            reading,
        )
        return BoundDimension(
            i, d.label, found.mine[0], None, False, f"dimensions[{i}]", rows_in=found
        )
    if not d.column:
        raise ResolveError("column.unknown", table=d.table, column="")
    column = _reached(snapshot, counted, d.table, d.column)
    table = _table(snapshot, d.table)
    known = next(c for c in table.columns if c.name == d.column)
    source = f"dimensions[{i}]"
    if d.time_grain:
        if d.bins is not None:
            raise ResolveError("dimension.bins", dimension=d.label)
        if not _is_time(known):
            raise ResolveError("time.not_time", column=column.name, column_label=column.label)
        return BoundDimension(
            i, d.label, column, d.time_grain, d.table == counted, source, fill=d.fill
        )
    if d.fill:
        raise ResolveError("fill.no_time", dimension=d.label)
    if d.bins is not None:
        # A number's range among the edges (정의 표 dim.bins).
        if not d.bins or not _NUMERIC.match(known.type.lower()):
            raise ResolveError("dimension.bins", dimension=d.label)
        edges = tuple(sorted(set(d.bins)))
        return BoundDimension(i, d.label, column, None, False, source, bins=edges)
    name = None
    if known.code_domain is None:
        grouped = {x.column for x in spec.dimensions if x.table == d.table and x.column}
        name = _name_beside(snapshot, d, column, grouped)
    return BoundDimension(
        i, d.label, column, None, False, source, name=name, code_domain=known.code_domain
    )


# ======================================================================================
# The period (§2.1)
# ======================================================================================


def _covered_until(tables: list[TableKnowledge]) -> date | None:
    newest = [d for d in (newest_day(t) for t in tables) if d is not None]
    return min(newest) if newest else None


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
    covered = _covered_until(counted)
    if isinstance(asked, RelativePeriod):
        start, end = relative_days(asked, today)
        kind, relative = asked.relative, asked
    else:
        assert isinstance(asked, Period)
        check_quote(asked.quote, question)
        start, end, kind, relative = asked.start, asked.end, None, None
        if start > end:
            raise ResolveError("period.order", start=str(start), end=str(end))
    named = _named_column(snapshot, spec, [t.id for t in counted])
    firsts = [earliest_day(t) for t in counted]
    return BoundPeriod(
        start=start,
        end=end,
        asked=kind,
        clock=today,
        relative=relative,
        covered_until=covered,
        column=named,
        covered_from=max(firsts) if firsts and all(firsts) else None,  # type: ignore[type-var]
    )


def _named_column(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, counted: list[str]
) -> BoundColumn | None:
    """The date a period is named on: a date of the counted rows."""
    ref = spec.period.column if spec.period is not None else None
    if ref is None:
        return None
    if ref.table not in counted:
        raise ResolveError(
            "period.column_elsewhere",
            column=f"{ref.table}.{ref.column}",
            column_label=f"{ref.table}.{ref.column}",
        )
    table = _table(snapshot, ref.table)
    known = next((c for c in table.columns if c.name == ref.column), None)
    if known is None:
        raise ResolveError("column.unknown", table=ref.table, column=ref.column)
    if not (_is_time(known) or known.name in table.temporal_partition_keys):
        raise ResolveError(
            "period.column_not_time",
            column=known.name,
            column_label=known.label or known.name,
            dates=", ".join(sorted(_time_columns(table))),
        )
    return bound_column(table, ref.column)


def _counted(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[str]:
    """The tables the measures count rows of, in order (a spec of no measures: the
    table of its first breakdown)."""
    tables = [
        (_metric(snapshot, m.metric).table if m.metric else m.table) or "" for m in spec.measures
    ]
    found = list(dict.fromkeys(t for t in tables if t))
    if not found and not spec.measures and spec.dimensions:
        return [spec.dimensions[0].table]
    return found


def _period_column_used(
    spec: QuerySpec, period: BoundPeriod, measures: Sequence[BoundMeasure]
) -> None:
    """P1 (§2.3): a period named on a date is the time of the figures of its table; a
    metric counted by a date of its own would leave it unused, and is refused, naming
    that date, rather than counted by one and said to be by the other."""
    named = period.column
    if named is None or not measures:
        return
    everything = [*measures, *(m.divided_by for m in measures if m.divided_by)]
    for m in everything:
        own = m.own_date
        if own is not None and m.table.id == named.table.id and own.name != named.name:
            raise ResolveError(
                "period.column_unused",
                column=named.name,
                column_label=named.label,
                measure=m.label,
                own=own.label,
            )
    if not any(
        isinstance(m, TimedMeasure) and m.time.name == named.name and m.table.id == named.table.id
        for m in everything
    ):
        other = everything[0]
        its = other.time.label if isinstance(other, TimedMeasure) else "-"
        raise ResolveError(
            "period.column_unused",
            column=named.name,
            column_label=named.label,
            measure=other.label,
            own=its,
        )


# ======================================================================================
# resolve
# ======================================================================================


def resolve(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    *,
    today: date,
    question: str | None = None,
) -> BoundSpec:
    if not spec.answerable:
        raise ResolveError("answer.unanswerable", reason=spec.reason or "답할 수 없는 질문입니다.")
    if spec.parts:
        # Parts are a question split, never a figure's (answer._split): both at once is two
        # readings of one spec (2026-10-05, customer-018), refused by both compilers alike.
        raise ResolveError("spec.parts_answerable")
    _unplanned(snapshot, spec)
    for code, values in reading_problems(snapshot, spec):
        raise ResolveError(code, **values)
    _entries_placed(spec)
    if spec.funnel is not None:
        return _funnel(snapshot, spec, today, question)
    if not (spec.measures or spec.dimensions):
        raise ResolveError("answer.nothing")
    computed = [m.model_dump(exclude={"label"}) for m in spec.measures]
    if any(m in computed[:i] for i, m in enumerate(computed)):
        raise ResolveError("measure.duplicate")
    if (spec.top or spec.offset) and not spec.measures:
        raise ResolveError("top.no_measure")
    if spec.over is not None:
        return _over(snapshot, spec, today, question)
    counted_ids = _counted(snapshot, spec)
    if counted_ids:
        _named_column(snapshot, spec, counted_ids)
    if any(m.period_shift for m in spec.measures):
        # 정의 표 shift.period: a period to move, and no time bucket beside it.
        if spec.period is None:
            raise ResolveError("shift.period")
        if any(d.time_grain for d in spec.dimensions):
            raise ResolveError("shift.time_dimension")
    placed = _placed(snapshot, spec, counted_ids)
    if len(placed) > 1:
        return _met(snapshot, spec, placed, counted_ids, today, question)
    shift = next((key[2] for key in placed), None)
    if shift is not None:
        # Every figure moved alike: the question over the moved period.
        tables = [_table(snapshot, t) for t in counted_ids]
        moved = spec.model_copy(update={"period": _moved(snapshot, spec, tables, today, shift)})
        bound = _one(snapshot, moved, counted_ids, today, None)
        assert bound.period is not None
        return replace(
            bound, period=replace(bound.period, shift=shift), set_fields=set_fields(spec)
        )
    return _one(snapshot, spec, counted_ids, today, question)


def _moved(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    tables: list[TableKnowledge],
    today: date,
    shift: Shift,
) -> Period:
    """The question's period moved (정의 표 shift.period), as the days it is."""
    asked = _period(snapshot, spec, tables, today, None)
    assert asked is not None and spec.period is not None
    start, end = shifted_period(asked.start, asked.end, shift)
    return Period(start=start, end=end, column=spec.period.column)


def _one(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    counted_ids: list[str],
    today: date,
    question: str | None,
    figures: Sequence[Placed] | None = None,
    filter_paths: Sequence[int] | None = None,
    reading: Reading | None = None,
) -> BoundSpec:
    """A spec of one table (and one date its figures are bucketed by). `figures`: the
    part's measures with their places in the whole spec (a part of a drill-across);
    `filter_paths`: each condition's place in it."""
    period_asked = spec.period is not None
    if figures is None:
        figures = [Placed(i, m) for i, m in enumerate(spec.measures) if m.derive is None]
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
        )
        for f in figures
    )
    derived = _derived(spec)
    counted = [_table(snapshot, t) for t in counted_ids]
    base = counted_ids[0]
    dimensions = tuple(
        _dimension(snapshot, spec, base, i, d, reading) for i, d in enumerate(spec.dimensions)
    )
    paths = filter_paths if filter_paths is not None else range(len(spec.filters))
    filters = tuple(
        (f"filters[{i}]", _condition(snapshot, base, c))
        for i, c in zip(paths, spec.filters, strict=True)
    )
    period = _period(snapshot, spec, counted, today, question)
    presences = tuple(
        rows_in(snapshot, spec, base, r, f"rows_in[{i}]", reading)
        for i, r in enumerate(spec.rows_in)
    ) + tuple(
        _entered(snapshot, base, c, f"filters[{i}]")
        for i, c in zip(paths, spec.filters, strict=True)
        if c.reading == "entries"
    )
    named = frozenset(counted_columns(snapshot, spec, base))
    windows = tuple(
        _window(snapshot, base, w, f"windows[{i}]", named) for i, w in enumerate(spec.windows)
    )
    asked = [(p.other.id, p.subject.id, p.filters, p.later, p.span, p.present) for p in presences]
    if any((*a[:5], not a[5]) in asked for a in asked):
        raise ResolveError("rows_in.opposite")
    for p in [*presences, *(r for m in measures for r in m.rows_in)]:
        _next_period_held(p, period)
    if period is not None:
        _period_column_used(spec, period, measures)
        if not measures:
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
            if period.column is None:
                period = replace(period, column=bound_column(counted[0], time))
    return BoundSpec(
        tables=tuple(bound_table(t) for t in counted),
        measures=measures,
        dimensions=dimensions,
        filters=filters,
        period=period,
        rules=_rules_read(snapshot, counted, presences, measures, dimensions, windows),
        top=spec.top.n if spec.top else None,
        lowest=bool(spec.top and spec.top.lowest),
        offset=spec.offset,
        set_fields=set_fields(spec),
        derived=derived,
        top_per_group=_top_per_group(spec),
        compare=_compare(spec, measures),
        rows_in=presences,
        windows=windows,
    )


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
    entries of rows the question does not count."""
    placed = {id(c) for c in spec.filters} | {id(c) for m in spec.measures for c in m.filters}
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
    newest) could return nothing: refused, not answered as no one."""
    if p.later is None or period is None or p.other.newest is None:
        return
    start = shifted_bucket(bucket_start(period.start, p.later.grain), p.later.grain, p.later.after)
    if start > p.other.newest:
        raise ResolveError(
            "rows_in.not_yet",
            table=p.other.id,
            table_label=p.other.label or p.other.id,
            newest=str(p.other.newest),
            hint=" 그 다음 기간은 아직 없습니다. 끝난 기간으로 물어 주세요.",
        )


# ======================================================================================
# A funnel (D7): how many subjects reach each step, each after the one before
# ======================================================================================


def _written(table: str, conditions: Sequence[Condition]) -> tuple[str, frozenset[Any]]:
    """A step's rows as written alike (D7): `=` of a list and `in` the same, `!=` of a
    list and `not in`, one value a list of one, values in any order."""
    found = set()
    for c in conditions:
        op = c.op
        values: tuple[str, ...]
        if op in ("=", "in", "!=", "not in"):
            op = "in" if op in ("=", "in") else "not in"
            values = tuple(sorted(set(c.value if isinstance(c.value, list) else [c.value])))
        else:
            values = tuple(c.value) if isinstance(c.value, list) else (c.value,)
        found.add((c.table, c.column, op, values))
    return table, frozenset(found)


def _funnel(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, today: date, question: str | None
) -> BoundSpec:
    funnel = spec.funnel
    assert funnel is not None
    extra = [
        name
        for name, value in (
            ("measures", spec.measures),
            ("dimensions", spec.dimensions),
            ("rows_in", spec.rows_in),
            ("top", spec.top),
            ("top_per_group", spec.top_per_group),
            ("compare", spec.compare),
            ("offset", spec.offset),
        )
        if value
    ]
    if extra:
        raise ResolveError("funnel.fields", fields=", ".join(extra))
    steps = []
    written = []
    for i, s in enumerate(funnel.steps):
        table = _table(snapshot, s.table or funnel.table)
        subject = s.subject or funnel.subject
        time = s.time or (funnel.time if table.id == funnel.table else None)
        if time is None:
            raise ResolveError("funnel.step_time", step=s.label)
        for c in s.filters:
            if c.table != table.id:
                raise ResolveError("funnel.step_filter", step=s.label, table=table.id)
        written.append(_written(table.id, s.filters))
        steps.append(
            BoundStep(
                label=s.label,
                table=bound_table(table),
                subject=bound_column(table, subject),
                time=bound_column(table, time),
                filters=tuple(_condition(snapshot, table.id, c) for c in s.filters),
                again=tuple(j for j in range(i) if written[j] == written[i]),
                source=f"funnel.steps[{i}]",
            )
        )
    tables = list(dict.fromkeys(s.table.id for s in steps))
    for c in spec.filters:
        if c.table not in tables:
            raise ResolveError("funnel.filter_table", table=c.table)
    counted = [_table(snapshot, t) for t in tables]
    period = _period(snapshot, spec, counted, today, question)
    if period is not None and period.column is not None:
        named = period.column
        if not any(s.time.table.id == named.table.id and s.time.name == named.name for s in steps):
            raise ResolveError(
                "period.column_unused",
                column=named.name,
                column_label=named.label,
                measure="funnel",
                own=steps[0].time.label,
            )
    filters = tuple(
        (f"filters[{i}]", _condition(snapshot, c.table, c)) for i, c in enumerate(spec.filters)
    )
    return BoundSpec(
        tables=tuple(bound_table(t) for t in counted),
        measures=(),
        dimensions=(),
        filters=filters,
        period=period,
        rules=tuple((t.id, table_rules(snapshot, t)) for t in counted),
        top=None,
        lowest=False,
        offset=0,
        set_fields=set_fields(spec),
        steps=tuple(steps),
    )


# ======================================================================================
# A question over an inner one (정의 표 over.inner)
# ======================================================================================

_OVER_COLUMN = re.compile(r"^(d|m)(\d+)$")


def _inner_type(snapshot: KnowledgeSnapshot, inner: QuerySpec, column: str) -> str:
    """The type of an inner result's column, as the outer question reads it."""
    found = _OVER_COLUMN.match(column)
    assert found is not None
    index = int(found[2])
    if found[1] == "d":
        d = inner.dimensions[index]
        if d.time_grain:
            return "date"
        known = next((c for c in _table(snapshot, d.table).columns if c.name == d.column), None)
        return known.type if known else "string"
    m = inner.measures[index]
    agg: str | None
    table: str | None
    target: str | None
    if m.metric:
        metric = _metric(snapshot, m.metric)
        agg, table, target = metric.aggregation, metric.table, metric.target_column
    else:
        agg, table, target = m.aggregation, m.table, m.column
    if agg in ("count", "count_distinct"):
        return "bigint"
    if agg in ("min", "max", "first", "last") and table and target:
        # A row's own value (a first purchase's kind, a first day): its column's type, as
        # phase 1 reads it (compiler/over.py).
        known = next((c for c in _table(snapshot, table).columns if c.name == target), None)
        return known.type if known else "double"
    return "double"


def _of_two(d: Derived) -> bool:
    """A figure made of two others of the same group: their difference, sum, ratio or
    change from one to the other (no reading along time)."""
    return d.op in ("difference", "sum", "ratio") or (d.op == "change_rate" and d.other is not None)


def _over(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, today: date, question: str | None
) -> BoundSpec:
    """The inner query bound as a question of its own; the outer one bound over its rows,
    a table of the inner result's columns."""
    over = spec.over
    assert over is not None
    if not over.measures or any(m.derive for m in over.measures):
        raise ResolveError("over.measures")
    # Its outer columns read by their inner position, as phase 1 reads them (one function).
    spec = as_inner_columns(spec)
    if spec.rows_in or any(d.rows_in for d in spec.dimensions):
        raise Unsupported("plan.unplanned", field="rows_in")
    for i, m in enumerate(spec.measures):
        if m.rows_in or (m.derive is not None and not _of_two(m.derive)):
            # A figure read along time over an inner result: not yet planned.
            raise Unsupported("plan.unplanned", field=f"measures[{i}]")
        if m.derive is not None:
            continue  # of two outer figures in one group, planned as a table's (D20)
        if m.metric or not m.aggregation:
            raise ResolveError("over.aggregation", measure=m.label)
    if spec.period and over.period and spec.period != over.period:
        raise ResolveError("over.period")
    inner_spec = QuerySpec(
        answerable=True,
        measures=over.measures,
        dimensions=over.dimensions,
        filters=over.filters,
        period=over.period or spec.period,
        windows=over.windows,
        rows_in=over.rows_in,
    )
    inner = resolve(snapshot, inner_spec, today=today, question=question)
    names = [f"d{i}" for i in range(len(over.dimensions))] + [
        f"m{i}" for i in range(len(over.measures))
    ]
    # Every outer column is an inner position on "over" by now: misnamed_over_columns
    # refused any other name before planning, and as_inner_columns put them there.
    rows = TableKnowledge(
        id="over",
        source_id="",
        database="over",
        name="over",
        label="안쪽 결과",
        role="event",
        columns=[
            ColumnKnowledge(name=n, type=_inner_type(snapshot, inner_spec, n), role="dimension")
            for n in names
        ],
    )
    known = snapshot.model_copy(update={"tables": [*snapshot.tables, rows], "joins": []})
    outer = _one(
        known, spec.model_copy(update={"over": None, "period": None}), ["over"], today, None
    )
    return replace(outer, inner=inner, set_fields=set_fields(spec))


# ======================================================================================
# rows_in (§2.3, D8): whether a counted row's subject has rows in another table
# ======================================================================================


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
            "rows_in.subject", table=other, candidates=", ".join(error.entities) or "-"
        ) from error
    if found is None:
        raise ResolveError("rows_in.subject", table=other, candidates="-")
    return found.entity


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
    if len(found) != 1:
        raise ResolveError("rows_in.tie", table=table_id, subject=subject)
    pairs = sorted(found[0].pairs, key=lambda p: p[1])
    return [c for c, _ in pairs], [p for _, p in pairs]


def _rows_time(table: TableKnowledge) -> str | None:
    """The date another table's rows are read in the question's period by: a snapshot's
    day, else its one date (a dated partition only when it has no other)."""
    if table.role == "snapshot" and table.temporal_partition_keys:
        return table.temporal_partition_keys[0]
    dates = _own_dates(table)
    if len(dates) == 1:
        return dates[0]
    if not dates:
        return table.temporal_partition_keys[0] if table.temporal_partition_keys else None
    raise ResolveError(
        "time.ambiguous",
        table=table.id,
        table_label=table.label or table.id,
        candidates=", ".join(dates),
    )


def _read_as_series(other: TableKnowledge, whole: QuerySpec, figure_tables: frozenset[str]) -> bool:
    """With no period, whether the question reads the other table's every partition
    (D4): an event table the question's figures are counted from, read along a time
    bucket; or one whose dated partition a time bucket groups by."""
    key = other.temporal_partition_keys[0] if other.temporal_partition_keys else None
    if key is None:
        return False
    buckets = [d for d in whole.dimensions if d.time_grain and d.column]
    if other.id in figure_tables:
        if other.role != "snapshot" and any(d.table == other.id for d in buckets):
            return True
        time = _rows_time(other)
        along = {
            time if d.table != other.id else d.column
            for d in buckets
            if d.table == other.id or d.table in figure_tables
        }
        if along and other.role != "snapshot":
            return True
        return key in along
    return key in {d.column for d in buckets if d.table == other.id}


def rows_in(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    counted: str,
    r: RowsIn,
    source: SpecPath,
    reading: Reading | None = None,
) -> BoundRowsIn:
    """`reading`: the whole question and the tables its figures count, when `spec` is a
    part of a drill-across (else `spec` and its own table)."""
    other = _table(snapshot, r.table)
    for c in r.filters:
        if c.table != other.id:
            raise ResolveError("rows_in.filter_table", table=c.table, other=other.id)
    subject = _table(snapshot, r.subject) if r.subject else None
    named = frozenset(counted_columns(snapshot, spec, counted))
    subject_id = subject.id if subject else _subject_of(snapshot, counted, other.id, named)
    dated = bool(r.date) or r.start_days is not None or r.end_days is not None
    if own_rows_ask_nothing(counted, other.id, subject_id, dated):
        raise ResolveError("rows_in.tie", table=other.id, subject=subject_id)
    if counted == subject_id == other.id:
        # Its own rows of a later period (a retention): tied by its own key (D8).
        own = own_key(other)
        if own is None:
            raise ResolveError("rows_in.tie", table=other.id, subject=subject_id)
        mine = theirs = [own]
    elif counted == subject_id:
        theirs, keys = _tied(snapshot, other.id, subject_id, None)
        mine, _ = _tied(snapshot, counted, subject_id, keys)
    else:
        mine, keys = _tied(snapshot, counted, subject_id, None)
        theirs, _ = _tied(snapshot, other.id, subject_id, keys)
    counted_table = _table(snapshot, counted)
    later = span = None
    ranged = r.start_days is not None or r.end_days is not None
    if r.date or ranged:
        if not r.date or r.of is None:
            raise ResolveError("rows_in.of", table=other.id, table_label=other.label or other.id)
        date_column = bound_column(other, r.date)
        of = _reached(snapshot, counted, r.of.table, r.of.column)
        if ranged:
            if r.start_days is None or r.end_days is None or r.start_days >= r.end_days:
                raise ResolveError("rows_in.range", start=r.start_days, end=r.end_days)
            span = BoundSpan(date_column, of, r.start_days, r.end_days)
        else:
            later = BoundLater(date_column, of, r.grain, r.after)
    time = None
    if spec.period is not None and r.within == "question" and later is None and span is None:
        own_time = _rows_time(other)
        time = bound_column(other, own_time) if own_time else None
    whole, figure_tables = reading or (spec, frozenset(_counted(snapshot, spec)))
    series = spec.period is None and _read_as_series(other, whole, figure_tables)
    return BoundRowsIn(
        source=source,
        other=bound_table(other),
        subject=bound_table(_table(snapshot, subject_id)),
        mine=tuple(bound_column(counted_table, c) for c in mine),
        theirs=tuple(bound_column(other, c) for c in theirs),
        filters=tuple(_condition(snapshot, other.id, c) for c in r.filters),
        rules=table_rules(snapshot, other),
        present=r.present,
        within=r.within,
        time=time,
        later=later,
        span=span,
        series=series,
    )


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
) -> BoundPoint:
    """A date of each counted row (정의 표 point.pick): the column it reaches N:1 when
    nothing is picked or kept, else the earliest (latest) among the other table's rows of
    the row's subject, by that table's rules and the conditions, every partition read."""
    table_id, column = at
    table = _table(snapshot, table_id)
    bound_column(table, column)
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
            mine, _ = _tied(snapshot, counted, subject_id, keys)
        else:
            mine, keys = _tied(snapshot, counted, subject_id, None)
            theirs, _ = _tied(snapshot, table.id, subject_id, keys)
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
    """정의 표 between: its two dates picked earliest by default."""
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
    """정의 표 window: the row's own date reached N:1, its anchor picked latest by
    default."""
    code = degenerate(w)
    if code:
        # Rows it cannot tell apart (windows.py): refused in phase 1's words.
        raise ResolveError(code, text=said(code, w, source))
    if not _reaches(snapshot, counted, w.column.table):
        raise ResolveError(
            "window.unreachable",
            table=counted,
            table_label=snapshot.table(counted).label or counted,
            column=f"{w.column.table}.{w.column.column}",
            column_label=w.column.column,
        )
    own = _reached(snapshot, counted, w.column.table, w.column.column)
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
    )
    return BoundWindow(source, own, anchor, w.start_days, w.end_days)


# ======================================================================================
# Figures of several tables, or of several dates of one along a trend (drill-across)
# ======================================================================================


@dataclass(frozen=True)
class Placed:
    """A base measure as a part asks it: its place in the whole spec, its output's name
    (not m{index}: a ratio's side), and whether its denominator is read in the part."""

    index: int
    measure: Measure
    name: str = ""
    divide: bool = True


# (the table, the date its figures are bucketed by, the period's move: 정의 표 shift.period)
Part = tuple[str, str | None, Shift | None]


def _axis_dimension(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, counted: list[str]
) -> Dimension | None:
    """The time bucket of a counted table's date: the axis every figure is read along,
    each on its own date (§2.3, D12)."""
    for d in spec.dimensions:
        timed = d.time_grain and d.column and d.table in counted
        if timed and d.column in _time_columns(_table(snapshot, d.table)):
            return d
    return None


def _part_of(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    table_id: str,
    metric_time: str | None,
    axis: Dimension | None,
) -> tuple[str, str | None]:
    """Where a figure is aggregated: its table, and along a trend the date it is bucketed
    by: its metric's own date, else the trend's when of its table, else its own time."""
    if axis is None:
        return table_id, None
    if metric_time:
        return table_id, metric_time
    if axis.table == table_id:
        return table_id, axis.column
    table = _table(snapshot, table_id)
    time, candidates = time_of(spec, table, None)
    if time is None:
        if candidates:
            raise ResolveError(
                "time.ambiguous",
                table=table.id,
                table_label=table.label or table.id,
                candidates=", ".join(candidates),
            )
        raise ResolveError("period.no_time", measure="-", table=table.label or table.id)
    return table_id, time


def _placed(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, counted: list[str]
) -> dict[Part, list[Placed]]:
    """The parts the measures are aggregated in, in order; a ratio whose denominator is
    of another part is split into its two sides, each read in its own."""
    axis = _axis_dimension(snapshot, spec, counted)
    parts: dict[Part, list[Placed]] = {}
    for i, m in enumerate(spec.measures):
        if m.derive is not None:
            continue
        metric = _metric(snapshot, m.metric) if m.metric else None
        table = metric.table if metric else m.table
        if not table:
            raise ResolveError("measure.incomplete", measure=m.label, hint="")
        key = (
            *_part_of(snapshot, spec, table, metric.time_column if metric else None, axis),
            m.period_shift,
        )
        below_id = _denominator(snapshot, m, metric)
        if below_id is None:
            parts.setdefault(key, []).append(Placed(i, m))
            continue
        below = _metric(snapshot, below_id)
        other = (*_part_of(snapshot, spec, below.table, below.time_column, axis), m.period_shift)
        if other == key:
            parts.setdefault(key, []).append(Placed(i, m))
            continue
        parts.setdefault(key, []).append(Placed(i, m, name=f"m{i}_above", divide=False))
        denominator = Measure(metric=below.id, label=f"{m.label}/")
        parts.setdefault(other, []).append(Placed(i, denominator, name=f"m{i}_below"))
    return parts


def _read_as(
    snapshot: KnowledgeSnapshot, part: str, table: str, column: str
) -> tuple[str, str, tuple[str, str, int] | None] | None:
    """Where a part's table finds `table`.`column`: itself through its N:1 joins; a key
    of a parent the part reaches (a row's game is the game); or the other column of a
    shared axis the analysis measured, said so. None: nowhere."""
    if _reaches(snapshot, part, table):
        return table, column, None
    for join in snapshot.joins:
        pairs = dict(join.pairs)
        if (
            join.child_table == table
            and len(join.pairs) == 1
            and column in pairs
            and _reaches(snapshot, part, join.parent_table)
        ):
            return join.parent_table, pairs[column], None
    found = [
        (axis, other)
        for axis in snapshot.shared_axes
        if (other := axis.side(table, column)) and _reaches(snapshot, part, other[0])
    ]
    if not found:
        return None
    axis, other = max(found, key=lambda f: (f[1][1] == column, f[0].overlap, f[0].shared))
    return other[0], other[1], (f"{table}.{column}", f"{other[0]}.{other[1]}", axis.shared)


def _reaches(snapshot: KnowledgeSnapshot, start: str, goal: str) -> bool:
    try:
        join_path(snapshot, start, goal)
    except ResolveError as error:
        if error.code == "path.none":
            return False
        raise
    return True


def _part_spec(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    part: Part,
    figures: list[Placed],
    axis: Dimension | None,
    axes: list[tuple[str, str, int]],
    moved: Period | None = None,
) -> tuple[QuerySpec, list[int]]:
    """A part as a spec of its own: its measures, the breakdown read on its table (the
    trend along its own date), the conditions its rows reach, the period (named on
    another table's date: read on its own); what is made after the parts meet left out."""
    table, along, _ = part
    counted = _counted(snapshot, spec)
    own_dated = any(
        _metric(snapshot, f.measure.metric).time_column for f in figures if f.measure.metric
    )
    dimensions = []
    for d in spec.dimensions:
        if d.rows_in is not None:
            dimensions.append(d)  # each part ties its own rows to the subject
            continue
        if d is axis and along is not None:
            dimensions.append(d.model_copy(update={"table": table, "column": along}))
            continue
        timed = d.time_grain and d.column and d.table in counted
        if along is not None and timed and d.column in _time_columns(_table(snapshot, d.table)):
            # Every time bucket of a counted table's date reads each part on its own
            # date: its metric's, the bucket's when of its table, else its time (D12).
            column = d.column if d.table == table and not own_dated else along
            dimensions.append(d.model_copy(update={"table": table, "column": column}))
            continue
        found = _read_as(snapshot, table, d.table, d.column)
        if found is None:
            raise Unsupported(
                "across.unreachable",
                what=d.label,
                table=table,
                table_label=snapshot.table(table).label or table,
            )
        if found[2]:
            axes.append(found[2])
        dimensions.append(d.model_copy(update={"table": found[0], "column": found[1]}))
    filters, paths = [], []
    for i, c in enumerate(spec.filters):
        found = _read_as(snapshot, table, c.table, c.column)
        if found is None:
            raise Unsupported(
                "across.unreachable",
                what=f"{c.table}.{c.column}",
                table=table,
                table_label=snapshot.table(table).label or table,
            )
        if found[2]:
            axes.append(found[2])
        filters.append(c.model_copy(update={"table": found[0], "column": found[1]}))
        paths.append(i)
    period: Period | RelativePeriod | None = moved or spec.period
    if period is not None and period.column is not None and period.column.table != table:
        period = period.model_copy(update={"column": None})
    asked = spec.model_copy(
        update={
            "measures": [f.measure for f in figures],
            "dimensions": dimensions,
            "filters": filters,
            "period": period,
            "top": None,
            "offset": 0,
            "top_per_group": None,
            "compare": [],
        }
    )
    return asked, paths


def _met(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    placed: dict[Part, list[Placed]],
    counted: list[str],
    today: date,
    question: str | None,
) -> BoundSpec:
    """A spec whose figures are aggregated in several parts: each part bound as a spec of
    one table, the whole bound over them."""
    tables = [_table(snapshot, t) for t in counted]
    if len({t.source_id for t in tables}) > 1:
        raise Unsupported("across.sources", tables=", ".join(t.id for t in tables))
    axis = _axis_dimension(snapshot, spec, counted)
    axes: list[tuple[str, str, int]] = []
    parts = []
    reading = (spec, frozenset(counted))
    for key, figures in placed.items():
        shift = key[2]
        moved = _moved(snapshot, spec, tables, today, shift) if shift else None
        asked, paths = _part_spec(snapshot, spec, key, figures, axis, axes, moved)
        found = _one(
            snapshot, asked, [key[0]], today, None if moved else question, figures, paths, reading
        )
        if shift:
            assert found.period is not None
            found = replace(found, period=replace(found.period, shift=shift))
        parts.append(found)
    whole = parts[0]
    measures: dict[int, BoundMeasure] = {}
    for p in parts:
        for m in p.measures:
            if m.name.endswith("_below"):
                continue
            measures[m.index] = replace(m, name="")
    for p in parts:
        for m in p.measures:
            if m.name.endswith("_below"):
                # The whole's figure is the ratio of the two sides.
                measures[m.index] = replace(measures[m.index], divided_by=replace(m, name=""))
    period = _period(snapshot, spec, tables, today, question)
    dimensions = tuple(
        replace(d, column=bound_column(_table(snapshot, axis.table), axis.column))
        if axis is not None and d.index == spec.dimensions.index(axis)
        else d
        for d in whole.dimensions
    )
    return replace(
        whole,
        dimensions=dimensions,
        tables=tuple(bound_table(t) for t in tables),
        measures=tuple(measures[i] for i in sorted(measures)),
        period=period,
        rules=tuple(r for p in parts for r in p.rules),
        top=spec.top.n if spec.top else None,
        lowest=bool(spec.top and spec.top.lowest),
        offset=spec.offset,
        set_fields=set_fields(spec),
        derived=_derived(spec),
        top_per_group=_top_per_group(spec),
        compare=_compare(spec, measures.values()),
        parts=tuple(parts),
        axes=tuple(dict.fromkeys(axes)),
    )


# ======================================================================================
# Figures made after aggregating, and the groups kept (M2)
# ======================================================================================


def _derived(spec: QuerySpec) -> tuple[BoundDerived, ...]:
    """Each derived figure, of base measures: its fields checked (a derived figure's own
    conditions are refused in _unplanned)."""
    base = {i for i, m in enumerate(spec.measures) if m.derive is None}
    found = []
    for i, m in enumerate(spec.measures):
        d = m.derive
        if d is None:
            continue
        for ref in (d.of, d.other):
            if ref is not None and ref not in base:
                raise ResolveError("derive.of", measure=m.label, ref=ref)
        if d.op in ("difference", "sum", "ratio") and d.other is None:
            raise ResolveError("derive.two", measure=m.label, op=d.op)
        if d.op == "moving_average" and not (d.periods and d.periods >= 1):
            raise ResolveError("derive.periods", measure=m.label)
        within = d.within if d.op == "share" else None
        if within is not None and not 0 <= within < len(spec.dimensions):
            raise ResolveError("derive.within", measure=m.label, within=within)
        if within is not None and len(spec.dimensions) < 2:
            raise ResolveError("derive.within_whole", measure=m.label)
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
            )
        )
    if found and not base:
        raise ResolveError("answer.nothing")
    return tuple(found)


def _top_per_group(spec: QuerySpec) -> BoundTopPerGroup | None:
    top = spec.top_per_group
    if top is None:
        return None
    if not 0 <= top.dimension < len(spec.dimensions) or not 0 <= top.measure < len(spec.measures):
        raise ResolveError("top_per_group.index", dimension=top.dimension, measure=top.measure)
    return BoundTopPerGroup(dimension=top.dimension, n=top.n, measure=top.measure)


def figure_kind(m: BoundMeasure) -> str:
    """`number`, or the type of the row's value a first, last, minimum or maximum picks."""
    plain = m.divided_by is None and m.gap is None and m.between is None
    if plain and m.agg in ("min", "max", "first", "last") and m.target is not None:
        return "number" if is_number(m.target.type) else m.target.type.lower()
    return "number"


def _compare(spec: QuerySpec, measures: Iterable[BoundMeasure]) -> tuple[BoundCompare, ...]:
    """Each comparison of a figure with a number or another figure of its kind (Trino
    compares no date, text or boolean with a number: TYPE_MISMATCH)."""
    kinds = {m.index: figure_kind(m) for m in measures}
    found = []
    for i, c in enumerate(spec.compare):
        for ref in (c.measure, c.other):
            if ref is not None and not 0 <= ref < len(spec.measures):
                raise ResolveError("compare.index", measure=ref)
        if (c.other is None) == (c.value is None):
            raise ResolveError("compare.value")
        mine = kinds.get(c.measure, "number")
        theirs = kinds.get(c.other, "number") if c.other is not None else "number"
        if mine != theirs:
            other = spec.measures[c.other].label if c.other is not None else f"{c.value:g}"
            raise ResolveError(
                "compare.unlike", measure=spec.measures[c.measure].label, kind=mine, other=other
            )
        found.append(
            BoundCompare(
                measure=c.measure, op=c.op, other=c.other, value=c.value, source=f"compare[{i}]"
            )
        )
    return tuple(found)
