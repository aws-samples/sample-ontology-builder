"""The single-table shape: BoundSpec -> LogicalPlan, a pure function.

One counted table and the parents its columns are read through (N:1 joins); its rules,
the question's conditions and its period; the measures by the breakdown; ranked, cut and
shown. What the rows are read over is decided here once:

- the partitions: a period on the partition key is its own pruning; a period on another
  date reads every partition (a value is never changed by pruning); no period reads the
  newest partition, unless a time bucket of the table reads its series in full;
- a snapshot's days: newest, within the period, or each; a count reads one day per
  bucket (LastPer), never adds its days up;
- each figure's period is on its own time dimension: one row filter when they share it,
  each inside its own aggregate when they do not.
"""

from knoria_core.query.plan.bound import (
    BoundColumn,
    BoundDimension,
    BoundJoin,
    BoundMeasure,
    BoundPeriod,
    BoundSpec,
    TimedMeasure,
)
from knoria_core.query.plan.errors import Unsupported
from knoria_core.query.plan.nodes import (
    NOT_SNAPSHOT,
    AggMeasure,
    Aggregate,
    AnyInPeriod,
    DaySelection,
    Each,
    Empty,
    EveryPartition,
    Filter,
    GrainKey,
    InPeriod,
    JoinN1,
    LastPer,
    Limit,
    Newest,
    Output,
    Pin,
    Plan,
    Project,
    Ratio,
    Scan,
    Sort,
    SortKey,
    TimedAgg,
    TimelessAgg,
    TotalOrder,
    Within,
)
from knoria_core.query.plan.resolve import bound_column
from knoria_core.query.spec import ROWS_SHOWN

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


def sql_type(knowledge_type: str) -> str:
    kind = knowledge_type.lower()
    base = kind.split("(")[0].strip()
    if base in _SQL_TYPES:
        return _SQL_TYPES[base]
    if base.startswith(("varchar", "char")):
        return "VARCHAR"
    return knowledge_type.upper()


def _measure_type(m: BoundMeasure) -> str:
    if m.divided_by is not None or m.agg == "avg":
        return "DOUBLE"
    if m.agg in ("count", "count_distinct"):
        return "BIGINT"
    target = sql_type(m.target.type) if m.target else "BIGINT"
    if m.agg == "sum" and target in ("INTEGER", "SMALLINT", "TINYINT"):
        return "BIGINT"
    return target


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


def _chains(spec: BoundSpec, keys: list[GrainKey]) -> list[tuple[BoundJoin, ...]]:
    """Each chain of joins the plan reads through, and every chain before it, in the
    order they are first needed."""
    columns: list[BoundColumn] = [k.column for k in keys]
    for _, p in spec.filters:
        columns.append(p.column)
    for m in _figures(spec):
        columns += [p.column for p in (*m.metric_filters, *m.filters)]
        if m.target is not None:
            columns.append(m.target)
    found: list[tuple[BoundJoin, ...]] = []
    for c in columns:
        for n in range(1, len(c.via) + 1):
            chain = c.via[:n]
            if chain not in found:
                found.append(chain)
    return found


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


def _days(spec: BoundSpec, times: list[BoundColumn], keys: list[GrainKey]) -> DaySelection:
    table = spec.tables[0]
    day = table.day_key
    if day is None:
        return NOT_SNAPSHOT
    if spec.period is not None:
        if {t.name for t in times} == {day}:
            return Within(spec.period.start, spec.period.end)
        return Each()
    if any(k.grain and k.column.name == day and not k.column.via for k in keys):
        return Each()
    return Newest()


def _partition(
    spec: BoundSpec, scan: Scan, times: list[BoundColumn], keys: list[GrainKey]
) -> Filter | None:
    """The partitions read, said by a node: pinned, ranged by the period, or all."""
    table = scan.table
    if not table.partition_keys:
        return None
    key = table.partition_keys[0]
    period = spec.period
    if isinstance(scan.days, Within) or (period is not None and [t.name for t in times] == [key]):
        assert period is not None
        column = bound_column(table.knowledge, key)
        predicate = InPeriod(column, period.start, period.end)
        return Filter(
            input=scan, predicate=predicate, scope="partition", source=frozenset({"period"})
        )
    if period is not None:
        reason = "period_elsewhere"
    elif isinstance(scan.days, Each) or (
        table.day_key is None and any(k.grain and not k.column.via for k in keys)
    ):
        reason = "series"
    elif table.latest:
        values = tuple((bound_column(table.knowledge, k), v) for k, v in table.latest)
        return Filter(input=scan, predicate=Pin(table, values), scope="partition")
    else:
        reason = "no_newest"
    return Filter(input=scan, predicate=EveryPartition(table, reason), scope="partition")


def _empty(
    m: BoundMeasure, period: BoundPeriod | None, keys: list[GrainKey], axis: GrainKey | None
) -> Empty:
    """§2.3 empty values and 0, for an adding figure: 0 where the data covers its group,
    NULL where it does not."""
    if m.agg not in _ADDING:
        return Empty(covered=False)
    if axis is not None:
        snapshot_day = m.table.day_key is not None and axis.column.name == m.table.day_key
        until = period.covered_until if period is not None and not snapshot_day else None
        return Empty(bucket=axis.name, covered_until=until, dated=(axis.name,))
    dated = tuple(k.name for k in keys if k.grain)
    if period is not None and period.covered_until is not None:
        return Empty(covered=period.start <= period.covered_until, dated=dated)
    return Empty(dated=dated)


def _alone(spec: BoundSpec) -> bool:
    """One figure with no conditions of its own in the spec: its metric's filters are
    the rows it counts, a row filter (a group of none of its rows is no group)."""
    return (
        len(spec.measures) == 1
        and spec.measures[0].divided_by is None
        and not spec.measures[0].filters
    )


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
) -> AggMeasure:
    source = frozenset({m.source})
    empty = _empty(m, spec.period, keys, axis)
    own = m.filters if _alone(spec) else (*m.metric_filters, *m.filters)
    if not isinstance(m, TimedMeasure):
        return TimelessAgg(name=name, measure=m, own=own, empty=empty, shown=shown, source=source)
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
        source=source | ({"period"} if own_period else set()),
    )


def plan_single(spec: BoundSpec) -> Plan:
    table = spec.tables[0]
    figures = _figures(spec)
    keys: list[GrainKey] = []
    for d in spec.dimensions:
        keys.append(
            GrainKey(
                name=f"d{d.index}",
                label=d.label,
                column=_bucket_column(d, figures),
                grain=d.grain,
                dimension=d.index,
                source=frozenset({d.source}),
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
                )
            )
    axes = [k for k, d in zip(keys, _key_dimensions(spec, keys), strict=True) if d.axis]
    axis = axes[0] if axes else None
    times = _period_times(spec)
    days = _days(spec, times, keys)
    plan: Plan = Scan(
        table=table,
        days=days,
        source=frozenset({"period"}) if isinstance(days, Within) else frozenset(),
    )
    for chain in _chains(spec, keys):
        plan = JoinN1(input=plan, via=chain)
    partition = _partition(spec, Scan(table=table, days=days), times, keys)
    if partition is not None:
        plan = Filter(
            input=plan,
            predicate=partition.predicate,
            scope="partition",
            source=partition.source,
        )
    for rule in spec.rules_of(table.id):
        plan = Filter(input=plan, predicate=rule, scope="rule", hidden=rule.hidden)
    for path, predicate in spec.filters:
        plan = Filter(input=plan, predicate=predicate, scope="row", source=frozenset({path}))
    if _alone(spec):
        alone = spec.measures[0]
        for predicate in alone.metric_filters:
            plan = Filter(
                input=plan, predicate=predicate, scope="row", source=frozenset({alone.source})
            )
    partition_period = isinstance(partition.predicate, InPeriod) if partition else False
    apart = len(times) > 1
    if spec.period is not None and not partition_period:
        period = spec.period
        parts = tuple(InPeriod(t, period.start, period.end) for t in times)
        predicate = parts[0] if len(parts) == 1 else AnyInPeriod(parts)
        plan = Filter(input=plan, predicate=predicate, scope="row", source=frozenset({"period"}))
    measures: list[AggMeasure] = []
    outputs: list[Output] = []
    for k in keys:
        kind = "DATE" if k.grain else sql_type(k.column.type)
        outputs.append(
            Output(name=k.name, label=k.label, sql_type=kind, value=k.name, source=k.source)
        )
    for i, m in enumerate(spec.measures):
        measures.append(_agg(f"m{i}", m, spec, apart, days, keys, axis))
        value: str | Ratio = f"m{i}"
        if m.divided_by is not None:
            below = f"m{i}_below"
            measures.append(_agg(below, m.divided_by, spec, apart, days, keys, axis, shown=False))
            value = Ratio(f"m{i}", below)
        outputs.append(
            Output(
                name=f"m{i}",
                label=m.label,
                sql_type=_measure_type(m),
                value=value,
                source=frozenset({m.source}),
            )
        )
    grouped = Aggregate(input=plan, grain=tuple(keys), measures=tuple(measures))
    shown = Project(input=grouped, outputs=tuple(outputs))
    return _ordered(spec, shown, keys)


def _key_dimensions(spec: BoundSpec, keys: list[GrainKey]) -> list[BoundDimension]:
    by_index = {d.index: d for d in spec.dimensions}
    return [by_index[k.dimension] for k in keys]


def _ordered(spec: BoundSpec, shown: Project, keys: list[GrainKey]) -> Plan:
    """§D11 (T3): the first n asked are the first n by the first measure, shown in time
    order when the rows have a time bucket; without them a series keeps its newest rows,
    anything else its first by the first measure; ROWS_SHOWN at most, one row more read
    so that the answer knows it was cut."""
    grain = tuple(k.name for k in keys)
    ordered_by = next((k for k in keys if k.grain), None)
    rest = [k.name for k in keys if k is not ordered_by]
    read = ROWS_SHOWN + 1
    rank = SortKey("m0", desc=not spec.lowest, nulls_first=False) if spec.measures else None
    cut_source = frozenset({*(["top"] if spec.top else []), *(["offset"] if spec.offset else [])})
    if spec.top or spec.offset:
        assert rank is not None
        by_rank = Sort(input=shown, keys=TotalOrder((rank, *(SortKey(n) for n in grain)), grain))
        cut = Limit(input=by_rank, n=spec.top or read, offset=spec.offset, source=cut_source)
        if ordered_by is None:
            return cut
        in_time = (SortKey(ordered_by.name), *(SortKey(n) for n in rest))
        return Sort(input=cut, keys=TotalOrder(in_time, grain))
    if ordered_by is not None:
        names = [ordered_by.name, *rest]
        newest = Sort(
            input=shown,
            keys=TotalOrder(tuple(SortKey(n, desc=True, nulls_first=True) for n in names), grain),
        )
        cut = Limit(input=newest, n=read)
        return Sort(input=cut, keys=TotalOrder(tuple(SortKey(n) for n in names), grain))
    first = (rank,) if rank is not None else ()
    return Limit(
        input=Sort(input=shown, keys=TotalOrder((*first, *(SortKey(n) for n in grain)), grain)),
        n=read,
    )
