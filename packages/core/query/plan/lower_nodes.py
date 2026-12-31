"""Each plan node that lowers the plan below it (part of lower): the rows below an
Aggregate (Scan, Filter, RowMarks, JoinN1, JoinPeriods, Gaps, InnerRows), what reads other rows
(SemiJoin, Pick, PointAt, InWindow, Elapsed), the Aggregate's SELECT, and the relations
over it (Combine, Meet, Funnel, TimeSpine, Window, Trim, Derive, Rank, Keep). One module
because they recurse into one another: a condition reads another plan's rows, and an inner
query's rows are a relation.
"""

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import replace
from functools import partial
from typing import NamedTuple

from sqlglot import exp

from core.query.exact_numbers import decimal_round
from core.query.plan.bound import (
    BoundColumn,
    BoundComing,
    BoundCompared,
    BoundCondition,
    BoundHaving,
    BoundOnce,
    BoundOneRow,
    BoundPredicate,
    BoundThingRows,
    BoundTree,
    OwnRule,
    ParentRule,
    TimelessMeasure,
)
from core.query.plan.digits import (
    DECIMAL,
    WORKED_OUT,
    Made,
    at_digits,
    compared_with,
    figures_made,
    ordered_by,
    rows_come_to,
)
from core.query.plan.errors import PlanBug, Unsupported
from core.query.plan.expression import as_given, number_of, sql_type_of
from core.query.plan.lower_calendar import (
    _covered,
    _covered_from,
    _exploded,
    _rows_on_calendar,
    _taken,
    _taken_counts,
)
from core.query.plan.lower_figures import (
    _aggregate,
    _along,
    _bins,
    _compared,
    _dated,
    _derived,
    _empty_as_said,
    _output,
    _unless,
    who_shown,
)
from core.query.plan.lower_relations import (
    COMPARED_UNKNOWN,
    HAD,
    ROWS_FIRST,
    _extended,
    _Lowering,
    _named,
    _over,
    _Rel,
    _where,
    covered_name,
)
from core.query.plan.lower_rows import (
    GAP,
    GAP_OWN,
    _inside,
    _last_day,
    _Query,
    _rule,
    _with_gaps,
    condition,
    days_read,
    join_parent,
    told_apart,
    who,
)
from core.query.plan.lower_shares import ranked_rows
from core.query.plan.lower_values import (
    _UNIT_SECONDS,
    _day_literal,
    _moment,
    as_day,
    bucket,
    compare,
    expression_sql,
    in_period,
    labelled,
    typed,
)
from core.query.plan.median import MEDIAN, median_query, met
from core.query.plan.near import lowered as near_lowered
from core.query.plan.nodes import (
    MEMBERSHIP_DISTINCT,
    MEMBERSHIP_PAIRS,
    MEMBERSHIP_UNCLASSIFIED,
    AggMeasure,
    Aggregate,
    AnyFigure,
    AnyInPeriod,
    Beside,
    Combine,
    Compared,
    Derive,
    Elapsed,
    EveryPartition,
    FigureCondition,
    Filter,
    Funnel,
    FunnelRows,
    Gaps,
    GrainKey,
    InnerRows,
    InPeriod,
    InRanges,
    InWindow,
    JoinN1,
    JoinPeriods,
    JoinThings,
    Keep,
    Labelled,
    Limit,
    Meet,
    MembershipRows,
    MembershipTotals,
    Nearby,
    Observed,
    PartitionWindow,
    Pick,
    Pin,
    Plan,
    PointAt,
    Project,
    Rank,
    Relation,
    Roster,
    RowMarks,
    Scan,
    SemiJoin,
    Sort,
    TimedAgg,
    TimelessAgg,
    TimeSpine,
    Trim,
    Window,
    is_part,
    spine_of,
)
from core.query.plan.thing_rows import come_to, join_things, label_chosen
from core.query.snapshot_taken import taken_columns
from core.sqltree import (
    Key,
    aliased,
    all_of,
    any_of,
    cast,
    cut_first,
    fragment,
    number,
    string,
    subquery,
)
from core.sqltree import column as col
from core.sqltree import table as table_ref


def _own(q: _Query, p: BoundCondition | SemiJoin | InWindow) -> exp.Expr:
    """What a figure counts its own rows by, one of its conditions."""
    if isinstance(p, SemiJoin):
        return _presence(q, p)
    return _in_window(q, p) if isinstance(p, InWindow) else condition(q, p)


def _partitions(p: PartitionWindow, key: exp.Expr) -> exp.Expr:
    """The partitions of a window: from its first to its last, or cut at the one it has."""
    if p.start is not None and p.end is not None:
        return in_period(p.key, key, p.start, p.end)
    op, day = (">=", p.start) if p.end is None else ("<=", p.end)
    return compare(BoundPredicate(p.key, op, (str(day),)), key)


def _predicate(q: _Query, f: Filter) -> exp.Expr | None:
    p = f.predicate
    if isinstance(p, BoundPredicate | BoundCompared | BoundOneRow | BoundThingRows | BoundTree):
        return condition(q, p)
    if isinstance(p, InPeriod):
        return in_period(p.column, q.ref(p.column), p.start, p.end)
    if isinstance(p, AnyInPeriod):
        return exp.paren(
            any_of([in_period(x.column, q.ref(x.column), x.start, x.end) for x in p.parts])
        )
    if isinstance(p, InRanges | AnyFigure):
        groups = p.ranges if isinstance(p, InRanges) else p.figures
        each = [all_of([condition(q, x) for x in r]) for r in groups]
        return exp.paren(any_of([e for e in each if e is not None]))
    if isinstance(p, Pin):
        return all_of([exp.EQ(this=q.ref(c), expression=typed(c.type, v)) for c, v in p.values])
    if isinstance(p, PartitionWindow):
        return _partitions(p, q.ref(p.key))
    if isinstance(p, EveryPartition):
        return None
    if isinstance(p, OwnRule | ParentRule):
        return _rule(q, p, q.base)
    if isinstance(p, SemiJoin):
        return _presence(q, p)
    if isinstance(p, InWindow):
        return _in_window(q, p)
    if isinstance(p, Nearby):
        return near_lowered(q, p, _rows)
    raise PlanBug("bug.node", node="Filter", detail=f"no lowering for {type(p).__name__}")


def _picked(q: _Query, p: Pick) -> exp.Expr:
    """The earliest (latest) date among the other rows of the counted row's subject: a
    scalar subquery, correlated on the tie (NULL when there is none)."""
    inner = _Query(q.names, drop_hidden=q.drop_hidden)
    source = _rows(inner, p.other)
    q.reads |= inner.reads
    value = (
        _moment(p.column, inner.ref(p.column))
        if p.moment
        else as_day(p.column, inner.ref(p.column))
    )
    chosen = "min" if p.pick == "earliest" else "max"
    rows = exp.select(fragment(f"{chosen}(:v)", v=value)).from_(source)
    for join in inner.joins:
        rows = rows.join(join)
    on = [
        exp.EQ(this=who(inner, theirs), expression=who(q, mine))
        for mine, theirs in zip(p.mine, p.theirs, strict=True)
    ]
    kept = all_of([*inner.where, *on])
    assert kept is not None
    return exp.Subquery(this=rows.where(kept))


def _point(q: _Query, p: PointAt) -> exp.Expr:
    """A date of each counted row, as a DATE (a TIMESTAMP when read as a time)."""
    if p.picked is not None:
        return _picked(q, p.picked)
    ref = q.ref(p.column)
    return _moment(p.column, ref) if p.moment else as_day(p.column, ref)


def _in_window(q: _Query, w: InWindow) -> exp.Expr:
    """The row's day from start_days (in) to end_days (out) days after its anchor's: a
    NULL on either side keeps no row."""
    anchor = _point(q, w.anchor)
    own = as_day(w.column, q.ref(w.column))
    return exp.paren(
        fragment(
            ":d >= date_add('day', :lo, :a) AND :d < date_add('day', :hi, :a)",
            d=own,
            lo=number(w.start_days),
            hi=number(w.end_days),
            a=anchor,
        )
    )


def _elapsed(q: _Query, e: Elapsed) -> exp.Expr:
    """The time from the start date to the end date in whole units (toward zero)."""
    start, end = _point(q, e.start), _point(q, e.end)
    if e.unit == "day":
        return fragment("date_diff('day', :s, :e)", s=start, e=end)
    return fragment(
        "CAST(truncate(CAST(date_diff('second', :s, :e) AS DOUBLE) / :u) AS BIGINT)",
        s=start,
        e=end,
        u=number(_UNIT_SECONDS[e.unit]),
    )


def _come_to(q: _Query, s: SemiJoin) -> exp.Expr:
    """Definition table rows_in.having: that the counted row's subject is one whose rows of s.other
    come to so much: those rows grouped by who their subject is, each group's figure
    compared, met on the tie (EXISTS over the groups; a subject of no rows has no group,
    a figure of NULL compares true with nothing)."""
    having = s.having
    assert having is not None
    names = [f"k{i}" for i in range(len(s.theirs))]

    def whose(rows: _Query) -> list[tuple[str, exp.Expr]]:
        return [(n, who(rows, theirs)) for n, theirs in zip(names, s.theirs, strict=True)]

    rows = _of_each(q, s.other, whose, lambda inner: _coming(inner, having))
    alias = q.names("h")
    on: list[exp.Expr] = [
        exp.EQ(this=col(alias, n), expression=who(q, mine))
        for n, mine in zip(names, s.mine, strict=True)
    ]
    value: exp.Expr = col(alias, "v")
    of = DECIMAL
    if isinstance(having, BoundComing):  # at its digits already
        value = come_to(having, alias, range(len(having.figures)))
    else:
        of = rows_come_to(having)
    on.append(compared_with(having.op, value, of, having.value))
    kept = all_of(on)
    assert kept is not None
    return exp.Exists(this=exp.select("1").from_(subquery(rows, alias)).where(kept))


def _of_each(
    q: _Query,
    plan: Plan,
    whose: Callable[[_Query], list[tuple[str, exp.Expr]]],
    figures_of: Callable[[_Query], tuple[dict[str, exp.Expr], list[AggMeasure]]],
) -> exp.Select:
    """The rows of `plan` in groups of those `whose` says are of one subject, each group one row of
    what it is grouped by and its figures, by their names (the medians each a query of its own,
    _met_by_group)."""
    inner = _Query(q.names, drop_hidden=q.drop_hidden)
    source = _rows(inner, plan)
    keys = whose(inner)
    figures, medians = figures_of(inner)
    if medians:
        source, values = _met_by_group(inner, plan, source, keys, whose, figures, medians)
        keys = [(n, values[n]) for n, _ in keys]
        rows = exp.select(*(aliased(v, n) for n, v in values.items())).from_(source)
    else:
        items = [*(aliased(k, n) for n, k in keys), *(aliased(f, n) for n, f in figures.items())]
        rows = _read(inner, source, items)
    q.reads |= inner.reads
    return rows.group_by(*(k.copy() for _, k in keys))


def _coming(
    q: _Query, having: BoundHaving | BoundComing
) -> tuple[dict[str, exp.Expr], list[AggMeasure]]:
    """The figures of a group of rows that what they come to is read from, each by its name in
    the select of the groups, and the medians."""
    if isinstance(having, BoundComing):
        return _figures_by_place(q, having.figures)
    target: exp.Expr | None = None
    if having.once is not None:
        value = q.ref(having.column) if having.column is not None else None
        return {"v": _things(q, having.once, None, value)}, []
    if having.column is not None:
        ref = q.ref(having.column)
        target = who(q, having.column) if having.agg == "count_distinct" else ref
    read = q.type_of(having.column) if having.column is not None else ""
    return {"v": _aggregate(having.agg, target, input_type=read)}, []


def _figures_by_place(
    q: _Query, figures: Sequence[TimelessMeasure]
) -> tuple[dict[str, exp.Expr], list[AggMeasure]]:
    """The figures of a subject's rows, each named by its place among them (m0, m1), and the
    medians."""
    q.grouped = True  # a subject of no row is no group
    of = [TimelessAgg(name=f"m{i}", measure=m, own=m.filters) for i, m in enumerate(figures)]
    return _figures(q, of)


def _with_things(q: _Query, n: JoinThings) -> None:
    """What each row's thing has elsewhere, told of the row where a condition asks it
    (plan/thing_rows.py)."""

    def of_each(
        s: SemiJoin,
        whose: Callable[[_Query], list[tuple[str, exp.Expr]]],
        figures: Sequence[TimelessMeasure],
    ) -> exp.Select:
        return _of_each(q, s.other, whose, lambda inner: _figures_by_place(inner, figures))

    join_things(q, n, of_each)


def _found(q: _Query, s: SemiJoin) -> exp.Expr:
    """That the counted row's subject has a row of s.other: EXISTS, correlated on the tie
    (and on the bucket a period later, or the days of a range, after the row's date);
    with a figure its rows come to, a subject whose rows come to it (_come_to)."""
    if s.having is not None:
        return _come_to(q, s)
    inner = _Query(q.names, drop_hidden=q.drop_hidden)
    source = _rows(inner, s.other)
    q.reads |= inner.reads
    on: list[exp.Expr] = [
        exp.EQ(this=who(inner, theirs), expression=who(q, mine))
        for mine, theirs in zip(s.mine, s.theirs, strict=True)
    ]
    if s.later is not None:
        later = s.later
        mine_day = bucket(later.grain, as_day(later.of, q.ref(later.of)))
        on.append(
            exp.EQ(
                this=bucket(later.grain, as_day(later.date, inner.ref(later.date))),
                expression=fragment(
                    "date_add(:g, :n, :d)", g=string(later.grain), n=number(later.after), d=mine_day
                ),
            )
        )
    if s.span is not None:
        span = s.span
        anchor = as_day(span.of, q.ref(span.of))
        theirs_day = as_day(span.date, inner.ref(span.date))
        on.append(
            exp.GTE(
                this=theirs_day,
                expression=fragment("date_add('day', :n, :d)", n=number(span.start_days), d=anchor),
            )
        )
        on.append(
            exp.LT(
                this=theirs_day.copy(),
                expression=fragment("date_add('day', :n, :d)", n=number(span.end_days), d=anchor),
            )
        )
    if s.inside is not None:
        on += _inside(
            s.inside, q.ref(s.inside.own), inner.ref(s.inside.start), inner.ref(s.inside.end)
        )
    rows = exp.select("1").from_(source)
    for join in inner.joins:
        rows = rows.join(join)
    kept = all_of([*inner.where, *on])
    assert kept is not None
    return exp.Exists(this=rows.where(kept))


def _with_periods(q: _Query, n: JoinPeriods) -> None:
    """Definition table during (each): every period row of the same subject the row's day is in,
    beside it (INNER JOIN on the period rows as their table reads them): a row in two
    periods is two rows, one of none is none. Its columns are reached as `n.join`'s."""
    inner = _Query(q.names, drop_hidden=q.drop_hidden)
    source = _rows(inner, n.other)
    q.reads |= inner.reads
    rows = exp.select(exp.Column(this=exp.Star(), table=exp.to_identifier(inner.base))).from_(
        source
    )
    for join in inner.joins:
        rows = rows.join(join)
    where = all_of(inner.where)
    if where is not None:
        rows = rows.where(where)
    alias = q.names("p")
    q.aliases[(n.join.id,)] = alias
    on: list[exp.Expr] = [
        exp.EQ(this=col(alias, theirs.name), expression=who(q, mine))
        for mine, theirs in zip(n.mine, n.theirs, strict=True)
    ]
    on += _inside(
        n.inside,
        q.ref(n.inside.own),
        col(alias, n.inside.start.name),
        col(alias, n.inside.end.name),
    )
    q.joins.append(exp.Join(this=subquery(rows, alias), on=all_of(on), kind="INNER"))


def _presence(q: _Query, s: SemiJoin) -> exp.Expr:
    """The rows a rows_in keeps: those whose subject has rows (present), or whose subject
    has none and is known (a row of no key is neither, §2.3 D8)."""
    found = _found(q, s)
    if s.present:
        return found
    known = [exp.not_(exp.Is(this=q.ref(c), expression=exp.Null())) for c in s.mine]
    for step in (s.later, s.span):
        if step is not None:
            # A row of no date to count from is neither with rows nor without.
            day = as_day(step.of, q.ref(step.of))
            known.append(exp.not_(exp.Is(this=day, expression=exp.Null())))
    kept = all_of([exp.not_(found), *known])
    assert kept is not None
    return exp.paren(kept)


def _key(q: _Query, k: GrainKey, output_type: str) -> exp.Expr:
    if k.presence is not None:
        # Two groups: those whose subject has rows there and those without.
        split = exp.Case(
            ifs=[exp.If(this=_found(q, k.presence), true=string("있음"))], default=string("없음")
        )
        return cast(split, output_type)
    if k.who is not None:
        return who_shown(q, k.column, k.who, output_type)
    if k.labels is not None:
        return cast(label_chosen(q, k.labels), output_type)
    ref = q.ref(k.column)
    if k.given is not None:
        ref = expression_sql(q.ref, as_given(k.column, (k.given,)), lambda c: condition(q, c))
    if k.unless is not None:
        return cast(_unless(q, k.unless, ref), output_type)
    if k.bins:
        return cast(_bins(ref, k.bins), output_type)
    value = bucket(k.grain, as_day(k.column, ref)) if k.grain else ref
    return cast(value, output_type)


class _OfRow(NamedTuple):
    """What a figure reads of each row it is made of."""

    value: exp.Expr | None  # None: the row itself, counted
    kept: exp.Expr | None  # its own conditions, when it has some
    by: exp.Expr | None  # what a first, a last or a list is ordered by
    # The type of its values: "" of a time between two dates or between rows (whole units, or a
    # DOUBLE).
    type: str

    def counted(self) -> exp.Expr | None:
        """The value, NULL on a row its own conditions do not keep: they stay inside the figure,
        beside the others."""
        if self.kept is None:
            return self.value
        counted = number(1) if self.value is None else self.value.copy()
        return exp.Case(ifs=[exp.If(this=self.kept, true=counted)])

    def ordered(self) -> exp.Expr | None:
        if self.by is None or self.kept is None:
            return self.by
        return exp.Case(ifs=[exp.If(this=self.kept, true=self.by)])

    def missing(self) -> exp.Expr:
        """How many of the rows it counts have no value (definition table measure.when_missing)."""
        assert self.value is not None
        missing: exp.Expr = exp.Is(this=self.value.copy(), expression=exp.Null())
        if self.kept is not None:
            missing = exp.and_(self.kept.copy(), missing)
        return exp.Count(this=exp.Case(ifs=[exp.If(this=missing, true=number(1))]))


def _of_row(q: _Query, m: AggMeasure) -> _OfRow:
    measure = m.measure
    asked = [*m.own, *m.presence, *([m.window] if m.window is not None else [])]
    if measure.gap is not None and asked:
        # Told of each row before its gap (Gaps.among).
        own: list[exp.Expr] = [exp.EQ(this=col(q.base, GAP_OWN), expression=number(1))]
    else:
        own = [_own(q, p) for p in asked]
    if isinstance(m, TimedAgg):
        if m.period is not None:
            own.append(in_period(m.time_dim, q.ref(m.time_dim), m.period.start, m.period.end))
        if m.pick is not None:
            own.append(_last_day(q, m.pick))
    target: exp.Expr | None = (
        (who(q, measure.target) if measure.agg == "count_distinct" else q.ref(measure.target))
        if measure.target
        else None
    )
    if measure.gap is not None:
        target = col(q.base, GAP)
    if m.elapsed is not None:
        target = _elapsed(q, m.elapsed)
    made = number_of(measure)
    if made is not None:
        target = expression_sql(q.ref, made, lambda c: condition(q, c))
    by: exp.Expr | None = q.ref(measure.by) if measure.by is not None else None
    input_type = (
        sql_type_of(made, measure.label)
        if made is not None
        else q.type_of(measure.target)
        if measure.target is not None and measure.gap is None and m.elapsed is None
        else ""
    )
    return _OfRow(target, all_of(own), by, input_type)


def _measure(q: _Query, m: AggMeasure) -> exp.Expr:
    measure = m.measure
    row = _of_row(q, m)
    if measure.once is not None:
        return _empty_as_said(q, m, _things(q, measure.once, row.kept, row.value), row.kept)
    target, kept = row.counted(), row.kept
    if measure.count_all_inputs:
        assert target is not None and measure.agg == "avg"
        # An explicit ratio of a sum to all its input records. Both aggregates
        # share the eligible rows; SUM keeps SQL NULL for no measured contribution.
        count = exp.Count(this=exp.Star()) if kept is None else exp.CountIf(this=kept.copy())
        figure = fragment("SUM(CAST(:x AS DOUBLE)) / NULLIF(:n, 0)", x=target, n=count)
    else:
        figure = _aggregate(
            measure.agg,
            target,
            row.ordered(),
            input_type=row.type,
            descending=measure.descending,
            separator=measure.separator,
        )
    shown = _empty_as_said(q, m, figure, kept)
    return _unless_missing(row.missing(), shown) if measure.whole else shown


def _unless_missing(missing: exp.Expr, figure: exp.Expr) -> exp.Expr:
    """Definition table measure.when_missing: no figure where a row it counts has no value."""
    none = exp.EQ(this=missing, expression=number(0))
    return exp.Case(ifs=[exp.If(this=none, true=figure)])


def _figures(
    q: _Query, measures: Sequence[AggMeasure]
) -> tuple[dict[str, exp.Expr], list[AggMeasure]]:
    """The figures one aggregation makes, by name, and those it does not: the medians."""
    medians = [m for m in measures if m.measure.agg == "median"]
    return {m.name: _measure(q, m) for m in measures if m.measure.agg != "median"}, medians


def _read(q: _Query, rows: exp.Expr, items: Sequence[exp.Expr] = ()) -> exp.Select:
    """`items` of the rows below an Aggregate as q reads them: `rows`, its joins and its
    conditions. Read once the keys and figures are lowered: a figure's own condition can join
    rows of its own (a snapshot's newest day, _last_day)."""
    query = exp.Select(expressions=list(items)).from_(rows)
    for join in q.joins:
        query = query.join(join)
    kept = all_of(q.where)
    return query.where(kept) if kept is not None else query


def _grouped(query: exp.Select, shown: Project, keys: Collection[str]) -> exp.Select:
    """`query`, its outputs those of `shown`, grouped by the ones that are `keys`, by place."""
    positions = [i + 1 for i, o in enumerate(shown.outputs) if o.value in keys]
    return query.group_by(*(number(p) for p in positions)) if positions else query


def _things(q: _Query, once: BoundOnce, kept: exp.Expr | None, value: exp.Expr | None) -> exp.Expr:
    """How many things the rows are of (definition table cond.one_row, of no order), each once: of
    those a figure's own conditions keep (`kept`), and that hold the `value` it counts."""
    names = [q.ref(c) for c in once.each]
    thing = names[0] if len(names) == 1 else exp.Anonymous(this="ROW", expressions=names)
    held = exp.not_(exp.Is(this=value, expression=exp.Null())) if value is not None else None
    asked = all_of([x for x in (kept, held) if x is not None])
    if asked is not None:
        thing = exp.Case(ifs=[exp.If(this=asked, true=thing)])
    return exp.Count(this=exp.Distinct(expressions=[thing]))


def _select(q: _Query, shown: Project) -> exp.Select:
    grouped = shown.input
    assert isinstance(grouped, Aggregate)
    rows = _rows(q, grouped.input)
    types = {o.name: o.sql_type for o in shown.outputs}
    q.grouped = bool(grouped.grain)
    for k in grouped.grain:
        q.keys[k.name] = _key(q, k, types[k.name])
    q.measures, medians = _figures(q, grouped.measures)
    if medians:
        return _with_medians(q, shown, rows, medians)
    values = {**q.keys, **q.measures}
    items = []
    for o in shown.outputs:
        value = _output(values, o.value)
        items.append(aliased(value if o.value in q.keys else cast(value, o.sql_type), o.name))
    return _grouped(_read(q, rows, items), shown, q.keys)


def _with_medians(
    q: _Query, shown: Project, rows: exp.Expr, medians: Sequence[AggMeasure]
) -> exp.Select:
    """Definition table agg.median: the outputs of an aggregation some of whose figures are
    medians, every one cast to its type (I14), a key too: a key met has no type the check can
    read, as the key's own value has."""
    grouped = shown.input
    assert isinstance(grouped, Aggregate)
    types = {o.name: o.sql_type for o in shown.outputs}

    def keyed(again: _Query) -> list[tuple[str, exp.Expr]]:
        return [(k.name, _key(again, k, types[k.name])) for k in grouped.grain]

    keys = list(q.keys.items())
    source, values = _met_by_group(q, grouped.input, rows, keys, keyed, q.measures, medians)
    items = [aliased(cast(_output(values, o.value), o.sql_type), o.name) for o in shown.outputs]
    return _grouped(exp.Select(expressions=items).from_(source), shown, q.keys)


def _met_by_group(
    q: _Query,
    plan: Plan,
    rows: exp.Expr,
    keys: Sequence[tuple[str, exp.Expr]],
    keyed: Callable[[_Query], Sequence[tuple[str, exp.Expr]]],
    figures: Mapping[str, exp.Expr],
    medians: Sequence[AggMeasure],
) -> tuple[exp.Expr, dict[str, exp.Expr]]:
    """Definition table agg.median: the figures of one aggregation, some of them medians. Each
    median is counted in a query of its own (plan/median.median_query) over the rows of `plan`,
    read again under names of their own: the same FROM, JOINs and WHERE, each key the same
    value (`keyed`), and the figure's own conditions inside its value, as every figure's. It
    meets the aggregation's other figures (`figures`, over `rows` as q read them, in groups of
    `keys`) by the groups' keys (plan/median.met): the FROM to group by them, and each key's
    and figure's value there."""
    aggregated = dict(figures)
    for m in medians:
        if m.measure.whole:
            aggregated[_missing_name(m.name)] = _of_row(q, m).missing()
    parts: list[tuple[exp.Select, Mapping[str, str]]] = []
    if keys or aggregated:
        items = [*(aliased(k, n) for n, k in keys), *(aliased(f, n) for n, f in aggregated.items())]
        one = _read(q, rows, items)
        if keys:
            one = one.group_by(*(number(p) for p in range(1, len(keys) + 1)))
        parts.append((one, {n: n for n in aggregated}))
    for m in medians:
        again = _Query(q.names, drop_hidden=q.drop_hidden)
        source = _rows(again, plan)
        by = keyed(again)
        row = _of_row(again, m)
        target = row.counted()
        assert target is not None  # a median reads a value (resolve: measure.needs_column)
        counted = median_query(_read(again, source), target, q.names, row.type, by)
        # Its rows, keys and value each read what they read (a date picked of other rows).
        q.reads |= again.reads
        parts.append((counted, {m.name: MEDIAN}))
    names = [*aggregated, *(m.name for m in medians)]
    found, values = met(parts, [n for n, _ in keys], names, q.names)
    for m in medians:
        if m.measure.whole:
            missing = values.pop(_missing_name(m.name))
            values[m.name] = _unless_missing(missing, values[m.name])
    return found, values


def _missing_name(figure: str) -> str:
    """The column saying how many of the rows a median counts have no value."""
    return f"{figure}_missing"


def _rows(q: _Query, plan: Plan) -> exp.Expr:
    """FROM, joins and WHERE of the rows below an Aggregate, in the plan's order."""
    below: list[Plan] = []
    node = plan
    while not isinstance(node, Scan | InnerRows | MembershipRows):
        if not isinstance(node, JoinN1 | JoinPeriods | JoinThings | RowMarks | Filter | Gaps):
            raise Unsupported("plan.unplanned", field=type(node).__name__)
        below.append(node)
        node = node.input
    source: exp.Expr
    if isinstance(node, MembershipRows):
        from core.query.plan.lower_membership import membership_rows

        source = membership_rows(q, node, _rows)
    elif isinstance(node, InnerRows):
        # The inner query's rows, read as a table: one aggregation, or a relation of its
        # figures (over a calendar, met across tables, made after aggregating), its first
        # n subjects when it asks them.
        shown = node.shown
        assert isinstance(shown, Project)
        q.input_types = {output.name: output.sql_type for output in shown.outputs}
        q.input_made = figures_made(node.query)
        select: exp.Query
        if is_part(node.query):
            inner = _Query(q.names, drop_hidden=q.drop_hidden)
            select = _select(inner, shown)
            q.reads |= inner.reads
        else:
            relation = _Lowering(q.names, q.drop_hidden)
            select, _, _ = ordered_query(relation, node.query)
            q.reads |= relation.reads
        if node.shares is not None:
            assert isinstance(select, exp.Select)  # no first n beside a top share (resolve)
            select = ranked_rows(q.names, select, node, q.input_made)
        q.base = q.names("q")
        q.aliases[()] = q.base
        source = subquery(select, q.base)
    else:
        q.base = q.names("t")
        q.aliases[()] = q.base
        q.reads.add(node.table.id)
        source = table_ref(node.table.database, node.table.name, q.base)
        # The days the rows are read on: a table joined to them by day is read on those.
        # Under a figure of gaps, only what is kept before them (the row before each is
        # read from every partition; the rows reported are cut after).
        gaps = [i for i, n in enumerate(below) if isinstance(n, Gaps)]
        first = below[gaps[-1] + 1 :] if gaps else below
        days = days_read(node.table, [n for n in first if isinstance(n, Filter)])
        if days is not None:
            q.days[q.base] = days
        q.until = dict(node.verified_until)
    joined: list[JoinN1] = []
    things: list[JoinThings] = []
    for n in reversed(below):
        if isinstance(n, Gaps):
            own = all_of([_own(q, p) for p in n.among])
            source = _with_gaps(q, source, n, joined, own)
            for asked in things:  # beside the rows as they are read from here on
                _with_things(q, asked)
            continue
        if isinstance(n, JoinThings):
            things.append(n)
            _with_things(q, n)
            continue
        if isinstance(n, RowMarks):
            assert isinstance(node, Scan)
            source = told_apart(q, node.table, n.picks, source)
            continue
        if isinstance(n, JoinPeriods):
            _with_periods(q, n)
            continue
        if isinstance(n, JoinN1):
            joined.append(n)
            join_parent(q, n)
        elif isinstance(n, Filter):
            if n.hidden and q.drop_hidden:
                continue
            found = _predicate(q, n)
            if found is not None:
                q.where.append(found)
        else:
            raise Unsupported("plan.unplanned", field=type(n).__name__)
    return source


def _part(ctx: _Lowering, shown: Project) -> _Rel:
    q = _Query(ctx.names, drop_hidden=ctx.drop_hidden)
    select = _select(q, shown)
    ctx.reads |= q.reads
    return _Rel(select, tuple(o.name for o in shown.outputs))


def _subset_totals(ctx: _Lowering, node: MembershipTotals) -> list[tuple[str, exp.Expr]]:
    """Over kept categories: the same measure over every kept row with no grain (each
    fact once, its own conditions and period as the groups read them), and the sum of
    the groups' counts (a fact in two kept categories twice)."""
    grouped = node.input.input
    assert isinstance(grouped, Aggregate)
    [measure] = [o for o in node.input.outputs if o.name == node.measure]
    whole = Project(input=replace(grouped, grain=()), outputs=(measure,))
    distinct = exp.Subquery(this=_part(ctx, whole).query)
    rows = grouped.input
    assert isinstance(rows, MembershipRows)
    distinct.meta["membership_totals"] = rows.binding.source
    pairs = exp.Window(this=exp.Sum(this=col(None, node.measure)), over="OVER")
    return [(MEMBERSHIP_DISTINCT, distinct), (MEMBERSHIP_PAIRS, pairs)]


def _relation(ctx: _Lowering, node: Relation) -> _Rel:
    if isinstance(node, MembershipTotals):
        below = _part(ctx, node.input)
        unclassified = exp.Case(
            ifs=[
                exp.If(
                    this=exp.Is(this=col(None, node.category), expression=exp.Null()),
                    true=col(None, node.measure),
                )
            ],
            default=number(0),
        )
        if node.subset:
            return _extended(ctx, below, _subset_totals(ctx, node))
        counted = exp.Window(this=exp.Max(this=unclassified), over="OVER")
        return _extended(ctx, below, [(MEMBERSHIP_UNCLASSIFIED, counted)])
    if isinstance(node, Project):
        if not is_part(node):
            raise PlanBug("bug.node", node="Project", detail="a relation's Project is a part")
        return _part(ctx, node)
    if isinstance(node, Combine):
        parts = [_part(ctx, p) for p in node.parts]
        query: exp.Query = parts[0].query
        for other in parts[1:]:
            query = exp.union(query, other.query, distinct=False)
        return _Rel(query, parts[0].columns)
    if isinstance(node, Meet):
        return _met(ctx, node)
    if isinstance(node, Roster):
        return _rostered(ctx, node)
    if isinstance(node, Funnel):
        return _funnel(ctx, node)
    if isinstance(node, TimeSpine):
        return _spine(ctx, node)
    if isinstance(node, Window):
        return _window(ctx, node)
    if isinstance(node, Trim):
        return _trim(ctx, node)
    if isinstance(node, Observed):
        # A bucket the calendar laid for no row of its group (HAD 0) is no row.
        below = _relation(ctx, node.input)
        return _where(ctx, below, exp.EQ(this=col(None, HAD), expression=number(1)))
    if isinstance(node, Derive):
        return _derive(ctx, node)
    if isinstance(node, Rank):
        return _rank(ctx, node)
    if isinstance(node, Beside):
        return _beside(ctx, node)
    if isinstance(node, Keep):
        below = _relation(ctx, node.input)
        kept = all_of([_compared(c, ctx.made) for c in node.compared])
        assert kept is not None
        # How many groups have a compared figure of no value known, counted over every
        # group before the compare keeps any; carried to the end (COMPARED_UNKNOWN).
        read = sorted(
            {c.measure for c in node.compared} | {c.other for c in node.compared if c.other}
        )
        unknown = exp.or_(*(exp.Is(this=col(None, m), expression=exp.Null()) for m in read))
        counted = exp.Window(this=exp.func("count_if", unknown), over="OVER")
        return _where(ctx, _extended(ctx, below, [(COMPARED_UNKNOWN, counted)]), kept)
    if isinstance(node, Labelled):
        below = _relation(ctx, node.input)
        holds = partial(_figure_condition, ctx.made)
        chosen: list[tuple[str, exp.Expr]] = [
            (g.name, cast(labelled(g.branches, g.otherwise, holds), "VARCHAR")) for g in node.labels
        ]
        return _extended(ctx, below, chosen)
    raise PlanBug("bug.node", node=type(node).__name__, detail="no lowering")


def _figure_condition(made: Mapping[str, Made], c: FigureCondition) -> exp.Expr:
    """A condition of a group's figures (definition table measure.labels): each figure
    compared as compare keeps groups (a figure of no value holds none), every one of a
    group's (all_of), any (any_of), or none: NOT of any, COALESCEd to FALSE."""
    if isinstance(c, Compared):
        return _compared(c, made)
    items = [_figure_condition(made, x) for x in c.items]
    if c.kind == "all_of":
        kept = all_of(items)
        assert kept is not None
        return exp.paren(kept, copy=False)
    either = exp.paren(any_of(items), copy=False)
    if c.kind == "any_of":
        return either
    return exp.not_(exp.func("coalesce", either, exp.false()))


def _trim(ctx: _Lowering, node: Trim) -> _Rel:
    """The calendar from the question's first bucket, or from the rows' first (carried by
    the calendar, ROWS_FIRST) where the buckets before were laid for windows only."""
    below = _relation(ctx, node.input)
    axis = spine_of(node).axis
    start = col(None, ROWS_FIRST) if node.start is None else _day_literal(node.start)
    kept = exp.or_(
        exp.GTE(this=col(None, axis), expression=start),
        exp.Is(this=col(None, axis), expression=exp.Null()),
    )
    trimmed = _where(ctx, below, kept)
    if node.start is not None:
        return trimmed
    columns = tuple(c for c in trimmed.columns if c != ROWS_FIRST)
    _, source = _over(ctx, trimmed)
    return _Rel(exp.Select(expressions=_named(columns)).from_(source), columns)


def _spine(ctx: _Lowering, spine: TimeSpine) -> _Rel:
    """Every bucket for every group, the figures of the rows below aligned on it; where a
    figure has no row, §2.3's rule: 0 for an adding figure the data covers, else NULL. A
    row of no date is kept after the calendar's. The rows below are read once."""
    rows = _relation(ctx, spine.input)
    if spine.groups or spine.start is None:
        aligned, carried = _exploded(ctx, spine, rows)
    else:
        aligned, carried = _rows_on_calendar(ctx, spine, rows), ()
    axis = spine.axis
    a = ctx.names("a")
    source = exp.Select().from_(subquery(aligned.query, a))
    taken: dict[str, str] = {}
    for f in spine.figures:
        day = f.coverage.taken
        if day is not None and day.table.id not in taken:
            alias = taken[day.table.id] = ctx.names("k")
            source = source.join(
                subquery(_taken(ctx, spine.grain, f.coverage), alias),
                on=exp.EQ(this=col(alias, "d"), expression=col(a, axis)),
                join_type="LEFT",
            )
    none = exp.EQ(this=col(a, HAD), expression=number(0))
    figures = {f.name: f for f in spine.figures}
    items: list[exp.Expr] = []
    for c in rows.columns:
        found = figures.get(c)
        if found is None:
            if c != axis and c not in spine.groups:
                raise PlanBug("bug.node", node="TimeSpine", detail=f"{c} is no key and no figure")
            items.append(aliased(col(a, c), c))
            continue
        covered = _covered_from(spine, found, col(a, axis), taken, a)
        empty: exp.Expr = exp.Null()
        if found.adds:
            empty = (
                number(0)
                if covered is None
                else exp.Case(ifs=[exp.If(this=covered, true=number(0))])
            )
        value: exp.Expr = exp.Case(ifs=[exp.If(this=none.copy(), true=empty)], default=col(a, c))
        if found.coverage.kept:
            value = _of_days_asked(col(a, axis), covered, value)
        items.append(aliased(value, c))
    flags = [
        aliased(
            number(1)
            if (covered := _covered_from(spine, f, col(a, axis), taken, a)) is None
            else exp.Case(ifs=[exp.If(this=covered, true=number(1))], default=number(0)),
            covered_name(f.name),
        )
        for f in spine.figures
    ]
    items += [*flags, aliased(col(a, HAD), HAD), *(aliased(col(a, c), c) for c in carried)]
    counted = taken_columns(len(taken))
    items += _taken_counts(spine, a, list(taken.values()), counted)
    columns = (
        *rows.columns,
        *(covered_name(f.name) for f in spine.figures),
        HAD,
        *carried,
        *counted,
    )
    return _Rel(source.select(*items), columns)


def _of_days_asked(day: exp.Expr, covered: exp.Expr | None, value: exp.Expr) -> exp.Expr:
    """A figure of the days asked of a snapshot (Coverage.kept), in the bucket of `day`: none where
    the bucket holds no such day, whatever the rows of its other days come to."""
    assert covered is not None
    no_day = exp.Is(this=day, expression=exp.Null())
    return exp.Case(ifs=[exp.If(this=exp.or_(no_day, covered.copy()), true=value)])


PRESENT = "present"


def _axis_grain(meet: Meet) -> str | None:
    """The grain of the time bucket the parts meet on."""
    for p in meet.parts:
        grouped = (p.question if isinstance(p, Combine) else p).input
        if isinstance(grouped, Aggregate):
            for k in grouped.grain:
                if k.name == meet.axis:
                    return k.grain
    return None


def _met(ctx: _Lowering, meet: Meet) -> _Rel:
    """The parts FULL OUTER JOINed on the whole grain (each marked, so a group a part
    lacks is told from its figure unknown), a part's group meeting the group of the parts
    before whose keys are not distinct from its own (same_keys: no value meets no value,
    and only it), each part's figures where it has no row by §2.3's rule, then the ratios
    of two parts' figures."""
    rels = [_relation(ctx, p) for p in meet.parts]
    marked = [_extended(ctx, r, [(PRESENT, number(1))]) for r in rels]
    aliases = [ctx.names("p") for _ in rels]
    # Each key in the type the parts write it in (one: derived._across refuses parts whose
    # keys differ in it).
    types = {
        o.name: o.sql_type
        for p in meet.parts
        for o in (p.question if isinstance(p, Combine) else p).outputs
    }

    def key(name: str, upto: int) -> exp.Expr:
        values = [col(a, name) for a in aliases[:upto]]
        return (
            values[0] if len(values) == 1 else exp.Coalesce(this=values[0], expressions=values[1:])
        )

    source = exp.Select().from_(subquery(marked[0].query, aliases[0]))
    for k in range(1, len(marked)):
        part = subquery(marked[k].query, aliases[k])
        if meet.on:
            on = same_keys([(key(n, k), col(aliases[k], n), types[n]) for n in meet.on])
            source = source.join(exp.Join(this=part, on=on, side="FULL", kind="OUTER"))
        else:
            source = source.join(part, join_type="CROSS")
    grain = _axis_grain(meet)
    owner = {c: aliases[i] for i, r in enumerate(rels) for c in r.columns if c not in meet.on}
    taken: dict[str, str] = {}
    axis_value = key(meet.axis, len(aliases)) if meet.axis else None
    for f in meet.figures:
        day = f.coverage.taken if f.coverage is not None else None
        if day is not None and day.table.id not in taken and grain is not None:
            assert axis_value is not None and f.coverage is not None
            alias = taken[day.table.id] = ctx.names("k")
            source = source.join(
                subquery(_taken(ctx, grain, f.coverage), alias),
                on=exp.EQ(this=col(alias, "d"), expression=axis_value.copy()),
                join_type="LEFT",
            )
    items: list[exp.Expr] = [aliased(key(n, len(aliases)), n) for n in meet.on]
    names: list[str] = list(meet.on)
    for f in meet.figures:
        here = owner[f.name]
        absent = exp.Is(this=col(here, PRESENT), expression=exp.Null())
        empty: exp.Expr = exp.Null()
        covered = None
        if f.coverage is not None and axis_value is not None and grain is not None:
            covered = _covered(f.coverage, axis_value, taken, grain)
        if f.adds:
            kept: list[exp.Expr] = [
                exp.not_(exp.Is(this=key(n, len(aliases)), expression=exp.Null())) for n in f.dated
            ]
            if covered is not None:
                kept.append(covered)
            if not f.covered:
                empty = exp.Null()
            elif kept:
                empty = exp.Case(ifs=[exp.If(this=all_of(kept), true=number(0))])
            else:
                empty = number(0)
        value: exp.Expr = exp.Case(ifs=[exp.If(this=absent, true=empty)], default=col(here, f.name))
        if f.coverage is not None and f.coverage.kept:
            assert axis_value is not None
            value = _of_days_asked(axis_value.copy(), covered, value)
        items.append(aliased(value, f.name))
        names.append(f.name)
    met = _Rel(source.select(*items), tuple(names))
    if not meet.ratios:
        return met
    divided = _extended(
        ctx,
        met,
        [
            (
                r.name,
                fragment(
                    "CAST(:a AS DOUBLE) / nullif(:b, 0)", a=col(None, r.above), b=col(None, r.below)
                ),
            )
            for r in meet.ratios
        ],
    )
    sides = {x for r in meet.ratios for x in (r.above, r.below)}
    shown = tuple(c for c in divided.columns if c not in sides)
    _, below = _over(ctx, divided)
    return _Rel(exp.Select(expressions=_named(shown)).from_(below), shown)


def _rostered(ctx: _Lowering, node: Roster) -> _Rel:
    """The figures' groups FULL OUTER JOINed with every one of the things they are by, on
    every key not distinct (same_keys), as two parts meet (_met): a thing of no group gives
    each figure what §2.3 reads there, a group of no thing registered keeps its own. A row
    of the things of no value in any key names none; a group of no value in any key and in
    any figure is left out, whatever is counted, ranked or cut of the rows after."""
    groups = _extended(ctx, _relation(ctx, node.input), [(PRESENT, number(1))])
    every = _part(ctx, node.every)
    mine, theirs = ctx.names("p"), ctx.names("p")
    types = {o.name: o.sql_type for o in node.every.outputs}
    on = same_keys([(col(mine, k), col(theirs, k), types[k]) for k in node.on])
    source = (
        exp.Select()
        .from_(subquery(groups.query, mine))
        .join(exp.Join(this=subquery(every.query, theirs), on=on, side="FULL", kind="OUTER"))
    )
    items: list[exp.Expr] = [
        aliased(exp.Coalesce(this=col(mine, k), expressions=[col(theirs, k)]), k) for k in node.on
    ]
    absent = exp.Is(this=col(mine, PRESENT), expression=exp.Null())
    for f in node.figures:
        empty = number(0) if f.adds and f.covered else exp.Null()
        value = exp.Case(ifs=[exp.If(this=absent.copy(), true=empty)], default=col(mine, f.name))
        items.append(aliased(value, f.name))
    # An empty text names nothing either: a group is shown by it as by no value.
    named = [
        exp.func("NULLIF", col(mine, k), string("")) if types[k] == "VARCHAR" else col(mine, k)
        for k in node.on
    ]
    told = [*named, *(col(mine, f.name) for f in node.figures), *(col(theirs, k) for k in node.on)]
    shown = exp.or_(*(exp.not_(exp.Is(this=x, expression=exp.Null())) for x in told))
    return _Rel(source.select(*items).where(shown), (*node.on, *(f.name for f in node.figures)))


def _funnel_rows(ctx: _Lowering, rows: FunnelRows) -> exp.Select:
    """A table's rows the steps read, each numbered apart from the others of its subject
    (by its verified key, else by what the steps read of it)."""
    q = _Query(ctx.names, drop_hidden=ctx.drop_hidden)
    source = _rows(q, rows.rows)
    ctx.reads |= q.reads
    number_of = exp.Window(
        this=exp.RowNumber(),
        partition_by=[q.ref(rows.apart)] if rows.apart is not None else [],
        # Each value as its type orders it (D7): an amount as a number, never as text.
        order=exp.Order(
            expressions=[exp.Ordered(this=q.ref(c), nulls_first=False) for c in rows.identity]
        ),
    )
    query = exp.Select(
        expressions=[*(aliased(q.ref(c), c.name) for c in rows.columns), aliased(number_of, "rid")]
    ).from_(source)
    for join in q.joins:
        query = query.join(join)
    kept = all_of(q.where)
    return query.where(kept) if kept is not None else query


def _funnel(ctx: _Lowering, funnel: Funnel) -> _Rel:
    """Each step, of each subject its first row at or after the step before's moment
    (its day, for a step written as a day) that no earlier step of the table took, after
    a repeated step strictly (D7); counted, each over the first step's count."""
    ctes: list[tuple[str, exp.Query]] = []
    numbered = []
    for rows in funnel.tables:
        name = ctx.names("r")
        ctes.append((name, _funnel_rows(ctx, rows)))
        numbered.append(name)
    steps: list[str] = []
    for n, step in enumerate(funnel.steps):
        alias = ctx.names("t")

        def ref(c: BoundColumn, alias: str = alias) -> exp.Column:
            return col(alias, c.name)

        where: list[exp.Expr] = [exp.not_(exp.Is(this=ref(step.subject), expression=exp.Null()))]
        if any(p.code_set is not None for p in step.filters):
            raise Unsupported("plan.unplanned", field="code_set")  # a funnel step's: not yet
        where += [compare(p, ref(p.column)) for p in step.filters]
        if step.period is not None:
            p = step.period
            where.append(in_period(p.column, ref(p.column), p.start, p.end))
        elif not n:
            # D7: a row of no time takes no step (a later step's is told by the time before it).
            where.append(exp.not_(exp.Is(this=ref(step.time), expression=exp.Null())))
        moment = _moment(step.time, ref(step.time))
        by_day = step.time.type.lower().startswith("date")
        key = cast(ref(step.subject), "VARCHAR")
        first = moment
        joins: dict[str, list[exp.Expr]] = {}
        if n:
            prior = steps[n - 1]
            if by_day:
                since = fragment("CAST(:s AS DATE)", s=col(prior, "s"))
                after: exp.Expr = exp.GTE(this=cast(ref(step.time), "DATE"), expression=since)
                first = fragment("greatest(:f, :s)", f=moment, s=col(prior, "s"))
            else:
                after = exp.GTE(this=moment.copy(), expression=col(prior, "s"))
            joins[prior] = [exp.EQ(this=key.copy(), expression=col(prior, "k")), after]
        for j, earlier in enumerate(steps):
            if funnel.steps[j].rows != step.rows:
                continue
            on = joins.setdefault(earlier, [exp.EQ(this=key.copy(), expression=col(earlier, "k"))])
            on.append(exp.NEQ(this=col(alias, "rid"), expression=col(earlier, "r")))
            if j in step.again:
                # The step again: strictly after it (another day, for a day).
                on.append(
                    exp.GT(
                        this=cast(ref(step.time), "DATE"),
                        expression=fragment("CAST(:s AS DATE)", s=col(earlier, "s")),
                    )
                    if by_day
                    else exp.GT(this=moment.copy(), expression=col(earlier, "s"))
                )
        order = exp.Order(
            expressions=[exp.Ordered(this=first.copy()), exp.Ordered(this=col(alias, "rid"))]
        )
        picked = exp.select(
            exp.alias_(key, "k"),
            exp.alias_(first, "s"),
            exp.alias_(col(alias, "rid"), "r"),
            exp.alias_(
                exp.Window(this=exp.RowNumber(), partition_by=[key.copy()], order=order), "n"
            ),
        ).from_(exp.to_table(numbered[step.rows]).as_(alias))
        for cte, on in joins.items():
            picked = picked.join(exp.to_table(cte), on=all_of(on))
        kept = all_of(where)
        assert kept is not None
        name = ctx.names("f")
        reached = exp.select(col(None, "k"), col(None, "s"), col(None, "r")).from_(
            subquery(picked.where(kept), ctx.names("q"))
        )
        ctes.append((name, reached.where(exp.EQ(this=col(None, "n"), expression=number(1)))))
        steps.append(name)
    counts: exp.Query = exp.select(
        aliased(number(1), "i"),
        aliased(string(funnel.steps[0].label), "label"),
        exp.alias_(fragment("count(*)"), "n"),
    ).from_(exp.to_table(steps[0]))
    for i, (step, name) in enumerate(zip(funnel.steps, steps, strict=True)):
        if i == 0:
            continue
        counts = exp.union(
            counts,
            exp.select(
                aliased(number(i + 1), "i"),
                aliased(string(step.label), "label"),
                exp.alias_(fragment("count(*)"), "n"),
            ).from_(exp.to_table(name)),
            distinct=False,
        )
    share = fragment("CAST(n AS DOUBLE) / nullif(first_value(n) OVER (ORDER BY i), 0)")
    query = exp.select(
        col(None, "i"), col(None, "label"), col(None, "n"), aliased(share, "share")
    ).from_(subquery(counts, ctx.names("c")))
    return _Rel(query, ("i", "label", "n", "share"), tuple(ctes))


def _window(ctx: _Lowering, node: Window) -> _Rel:
    below = _relation(ctx, node.input)
    spine = spine_of(node)
    axis = col(None, spine.axis)
    added = [(f.name, _dated(axis, _along(f, spine))) for f in node.figures]
    return _extended(ctx, below, added)


def _derive(ctx: _Lowering, node: Derive) -> _Rel:
    below = _relation(ctx, node.input)
    return _extended(ctx, below, [(f.name, _derived(f, ctx.made)) for f in node.figures])


def _rank(ctx: _Lowering, node: Rank) -> _Rel:
    below = _relation(ctx, node.input)

    def by(name: str) -> exp.Expr:
        return ordered_by(col(None, name), ctx.made.get(name))

    order = [
        exp.Ordered(this=by(node.by), desc=True, nulls_first=False),
        *(
            exp.Ordered(
                this=_placed(col(None, k.output), k.among) if k.among else by(k.output),
                desc=k.desc,
                nulls_first=k.nulls_first,
            )
            for k in node.ties
        ),
        *(exp.Ordered(this=col(None, g)) for g in node.grain),
    ]
    number_of = exp.Window(
        this=exp.RowNumber(),
        partition_by=[col(None, node.per), *([col(None, node.per_kind)] if node.per_kind else [])],
        order=exp.Order(expressions=order),
    )
    ranked = _extended(ctx, below, [("rn", number_of)])
    return _where(ctx, ranked, exp.LTE(this=col(None, "rn"), expression=number(node.n)))


def _shown(ctx: _Lowering, shown: Project) -> exp.Select:
    """The outputs of a relation, each CAST to its declared type (I14), and what is carried
    after them."""
    assert not isinstance(shown.input, Aggregate)
    below = _relation(ctx, shown.input)
    _, source = _over(ctx, below, "w")
    items: list[exp.Expr] = []
    for o in shown.outputs:
        if not isinstance(o.value, str) or o.value not in below.columns:
            raise PlanBug("bug.node", node="Project", detail=f"{o.name} is no column below")
        items.append(aliased(cast(col(None, o.value), o.sql_type), o.name))
    items += _named(shown.carried)
    query = exp.Select(expressions=items).from_(source)
    for name, cte in below.ctes:
        query = query.with_(name, as_=cte)
    return query


def ordered_query(ctx: _Lowering, plan: Plan) -> tuple[exp.Query, exp.Select, Project]:
    """A Project's SELECT ordered and cut by the Sort and Limit layers above it (the answer's,
    or an inner query's first n subjects: definition table over.inner_cut); the SELECT before
    them, its outputs in order, and the Project."""
    ctx.made = figures_made(plan)
    layers: list[Sort | Limit] = []
    node = plan
    while isinstance(node, Sort | Limit):
        layers.append(node)
        node = node.input
    if not isinstance(node, Project):
        raise Unsupported("plan.unplanned", field=type(node).__name__)
    select = _part(ctx, node).query if is_part(node) else _shown(ctx, node)
    assert isinstance(select, exp.Select)
    query: exp.Query = select
    # The columns carried after the outputs order the rows too (the keys a row pick added).
    positions = {n: i + 1 for i, n in enumerate((*(o.name for o in node.outputs), *node.carried))}
    rounded = {o.name for o in node.outputs if o.decimals is not None}
    series = bool(layers) and isinstance(layers[0], Sort) and layers[0].beyond_first
    if series:
        shown, limit, cut = layers
        assert isinstance(shown, Sort) and isinstance(limit, Limit) and isinstance(cut, Sort)

        def keys(sort: Sort) -> list[Key]:
            return [(positions[k.output], k.desc, k.nulls_first) for k in sort.keys.keys]

        if any(k.output in rounded for k in (*shown.keys.keys, *cut.keys.keys)):
            raise PlanBug("bug.node", node="Sort", detail="a series is cut by a figure rounded")
        # A series cut to its newest buckets: by its buckets, so its figures are rounded in
        # the rows it cuts (definition table measure.decimals).
        rows = _rounded(ctx, select, node) if rounded else select
        query = cut_first(rows, keys(cut), keys(shown), limit.n, ctx.names)
        layers = []
    # The figures asked in so many decimals are rounded under the outermost order, which
    # orders by their values before (definition table measure.decimals): the cut and the
    # order are the values', the rows shown the rounded ones.
    outermost = next((layer for layer in layers if isinstance(layer, Sort)), None)
    first_n = [x.input for x in layers if isinstance(x, Limit) and x.source & _FIRST_N]
    for layer in reversed(layers):
        if isinstance(layer, Sort):
            among = any(k.among for k in layer.keys.keys)
            # Definition table compare.digits: where the first n are asked, or another key orders
            # those that are tied. (Rows only shown in an order are in the values' own.)
            worked = {
                k.output
                for k in layer.keys.keys
                if ctx.made.get(k.output) == WORKED_OUT
                and (any(layer is s for s in first_n) or k.as_shown)
            }
            if rounded and layer is outermost:
                # Ordered by its source's columns, as an output's name would be the rounded one:
                # what a key compared as shown is, by its place.
                over = ctx.names("r")
                query = _rounded(ctx, query, node, over).order_by(
                    *(
                        exp.Ordered(
                            this=_placed(col(over, k.output), k.among)
                            if k.among
                            else number(positions[k.output])
                            if k.as_shown and k.output in rounded
                            else at_digits(col(over, k.output), WORKED_OUT)
                            if k.output in worked
                            else col(over, k.output),
                            desc=k.desc,
                            nulls_first=k.nulls_first,
                        )
                        for k in layer.keys.keys
                    )
                )
                continue
            if (
                isinstance(query, exp.Select)
                and not query.args.get("limit")
                and not query.args.get("order")
                and not among
            ):
                target = query
                alias = None
            else:
                alias = ctx.names("s")
                target = exp.select(exp.Star()).from_(
                    exp.Subquery(
                        this=query,
                        alias=exp.TableAlias(this=exp.to_identifier(alias, quoted=False)),
                    )
                )
            query = target.order_by(
                *(
                    exp.Ordered(
                        this=_placed(col(alias, k.output), k.among)
                        if k.among
                        else at_digits(
                            _made_of(target, positions[k.output], alias, k.output), WORKED_OUT
                        )
                        if k.output in worked
                        else number(positions[k.output]),
                        desc=k.desc,
                        nulls_first=k.nulls_first,
                    )
                    for k in layer.keys.keys
                )
            )
        else:
            if layer.offset:
                query = query.offset(layer.offset)
            query = query.limit(layer.n)
    if rounded and not series and outermost is None:
        query = _rounded(ctx, query, node)  # rows in no order: rounded as they are
    return query, select, node


# A cut the question asks: its first n, or what is after them.
_FIRST_N = frozenset({"top", "offset"})


def _made_of(target: exp.Select, at: int, alias: str | None, name: str) -> exp.Expr:
    """An output's value where its SELECT is ordered: what it is made of, and never its name, which
    a column of the rows it reads may have too."""
    if alias is not None:
        return col(alias, name)
    value: exp.Expr = target.expressions[at - 1].unalias()
    return value.copy()


def _rounded(ctx: _Lowering, query: exp.Query, shown: Project, alias: str = "") -> exp.Select:
    """Definition table measure.decimals: the rows of `query` with each figure asked in so
    many decimals rounded to them as the decimal it stands for (_decimal_rounding), cast
    to its declared type again (I14); the other outputs, and what is carried after them, as
    they are."""
    alias = alias or ctx.names("r")
    items = [
        aliased(
            cast(_decimal_rounding(col(alias, o.name), o.sql_type, o.decimals), o.sql_type)
            if o.decimals is not None
            else col(alias, o.name),
            o.name,
        )
        for o in shown.outputs
    ]
    items += [aliased(col(alias, c), c) for c in shown.carried]
    return exp.Select(expressions=items).from_(subquery(query, alias))


def _decimal_rounding(value: exp.Expr, sql_type: str, places: int) -> exp.Expr:
    """A figure rounded to `places` decimals, half away from zero, as the decimal it stands
    for: a DOUBLE as the decimal its 15 significant digits write (exact_numbers.
    decimal_round, the rounding of a model's SQL too: 0.285, held as 0.28499999999999998,
    is 0.29); a DECIMAL exactly and a whole number as it is (ROUND)."""
    if sql_type == "DOUBLE":
        return decimal_round(value, places)
    return exp.Round(this=value, decimals=number(places))


def _placed(value: exp.Expr, among: tuple[str, ...]) -> exp.Expr:
    """A value's place among `among` (NULL for any other)."""
    return exp.Case(
        ifs=[
            exp.If(this=exp.EQ(this=value.copy(), expression=string(v)), true=number(i))
            for i, v in enumerate(among)
        ]
    )


def _beside(ctx: _Lowering, node: Beside) -> _Rel:
    """Each row of the relation below with the figures of `other` whose keys are its own
    (not distinct, same_keys: a group of no value meets the figures of no value), or of
    every row when there are no keys (one row, beside each)."""
    below = _relation(ctx, node.input)
    other = _part(ctx, node.other)
    left, rows = _over(ctx, below)
    right, figures = _over(ctx, other, "o")
    items = [*_named(below.columns, left), *(aliased(col(right, f), f) for f in node.figures)]
    query = exp.Select(expressions=items).from_(rows)
    if node.on:
        # Each key in the type it is written in (I14): the groups' and these figures' alike.
        types = {o.name: o.sql_type for o in node.other.outputs}
        on = same_keys([(col(left, k), col(right, k), types[k]) for k in node.on])
        query = query.join(figures, on=on, join_type="LEFT")
    else:
        query = query.join(figures, join_type="CROSS")
    return _Rel(query, (*below.columns, *node.figures), below.ctes)


_FLOATS = ("REAL", "DOUBLE")
_NUMBERS = ("TINYINT", "SMALLINT", "INTEGER", "BIGINT", *_FLOATS)


def same_keys(keys: list[tuple[exp.Expr, exp.Expr, str]]) -> exp.Expr:
    """Two rows met on each key (one row's, the other's, the SQL type a group key is
    written in: single._key_outputs) not distinct from the other: a key of no value meets
    a key of no value, and only it. Trino hashes a join on its equalities alone; on IS NOT
    DISTINCT FROM alone it compares every pair of rows (Athena, a LEFT JOIN of 1e5 rows a
    side: 172 s, on this condition 0.6 s). So beside each IS NOT DISTINCT FROM, an
    equality of the two keys, each of no value put at a value of its type, a NaN there
    too (NaN = NaN is false on Trino, true on DuckDB): true of every two keys not
    distinct, it hashes every pair met, and IS NOT DISTINCT FROM keeps of them the very
    pairs it alone keeps (a key of no value, never the value it is put at). A key of a
    type of no such value here (an ARRAY, whose `=` is NULL of a NULL element) is met by
    IS NOT DISTINCT FROM alone. A FULL OUTER JOIN (_met) Trino plans alike, IS NOT
    DISTINCT FROM the filter beside the hashed equality, a row it keeps no pair of
    written once, met by none."""
    met: list[exp.Expr] = []
    for mine, theirs, sql_type in keys:
        zero = _zero(sql_type)
        if zero is not None:
            met.append(
                exp.EQ(
                    this=_at_zero(mine, sql_type, zero),
                    expression=_at_zero(theirs, sql_type, zero),
                )
            )
        met.append(exp.NullSafeEQ(this=mine, expression=theirs))
    on = all_of(met)
    assert on is not None
    return on


def _zero(sql_type: str) -> exp.Expr | None:
    """The value of the type a key of no value stands at (same_keys): any of the type
    would do, the IS NOT DISTINCT FROM beside telling the two apart."""
    if sql_type in _NUMBERS or sql_type.startswith("DECIMAL"):
        return cast(number(0), sql_type)
    if sql_type == "VARCHAR":
        return string("")
    if sql_type == "BOOLEAN":
        return exp.false()
    if sql_type in ("DATE", "TIMESTAMP"):
        return cast(string("1970-01-01"), sql_type)
    if sql_type == "TIME":
        return cast(string("00:00:00"), sql_type)
    return None


def _at_zero(key: exp.Expr, sql_type: str, zero: exp.Expr) -> exp.Expr:
    """A key, of no value at `zero`; a REAL's or a DOUBLE's NaN at it too."""
    if sql_type in _FLOATS:
        key = exp.Case(ifs=[exp.If(this=exp.not_(exp.IsNan(this=key.copy())), true=key.copy())])
    return exp.Coalesce(this=key.copy(), expressions=[zero.copy()])
