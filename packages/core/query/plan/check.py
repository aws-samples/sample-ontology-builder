"""check: the invariants that cross nodes (query-compiler.md).

A plan that breaks one is the plan function's mistake (PlanBug); what the knowledge
cannot answer (a date whose form is not known) is refused (Unsupported).

- I1 every field the spec sets is some node's source (consumed from provenance)
- I2 a period filter is on a time dimension of the measures above it, and every timed
  measure reads the period on its own time dimension
- I3 the parts a Combine joins are alike but for their periods: the same grain, the
  same measures, the same rules and conditions, their periods apart
- I5 a figure that does not add up across groups is not added up again (a share, a
  running total, a sum), and a snapshot's counts not across its days
- I6 each table is reached by one chain of joins
- I8 a snapshot's count over several days reads one day per bucket
- I9 a text date of unknown form is no period's and no bucket's
- I11 sql and checked_sql differ only by the rules the person may not see, and what the
  plan reads is what the SQL reads
- I12 a node that changes what is counted leaves a note: the reader's, or the basis's
  (how it was computed, said in the answer's read: render.Said)
- I13 a partitioned scan is pinned, ranged, or said to be read in full
- I14 each output's SQL type is the one its Project declares
- I17 no select of the SQL requires one column to equal two values (contradiction.py):
  no row answers it, and a figure would be 0 with no word of why
- a row a condition keeps as the one of its thing is told among its table's rows by its
  rules alone (definition table cond.one_row), wherever a reading asks it; where it is picked
  last (`every`), what is of those rows counts their things, each once, or keeps one by itself
- what a condition asks of the thing a row is of is read beside the row, and nothing else is
  (definition table cond.thing_rows)
- I16 after the aggregate, one order (D11): derived figures, compare, the first n per
  group, top/offset; every node has its place in it (PLACE)
- a figure is rounded to the decimals asked only where the answer shows it: the answer's
  own outputs, each a figure (definition table measure.decimals)
"""

from collections.abc import Collection, Iterable
from dataclasses import replace
from datetime import date
from itertools import pairwise

import sqlglot
from sqlglot import exp

from core.knowledge.model import KnowledgeSnapshot
from core.query.contradiction import contradiction
from core.query.firewall import Refused, guard_sql, source_columns
from core.query.plan.bound import (
    BoundColumn,
    BoundComing,
    BoundCompared,
    BoundCondition,
    BoundJoin,
    BoundMeasure,
    BoundMembership,
    BoundOnce,
    BoundOneRow,
    BoundPredicate,
    BoundSpec,
    BoundThingRows,
    BoundTree,
    TimedMeasure,
)
from core.query.plan.errors import PlanBug, Unsupported
from core.query.plan.expression import (
    columns_of,
    condition_columns,
    expression_one_rows,
    one_rows_in,
    things_in,
)
from core.query.plan.lower import Lowered
from core.query.plan.nodes import (
    Aggregate,
    AnyFigure,
    AnyInPeriod,
    Beside,
    Combine,
    Derive,
    DerivedFigure,
    Each,
    Elapsed,
    EveryPartition,
    Filter,
    Funnel,
    FunnelRows,
    FunnelStep,
    Gaps,
    GrainKey,
    InnerRows,
    InPeriod,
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
    Output,
    Part,
    PartitionWindow,
    Pick,
    Pin,
    Plan,
    PointAt,
    Project,
    Rank,
    Ratio,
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
    WindowFigure,
    Within,
    as_of_days,
    children,
    consumed,
    covers,
    is_part,
    own_scans,
    own_time_key,
    scans,
    spine_of,
    walk,
    walk_own,
)
from core.query.plan.periods import shifted_period
from core.query.readding import readds_snapshot_days
from core.sqltree import DIALECT


def unconsumed(plan: Part, spec: BoundSpec) -> list[str]:
    used = consumed(plan)
    # Every one there is (fill), and what one of none shows (blank), is what a calendar or a
    # roster adds: the grouping its breakdown makes reads the breakdown, never that.
    added = (".fill", ".blank")
    return sorted(
        p for p in spec.set_fields if not (p in used if p.endswith(added) else covers(used, p))
    )


def check_i1(plan: Part, spec: BoundSpec) -> None:
    """I1, and of a question over an inner one, I1 of the inner query on its own plan: the
    outer reads every inner field by reading the inner rows (definition table over.inner_cut)."""
    if spec.inner is not None:
        for n in walk(plan):
            if isinstance(n, InnerRows):
                check_i1(n.query, spec.inner)
    left = unconsumed(plan, spec)
    if left:
        raise PlanBug("bug.unconsumed", fields=", ".join(left))


def _question_rows(rows: Plan, figures: frozenset[str]) -> Plan:
    """The rows below an aggregate without the conditions its figures keep them by (rule
    1's exceptions, an inner query's population): the question's rows."""
    if isinstance(rows, Filter) and rows.scope == "row" and rows.source <= figures:
        return _question_rows(rows.input, figures)
    if isinstance(rows, Filter | JoinN1 | JoinPeriods):
        return replace(rows, input=_question_rows(rows.input, figures))
    return rows


def check_beside(plan: Part, spec: BoundSpec) -> None:
    """I3' and I5' (definition table measure.overall): each figure counted over every row of
    the question is beside the groups, aggregated by fewer of their keys over the very rows
    they are made of (never from the groups' figures, which do not add up to it), but for
    the conditions the groups' own figures keep the rows by."""
    asked = {spec.output_of(m) for m in spec.measures if m.overall is not None}
    found: set[str] = set()
    for n in walk(plan):
        if not isinstance(n, Beside):
            continue
        main = next((x for x in walk_own(n.input) if is_part(x)), None)
        if not isinstance(main, Project) or not isinstance(main.input, Aggregate):
            raise PlanBug("bug.beside", detail="groups")
        grouped, other = main.input, n.other.input
        assert isinstance(other, Aggregate)
        keys = {k.name: k for k in grouped.grain}
        if any(keys.get(k.name) != k for k in other.grain) or len(other.grain) >= len(keys):
            raise PlanBug("bug.beside", detail="grain")
        figures = frozenset(m.measure.source for m in grouped.measures)
        if _question_rows(grouped.input, figures) != other.input:
            raise PlanBug("bug.beside", detail="rows")
        overall = {m.name for m in other.measures if m.measure.overall is not None}
        if not set(n.figures) <= overall:
            raise PlanBug("bug.beside", detail="figures")
        found |= set(n.figures)
    if found != asked:
        raise PlanBug("bug.beside", detail="figures")


def _aggregates(plan: Part) -> list[Aggregate]:
    return [n for n in walk(plan) if isinstance(n, Aggregate)]


def check_i2(plan: Part, spec: BoundSpec) -> None:
    """Over each aggregation (a Combine's parts each)."""
    found = _aggregates(plan)
    if not found:
        _check_i2(plan, None, spec)
    for grouped in found:
        _check_i2(grouped, grouped, spec)


def _check_i2(plan: Part, grouped: Aggregate | None, spec: BoundSpec) -> None:
    timed = [m for m in grouped.measures if isinstance(m, TimedAgg)] if grouped else []
    times = {(m.time_dim.table.id, m.time_dim.name) for m in timed}
    times |= {(s.time.table.id, s.time.name) for s in spec.steps}
    if not timed and not spec.steps and spec.period is not None and spec.period.column is not None:
        times = {(spec.period.column.table.id, spec.period.column.name)}
    if grouped is not None and not grouped.measures:
        # The groups alone, every figure asked over more rows than theirs (measure.overall): of
        # the rows in the period by the date those are counted by.
        times |= {
            (m.time.table.id, m.time.name) for m in spec.measures if isinstance(m, TimedMeasure)
        }
    filtered: set[tuple[str, str]] = set()
    for f in walk_own(plan):
        if not isinstance(f, Filter):
            continue
        if f.scope == "partition" and as_of_days(timed, f.predicate):
            continue  # the snapshot's days a count along another date is read on one of
        parts = (
            [f.predicate]
            if isinstance(f.predicate, InPeriod)
            else list(f.predicate.parts)
            if isinstance(f.predicate, AnyInPeriod)
            else []
        )
        for p in parts:
            key = (p.column.table.id, p.column.name)
            if key not in times:
                raise PlanBug("bug.period_column", column=p.column.name)
            if isinstance(f.predicate, InPeriod):
                filtered.add(key)
    if spec.period is None:
        return
    for m in timed:
        if m.period is None and (m.time_dim.table.id, m.time_dim.name) not in filtered:
            raise PlanBug("bug.period_column", column=m.time_dim.name)


def _read_columns(plan: Part) -> Iterable[BoundColumn]:
    for n in walk_own(plan):
        if isinstance(n, Filter) and isinstance(
            n.predicate, BoundPredicate | BoundCompared | BoundOneRow | BoundThingRows | BoundTree
        ):
            yield from condition_columns(n.predicate)
        elif isinstance(n, Filter) and isinstance(n.predicate, InPeriod):
            yield n.predicate.column
        elif isinstance(n, GrainKey) and n.labels is not None:
            yield from (x for c, _ in n.labels.branches for x in condition_columns(c))
        elif isinstance(n, GrainKey):
            yield n.column
        elif isinstance(n, TimedAgg | TimelessAgg):
            if n.measure.target is not None:
                yield n.measure.target
            if n.measure.expression is not None:
                yield from columns_of(n.measure.expression)
            yield from (x for p in n.own for x in condition_columns(p))
        elif isinstance(n, SemiJoin):
            yield from n.mine  # whose the counted row is, said by the row it belongs to


def check_i6(plan: Part) -> None:
    """Within each aggregation: parts of other tables reach a table their own way. Each
    reading on its own (the counted rows, and apart from them another table's rows a
    rows_in reads, an inner query, the rows a point is picked from): two readings may
    each reach a table by their own table's join (a window's anchor of the same game).
    Explicitly selected roles are separate readings; automatic readings of one logical
    parent (physical table and parent conditions) must still agree on their path."""
    found: list[Part] = [*_aggregates(plan)]
    for grouped in found or [plan]:
        for scope in _scopes(grouped):
            _check_i6(scope)


def _scopes(plan: Part) -> Iterable[Part]:
    """The plan's own reading, then each reading below it apart from it (walk_own)."""
    yield plan
    for n in walk(plan):
        if isinstance(n, InnerRows):
            # Each aggregation of an inner query on its own: figures of several tables are
            # each part's reading (a Meet's), as an outer question's are (check_i6).
            yield from _aggregates(n.query)
        elif isinstance(n, SemiJoin | Pick | Nearby):
            yield from children(n)
        elif isinstance(n, MembershipRows):
            yield from n.lookups


def _check_i6(plan: Part) -> None:
    chains: dict[tuple[str, tuple[tuple[str, str, str], ...]], set[tuple[str, ...]]] = {}
    for c in _read_columns(plan):
        if c.via and not c.via_selected:
            parent = (c.table.id, tuple(sorted(c.via[-1].parent_conditions)))
            chains.setdefault(parent, set()).add(tuple(j.id for j in c.via))
    for (table, _conditions), found in chains.items():
        if len(found) > 1:
            raise PlanBug(
                "bug.path", table=table, chains=" | ".join(" → ".join(c) for c in sorted(found))
            )


def conditions_of(n: Part) -> list[BoundCondition]:
    """The conditions a node holds on the rows below it: the question's, any figure's, a label's
    of each row, a figure's own."""
    if isinstance(n, Filter) and isinstance(n.predicate, AnyFigure):
        return [c for figure in n.predicate.figures for c in figure]
    if isinstance(n, Filter) and isinstance(
        n.predicate, BoundPredicate | BoundCompared | BoundOneRow | BoundThingRows | BoundTree
    ):
        return [n.predicate]
    if isinstance(n, GrainKey) and n.labels is not None:
        return [c for c, _ in n.labels.branches]
    return [*n.own] if isinstance(n, TimedAgg | TimelessAgg) else []


def readings(plan: Part) -> Iterable[list[Part]]:
    """The nodes of each reading of rows apart from the others: of each of the tables that meet,
    and of each reading below one (_scopes)."""
    apart: list[Part] = [*_aggregates(plan)] or [plan]
    for one in apart:
        yield from (list(walk_own(scope)) for scope in _scopes(one))


def _asked_one(
    conditions: Iterable[BoundCondition], measures: Iterable[BoundMeasure]
) -> Iterable[BoundOneRow]:
    yield from (x for c in conditions for x in one_rows_in(c) if not x.every)
    for m in measures:
        if m.expression is not None:
            yield from expression_one_rows(m.expression)


def check_one_rows(plan: Part) -> None:
    """Definition table cond.one_row: each row a reading asks to be the one of its thing is told
    where it reads that table (RowMarks, a join's picks), among the rows the table's rules keep
    and by nothing else the question asks. Of rows picked last, each figure counts the things or
    keeps one of each by itself."""
    for own in readings(plan):
        figures = [n for n in own if isinstance(n, TimedAgg | TimelessAgg)]
        asked = (c for n in own for c in conditions_of(n))
        _check_told(own, _asked_one(asked, [n.measure for n in figures]))
        for n in figures:
            _check_once([*_of_every_figure(own), *n.own], n.measure.once)
    for s in (n for n in walk(plan) if isinstance(n, SemiJoin)):
        own = list(walk_own(s.other))
        if isinstance(s.having, BoundComing):
            kept = [c for m in s.having.figures for c in m.filters]
            _check_told(own, _asked_one(kept, s.having.figures))
            for m in s.having.figures:
                _check_once([*_of_every_figure(own), *m.filters], m.once)
        elif s.having is not None:
            _check_once(_of_every_figure(own), s.having.once)


def _of_every_figure(own: list[Part]) -> list[object]:
    """What every row of a reading holds, whatever figure it is of."""
    return [n.predicate for n in own if isinstance(n, Filter)]


def _check_once(conditions: list[object], once: BoundOnce | None) -> None:
    """Of the rows kept one of each thing that a figure is of (`conditions`): those picked last are
    its things, each counted once, or it holds to the one of each by itself."""
    rows = [c for c in conditions if isinstance(c, BoundOneRow)]
    last = [c for c in rows if c.every]
    if once is not None:
        kept = bool(last) and all(set(c.each) == set(once.each) for c in last)
    else:
        kept = {c.mark() for c in last} <= {c.mark() for c in rows if not c.every}
    if not kept:
        raise PlanBug("bug.node", node="BoundOnce", detail="rows of a thing counted apart")


def _check_told(own: list[Part], asked: Iterable[BoundOneRow]) -> None:
    told: set[tuple[tuple[str, ...], BoundOneRow]] = set()
    there: tuple[str, ...]
    for n in own:
        if isinstance(n, RowMarks):
            below = [x.predicate for x in walk_own(n.input) if isinstance(x, Filter)]
            there, rules = (), tuple(below[::-1])
        elif isinstance(n, JoinN1):
            there, rules = tuple(j.id for j in n.via), n.rules
        else:
            continue
        told |= {(there, p) for p in n.picks}
        if any(p.rules != rules for p in n.picks):
            raise PlanBug("bug.node", node=type(n).__name__, detail="rows told by other rules")
    for x in asked:
        if (tuple(j.id for j in x.via), x.mark()) not in told:
            raise PlanBug("bug.node", node="RowMarks", detail=f"no row of {x.table.id} told")


def check_things(plan: Part) -> None:
    """Definition table cond.thing_rows: what each condition asks of the thing its row is of is
    read beside the row, and none is that no condition asks: one the plan dropped would be taken
    as read (I1)."""
    asked: set[str] = set()
    read: set[str] = set()
    for own in readings(plan):
        here = {x.rows.source for n in own for c in conditions_of(n) for x in things_in(c)}
        beside = {at for n in own if isinstance(n, JoinThings) for s in n.rows for at in s.source}
        if not here <= beside:
            raise PlanBug("bug.node", node="JoinThings", detail=", ".join(sorted(here - beside)))
        asked |= here
        read |= beside
    if not read <= asked:
        raise PlanBug("bug.unconsumed", fields=", ".join(sorted(read - asked)))


def check_i8(plan: Part) -> None:
    for grouped in _aggregates(plan):
        days = {s.table.id: s.days for s in own_scans(grouped)}
        for m in grouped.measures:
            if not isinstance(m, TimedAgg) or m.measure.agg != "count":
                continue
            table = m.measure.table
            several = isinstance(days.get(table.id), Within | Each)
            if several and m.time_dim.name == table.day_key and m.pick is None:
                raise PlanBug("bug.snapshot_days", measure=m.measure.label)


def _dated_columns(plan: Part) -> Iterable[tuple[BoundColumn, str]]:
    for n in walk(plan):
        if isinstance(n, Filter):
            p = n.predicate
            for part in [p] if isinstance(p, InPeriod) else getattr(p, "parts", ()):
                yield part.column, "기간"
            if isinstance(p, PartitionWindow):
                yield p.key, "파티션"
        if isinstance(n, TimedAgg):
            if n.period is not None:
                yield n.period.column, "기간"
            if n.pick is not None:
                yield n.pick.day, "기준일"
        if isinstance(n, Aggregate):
            for k in n.grain:
                if k.grain:
                    yield k.column, "시간 단위"


def check_i9(plan: Part) -> None:
    for column, use in _dated_columns(plan):
        if column.text and column.form is None:
            raise Unsupported("date.form_unknown", column=column.label, use=use)


def check_i13(plan: Part) -> None:
    for scan in scans(plan):
        if not scan.table.partition_keys:
            continue
        if not any(isinstance(n, Filter) and n.scope == "partition" for n in walk(plan)):
            raise PlanBug("bug.partition", table=scan.table.id)


# ======================================================================================
# I3: a Combine's parts are alike but for their periods
# ======================================================================================

_PERIODS = (InPeriod, AnyInPeriod, PartitionWindow, Pin, EveryPartition)


def _conditions(part: Part) -> list[tuple[str, object, bool]]:
    """What a part's rows are kept by, its period apart: the rules and the conditions,
    a rows_in's by what it ties and keeps of the other rows (their period apart)."""
    return [
        (n.scope, _alike(n.predicate), n.hidden)
        for n in walk_own(part)
        if isinstance(n, Filter) and not isinstance(n.predicate, _PERIODS)
    ]


def _alike(p: object) -> object:
    if isinstance(p, SemiJoin):
        return (
            "rows_in",
            p.table.id,
            p.mine,
            p.theirs,
            p.present,
            p.later,
            p.span,
            p.period,
            p.having,
            tuple(_conditions(p.other)),
        )
    return p


def _period_of(part: Part) -> tuple[date, date] | None:
    """The days a part counts: its period filter's, else a figure's own."""
    for n in walk_own(part):
        if isinstance(n, Filter) and isinstance(n.predicate, InPeriod) and n.scope == "row":
            return n.predicate.start, n.predicate.end
        if isinstance(n, Filter) and isinstance(n.predicate, AnyInPeriod):
            first = n.predicate.parts[0]
            return first.start, first.end
        if isinstance(n, TimedAgg) and n.period is not None:
            return n.period.start, n.period.end
    for s in own_scans(part):
        if isinstance(s.days, Within):
            return s.days.start, s.days.end
    for n in walk_own(part):
        if isinstance(n, Filter) and isinstance(n.predicate, InPeriod):
            return n.predicate.start, n.predicate.end
    return None


def _measures_alike(grouped: Aggregate) -> list[tuple[object, ...]]:
    return [
        (m.name, m.measure, m.own, m.shown, isinstance(m, TimedAgg) and m.time_dim)
        for m in grouped.measures
    ]


def check_i3(plan: Part) -> None:
    for combine in (n for n in walk(plan) if isinstance(n, Combine)):
        parts = combine.parts
        grouped = [p.input for p in parts]
        assert all(isinstance(g, Aggregate) for g in grouped)
        first = grouped[0]
        assert isinstance(first, Aggregate)
        for other in grouped[1:]:
            assert isinstance(other, Aggregate)
            if [(k.name, k.column, k.grain) for k in other.grain] != [
                (k.name, k.column, k.grain) for k in first.grain
            ]:
                raise PlanBug("bug.combine", detail="grain")
            if _measures_alike(other) != _measures_alike(first):
                raise PlanBug("bug.combine", detail="measures")
        if len({s.table.id for p in parts for s in own_scans(p)}) != 1:
            raise PlanBug("bug.combine", detail="tables")
        if any(_conditions(p) != _conditions(parts[0]) for p in parts[1:]):
            raise PlanBug("bug.combine", detail="rules and conditions")
        periods = [_period_of(p) for p in parts]
        if any(p is None for p in periods):
            raise PlanBug("bug.combine", detail="periods")
        spans = sorted(p for p in periods if p is not None)
        if any(a[1] >= b[0] for a, b in pairwise(spans)):
            raise PlanBug("bug.combine", detail="periods, which overlap")
    for meet in (n for n in walk(plan) if isinstance(n, Meet)):
        shown = [p.question if isinstance(p, Combine) else p for p in meet.parts]
        grains = []
        for s in shown:
            assert isinstance(s.input, Aggregate)
            grains.append([(k.name, k.grain) for k in s.input.grain])
        if any(g != grains[0] for g in grains[1:]):
            raise PlanBug("bug.meet", detail="grain")
        # The parts count one period, each moved as it names (definition table shift.period).
        shifts = meet.shifts or (None,) * len(shown)
        periods = [_period_of(s) for s in shown]
        read = {shift: period for shift, period in zip(shifts, periods, strict=True)}
        if any(read[shift] != period for shift, period in zip(shifts, periods, strict=True)):
            raise PlanBug("bug.meet", detail="periods")
        base = read.get(None)
        for shift, period in read.items():
            if shift is not None and base is not None and period != shifted_period(*base, shift):
                raise PlanBug("bug.meet", detail="periods, moved")
        asked = [_asked_conditions(s, meet.shares) for s in shown]
        if any(a != asked[0] for a in asked[1:]):
            raise PlanBug("bug.meet", detail="question's conditions")


def _asked_conditions(part: Part, shares: tuple[tuple[str, ...], ...] = ()) -> frozenset[str]:
    """The question's conditions a part's rows are kept by (each read on its table), a
    default filter's share on its table read as the default's (its first share's path)."""
    one = {path: group[0] for group in shares for path in group}
    return frozenset(
        one.get(path, path)
        for n in walk(part)
        if isinstance(n, Filter) and n.scope == "row"
        for path in n.source
        if path.startswith("filters[")
    )


# ======================================================================================
# I5: what does not add up is not added up again
# ======================================================================================


def _figures_of(plan: Part) -> dict[str, tuple[TimedAgg | TimelessAgg, bool, Project]]:
    """Each output of the plan's parts: its measure, whether it is a ratio, and the part
    that aggregates it (a drill-across's parts each their own)."""
    found: dict[str, tuple[TimedAgg | TimelessAgg, bool, Project]] = {}
    for n in walk_own(plan):
        if not is_part(n):
            continue
        assert isinstance(n, Project) and isinstance(n.input, Aggregate)
        measures = {m.name: m for m in n.input.measures}
        for o in n.outputs:
            name = o.value.above if isinstance(o.value, Ratio) else o.value
            if name in measures:
                found.setdefault(o.name, (measures[name], isinstance(o.value, Ratio), n))
    return found


def _one_day_each(part: Project, day: str | None) -> bool:
    """Whether each group of the part's figures is of one of the snapshot's days: broken
    down by that day, day by day; else its rows read one day."""
    assert isinstance(part.input, Aggregate)
    keys = [k for k in part.input.grain if k.grain and k.column.name == day and not k.column.via]
    if keys:
        return keys[0].grain == "day"
    days = {s.table.id: s.days for s in own_scans(part)}
    return all(
        not isinstance(d, Within | Each) or (isinstance(d, Within) and d.start == d.end)
        for d in days.values()
    )


def check_i5(plan: Part) -> None:
    """Each figure added up again is read on the part that aggregates it: its own groups
    and its own rows (the refusal's reading, plan/derived._refuse_readding). An inner
    query's figures (over) on their own, by their own names."""
    for n in walk(plan):
        if isinstance(n, InnerRows):
            _check_i5(n.query)
    _check_i5(plan)


def _check_i5(plan: Part) -> None:
    figures = _figures_of(plan)
    made = {f.name: f for n in walk_own(plan) if isinstance(n, Derive | Window) for f in n.figures}

    def readd(
        name: str, what: str, *, along: str | None = None, within: Collection[str] | None = None
    ) -> None:
        """The operation adds over the grain key `along` (a running total), or over every
        key but those `within` (a share); a sum of two figures over none. A figure made of
        others adds up as the sums and differences it is made of do (definition table
        derive.chain), and in a sum of its own row alone what was so far or before of one."""
        own_row = along is None and within is None
        left, seen = [name], set[str]()
        while left:
            if (at := left.pop()) in seen:
                continue
            seen.add(at)
            f = made.get(at)
            if f is None:
                readd_counted(at, what, along=along, within=within)
            elif isinstance(f, DerivedFigure) and f.op in ("sum", "difference"):
                left += f.reads
            elif own_row and isinstance(f, WindowFigure) and f.op in ("previous", "running_total"):
                left.append(f.of)
            else:
                raise PlanBug("bug.additive", measure=at, what=what)

    def readd_counted(
        name: str, what: str, *, along: str | None, within: Collection[str] | None
    ) -> None:
        if name not in figures:
            return
        m, ratio, part = figures[name]
        additivity, once = m.measure.additivity, m.measure.once
        groups = along is not None or within is not None
        again = once is not None and (once.spread if groups else once.mixed)
        if ratio or again or additivity.kind == "non_additive" or (m.measure.whole and groups):
            raise PlanBug("bug.additive", measure=m.measure.label, what=what)
        if additivity.kind != "semi_additive":
            return
        day = additivity.along
        assert isinstance(part.input, Aggregate)
        sums = any(
            (k.name == along or (within is not None and k.name not in within))
            and k.grain
            and k.column.name == day
            and not k.column.via
            for k in part.input.grain
        )
        one_day = _one_day_each(part, day)
        if readds_snapshot_days(m.measure.agg, one_day_each=one_day, sums_its_day=sums):
            raise PlanBug("bug.additive", measure=m.measure.label, what=what)

    for n in walk_own(plan):
        if isinstance(n, Window):
            axis = spine_of(n).axis
            for f in n.figures:
                if f.op == "running_total":
                    readd(f.of, "running_total", along=axis)
        elif isinstance(n, Derive):
            for d in n.figures:
                if d.op == "share":
                    readd(d.of, "share", within=d.within)
                elif d.op == "sum":
                    readd(d.of, "sum")
                    if d.other is not None:
                        readd(d.other, "sum")


def check_i10(plan: Part, spec: BoundSpec) -> None:
    """Rows elsewhere are read by their table's rules: every rule of the other table a
    rows_in reads is a rule Filter of its rows (I10)."""
    for s in (n for n in walk(plan) if isinstance(n, SemiJoin | Pick | Nearby)):
        kept = {n.predicate for n in walk(s.other) if isinstance(n, Filter) and n.scope == "rule"}
        missing = [r for r in spec.rules_of(s.table.id) if r not in kept]
        if missing:
            raise PlanBug("bug.semi_rules", table=s.table.id, rules=len(missing))
    for n in walk_own(plan):
        if isinstance(n, Roster):
            _check_roster(n, spec)
        elif isinstance(n, InnerRows) and spec.inner is not None:
            # An inner query's things are its own question's, never the outer's.
            for inside in walk_own(n.query):
                if isinstance(inside, Roster):
                    _check_roster(inside, spec.inner)
    for member in (n for n in walk(plan) if isinstance(n, MembershipRows)):
        for scope in (member.input, *member.lookups):
            own = list(walk_own(scope))
            kept = {n.predicate for n in own if isinstance(n, Filter) and n.scope == "rule"}
            for scan in (n for n in own if isinstance(n, Scan)):
                missing = [rule for rule in spec.rules_of(scan.table.id) if rule not in kept]
                if missing:
                    raise PlanBug("bug.semi_rules", table=scan.table.id, rules=len(missing))


def _check_roster(roster: Roster, spec: BoundSpec) -> None:
    """Definition table roster.every: the things are the rows of the one table that registers
    them, each kept by its rules (I10) and the question's conditions on it, by nothing else:
    no period, no condition of the counted rows, no other table's."""
    asked = spec.roster
    if asked is None:
        raise PlanBug("bug.roster", detail="unasked")
    own = list(walk_own(roster.every))
    if [s.table.id for s in own if isinstance(s, Scan)] != [asked.table.id]:
        raise PlanBug("bug.roster", detail="table")
    kept = [(n.scope, n.predicate) for n in own if isinstance(n, Filter)]
    expected = [("rule", r) for r in asked.rules] + [("row", p) for _, p in asked.filters]
    if kept[::-1] != expected:
        raise PlanBug("bug.roster", detail="conditions")
    figures = {o.name for o in _first_part(roster.input).outputs} - set(roster.on)
    if isinstance(roster.input, Project) and {f.name for f in roster.figures} != figures:
        raise PlanBug("bug.roster", detail="figures")
    if roster.blank is not bool(asked.blank):
        raise PlanBug("bug.roster", detail="blank")


def _first_part(rows: Project | Meet) -> Project:
    found = rows.parts[0] if isinstance(rows, Meet) else rows
    return found.question if isinstance(found, Combine) else found


# Where each node is in the order of a question (D11): 1 the rows, 2 their aggregate,
# then over the aggregated rows 3 the derived figures (lookbacks, shares, derivations)
# over every group, 4 compare, 5 the first n per group, 6 top/offset. None: a node of
# the rows' shape (outputs, order), which keeps every row. A node is given its place
# when it is added (test_post_aggregation_order).
PLACE: dict[type[Part], int | None] = {
    Scan: 1,
    JoinN1: 1,
    JoinPeriods: 1,
    JoinThings: 1,
    RowMarks: 1,
    Filter: 1,
    SemiJoin: 1,
    Nearby: 1,
    Pick: 1,
    PointAt: 1,
    InWindow: 1,
    Elapsed: 1,
    Gaps: 1,
    InnerRows: 1,
    MembershipRows: 1,
    GrainKey: 1,
    FunnelRows: 1,
    FunnelStep: 1,
    TimedAgg: 2,
    TimelessAgg: 2,
    Aggregate: 2,
    Meet: 2,
    # The things no row is counted for are groups before any figure is made of the groups.
    Roster: 2,
    Combine: 2,
    TimeSpine: 2,
    Funnel: 2,
    Window: 3,
    MembershipTotals: 3,
    Trim: 3,
    Observed: 3,
    Derive: 3,
    # Beside the aggregated rows (measure.overall): a figure of more rows set beside every
    # group, over the calendar and the figures read back, before any figure is made of it.
    Beside: 3,
    # Each group labelled by its figures (measure.labels), made figures included, before
    # the groups are kept by them or the first n taken.
    Labelled: 4,
    Keep: 4,
    Rank: 5,
    Limit: 6,
    Project: None,
    Output: None,
    Sort: None,
}


def check_i16(plan: Part) -> None:
    """I16: down from each node after the aggregate, through the nodes after it, each is
    of an earlier place or the same one, and they stand on an aggregate."""
    for node in walk(plan):
        place = PLACE[type(node)]
        if place is None or place < 3:
            continue
        below = getattr(node, "input", None)
        while isinstance(below, Part) and (PLACE[type(below)] or 3) >= 3:
            if (PLACE[type(below)] or 0) > place:
                raise PlanBug("bug.order", above=type(node).__name__, below=type(below).__name__)
            below = getattr(below, "input", None)
        if not isinstance(below, Part) or PLACE[type(below)] != 2:
            raise PlanBug("bug.order", above=type(node).__name__, below=type(below).__name__)


def check_plan(plan: Part, spec: BoundSpec, *, rewritten: bool = False) -> None:
    """The invariants read on the plan alone, before it is lowered. `rewritten`: after
    rewrite, which merges only parts it shows alike (I3, and that a figure over every row is of
    the groups' rows, held of the plan it began from; a merged part's period is both its
    readings')."""
    check_i1(plan, spec)
    check_i2(plan, spec)
    if not rewritten:
        check_i3(plan)
        check_beside(plan, spec)
    check_i5(plan)
    check_i6(plan)
    check_i10(plan, spec)
    check_one_rows(plan)
    check_things(plan)
    check_i8(plan)
    check_i9(plan)
    check_i13(plan)
    check_i16(plan)
    check_membership(plan, spec)
    check_spine_groups(plan)
    check_decimals(plan)


def check_decimals(plan: Part) -> None:
    """Definition table measure.decimals: a figure is rounded where the answer shows it,
    the answer's own outputs (plan/decimals.py), never below them: what orders, cuts,
    compares or derives reads the value before."""
    projects = [node for node in walk(plan) if isinstance(node, Project)]
    for node in projects:
        shown = node is projects[0]
        for o in node.outputs:
            if o.decimals is not None and not (shown and o.role == "measure"):
                raise PlanBug(
                    "bug.node", node="Project", detail=f"{o.name} rounded where it is not shown"
                )


def check_membership(plan: Part, spec: BoundSpec) -> None:
    members = [node for node in walk(plan) if isinstance(node, MembershipRows)]
    if spec.membership is None:
        if members:
            raise PlanBug(
                "bug.node", node="MembershipRows", detail="membership has no bound reading"
            )
        return
    if len(members) != 1 or members[0].binding != spec.membership:
        raise PlanBug(
            "bug.node", node="MembershipRows", detail="membership differs from its bound reading"
        )
    aggregates = [node for node in walk(plan) if isinstance(node, Aggregate)]
    if len(aggregates) != 1 or aggregates[0].input is not members[0]:
        raise PlanBug(
            "bug.node", node="MembershipRows", detail="membership has one direct aggregation"
        )
    aggregate = aggregates[0]
    if (
        len(aggregate.measures) != 1
        or aggregate.measures[0].measure.agg != "count_distinct"
        or aggregate.measures[0].measure.target != spec.membership.fact
        or aggregate.measures[0].measure.additivity.kind != "non_additive"
        or not aggregate.grain
        or aggregate.grain[0].column != spec.membership.category
        or any(
            key.column not in (spec.membership.category, spec.membership.category_name)
            for key in aggregate.grain
        )
    ):
        raise PlanBug(
            "bug.node",
            node="MembershipRows",
            detail="membership must count its canonical fact key by canonical categories",
        )


def check_membership_sql(plan: Part, lowered: Lowered) -> None:
    """Every explicit membership edge keeps its exact keys and parent conditions.

    Tags locate an edge, not its expected SQL: expected predicates come independently
    from the immutable binding. A removed tag, changed role or altered ON fails closed.
    """
    expected = {}
    bindings = {}
    for node in walk(plan):
        if isinstance(node, MembershipRows):
            b = node.binding
            bindings[b.source] = b
            expected.update(
                {
                    (b.source, "entity"): b.entity_join,
                    (b.source, "category"): b.category_join,
                    **{(b.source, f"path:{i}"): join for i, join in enumerate(b.entity.via)},
                }
            )
    if not expected:
        return
    # Over kept categories the totals' subquery reads the same membership rows again (its
    # figure with no grain): each copy is checked as the one, never edges of both mixed.
    totals = [
        sub for sub in lowered.tree.find_all(exp.Subquery) if sub.meta.get("membership_totals")
    ]
    subset = {source for source, b in bindings.items() if b.categories}
    if {t.meta["membership_totals"] for t in totals} != subset or len(totals) != len(subset):
        raise PlanBug("bug.node", node="MembershipTotals", detail="SQL lost a subset total")
    _check_membership_copy(lowered.tree, expected, bindings, apart=tuple(totals))
    for total in totals:
        _check_membership_copy(total.this, expected, bindings)


def _under(node: exp.Expr, apart: tuple[exp.Expr, ...]) -> bool:
    parent = node.parent
    while parent is not None:
        if any(parent is a for a in apart):
            return True
        parent = parent.parent
    return False


def _check_membership_copy(
    tree: exp.Expr,
    expected: dict[tuple[str, str], BoundJoin],
    bindings: dict[str, BoundMembership],
    *,
    apart: tuple[exp.Expr, ...] = (),
) -> None:
    """One copy of the membership rows in `tree`, the copies under `apart` left out."""

    def own(kind: type[exp.Expr]) -> list[exp.Expr]:
        return [n for n in tree.find_all(kind) if not _under(n, apart)]

    from core.query.plan.lower_membership import CATEGORY, FACT, NAME
    from core.query.plan.lower_values import typed
    from core.sqltree import all_of, column

    found = set()
    tagged = {}
    for joined in own(exp.Join):
        on = joined.args.get("on")
        tag = on.meta.get("membership_edge") if isinstance(on, exp.Expr) else None
        if tag is None:
            continue
        source, role, ident, child, parent = tag
        key = (source, role)
        bound = expected.get(key)
        if bound is None or key in found or bound.id != ident:
            raise PlanBug("bug.node", node="MembershipRows", detail="SQL changed a membership role")
        scope = joined.parent
        if not isinstance(scope, exp.Select):
            raise PlanBug("bug.node", node="MembershipRows", detail="SQL lost the membership scope")
        base = scope.args.get("from_")
        if not isinstance(base, exp.From):
            raise PlanBug("bug.node", node="MembershipRows", detail="SQL lost its membership input")
        if role.startswith("path:"):
            index = int(role.partition(":")[2])
            previous = [
                other
                for other in scope.args.get("joins", [])
                if isinstance(other.args.get("on"), exp.Expr)
                and other.args["on"].meta.get("membership_edge", (None, None))[:2]
                == (source, f"path:{index - 1}")
            ]
            actual_child = (
                base.this.alias_or_name
                if index == 0
                else (previous[0].this.alias_or_name if len(previous) == 1 else "")
            )
        else:
            actual_child = base.this.alias_or_name
        actual_parent = joined.this.alias_or_name
        if child != actual_child or parent != actual_parent:
            raise PlanBug("bug.node", node="MembershipRows", detail="SQL crossed membership scopes")
        target = joined.this.this if isinstance(joined.this, exp.Subquery) else None
        actual = target.args.get("from_") if isinstance(target, exp.Select) else None
        physical = actual.this if isinstance(actual, exp.From) else None
        if not isinstance(physical, exp.Table) or (physical.db, physical.name) != (
            bound.parent.database,
            bound.parent.name,
        ):
            raise PlanBug(
                "bug.node", node="MembershipRows", detail="SQL changed a membership table"
            )
        predicates: list[exp.Expr] = [
            exp.EQ(this=column(child, left), expression=column(parent, right))
            for left, right in bound.pairs
        ]
        predicates.extend(
            exp.EQ(this=column(parent, name), expression=typed(kind, value))
            for name, value, kind in bound.parent_conditions
        )
        if on != all_of(predicates):
            raise PlanBug(
                "bug.node", node="MembershipRows", detail="SQL changed a membership predicate"
            )
        wanted = "LEFT" if role.startswith("path:") else "INNER"
        if (joined.args.get("side") or joined.args.get("kind") or "").upper() != wanted:
            raise PlanBug(
                "bug.node", node="MembershipRows", detail="SQL changed membership preservation"
            )
        found.add(key)
        tagged[key] = joined
    if found != set(expected):
        raise PlanBug(
            "bug.node", node="MembershipRows", detail="SQL lost a membership relationship"
        )
    for source, binding in bindings.items():
        pairs = [node for node in own(exp.Select) if node.meta.get("membership_pairs") == source]
        rows = [node for node in own(exp.Select) if node.meta.get("membership_rows") == source]
        attachments = [
            node for node in own(exp.Join) if node.meta.get("membership_attachment") == source
        ]
        if len(pairs) != 1 or len(rows) != 1 or len(attachments) != 1:
            raise PlanBug(
                "bug.node", node="MembershipRows", detail="SQL lost a membership relation"
            )
        pair, row, attachment = pairs[0], rows[0], attachments[0]
        for selected, root in ((pair, binding.bridge), (row, binding.fact.table)):
            source_from = selected.args.get("from_")
            source_query = (
                source_from.this.this
                if isinstance(source_from, exp.From) and isinstance(source_from.this, exp.Subquery)
                else None
            )
            source_root = (
                source_query.args.get("from_") if isinstance(source_query, exp.Select) else None
            )
            physical = source_root.this if isinstance(source_root, exp.From) else None
            if not isinstance(physical, exp.Table) or (physical.db, physical.name) != (
                root.database,
                root.name,
            ):
                raise PlanBug(
                    "bug.node", node="MembershipRows", detail="SQL changed a membership source"
                )
        if (
            tagged[(source, "entity")].parent is not pair
            or tagged[(source, "category")].parent is not pair
            or len(pair.args.get("joins", [])) != 2
            or len(row.args.get("joins", [])) != len(binding.entity.via) + 1
            or any(
                tagged[(source, f"path:{i}")].parent is not row
                for i in range(len(binding.entity.via))
            )
        ):
            raise PlanBug(
                "bug.node", node="MembershipRows", detail="SQL mixed membership relationship scopes"
            )
        if not pair.args.get("distinct") or not row.args.get("distinct"):
            raise PlanBug(
                "bug.node", node="MembershipRows", detail="SQL did not deduplicate membership"
            )
        if (
            attachment.parent is not row
            or not isinstance(attachment.this, exp.Subquery)
            or attachment.this.this is not pair
        ):
            raise PlanBug(
                "bug.node", node="MembershipRows", detail="SQL attached a different membership"
            )
        # Kept categories: a fact in none of them is not asked of (INNER); else kept apart.
        kept = "INNER" if binding.categories else "LEFT"
        if (attachment.args.get("side") or attachment.args.get("kind") or "").upper() != kept:
            raise PlanBug(
                "bug.node", node="MembershipRows", detail="SQL dropped unclassified facts"
            )
        base = row.args["from_"].this.alias_or_name
        owner = (
            tagged[(source, f"path:{len(binding.entity.via) - 1}")].this.alias_or_name
            if binding.entity.via
            else base
        )
        member = attachment.this.alias_or_name
        if attachment.args.get("on") != exp.EQ(
            this=column(owner, binding.entity.name), expression=column(member, "e")
        ):
            raise PlanBug(
                "bug.node", node="MembershipRows", detail="SQL changed the canonical membership tie"
            )
        entity = tagged[(source, "entity")].this.alias_or_name
        category = tagged[(source, "category")].this.alias_or_name
        expected_pairs = [
            (column(entity, binding.entity.name), "e"),
            (column(category, binding.category.name), "c"),
            *(
                [(column(category, binding.category_name.name), "n")]
                if binding.category_name
                else []
            ),
        ]
        expected_rows = [
            (column(base, binding.fact.name), FACT),
            (column(member, "c"), CATEGORY),
            *([(column(member, "n"), NAME)] if binding.category_name else []),
        ]
        for selected, required in ((pair, expected_pairs), (row, expected_rows)):
            if len(selected.expressions) != len(required) or any(
                not isinstance(actual, exp.Alias) or actual.alias != name or actual.this != value
                for actual, (value, name) in zip(selected.expressions, required, strict=True)
            ):
                raise PlanBug(
                    "bug.node", node="MembershipRows", detail="SQL changed membership identities"
                )


def check_spine_groups(plan: Part) -> None:
    """A calendar crosses its buckets only with groups apart from its time column: a key
    on that column itself (its raw value, another bucket of it) decides the bucket, and
    crossed with the calendar makes groups no row can be of (compiler_semantics.ko.txt), the
    column of any figure's bucket (nodes.own_time_key)."""
    for spine in (n for n in walk(plan) if isinstance(n, TimeSpine)):
        found = own_time_key(spine.input, spine.axis)
        if found is not None and found[1].name in spine.groups:
            raise PlanBug("bug.spine_own_time", axis=found[0].label, group=found[1].label)


def _tables(sql: str) -> set[str]:
    statement = sqlglot.parse_one(sql, dialect=DIALECT)
    ctes = {c.alias_or_name.lower() for c in statement.find_all(exp.CTE)}
    return {
        f"{t.db}.{t.name}"
        for t in statement.find_all(exp.Table)
        if t.db or t.name.lower() not in ctes
    }


def check_i11(
    snapshot: KnowledgeSnapshot,
    lowered: Lowered,
    checked: Lowered | None,
    stripped: Lowered | None,
) -> None:
    """`checked`: lowered without the hidden rules; `stripped`: the plan with its hidden
    rule Filters taken out, lowered: the two must be the same query."""
    sql = lowered.tree.sql(dialect=DIALECT)
    from core.knowledge.sql import execution_tables

    locations = execution_tables(snapshot)
    physical = {f"{locations[id].database}.{locations[id].name}" for id in lowered.reads}
    if _tables(sql) != physical:
        raise PlanBug("bug.reads", plan=sorted(physical), sql=sorted(_tables(sql)))
    shown = checked or lowered
    shown_sql = shown.tree.sql(dialect=DIALECT)
    if (
        checked is not None
        and stripped is not None
        and stripped.tree.sql(dialect=DIALECT) != shown_sql
    ):
        raise PlanBug("bug.scope", detail="checked_sql is not the plan without its hidden rules")
    try:
        sources = {snapshot.table(id).source_id for id in shown.reads}
        source_id = next(iter(sources)) if len(sources) == 1 else None
        read = guard_sql(shown_sql, source_columns(snapshot, source_id))
    except Refused as error:
        raise PlanBug("bug.reads", plan=sorted(shown.reads), sql=str(error)) from error
    if read != set(shown.reads):
        raise PlanBug("bug.reads", plan=sorted(shown.reads), sql=sorted(read))


def check_i12(plan: Part, noted: set[int]) -> None:
    """`noted`: the ids of the nodes a note was derived from."""
    for n in walk(plan):
        if changes_meaning(n) and id(n) not in noted:
            raise PlanBug("bug.note", node=type(n).__name__)


def changes_meaning(n: Part) -> bool:
    """A node the answer must say it read so: a rule, the partition read, the period,
    a snapshot's day, a joined snapshot's newest day, a near-unique parent joined, a
    condition that keeps rows without a value."""
    if isinstance(n, Filter):
        if n.scope in ("rule", "partition"):
            return True
        if isinstance(n.predicate, InPeriod | AnyInPeriod):
            return True
        p = n.predicate
        if isinstance(p, SemiJoin | Nearby):
            return True
        if isinstance(p, BoundCompared | BoundOneRow | BoundThingRows | BoundTree):
            return True  # a tree or numbers compared, said in words (definition table cond.tree)
        return isinstance(p, BoundPredicate) and keeps_null(p)
    if isinstance(n, GrainKey) and (n.presence is not None or n.labels is not None):
        return True
    if isinstance(n, Gaps | Funnel | Pick | JoinThings | MembershipRows | MembershipTotals):
        return True
    if isinstance(n, Scan) and n.members:
        return True  # rows of a family read combined (family.combined)
    if isinstance(n, JoinN1) and n.via[-1].on_newest:
        return True  # a daily snapshot read on its newest day (join.snapshot_day)
    if isinstance(n, JoinN1) and n.via[-1].evidence.parent_repeats:
        return True  # a near-unique parent: rows of a repeated key read twice
    if isinstance(n, TimedAgg | TimelessAgg) and (n.presence or n.measure.expression):
        return True  # rows elsewhere; a number computed on each row (measure.expression)
    if isinstance(n, TimedAgg | TimelessAgg) and any(
        isinstance(c, BoundCompared | BoundOneRow | BoundThingRows | BoundTree) for c in n.own
    ):
        return True  # its own tree, or numbers compared (definition table cond.tree)
    if isinstance(n, TimedAgg | TimelessAgg) and (
        n.empty.past_data is not None or n.empty.before_data is not None
    ):
        return True
    if isinstance(n, TimedAgg):
        return n.pick is not None or n.period is not None
    if isinstance(n, TimeSpine):
        # Buckets read back before the question's, a snapshot's days without one, the
        # buckets after the data's newest day.
        return n.read_back or any(
            f.coverage.taken is not None
            or f.coverage.until is not None
            or f.coverage.since is not None
            for f in n.figures
        )
    if isinstance(n, Derive):
        # A place among the rows (definition table derive.rank): which rows it is among, in
        # which direction, and how ties are placed, said. A figure of a formula
        # (derive.formula): what it is computed as.
        return any(f.places or f.formula is not None for f in n.figures)
    return isinstance(n, Rank | Keep | Labelled | Meet | Roster | Beside)


def keeps_null(p: BoundPredicate) -> bool:
    return p.op in ("!=", "not in", "not like") and p.column.nullable


def check_i14(shown: Project, lowered: Lowered) -> None:
    select = lowered.select
    items = select.expressions
    carried = [i.alias_or_name for i in items[len(shown.outputs) :]]
    if carried != list(shown.carried):
        raise PlanBug("bug.output_type", output=", ".join(carried), declared="carried", lowered="-")
    for o, item in zip(shown.outputs, items[: len(shown.outputs)], strict=True):
        value = item.this if isinstance(item, exp.Alias) else item
        declared = exp.DataType.build(o.sql_type, dialect=DIALECT)
        if not isinstance(value, exp.Cast) or value.to != declared:
            raise PlanBug(
                "bug.output_type",
                output=o.name,
                declared=o.sql_type,
                lowered=value.sql(dialect=DIALECT)[:60],
            )


def project_of(plan: Part) -> Project:
    return next(n for n in walk(plan) if isinstance(n, Project))


def check_i17(sql: str) -> None:
    """I17: no select requires one column to equal two values at once."""
    column = contradiction(sql)
    if column is not None:
        raise PlanBug("bug.contradiction", column=column)
