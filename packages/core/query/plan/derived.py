"""Figures made from aggregated ones: BoundSpec -> LogicalPlan, a pure function over the
single-table part, or over parts met on the breakdown (query-compiler.md).

The plan nodes preserve this order:

1. the part: rules and row conditions first, then the measures by the grain over the
   question's period; figures of several tables (or of several dates of one along a
   trend) are each a part of their own, met on the whole grain (Meet: drill-across), a
   group one part lacks 0 or NULL by the same rule as a bucket of none;
2. for a figure read back along time (the bucket before, the change from it, a moving
   average), the same part over the buckets before the period, the two combined (I3):
   the lookback is computation only (F3);
3. a calendar (TimeSpine) of every bucket for every group of the question's rows, where
   a figure of no rows is 0 when it adds up and the data covers the bucket, else NULL;
4. the figures read back (Window, I7), then the calendar trimmed to the question's
   buckets, then the totals so far of those; each bucket left is an answer row, filled
   or not (§2.3);
5. the figures of each answer row (a difference, a ratio, a sum, a change, a share of
   the rows' total), the first n of each group, the comparisons; then the rank and the
   cut (single.ordered). One made of others is made after them (derive.chain), and one that
   a figure read along time is made of on every bucket of the calendar, before step 4.

What does not add up is not added up again (I5): a share, a running total or a sum of a
figure that is no sum or count of rows is refused, and a snapshot's counts are not added
across its days.
"""

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from functools import reduce

from core.knowledge.days import covered_from, day_of
from core.knowledge.labels import a_name
from core.knowledge.model import TableKnowledge
from core.knowledge.sql import spine_range
from core.query.plan.bound import (
    BoundColumn,
    BoundCompare,
    BoundCondition,
    BoundDerived,
    BoundFigureCondition,
    BoundMeasure,
    BoundPredicate,
    BoundSpec,
    BoundTable,
    BoundTree,
    TimedMeasure,
)
from core.query.plan.date_parts import (
    EVERY_YEAR,
    asks_a_day_of,
    asks_days,
    by_part,
    day_conditions,
    days_kept_by,
    of_parts,
)
from core.query.plan.errors import Unsupported
from core.query.plan.lower_relations import COMPARED_UNKNOWN, LOOKBACK_ONLY
from core.query.plan.nodes import (
    AggMeasure,
    Aggregate,
    AnyInPeriod,
    Beside,
    Combine,
    Compared,
    Coverage,
    Derive,
    DerivedFigure,
    DeriveOp,
    FigureCondition,
    FigureTree,
    Filter,
    GrainKey,
    GroupLabels,
    InPeriod,
    Keep,
    Labelled,
    Meet,
    MetFigure,
    MetRatio,
    Observed,
    Output,
    Plan,
    Project,
    Rank,
    Relation,
    Roster,
    SpineAligned,
    SpineFigure,
    TimedAgg,
    TimeSpine,
    Trim,
    Window,
    WindowFigure,
    WindowOp,
    as_of_days,
    own_time_key,
    walk_own,
)
from core.query.plan.periods import (
    EVERY_DAY,
    Days,
    apart_days,
    bucket_last,
    bucket_start,
    buckets_off,
    days_kept,
    join_days,
    meet_days,
    shifted_bucket,
)
from core.query.plan.roster import roster_columns
from core.query.plan.single import (
    asked_ties,
    axis_of,
    beside_parts,
    ordered,
    own_figures,
    part,
    rows_of,
    sql_type,
    within_keys,
)
from core.query.readding import readds_snapshot_days
from core.query.snapshot_taken import taken_columns
from core.query.spec import FRACTION_PLACES

_ADDING = frozenset({"sum", "count", "count_distinct"})
_INTEGERS = frozenset({"TINYINT", "SMALLINT", "INTEGER", "BIGINT"})
_WHAT = {"share": "비중", "running_total": "누적", "sum": "합"}
_WINDOW_OPS: dict[str, WindowOp] = {
    "previous": "previous",
    "change_rate": "change_rate",
    "moving_average": "moving_average",
    "running_total": "running_total",
}
_ROW_OPS: dict[str, DeriveOp] = {
    "difference": "difference",
    "sum": "sum",
    "ratio": "ratio",
    "change_rate": "change_rate",
    "share": "share",
    "rank": "rank",
    "dense_rank": "dense_rank",
    "percent_rank": "percent_rank",
    "cume_dist": "cume_dist",
    "ntile": "ntile",
    "formula": "formula",
}


def made_after(spec: BoundSpec) -> bool:
    """The spec asks for figures made after aggregating, groups kept after, or figures
    aggregated apart and met."""
    return bool(
        spec.parts
        or spec.derived
        or spec.top_per_group
        or spec.compare
        # Every one of the things of the breakdown is a row (roster.every).
        or spec.roster
        # Each group labelled by its figures (measure.labels).
        or spec.labels
        # A figure over every row of the question is set beside the groups' (measure.overall).
        or any(m.overall for m in spec.measures)
        # A time-bucketed answer is read over a calendar of its periods (§2.3); a bucket of
        # an inner query's value is a breakdown of its rows, of no calendar (D9's own time).
        or any(d.fill or (d.grain and d.column.table.id != "over") for d in spec.dimensions)
    )


def _base(spec: BoundSpec) -> dict[int, BoundMeasure]:
    return {m.index: m for m in spec.measures}


def _labels(spec: BoundSpec) -> dict[int, str]:
    return {
        **{m.index: m.label for m in spec.measures},
        **{d.index: d.label for d in spec.derived},
        **{g.index: g.label for g in spec.labels},
    }


def _figure_node(c: BoundFigureCondition) -> FigureCondition:
    """A condition of a group's figures (measure.labels) as the plan compares them."""
    if isinstance(c, BoundCompare):
        other = f"m{c.other}" if c.other is not None else None
        return Compared(measure=f"m{c.measure}", op=c.op, other=other, value=c.value)
    return FigureTree(c.kind, tuple(_figure_node(x) for x in c.items))


@dataclass(frozen=True)
class _Aggregated:
    """What the figures made after aggregating are made from: one part, or parts met."""

    rows: Project | Meet
    keys: list[GrainKey]
    axis: GrainKey | None
    types: dict[str, str]
    # Each part: its spec (its own table's period and coverage) and its grain.
    parts: tuple[tuple[BoundSpec, list[GrainKey]], ...]

    def part_of(self, index: int) -> tuple[BoundSpec, list[GrainKey]]:
        """The part a base measure (its numerator, when split) is aggregated in."""
        for bound, keys in self.parts:
            if any(m.index == index and not m.name.endswith("_below") for m in bound.measures):
                return bound, keys
        return self.parts[0]


def _single(spec: BoundSpec, inner: bool = False) -> _Aggregated:
    question, keys = part(spec, inner=inner)
    return _Aggregated(
        rows=question,
        keys=keys,
        axis=axis_of(spec, keys),
        types={o.name: o.sql_type for o in question.outputs},
        parts=((own_figures(spec), keys),),
    )


def _first_beside(table: BoundTable, met: dict[str, TableKnowledge]) -> date | None:
    """With no period, the table's first day where the calendar it shares with the other
    figures' tables `met` may start before it (D6, knowledge/days.covered_from)."""
    return covered_from(table.knowledge, [t for i, t in met.items() if i != table.id])


def _tables_of(parts: Iterable[BoundSpec]) -> dict[str, TableKnowledge]:
    return {m.table.id: m.table.knowledge for bound in parts for m in bound.measures}


def _taken_on(spec: BoundSpec, m: BoundMeasure, axis: GrainKey) -> tuple[BoundCondition, ...]:
    """The conditions on the parts of a snapshot's day that a bucket holds a day of, for the
    figure to be read there (Coverage.kept): taken on another of its days, nothing is known of
    those asked."""
    return day_conditions(spec, m, daily=axis.grain == "day")


def _taken_alike(figures: Sequence[MetFigure | SpineFigure]) -> None:
    """The buckets a snapshot was taken in are found once, for all its figures: two that ask of
    different parts of its day (definition table date.part) are not read on one calendar yet."""
    kept: dict[str, tuple[BoundCondition, ...]] = {}
    for f in figures:
        taken = f.coverage.taken if f.coverage is not None else None
        if f.coverage is None or taken is None:
            continue
        if kept.setdefault(taken.table.id, f.coverage.kept) != f.coverage.kept:
            raise Unsupported("plan.unplanned", field="measures")


def _met_figures(
    bound: BoundSpec,
    shown: Project,
    axis: GrainKey | None,
    met: dict[str, TableKnowledge],
    reads_from: date | None = None,
) -> list[MetFigure]:
    """Each figure of a part as §2.3 reads it in a group the part holds no row of: the
    part's own coverage (its table's newest day and first partition, its period). The buckets
    read back before the period, from `reads_from`, may be before that first partition where
    the period is not."""
    grouped = shown.input
    assert isinstance(grouped, Aggregate)
    empties = {m.name: m.empty for m in grouped.measures}
    if axis is not None:
        # The part's own time bucket: its own date's.
        axis = next(k for k in grouped.grain if k.name == axis.name)
    found = []
    for m in bound.measures:
        name = bound.output_of(m)
        empty = empties[name]
        adds = m.agg in _ADDING and m.divided_by is None
        day = m.table.day_key
        if axis is not None and empty.bucket is not None:
            period = bound.period
            days = ((period.start, period.end),) if period is not None else ()
            since = empty.covered_from if period is not None else _first_beside(m.table, met)
            if period is not None and reads_from is not None:
                first = period.rows_held[1]
                since = first if first is not None and reads_from < first else None
            coverage = (
                Coverage(taken=axis.column, days=days, kept=_taken_on(bound, m, axis))
                if day is not None and axis.column.name == day and not axis.column.via
                else Coverage(until=empty.covered_until, since=since)
            )
            found.append(MetFigure(name=name, adds=adds, coverage=coverage, dated=(axis.name,)))
        else:
            found.append(MetFigure(name=name, adds=adds, covered=empty.covered, dated=empty.dated))
    return found


def _meet(
    spec: BoundSpec,
    parts: list[tuple[BoundSpec, Project | Combine]],
    keys: list[GrainKey],
    axis: GrainKey | None,
    reads_from: date | None = None,
) -> Meet:
    figures: list[MetFigure] = []
    met = _tables_of(b for b, _ in parts)
    for bound, rows in parts:
        question = rows.question if isinstance(rows, Combine) else rows
        figures += _met_figures(bound, question, axis, met, reads_from)
    _taken_alike(figures)
    ratios = tuple(
        MetRatio(name=f"m{m.index}", above=f"m{m.index}_above", below=f"m{m.index}_below")
        for m in spec.measures
        if any(x.name == f"m{m.index}_below" for b, _ in parts for x in b.measures)
    )
    # The tables of the parts met, a ratio's other table too (not only the question's own):
    # two are a meeting of tables (across.met), one a meeting of its own dates.
    tables = tuple(dict.fromkeys(t.label if a_name(t.label) else t.name for t in met.values()))
    return Meet(
        parts=tuple(rows for _, rows in parts),
        on=tuple(k.name for k in keys),
        axis=axis.name if axis is not None else None,
        figures=tuple(figures),
        ratios=ratios,
        tables=tables,
        breakdown=tuple(d.label for d in spec.dimensions),
        axes=spec.axes,
        shares=spec.shares,
        shifts=tuple(b.period.shift if b.period else None for b, _ in parts),
    )


def _across(spec: BoundSpec, inner: bool) -> _Aggregated:
    # An inner query's rows are the subjects its figures count (over.population): where each
    # has conditions of its own, those of each table that a figure of it counts, met.
    kept = inner and spec.counted_apart
    built = [(p, *part(p, inner=kept)) for p in spec.parts]
    first = built[0][2]
    names = [k.name for k in first]
    if any([k.name for k in keys] != names for _, _, keys in built):
        raise Unsupported("plan.unplanned", field="dimensions")
    wide = _met_as_whole([shown for _, shown, _ in built], names)
    if wide:
        built = [(p, _as_wide(shown, wide), keys) for p, shown, keys in built]
    axis = axis_of(built[0][0], first)
    types: dict[str, str] = {}
    for _, shown, _ in built:
        types.update({o.name: o.sql_type for o in shown.outputs})
    for m in spec.measures:
        if f"m{m.index}_below" in types:
            types[f"m{m.index}"] = "DOUBLE"
    rows = _meet(spec, [(p, shown) for p, shown, _ in built], first, axis)
    return _Aggregated(
        rows=rows,
        keys=first,
        axis=axis,
        types=types,
        parts=tuple((p, keys) for p, _, keys in built),
    )


def _met_as_whole(parts: Sequence[Project], names: Sequence[str]) -> frozenset[str]:
    """The keys the parts write as whole numbers of more than one width: met as the widest. Two
    of any other two types are not known to be one."""
    wide = set()
    for name in names:
        types = {o.sql_type for shown in parts for o in shown.outputs if o.name == name}
        if len(types) > 1:
            if not types <= _INTEGERS:
                raise Unsupported("plan.unplanned", field="dimensions")
            wide.add(name)
    return frozenset(wide)


def _as_wide(shown: Project, wide: frozenset[str]) -> Project:
    outputs = (replace(o, sql_type="BIGINT") if o.name in wide else o for o in shown.outputs)
    return replace(shown, outputs=tuple(outputs))


def _rostered(spec: BoundSpec, base: _Aggregated) -> Roster:
    """Definition table roster.every: the figures' groups met with every row of the table
    that registers the things they are by, a figure of a thing no row is counted for as
    §2.3 reads it where a part holds no row of a group (_met_figures), or of no value where
    the breakdown asks for it so."""
    roster = spec.roster
    assert roster is not None
    unplanned = Unsupported("plan.unplanned", field=min(roster.source))
    if any(k.grain or k.who for k in base.keys):
        # Which buckets a thing of no row has, or by which of two ids it is, is not said.
        raise unplanned
    columns = dict(roster_columns(roster))
    keys = tuple(replace(k, column=columns[k.name], source=roster.source) for k in base.keys)
    for k in keys:
        own, shown = sql_type(k.column.type), base.types[k.name]
        if own != shown and not {own, shown} <= _INTEGERS:
            raise unplanned  # a key of another kind: whether two are one is not known
    rows, *_ = rows_of(
        BoundSpec(
            tables=(roster.table,),
            measures=(),
            dimensions=(),
            filters=roster.filters,
            period=None,
            rules=((roster.table.id, roster.rules),),
            top=None,
            lowest=False,
            offset=0,
            set_fields=frozenset(),
        ),
        list(keys),
    )
    every = Project(
        input=Aggregate(input=rows, grain=keys, measures=(), source=roster.source),
        outputs=tuple(
            Output(
                name=k.name,
                label=k.label,
                sql_type=base.types[k.name],
                value=k.name,
                source=roster.source,
                role=k.output_role,
                of=f"d{k.dimension}" if k.output_role != "dimension" else None,
            )
            for k in keys
        ),
    )
    if isinstance(base.rows, Meet):
        sides = {x for r in base.rows.ratios for x in (r.above, r.below)}
        figures = [f for f in base.rows.figures if f.name not in sides]
        figures += [MetFigure(name=r.name, adds=False) for r in base.rows.ratios]
    else:
        figures = _met_figures(own_figures(spec), base.rows, None, _tables_of([spec]))
    if roster.blank:
        figures = [replace(f, adds=False) for f in figures]
    return Roster(
        input=base.rows,
        every=every,
        on=tuple(k.name for k in keys),
        figures=tuple(figures),
        blank=bool(roster.blank),
        source=roster.source | roster.blank,
    )


# ======================================================================================
# What is not computed, and what does not add up (I5)
# ======================================================================================


def _unplanned(spec: BoundSpec, base: _Aggregated, calendar: bool) -> None:
    """A figure read along time needs the table's own time bucket; a calendar over two
    time buckets, or over a date its figures are not counted by, is not planned yet."""
    along = [d for d in spec.derived if d.along_time]
    fill = [d for d in spec.dimensions if d.fill]
    keys, axis = base.keys, base.axis
    if axis is None:
        timed = [k for k in keys if k.grain]
        if along and timed:
            raise Unsupported("plan.unplanned", field=f"{along[0].source}.derive")
        if along:
            raise Unsupported("derive.no_time", measure=along[0].label)
        if fill:
            raise Unsupported("plan.unplanned", field=f"{fill[0].source}.fill")
        return
    if not calendar:
        return
    second = next((k for k in keys if k.grain and k is not axis), None)
    if second is not None:
        raise Unsupported("plan.unplanned", field=f"dimensions[{second.dimension}]")
    off = _off_own_time(base)
    if off is not None:
        raise Unsupported("plan.unplanned", field=f"{off.source}")


def _part_beside(base: _Aggregated) -> bool:
    """Whether a breakdown is by a part of the date of a figure's time bucket that tells its days
    apart (definition table date.part): which buckets hold a day of one of its groups, a calendar
    of every bucket for every group does not say."""
    axis = base.axis
    if axis is None:
        return False
    return any(
        by_part(d, k.column.table, {k.column.name})
        for bound, keys in base.parts
        for k in keys
        if k.name == axis.name and not k.column.via
        for d in bound.dimensions
        if d.index != axis.dimension
    )


def _off_own_time(base: _Aggregated) -> BoundMeasure | None:
    """A figure the time bucket is not the own date of (none: every figure is bucketed
    by its own date, and the calendar is of their data)."""
    axis = base.axis
    assert axis is not None
    for bound, part_keys in base.parts:
        along_on = next(k for k in part_keys if k.name == axis.name).column
        for m in [*bound.measures, *(m.divided_by for m in bound.measures if m.divided_by)]:
            if not isinstance(m, TimedMeasure) or m.time.name != along_on.name or m.time.via:
                return m
    return None


def _refuse_days_of_its_own(base: _Aggregated, axis: GrainKey) -> None:
    """Which buckets a snapshot was taken in on a day a figure's own conditions ask is read of a
    calendar (Coverage.kept): with none, a bucket of its other days alone would be a 0 never
    counted."""
    for bound, keys in base.parts:
        own = next(k for k in keys if k.name == axis.name)
        asked_of_all = replace(bound, filters=())
        for m in bound.measures:
            if own.column.name != m.table.day_key or own.column.via:
                continue
            for x in (m, m.divided_by):
                if x is not None and _taken_on(asked_of_all, x, own):
                    raise Unsupported("plan.unplanned", field=f"{m.source}.filters")


def _one_day_each(spec: BoundSpec, day_keys: list[GrainKey]) -> bool:
    """Whether each group of a snapshot's figure is of one of its days: a daily bucket
    of its day, else no period (the newest day) or a period of one day."""
    if day_keys:
        return day_keys[0].grain == "day"
    if spec.period is None:
        return not asks_days(spec)  # every day a part of its day says, else the newest
    return spec.period.start == spec.period.end


def _amounts(spec: BoundSpec, d: BoundDerived) -> list[BoundMeasure]:
    """The base measures the figures `d` adds up come to: each one's own, or those of the sums
    and differences it is made of. A sum adds two of its own row, and so what was so far or
    in the bucket before too; a share or a running total, whose rows are others too, does
    not: the bucket before of a group no row is of now is in no total. No other figure made
    of others is an amount (definition table derive.chain): it is not added up."""
    derived = {x.index: x for x in spec.derived}
    own_row = frozenset({"previous", "running_total"}) if d.op == "sum" else frozenset()
    found, seen, left = [], set[int](), [*reversed(d.reads)]
    measures = _base(spec)
    while left:
        if (place := left.pop()) in seen:
            continue
        seen.add(place)
        if (made := derived.get(place)) is None:
            found.append(measures[place])
        elif made.op in ("sum", "difference") or made.op in own_row:
            left += reversed(made.reads)
        else:
            said = {"measure": d.label, "of": made.label, "what": _WHAT[d.op]}
            raise Unsupported("derive.not_additive", **said)
    return found


def _refuse_readding(spec: BoundSpec, base: _Aggregated) -> None:
    """I5 (§3): a share, a running total or a sum reads only figures that add up across
    groups; a snapshot's (semi-additive along its day) are not added across its days, and
    its distinct subjects only where each group is of one day (phase 1's rule, H4)."""
    for d in spec.derived:
        if d.op not in _WHAT:
            continue
        for m in _amounts(spec, d):
            # Things counted once in each of two figures are fewer together (cond.one_row).
            again = m.once is not None and (m.once.mixed if d.op == "sum" else m.once.spread)
            kind = "non_additive" if m.divided_by is not None or again else m.additivity.kind
            said = {"measure": d.label, "of": m.label, "what": _WHAT[d.op]}
            # One group's value not known leaves what the groups come to unknown as well
            # (measure.when_missing); the sum of two figures of one group is empty with it.
            if kind == "non_additive" or (m.whole and d.op != "sum"):
                raise Unsupported("derive.not_additive", **said)
            if kind != "semi_additive":
                continue
            day = m.additivity.along
            bound, keys = base.part_of(m.index)
            if m.overall is not None:
                keys = [k for k in keys if k.dimension in m.overall.keeps]
            day_keys = [k for k in keys if k.grain and k.column.name == day and not k.column.via]
            axis = next((k for k in keys if base.axis and k.name == base.axis.name), None)
            where = {
                "table": m.table.id,
                "table_label": m.table.label or m.table.name,
                "hint": f" {_one_day_ways(spec, m.table, day, d.op)}",
            }
            parts = {x.index for x in bound.dimensions if day and by_part(x, m.table, {day})}
            by_day = [k for k in keys if k in day_keys or k.dimension in parts]
            sums = (d.op == "running_total" and axis is not None and axis in day_keys) or (
                d.op == "share" and any(k.dimension != d.within for k in by_day)
            )
            one_day = _one_day_each(bound, day_keys)
            if readds_snapshot_days(m.agg, one_day_each=one_day, sums_its_day=sums):
                raise Unsupported("derive.snapshot_days", **where, **said)


def _one_day_ways(spec: BoundSpec, table: BoundTable, day: str | None, op: str) -> str:
    """How a snapshot's figure is asked of one day at a time, said to the retry: a running
    total of subjects from each one's first day (over); a share of the period's last day,
    or of each day within it; a sum, of one day."""
    if op == "running_total":
        return "지금까지의 대상 수는 대상마다 첫 날을 구한 뒤(over) 그 날로 세세요."
    if op != "share":
        return "하루로 묻거나, 날짜를 일 단위 기준으로 넣어 그날 안에서 구하세요."
    by = [x.label for x in spec.dimensions if x.grain is None]
    last = (
        f"기간의 마지막 날({spec.period.end}) 하루로" if spec.period else "기간 없이 최신일 하루로"
    )
    named = next(
        (c.label or c.name for c in table.knowledge.columns if c.name == day), day or "기준일"
    )
    return (
        f"대신 (1) {last} 물어 그날의 {', '.join(by) or '전체'}별 비중을 구하거나, "
        f"(2) {named}을(를) 일 단위 기준으로도 넣어 날마다 그날 안의 비중(within)을 구하세요."
    )


# ======================================================================================
# The calendar and what is read along it
# ======================================================================================


def _lookback(spec: BoundSpec) -> int:
    """How many buckets before the question's the figures read back."""
    back = [
        (d.periods or 1) - 1 if d.op == "moving_average" else 1
        for d in spec.derived
        if d.reads_back
    ]
    return max(back, default=0)


def _spine_figures(
    base: _Aggregated, days_of: dict[int, tuple[tuple[date, date], ...]]
) -> tuple[SpineFigure, ...]:
    """Each figure on the calendar, covered by its own table's data: from its first
    partition to its newest day in its part's period, or a snapshot's days taken."""
    assert base.axis is not None
    figures = []
    figure_tables = _tables_of(b for b, _ in base.parts)
    for n, (bound, keys) in enumerate(base.parts):
        axis = next(k for k in keys if k.name == base.axis.name)
        period = bound.period
        days = days_of[n]
        until = period.covered_until if period is not None else None
        if period is not None and until is not None and until >= period.end:
            until = None  # the data covers every bucket asked
        since = period.covered_from if period is not None else None
        reads_from = days[0][0] if days else None
        if since is not None and reads_from is not None and reads_from >= since:
            since = None  # the data covers every bucket from the first read
        for m in bound.measures:
            snapshot_day = m.table.day_key is not None and axis.column.name == m.table.day_key
            first = since if period is not None else _first_beside(m.table, figure_tables)
            coverage = (
                Coverage(taken=axis.column, days=days, kept=_taken_on(bound, m, axis))
                if snapshot_day and not axis.column.via
                else Coverage(until=until, since=first)
            )
            figures.append(
                SpineFigure(
                    name=bound.output_of(m),
                    label=m.label,
                    adds=m.agg in _ADDING and m.divided_by is None,
                    coverage=coverage,
                    table=m.table,
                )
            )
    _taken_alike(figures)
    if isinstance(base.rows, Meet):
        # The met figures, a ratio of two parts' among them, are the calendar's.
        sides = {x for r in base.rows.ratios for x in (r.above, r.below)}
        met = {f.name: f for f in figures}
        figures = [f for f in figures if f.name not in sides]
        for r in base.rows.ratios:
            figures.append(replace(met[r.above], name=r.name, adds=False))
    return tuple(figures)


def _calendar(spec: BoundSpec, base: _Aggregated) -> tuple[Relation, tuple[str, ...]]:
    axis = base.axis
    assert axis is not None and axis.grain is not None
    grain = axis.grain
    period = spec.period
    back = _lookback(spec)
    along = [d for d in spec.derived if d.along_time]
    computed = _read_along(spec)
    reading = frozenset(d.source for d in along)
    filled = frozenset(f"{d.source}.fill" for d in spec.dimensions if d.fill)
    rows: Project | Combine | Meet = base.rows
    question_start = None
    start = end = None
    days_of: dict[int, tuple[tuple[date, date], ...]] = {n: () for n in range(len(base.parts))}
    # The calendar's days: the question's period where the figures' data covers it, or
    # the whole cover (knowledge.sql.spine_range, phase 1's too); the rows' own where a
    # first day was never measured, and said.
    counted = {m.table.id for bound, _ in base.parts for m in bound.measures}
    # The period bounds the calendar where each part counts it by the date it is
    # bucketed by; a period on another date leaves the buckets to the data's cover.
    axes = {
        (k.column.table.id, k.column.name)
        for _, keys in base.parts
        for k in keys
        if k.name == axis.name
    }
    dated = {(c.table.id, c.name) for c in _period_columns(base.rows)}
    bounded = spine_range(
        [t.knowledge for t in spec.tables if t.id in counted],
        (period.start, period.end) if period is not None and dated <= axes else None,
    )
    # An inner query's result has no first day to measure: its rows bound the calendar by
    # definition (phase 1's calendar_bounds), nothing left unmeasured to say.
    unmeasured = (
        ()
        if bounded.measured or spec.inner is not None
        else tuple(sorted(t.label or t.name for t in spec.tables if t.id in counted))
    )
    on_period = period is not None and dated <= axes
    if not on_period and bounded.start is not None and bounded.end is not None:
        start, end = bucket_start(bounded.start, grain), bucket_start(bounded.end, grain)
    if period is not None and on_period:
        assert bounded.start is not None and bounded.end is not None
        first = bucket_start(bounded.start, grain)
        start, end = first, bucket_start(bounded.end, grain)
        for n, (bound, _) in enumerate(base.parts):
            asked = bound.period or period
            days_of[n] = ((asked.start, asked.end),)
        if back:
            # The buckets before the question's, each counted as the same question asked
            # of that bucket; set before it, cut away once read.
            start = shifted_bucket(first, grain, -back)
            last = first - timedelta(days=1)
            source = frozenset(d.source for d in along if d.reads_back)
            combined: list[tuple[BoundSpec, Project | Combine]] = []
            for n, (bound, _) in enumerate(base.parts):
                asked = bound.period or period
                earlier, _ = part(replace(bound, period=replace(asked, start=start, end=last)))
                own = base.rows if isinstance(base.rows, Project) else base.rows.parts[n]
                assert isinstance(own, Project)
                combined.append((bound, Combine(parts=(own, earlier), source=source)))
                days_of[n] = ((start, last), *days_of[n])
            if isinstance(base.rows, Project):
                rows = combined[0][1]
            else:
                rows = _meet(spec, combined, base.keys, axis, reads_from=start)
            question_start = first
    if start is None and len(base.keys) > 1:
        # A calendar of the rows' own buckets is of the rows a figure counts; a figure's
        # own conditions keep the groups of the question's rows, whose buckets are more.
        conditioned = next(
            (m for m in _aggregated(base.rows) if m.own or m.presence or m.window), None
        )
        if conditioned is not None:
            raise Unsupported("plan.unplanned", field=f"{conditioned.measure.source}.filters")
    groups = tuple(k.name for k in base.keys if k is not axis)
    # A calendar of the rows (no first day measured, or none asked): a figure read back
    # from its first bucket reads the buckets before it, which no row holds and its data
    # may cover (§2.3 rule 3), laid first and cut away.
    before_rows = back if start is None else 0
    # With no period of its own date the measured days bound the calendar and no row: one of
    # another date than the one measured, or newer, is of a bucket outside it (definition
    # table spine.beyond).
    beyond = start is not None and not on_period
    days, off = _left_out(spec, axes, grain, (start, end), past=beyond and bool(back))
    spine = TimeSpine(
        input=rows,
        axis=axis.name,
        grain=grain,
        start=start,
        end=end,
        groups=groups,
        figures=_spine_figures(base, days_of),
        question_start=question_start,
        unmeasured=unmeasured,
        back_from_rows=before_rows,
        off=off,
        days=days,
        beyond=beyond,
        skipped=_off_calendar([c for _, c in spec.filters], axes, grain, None, None)
        if beyond
        else (),
        source=reading | filled,
    )
    rel: SpineAligned = spine
    for figures in _layers(computed):
        # On every bucket, those read back too: what is read along time below.
        rel = _derive(spec, rel, figures, ())
    back_figures = [_window_figure(spec, d) for d in along if d.reads_back]
    if back_figures:
        rel = Window(
            input=rel,
            figures=tuple(back_figures),
            source=frozenset(d.source for d in along if d.reads_back),
        )
    if question_start is not None or before_rows:
        rel = Trim(input=rel, start=question_start)
    observed = [d for d in spec.dimensions if d.observed]
    # What may be unknown in a bucket of rows: a sum, and a count its data does not cover there
    # (of the rows of another table, or of none that hold its conditions). Any other count's
    # total is the same either way.
    unknown = {b.output_of(m) for b, _ in base.parts for m in b.measures if m.agg == "sum"}
    unknown |= {f.name for f in spine.figures if f.coverage != Coverage()}
    running = [
        replace(
            _window_figure(spec, d),
            observed=bool(observed) and any(f"m{x}" in unknown for x in spec.comes_to(d.of)),
        )
        for d in along
        if d.op == "running_total"
    ]
    if running:
        rel = Window(
            input=rel,
            figures=tuple(running),
            source=frozenset(d.source for d in along if d.op == "running_total"),
        )
    # Every period of the question's is a calendar row (§2.3), read by every figure along
    # time; of them, the rows are those a group has rows in unless fill asks for every one
    # (empty.zero, 2026-12-08 user ruling).
    shown: Relation = rel
    if observed:
        shown = Observed(input=rel, source=frozenset(d.source for d in observed))
    carried = (
        *(LOOKBACK_ONLY if question_start is not None and groups else ()),
        *taken_columns(len(spine.taken)),
    )
    return shown, carried


# The most runs of buckets left out that are written out: more conditions in one WHERE are
# deeper than what reads it back goes.
RUNS_MOST = 400


def _left_out(
    spec: BoundSpec,
    axes: set[tuple[str, str]],
    grain: str,
    ends: tuple[date | None, date | None],
    *,
    past: bool,
) -> tuple[tuple[BoundCondition, ...], tuple[tuple[date, date], ...]]:
    """What the calendar leaves out (definition table spine.kept_days): what each of its days is
    asked (TimeSpine.days: the conditions on the parts of the date alone, of a calendar of days)
    and, by the other conditions, its runs of buckets no row can be of (TimeSpine.off). `past`: a
    figure counts back over buckets past the calendar's ends."""
    conditions = [c for _, c in spec.filters]
    days: tuple[BoundCondition, ...] = ()
    if grain == "day" and len(axes) == 1:
        days = tuple(c for c in conditions if of_parts(c, axes))
    others = [c for c in conditions if c not in days]
    # With no ends, or past them, which buckets hold no day asked is not known: none is one where
    # a bucket of any year holds one (the first of each month).
    open_ended = conditions if past else others if ends[0] is None else []
    if asks_a_day_of(open_ended, axes) and _off_calendar(open_ended, axes, grain, *EVERY_YEAR):
        raise Unsupported("plan.unplanned", field="filters")
    off = _off_calendar(others, axes, grain, *ends)
    if len(off) > RUNS_MOST:
        raise Unsupported("plan.unplanned", field="filters")
    return days, off


def _off_calendar(
    conditions: Iterable[BoundCondition],
    axes: set[tuple[str, str]],
    grain: str,
    start: date | None,
    end: date | None,
) -> tuple[tuple[date, date], ...]:
    """Definition table spine.kept_days: the buckets of the calendar no day the question's
    conditions on its own date keep is in. No row can be of them: laid, they were a 0 a
    figure never counted ("the 3 days before and after 5/24", read 5/21~5/27 with
    base_dt != 5/24, made 5/24 a row of 0). A condition of one figure, or on a date
    written in a form not said (a time, a text of either form), leaves every bucket."""
    if len(axes) != 1:
        return ()
    kept = EVERY_DAY
    ends = (start, bucket_last(end, grain) if end is not None else None)
    for f in conditions:
        kept = meet_days(kept, _days_of(f, axes, ends)[0])
    return buckets_off(kept, grain, start, end)


def _days_of(
    c: BoundCondition, axes: set[tuple[str, str]], ends: tuple[date | None, date | None]
) -> tuple[Days, Days]:
    """The days a row a condition keeps can be on (`may`), and those every row of the day is
    kept on (`must`), by its conditions on the question's own date (spine.kept_days): a
    condition on that date its days; any other, or a date of a form not said, every day
    may and none must; a group's its conditions' met (all_of), joined (any_of), or the
    complement of those any of them must, and must on the complement of those any may
    (none_of). One on a part of that date keeps the days it holds on (date_parts.py), looked for
    between the calendar's `ends`."""
    if isinstance(c, BoundTree):
        found = [_days_of(x, axes, ends) for x in c.items]
        may, must = [m for m, _ in found], [m for _, m in found]
        if c.kind == "all_of":
            return reduce(meet_days, may, EVERY_DAY), reduce(meet_days, must, EVERY_DAY)
        nothing: Days = ()
        either = reduce(join_days, may, nothing), reduce(join_days, must, nothing)
        if c.kind == "any_of":
            return either
        return apart_days(either[1]), apart_days(either[0])
    if isinstance(c, BoundPredicate) and (days := days_kept_by(c, axes, *ends)) is not None:
        return days, days if None not in ends else ()
    if (
        not isinstance(c, BoundPredicate)
        or c.code_set is not None
        or (c.column.table.id, c.column.name) not in axes
    ):
        return EVERY_DAY, ()
    written = _days_written(c.column, c.values)
    kept = days_kept(c.op, written) if written is not None else None
    return (kept, kept) if kept is not None else (EVERY_DAY, ())


def _days_written(column: BoundColumn, values: tuple[str, ...]) -> list[date] | None:
    """The days the values of a condition on `column` name, as the column compares them:
    a DATE's, a text's written in its own form (the rows' text is compared as text);
    None for another column or value."""
    form = "iso_date" if column.type.lower().startswith("date") else column.form
    if form not in ("iso_date", "compact_date"):
        return None
    days = []
    for v in values:
        found = day_of(v) if len(v) == (10 if form == "iso_date" else 8) else None
        if found is None:
            return None
        days.append(found)
    return days


def _window_figure(spec: BoundSpec, d: BoundDerived) -> WindowFigure:
    counted = spec.comes_to(d.of) if spec.made_from(d.of) else ()
    return WindowFigure(
        name=f"m{d.index}",
        op=_WINDOW_OPS[d.op],
        of=f"m{d.of}",
        periods=d.periods,
        counted=tuple(f"m{x}" for x in counted),
    )


def _read_along(spec: BoundSpec) -> tuple[BoundDerived, ...]:
    """The figures made of others that one read along time is made of: each computed on its row
    of base ones (resolve_fields._derived refuses any other)."""
    return spec.made_from(*(d.of for d in spec.derived if d.along_time))


def _layers(figures: Iterable[BoundDerived]) -> Iterator[list[BoundDerived]]:
    """`figures` made of others in the order they are made (definition table derive.chain): each
    after those of them it reads; the places among the rows when no figure of a row is left
    to make first, as they are of base figures alone (every figure of the rows is made, then
    each row placed by one)."""
    left = list(figures)
    while left:
        waiting = {d.index for d in left}
        ready = [d for d in left if not waiting.intersection(d.reads)]
        layer = [d for d in ready if not d.ranks] or ready
        yield layer
        left = [d for d in left if d not in layer]


def _derive(
    spec: BoundSpec, rel: Relation, figures: list[BoundDerived], grain: tuple[str, ...]
) -> Derive:
    return Derive(
        input=rel,
        figures=tuple(_row_figure(spec, d, grain) for d in figures),
        source=frozenset(d.source for d in figures),
    )


# ======================================================================================
# The plan
# ======================================================================================


def _type(d: BoundDerived, types: dict[str, str]) -> str:
    if d.ranks:
        return "DOUBLE" if d.op in FRACTION_PLACES else "BIGINT"
    of = types[f"m{d.of}"]
    if d.op == "previous":
        return of
    if d.op == "running_total":
        return "BIGINT" if of in _INTEGERS else of
    if d.op in ("difference", "sum"):
        assert d.other is not None
        other = types[f"m{d.other}"]
        if of in _INTEGERS and other in _INTEGERS:
            return "BIGINT"
        return of if of == other else "DOUBLE"
    return "DOUBLE"


def _row_figure(spec: BoundSpec, d: BoundDerived, grain: tuple[str, ...]) -> DerivedFigure:
    """A figure of each answer row: of two others, a share, a place (an ntile's ties
    split by the grain's keys), or a formula of several (derive.formula)."""
    return DerivedFigure(
        name=f"m{d.index}",
        op=_ROW_OPS[d.op],
        of=f"m{d.of}",
        other=None if d.op in ("share", "formula") or d.ranks else f"m{d.other}",
        within=within_keys(spec, d),
        lowest=d.lowest if d.ranks else None,
        buckets=d.buckets if d.op == "ntile" else None,
        ties=grain if d.op == "ntile" else (),
        formula=d.formula,
    )


def _beside(
    spec: BoundSpec,
    rel: Relation,
    keys: list[GrainKey],
    calendar: GrainKey | None,
    types: dict[str, str],
) -> tuple[Relation, dict[str, str]]:
    """Definition table measure.overall: each figure over every row of the question (or of
    each group of the dimensions it keeps) set beside every answer row, before any figure
    is made of it or a group kept by it. Over a calendar, a bucket of no row holds none
    of its own, and so does a group of registered things none of which a row is counted for
    (roster.every): a figure kept within each such group is not planned over them yet."""
    for other in beside_parts(spec, keys):
        grouped = other.input
        assert isinstance(grouped, Aggregate)
        on = tuple(k.name for k in grouped.grain)
        if (calendar is not None and calendar.name in on) or (spec.roster is not None and on):
            raise Unsupported("plan.unplanned", field=sorted(grouped.source)[0])
        figures = tuple(o.name for o in other.outputs if o.name not in on)
        rel = Beside(input=rel, other=other, on=on, figures=figures, source=grouped.source)
        types = {**types, **{o.name: o.sql_type for o in other.outputs if o.name in figures}}
    return rel, types


def plan_derived(spec: BoundSpec) -> Plan:
    shown, keys = derived_rows(spec)
    return ordered(spec, shown, keys)


def derived_rows(spec: BoundSpec, *, inner: bool = False) -> tuple[Project, list[GrainKey]]:
    """The answer's rows before they are ordered and cut: over a calendar, figures made
    after aggregating, the groups kept and the first n of each. `inner`: an inner query's
    (over), every row of which the question over it counts (single._inner_part)."""
    base = _across(spec, inner) if spec.parts else _single(spec, inner)
    keys, axis, types = base.keys, base.axis, base.types
    # A time bucket of each figure's own date has a row for each period its data covers
    # within the question's (compiler_semantics.ko.txt), as phase 1's; a bucket of another
    # date, or one of two, is a calendar of no figure's data, walked only when fill or a
    # figure read along time asks for it. An inner query's result has no dated columns
    # (D9, the interpreter's dated_columns): a bucket of one is not its figures' time.
    # A breakdown on the bucketed column itself (its raw value, its date, another bucket
    # of it) decides the bucket: crossed with the calendar it makes groups no row can be
    # of (compiler_semantics.ko.txt; oracle seed 5319). The bucket is each figure's own
    # date, and one calendar serves them all: any figure's (oracle seeds 4302, 6817). Then no
    # calendar: the rows'. So is one beside a part of that date (definition table date.part).
    own_grouped = own_time_key(base.rows, axis.name) if axis is not None else None
    parted = _part_beside(base)
    if own_grouped is not None or parted:
        asking = next(
            (d.source for d in spec.derived if d.along_time),
            next((f"{d.source}.fill" for d in spec.dimensions if d.fill), None),
        )
        if asking is not None and own_grouped is None:
            raise Unsupported("plan.unplanned", field=asking)
        if asking is not None and own_grouped is not None:
            on = own_grouped[0]
            assert on.grain is not None
            raise Unsupported("time.own_grouped", column=on.column.name, grain=on.grain)
    calendar = (
        axis is not None
        and own_grouped is None
        and not parted
        and (
            any(d.fill for d in spec.dimensions)
            or any(d.along_time for d in spec.derived)
            or (
                spec.inner is None
                and not any(k.grain and k is not axis for k in keys)
                and _off_own_time(base) is None
            )
        )
    )
    if axis is not None and not calendar:
        _refuse_days_of_its_own(base, axis)
    _unplanned(spec, base, calendar)
    _refuse_readding(spec, base)
    rel: Relation = _rostered(spec, base) if spec.roster is not None else base.rows
    carried: tuple[str, ...] = ()
    if calendar:
        rel, carried = _calendar(spec, base)
    rel, types = _beside(spec, rel, keys, axis if calendar else None, types)
    grain = tuple(k.name for k in keys)
    # The figures of each row, then (definition table derive.rank) each row's place among
    # the rows by one of them, made or not: over every group the question's rows make,
    # before any is labelled, kept or cut by them (D11).
    computed = {d.index for d in _read_along(spec)}
    after = [d for d in spec.derived if not d.along_time and d.index not in computed]
    for figures in _layers(after):
        rel = _derive(spec, rel, figures, grain)
    for figures in _layers(spec.derived):
        types = types | {f"m{d.index}": _type(d, types) for d in figures}
    if spec.labels:
        rel = Labelled(
            input=rel,
            labels=tuple(
                GroupLabels(
                    name=f"m{g.index}",
                    branches=tuple((_figure_node(c), label) for c, label in g.branches),
                    otherwise=g.otherwise,
                    source=g.source,
                )
                for g in spec.labels
            ),
            source=frozenset(g.source for g in spec.labels),
        )
        types = {**types, **{f"m{g.index}": "VARCHAR" for g in spec.labels}}
    # D11: compare keeps groups before the first n of each is taken (I16).
    if spec.compare:
        rel = Keep(
            input=rel,
            compared=tuple(
                Compared(
                    measure=f"m{c.measure}",
                    op=c.op,
                    other=f"m{c.other}" if c.other is not None else None,
                    value=c.value,
                )
                for c in spec.compare
            ),
            source=frozenset(c.source for c in spec.compare),
        )
    top = spec.top_per_group
    if top is not None:
        rel = Rank(
            input=rel,
            by=f"m{top.measure}",
            per=f"d{top.dimension}",
            per_kind=f"d{top.dimension}_kind" if f"d{top.dimension}_kind" in grain else None,
            n=top.n,
            grain=grain,
            ties=asked_ties(spec, keys, top.measure, lowest=False),
            source=frozenset({"top_per_group"}),
        )
    derived = {d.index: d for d in spec.derived}
    labels = _labels(spec)
    outputs = [
        Output(
            name=k.name,
            label=k.label,
            sql_type=types[k.name],
            value=k.name,
            source=k.source,
            role=k.output_role,
            of=f"d{k.dimension}" if k.output_role != "dimension" else None,
        )
        for k in keys
    ]
    labelled = {g.index: g for g in spec.labels}
    for i in range(spec.outputs):
        name = f"m{i}"
        found = derived.get(i)
        source = (
            found.source
            if found
            else labelled[i].source
            if i in labelled
            else _base(spec)[i].source
        )
        outputs.append(
            Output(
                name=name,
                label=labels[i],
                sql_type=types[name],
                value=name,
                source=frozenset({source}),
                role="measure",
            )
        )
    if spec.compare:
        # How many groups had a compared figure of no value known, carried last.
        carried = (*carried, COMPARED_UNKNOWN)
    return Project(input=rel, outputs=tuple(outputs), carried=carried), keys


def _aggregated(rows: Relation) -> list[AggMeasure]:
    """The figures the rows below aggregate."""
    return [m for n in walk_own(rows) if isinstance(n, Aggregate) for m in n.measures]


def _period_columns(rows: Relation) -> list[BoundColumn]:
    """The dates the counted rows below are kept in the question's period by (not those
    of another table's rows a rows_in reads: walk_own)."""
    found: list[BoundColumn] = []
    timed = [n for n in walk_own(rows) if isinstance(n, TimedAgg)]
    for n in walk_own(rows):
        if isinstance(n, Filter) and as_of_days(timed, n.predicate):
            continue  # the snapshot's days read on one of (snap.as_of), no figure's period
        if isinstance(n, Filter) and isinstance(n.predicate, InPeriod):
            found.append(n.predicate.column)
        elif isinstance(n, Filter) and isinstance(n.predicate, AnyInPeriod):
            found += [p.column for p in n.predicate.parts]
        elif isinstance(n, TimedAgg) and n.period is not None:
            found.append(n.period.column)
    return found
