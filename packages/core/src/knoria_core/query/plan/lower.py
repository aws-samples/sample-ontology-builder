"""lower: LogicalPlan -> one sqlglot tree (COMPILER-DESIGN.md §2.6).

One function per node kind, aliases from one Names issuer walked in the plan's order
(the same plan, the same SQL), output positions counted from the Project's outputs, and
every output CAST to the type the Project declares (I14). Predicates follow §2.3 as the
spec interpreter does: the complements (`!=`, `not in`, `not like`) keep NULL rows.
"""

from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any

from sqlglot import exp

from knoria_core.knowledge.row_identity import is_text, marker_literal, row_identity_of
from knoria_core.knowledge.row_identity import who as row_who
from knoria_core.query.plan.bound import (
    BoundColumn,
    BoundInside,
    BoundJoin,
    BoundPredicate,
    OwnRule,
    ParentRule,
)
from knoria_core.query.plan.errors import PlanBug, Unsupported
from knoria_core.query.plan.nodes import (
    AggMeasure,
    Aggregate,
    AnyInPeriod,
    Combine,
    Compared,
    Coverage,
    Derive,
    DerivedFigure,
    Elapsed,
    EveryPartition,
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
    Keep,
    LastPer,
    Limit,
    Meet,
    PartitionWindow,
    Pick,
    Pin,
    Plan,
    PointAt,
    Project,
    Rank,
    Ratio,
    Relation,
    Scan,
    SemiJoin,
    Sort,
    SpineFigure,
    TimedAgg,
    TimeSpine,
    Trim,
    Window,
    WindowFigure,
    is_part,
    spine_of,
)
from knoria_core.query.plan.periods import bucket_start
from knoria_core.query.snapshot_taken import held_days, taken_columns, taken_counts, taken_flag
from knoria_core.sqltree import (
    Key,
    Names,
    aliased,
    all_of,
    any_of,
    cast,
    compact_day,
    cut_first,
    fragment,
    iso_day,
    number,
    string,
    subquery,
    text_day,
)
from knoria_core.sqltree import column as col
from knoria_core.sqltree import table as table_ref

_NUMERIC = ("tinyint", "smallint", "int", "integer", "bigint", "float", "real", "double", "decimal")
_PERCENTILES = {"median": 0.5, "p90": 0.9, "p95": 0.95, "p99": 0.99}
_POSITIVE = {"!=": "=", "not in": "in", "not like": "like"}


# ======================================================================================
# Values, days and predicates
# ======================================================================================


def typed(kind: str, value: str) -> exp.Expr:
    """`value` as a literal of the column's type (resolve checked that it is one)."""
    kind = kind.lower()
    if kind.startswith(_NUMERIC):
        return number(value.strip())
    if kind.startswith("boolean"):
        return exp.Boolean(this=value.lower() == "true")
    if kind.startswith("date"):
        return cast(string(value), "DATE")
    if kind.startswith("timestamp"):
        return cast(string(value), "TIMESTAMP")
    return string(value)


def as_day(column: BoundColumn, ref: exp.Expr) -> exp.Expr:
    """A date or time column as a DATE, however its form writes days."""
    kind = column.type.lower()
    if kind.startswith("date"):
        return ref.copy()
    if kind.startswith("timestamp"):
        return cast(ref, "DATE")
    if column.form in ("iso_date", "iso_time"):
        return iso_day(ref)
    if column.form in ("compact_date", "compact_time"):
        return compact_day(ref)
    if column.form == "iso_or_compact":
        return text_day(ref)
    raise PlanBug("bug.date_form", column=column.name, use="day")


def in_period(column: BoundColumn, ref: exp.Expr, start: date, end: date) -> exp.Expr:
    """The rows whose day falls in [start, end]; a text date is compared as it writes days,
    so that a period on a dated partition prunes it."""
    kind = column.type.lower()
    if kind.startswith("date"):
        return exp.Between(
            this=ref, low=cast(string(str(start)), "DATE"), high=cast(string(str(end)), "DATE")
        )
    if kind.startswith("timestamp"):
        return fragment(
            ":r >= CAST(:s AS TIMESTAMP) AND :r < CAST(:e AS TIMESTAMP) + INTERVAL '1' DAY",
            r=ref,
            s=string(f"{start} 00:00:00"),
            e=string(f"{end} 00:00:00"),
        )
    if column.form == "iso_date":
        return exp.Between(this=ref, low=string(str(start)), high=string(str(end)))
    if column.form == "compact_date":
        return exp.Between(
            this=ref, low=string(start.strftime("%Y%m%d")), high=string(end.strftime("%Y%m%d"))
        )
    return exp.Between(
        this=as_day(column, ref),
        low=cast(string(str(start)), "DATE"),
        high=cast(string(str(end)), "DATE"),
    )


def bucket(grain: str, day: exp.Expr) -> exp.Expr:
    return fragment("date_trunc(:g, :d)", g=string(grain), d=day)


def compare(p: BoundPredicate, ref: exp.Expr) -> exp.Expr:
    """§2.3: `=`, `in`, `like` and comparisons as SQL (a NULL row is out); their
    complements keep the NULL rows; is null as is."""
    if p.op == "is null":
        return exp.Is(this=ref.copy(), expression=exp.Null())
    if p.op == "is not null":
        return exp.not_(exp.Is(this=ref.copy(), expression=exp.Null()))
    if p.op in _POSITIVE:
        positive = compare(BoundPredicate(p.column, _POSITIVE[p.op], p.values), ref)
        return exp.paren(
            exp.or_(exp.Is(this=ref.copy(), expression=exp.Null()), exp.not_(exp.paren(positive)))
        )
    kind = p.column.type
    if p.op == "between":
        low, high = (typed(kind, v) for v in p.values)
        return exp.Between(this=ref.copy(), low=low, high=high)
    if p.op == "like":
        return exp.Like(this=cast(ref, "VARCHAR"), expression=string(p.values[0]))
    if p.op == "in" or (p.op == "=" and len(p.values) > 1):
        return exp.In(this=ref.copy(), expressions=[typed(kind, v) for v in p.values])
    ops = {"=": exp.EQ, ">": exp.GT, ">=": exp.GTE, "<": exp.LT, "<=": exp.LTE}
    return ops[p.op](this=ref.copy(), expression=typed(kind, p.values[0]))


# ======================================================================================
# The query
# ======================================================================================


@dataclass
class _Query:
    names: Names
    base: str = ""
    # chain of join ids -> alias
    aliases: dict[tuple[str, ...], str] = field(default_factory=dict)
    source: exp.Expr | None = None
    joins: list[exp.Join] = field(default_factory=list)
    where: list[exp.Expr] = field(default_factory=list)
    keys: dict[str, exp.Expr] = field(default_factory=dict)
    measures: dict[str, exp.Expr] = field(default_factory=dict)
    reads: set[str] = field(default_factory=set)
    # Without the rules the person may not see (checked_sql).
    drop_hidden: bool = False
    # The rows are grouped (a breakdown): no group is of no rows.
    grouped: bool = False

    def ref(self, column: BoundColumn) -> exp.Column:
        chain = tuple(j.id for j in column.via)
        return col(self.aliases[chain], column.name)


def _join_on(q: _Query, join: BoundJoin, child: str, parent: str) -> list[exp.Expr]:
    on: list[exp.Expr] = [
        exp.EQ(this=col(child, c), expression=col(parent, p)) for c, p in join.pairs
    ]
    on += [
        exp.EQ(this=col(parent, c), expression=typed(kind, v))
        for c, v, kind in join.parent_conditions
    ]
    if join.aligned_on:
        day_child, day_parent = join.aligned_on
        on.append(
            exp.EQ(
                this=cast(col(child, day_child), "VARCHAR"),
                expression=cast(col(parent, day_parent), "VARCHAR"),
            )
        )
    else:
        kinds = {c.name: c.type for c in join.parent.knowledge.columns}
        on += [
            exp.EQ(this=col(parent, k), expression=typed(kinds.get(k, "string"), v))
            for k, v in join.parent.latest
        ]
    return on


def _rule(q: _Query, rule: OwnRule | ParentRule, alias: str) -> exp.Expr:
    """A rule as the rows it keeps: a row holding no value in the rule's column is not
    the value (kept, as `!=` keeps it)."""
    if isinstance(rule, OwnRule):
        keep = BoundPredicate(rule.column, "!=", (rule.value,))
        return compare(keep, col(alias, rule.column.name))
    return exp.not_(exp.paren(_excluded(q, rule, alias)))


def _excluded(q: _Query, rule: OwnRule | ParentRule, alias: str) -> exp.Expr:
    """The rows a rule leaves out: its column at the value, or a parent row left out by
    its own rules (transitively)."""
    if isinstance(rule, OwnRule):
        return exp.EQ(
            this=col(alias, rule.column.name), expression=typed(rule.column.type, rule.value)
        )
    inner = q.names("x")
    q.reads.add(rule.join.parent.id)
    parent = rule.join.parent
    flagged = any_of([_excluded(q, r, inner) for r in rule.rules])
    rows = (
        exp.select("1")
        .from_(table_ref(parent.database, parent.name, inner))
        .where(all_of([*_join_on(q, rule.join, alias, inner), exp.paren(flagged)]))
    )
    return exp.Exists(this=rows)


def condition(q: _Query, p: BoundPredicate) -> exp.Expr:
    """A condition as SQL: compare's, or a code set's (in_code_set)."""
    return in_code_set(q, p) if p.code_set is not None else compare(p, q.ref(p.column))


def in_code_set(q: _Query, p: BoundPredicate) -> exp.Expr:
    """정의 표 cond.code_set: the row's code is a member of the set on the row's own day,
    a row of the dictionary at its newest partition (its statement of every code's
    days), under the set's key, kept by its rules, whose code is the row's and whose
    valid days hold that day. Not in it: no such row, and a row of no code (§2.3)."""
    s = p.code_set
    assert s is not None
    inner = q.names("s")
    q.reads.add(s.dictionary.id)
    where: list[exp.Expr] = [exp.EQ(this=col(inner, s.code.name), expression=q.ref(p.column))]
    where += [
        exp.EQ(this=col(inner, c.name), expression=typed(c.type, v)) for c, v in s.key + s.newest
    ]
    where += [_rule(q, r, inner) for r in s.rules if not (q.drop_hidden and r.hidden)]
    if s.valid is not None:
        first, last = s.valid
        day = (
            as_day(s.day, q.ref(s.day))
            if s.day is not None
            else typed("date", str(s.dictionary.newest))
        )
        where.append(exp.LTE(this=as_day(first, col(inner, first.name)), expression=day))
        where.append(exp.GTE(this=as_day(last, col(inner, last.name)), expression=day.copy()))
    rows = exp.select("1").from_(table_ref(s.dictionary.database, s.dictionary.name, inner))
    kept = all_of(where)
    assert kept is not None
    found = exp.Exists(this=rows.where(kept))
    if p.op == "in":
        return found
    ref = q.ref(p.column)
    return exp.paren(exp.or_(exp.Is(this=ref, expression=exp.Null()), exp.not_(found)))


def _predicate(q: _Query, f: Filter) -> exp.Expr | None:
    p = f.predicate
    if isinstance(p, BoundPredicate):
        return condition(q, p)
    if isinstance(p, InPeriod):
        return in_period(p.column, q.ref(p.column), p.start, p.end)
    if isinstance(p, AnyInPeriod):
        return exp.paren(
            any_of([in_period(x.column, q.ref(x.column), x.start, x.end) for x in p.parts])
        )
    if isinstance(p, InRanges):
        each = [all_of([condition(q, x) for x in r]) for r in p.ranges]
        return exp.paren(any_of([e for e in each if e is not None]))
    if isinstance(p, Pin):
        return all_of([exp.EQ(this=q.ref(c), expression=typed(c.type, v)) for c, v in p.values])
    if isinstance(p, PartitionWindow):
        return in_period(p.key, q.ref(p.key), p.start, p.end)
    if isinstance(p, EveryPartition):
        return None
    if isinstance(p, OwnRule | ParentRule):
        return _rule(q, p, q.base)
    if isinstance(p, SemiJoin):
        return _presence(q, p)
    if isinstance(p, InWindow):
        return _in_window(q, p)
    raise PlanBug("bug.node", node="Filter", detail=f"no lowering for {type(p).__name__}")


def who(q: _Query, column: BoundColumn) -> exp.Expr:
    """A column a count, a breakdown or a tie of subjects reads, as who each row is
    (row_identity.who: another identifier where this one holds its placeholder)."""
    return row_who(
        column.table.knowledge, column.name, lambda name: q.ref(replace(column, name=name))
    )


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


def point_check(p: Pick, *, drop_hidden: bool = False) -> exp.Select:
    """Whether the date `p` picks can be picked for anyone: 1 when a row of the other rows
    (their rules and conditions) holds it, else 0. A date of no row leaves every counted
    row without one, so the answer says nothing; asked only then (answer._picked_none),
    reading no more than the pick did."""
    inner = _Query(Names(), drop_hidden=drop_hidden)
    source = _rows(inner, p.other)
    value = (
        _moment(p.column, inner.ref(p.column))
        if p.moment
        else as_day(p.column, inner.ref(p.column))
    )
    one = exp.select(number(1)).from_(source)
    for join in inner.joins:
        one = one.join(join)
    kept = all_of([*inner.where, exp.not_(exp.Is(this=value, expression=exp.Null()))])
    assert kept is not None
    one = one.where(kept).limit(1)
    return exp.select(aliased(fragment("count(*)"), "n")).from_(subquery(one, inner.names("e")))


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


def _found(q: _Query, s: SemiJoin) -> exp.Expr:
    """That the counted row's subject has a row of s.other: EXISTS, correlated on the tie
    (and on the bucket a period later, or the days of a range, after the row's date)."""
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


def _inside(inside: BoundInside, own: exp.Expr, start: exp.Expr, end: exp.Expr) -> list[exp.Expr]:
    """정의 표 during: the row's day from the period's first day to its last, both in; a
    NULL on any side holds no row."""
    day = as_day(inside.own, own)
    return [
        exp.GTE(this=day, expression=as_day(inside.start, start)),
        exp.LTE(this=day.copy(), expression=as_day(inside.end, end)),
    ]


def _with_periods(q: _Query, n: JoinPeriods) -> None:
    """정의 표 during (each): every period row of the same subject the row's day is in,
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


def who_shown(q: _Query, column: BoundColumn, part: str, output_type: str) -> exp.Expr:
    """정의 표 id.per_group, shown: who the row is as the identifier's own value ("value")
    and which identifier it is ("kind"), the two together a key (never one string)."""
    found = row_identity_of(column.table.knowledge, column.name)
    assert found is not None
    mine = q.ref(column)
    other = q.ref(replace(column, name=found.instead))
    text = is_text(column.table.knowledge, column.name)
    marked = exp.EQ(this=mine.copy(), expression=marker_literal(found, text))
    if part == "kind":
        kind = exp.Case(
            ifs=[exp.If(this=marked, true=string(found.instead))], default=string(column.name)
        )
        return cast(kind, output_type)
    # Each side cast to the key's type (text where the two differ), the whole too (I14).
    shown = exp.Case(
        ifs=[exp.If(this=marked, true=cast(other, output_type))], default=cast(mine, output_type)
    )
    return cast(shown, output_type)


def _unless(q: _Query, column: BoundColumn, value: exp.Expr) -> exp.Expr:
    """A name of `column`'s identifier, empty on the rows another identifier says who."""
    found = row_identity_of(column.table.knowledge, column.name)
    assert found is not None
    text = is_text(column.table.knowledge, column.name)
    marked = exp.EQ(this=q.ref(column), expression=marker_literal(found, text))
    return exp.Case(ifs=[exp.If(this=marked, true=exp.Null())], default=value)


def _key(q: _Query, k: GrainKey, output_type: str) -> exp.Expr:
    if k.presence is not None:
        # Two groups: those whose subject has rows there and those without.
        split = exp.Case(
            ifs=[exp.If(this=_found(q, k.presence), true=string("있음"))], default=string("없음")
        )
        return cast(split, output_type)
    if k.who is not None:
        return who_shown(q, k.column, k.who, output_type)
    ref = q.ref(k.column)
    if k.unless is not None:
        return cast(_unless(q, k.unless, ref), output_type)
    if k.bins:
        return cast(_bins(ref, k.bins), output_type)
    value = bucket(k.grain, as_day(k.column, ref)) if k.grain else ref
    return cast(value, output_type)


def _bins(ref: exp.Expr, edges: tuple[float, ...]) -> exp.Expr:
    """A number as the range among the edges it falls in (정의 표 dim.bins)."""
    names = [f"{e:g}" for e in edges]
    ifs = [exp.If(this=exp.Is(this=ref.copy(), expression=exp.Null()), true=exp.Null())]
    ifs.append(
        exp.If(
            this=exp.LT(this=ref.copy(), expression=number(names[0])), true=string(f"< {names[0]}")
        )
    )
    ifs += [
        exp.If(
            this=exp.LT(this=ref.copy(), expression=number(names[i + 1])),
            true=string(f"{names[i]}~{names[i + 1]}"),
        )
        for i in range(len(names) - 1)
    ]
    return exp.Case(ifs=ifs, default=string(f"≥ {names[-1]}"))


def _aggregate(kind: str, target: exp.Expr | None, by: exp.Expr | None = None) -> exp.Expr:
    if kind in ("first", "last"):
        # The value on the row of the smallest (largest) `by` (정의 표 agg.first_last).
        # Wrapped in an array so that a NULL value on that row is the answer rather
        # than skipped for the next row: engines differ on NULL `x` in min_by.
        assert target is not None and by is not None
        chosen = "min_by" if kind == "first" else "max_by"
        picked = f"element_at({chosen}(ARRAY[:x], :o), 1)"
        return fragment(picked, x=target, o=by)
    if target is None:
        return fragment("count(*)")
    if kind == "count_distinct":
        return exp.Count(this=exp.Distinct(expressions=[target.copy()]))
    if kind in _PERCENTILES:
        return fragment(
            "approx_percentile(:x, 1, :p, 0.0001)", x=target, p=number(_PERCENTILES[kind])
        )
    return fragment(f"{kind}(:x)", x=target)


def _last_day(q: _Query, pick: LastPer) -> exp.Expr:
    """The rows of the newest day the snapshot was taken on in each bucket (in the
    period): joined beside, read as the row's own day."""
    table = pick.day.table
    alias = q.names("l")
    day = col(None, pick.day.name)
    items: list[exp.Expr] = [exp.alias_(fragment("max(:k)", k=day), "last")]
    on: list[exp.Expr] = []
    if pick.bucket is not None:
        assert pick.grain is not None
        items.insert(0, exp.alias_(bucket(pick.grain, as_day(pick.day, day)), "b"))
        on.append(
            exp.EQ(
                this=col(alias, "b"),
                expression=bucket(pick.grain, as_day(pick.day, q.ref(pick.day))),
            )
        )
    days = exp.select(*items).from_(table_ref(table.database, table.name))
    if pick.start is not None and pick.end is not None:
        days = days.where(in_period(pick.day, day, pick.start, pick.end))
    if pick.bucket is not None:
        days = days.group_by(number(1))
    q.joins.append(
        exp.Join(
            this=exp.Subquery(
                this=days, alias=exp.TableAlias(this=exp.to_identifier(alias, quoted=False))
            ),
            on=all_of(on or [exp.true()]),
            side="LEFT",
        )
    )
    return exp.EQ(this=q.ref(pick.day), expression=col(alias, "last"))


def _measure(q: _Query, m: AggMeasure) -> exp.Expr:
    measure = m.measure
    own = [condition(q, p) for p in m.own]
    own += [_presence(q, s) for s in m.presence]
    if m.window is not None:
        own.append(_in_window(q, m.window))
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
    kept = all_of(own)
    if kept is not None:
        # A figure's own conditions stay inside its aggregate, beside the others.
        target = exp.Case(ifs=[exp.If(this=kept, true=(target or number(1)).copy())])
    by: exp.Expr | None = q.ref(measure.by) if measure.by is not None else None
    if by is not None and kept is not None:
        by = exp.Case(ifs=[exp.If(this=kept, true=by)])
    return _empty_as_said(q, m, _aggregate(measure.agg, target, by), kept)


def _empty_as_said(q: _Query, m: AggMeasure, figure: exp.Expr, kept: exp.Expr | None) -> exp.Expr:
    """§2.3: an adding figure over no rows of its group is 0 where the data covers the
    group, NULL where it does not; SQL's own (NULL for a sum) is replaced."""
    empty = m.empty
    agg = m.measure.agg
    if agg not in ("sum", "count", "count_distinct") or (kept is None and q.grouped):
        return figure  # a group of no rows is none: every group has its rows
    zero_when: list[exp.Expr] = [
        exp.not_(exp.Is(this=q.keys[name].copy(), expression=exp.Null())) for name in empty.dated
    ]
    if empty.bucket is not None and empty.covered_until is not None:
        zero_when.append(
            exp.LTE(
                this=q.keys[empty.bucket].copy(),
                expression=cast(string(str(empty.covered_until)), "DATE"),
            )
        )
    if empty.bucket is not None and empty.covered_from is not None:
        zero_when.append(
            exp.GTE(
                this=q.keys[empty.bucket].copy(),
                expression=cast(string(str(empty.covered_from)), "DATE"),
            )
        )
    if empty.covered and not zero_when and agg != "sum":
        return figure  # SQL's count over no rows is 0 already
    if not empty.covered:
        when_empty: exp.Expr = exp.Null()
    elif zero_when:
        when_empty = exp.Case(ifs=[exp.If(this=all_of(zero_when), true=number(0))])
    else:
        when_empty = number(0)
    rows = (
        exp.Count(this=exp.Case(ifs=[exp.If(this=kept, true=number(1))]))
        if kept is not None
        else fragment("count(*)")
    )
    return exp.Case(
        ifs=[exp.If(this=exp.EQ(this=rows, expression=number(0)), true=when_empty)],
        default=figure,
    )


def _output(q: _Query, value: str | Ratio) -> exp.Expr:
    if isinstance(value, Ratio):
        return fragment(
            "CAST(:a AS DOUBLE) / nullif(:b, 0)",
            a=q.measures[value.above],
            b=q.measures[value.below],
        )
    if value in q.keys:
        return q.keys[value]
    return q.measures[value]


def _select(q: _Query, shown: Project) -> exp.Select:
    grouped = shown.input
    assert isinstance(grouped, Aggregate)
    rows = _rows(q, grouped.input)
    types = {o.name: o.sql_type for o in shown.outputs}
    q.grouped = bool(grouped.grain)
    for k in grouped.grain:
        q.keys[k.name] = _key(q, k, types[k.name])
    for m in grouped.measures:
        q.measures[m.name] = _measure(q, m)
    items = []
    for o in shown.outputs:
        value = _output(q, o.value)
        items.append(aliased(value if o.value in q.keys else cast(value, o.sql_type), o.name))
    query = exp.Select(expressions=items).from_(rows)
    for join in q.joins:
        query = query.join(join)
    kept = all_of(q.where)
    if kept is not None:
        query = query.where(kept)
    positions = [i + 1 for i, o in enumerate(shown.outputs) if o.value in q.keys]
    if positions:
        query = query.group_by(*(number(p) for p in positions))
    return query


def _rows(q: _Query, plan: Plan) -> exp.Expr:
    """FROM, joins and WHERE of the rows below an Aggregate, in the plan's order."""
    below: list[Plan] = []
    node = plan
    while not isinstance(node, Scan | InnerRows):
        if not isinstance(node, JoinN1 | JoinPeriods | Filter | Gaps):
            raise Unsupported("plan.unplanned", field=type(node).__name__)
        below.append(node)
        node = node.input
    source: exp.Expr
    if isinstance(node, InnerRows):
        # The inner query's rows, read as a table: one aggregation, or over a calendar.
        if is_part(node.query):
            inner = _Query(q.names, drop_hidden=q.drop_hidden)
            select = _select(inner, node.query)
            q.reads |= inner.reads
        else:
            calendared = _Lowering(q.names, q.drop_hidden)
            select = _shown(calendared, node.query)
            q.reads |= calendared.reads
        q.base = q.names("q")
        q.aliases[()] = q.base
        source = subquery(select, q.base)
    else:
        q.base = q.names("t")
        q.aliases[()] = q.base
        q.reads.add(node.table.id)
        source = table_ref(node.table.database, node.table.name, q.base)
    joined: list[JoinN1] = []
    for n in reversed(below):
        if isinstance(n, Gaps):
            source = _with_gaps(q, source, n, joined)
            continue
        if isinstance(n, JoinPeriods):
            _with_periods(q, n)
            continue
        if isinstance(n, JoinN1):
            joined.append(n)
            chain = tuple(j.id for j in n.via)
            child = q.aliases[chain[:-1]]
            parent = q.names("t")
            q.aliases[chain] = parent
            join = n.via[-1]
            q.reads.add(join.parent.id)
            q.joins.append(
                exp.Join(
                    this=table_ref(join.parent.database, join.parent.name, parent),
                    on=all_of(_join_on(q, join, child, parent)),
                    side="LEFT",
                )
            )
        elif isinstance(n, Filter):
            if n.hidden and q.drop_hidden:
                continue
            found = _predicate(q, n)
            if found is not None:
                q.where.append(found)
        else:
            raise Unsupported("plan.unplanned", field=type(n).__name__)
    return source


GAP = "gap_value"
_UNIT_SECONDS = {"day": 86400, "hour": 3600, "minute": 60}


def _moment(column: BoundColumn, ref: exp.Expr) -> exp.Expr:
    """A date or time column as a TIMESTAMP (a day at its midnight)."""
    kind = column.type.lower()
    if kind.startswith("timestamp"):
        return ref.copy()
    if column.form in ("iso_time", "compact_time"):
        raise Unsupported("plan.unplanned", field="time.text_form")
    return cast(as_day(column, ref), "TIMESTAMP")


def _join_again(q: _Query, n: JoinN1) -> None:
    chain = tuple(j.id for j in n.via)
    child = q.aliases[chain[:-1]]
    parent = q.names("t")
    q.aliases[chain] = parent
    join = n.via[-1]
    q.reads.add(join.parent.id)
    q.joins.append(
        exp.Join(
            this=table_ref(join.parent.database, join.parent.name, parent),
            on=all_of(_join_on(q, join, child, parent)),
            side="LEFT",
        )
    )


def _with_gaps(q: _Query, source: exp.Expr, n: Gaps, joined: list[JoinN1]) -> exp.Expr:
    """The rows so far, each with its gap (D13), as a subquery the rest reads: every
    column of the counted table and the gap; the joins made again after it."""
    gap = n.gap
    by, per = q.ref(gap.by), q.ref(gap.per)
    moment = _moment(gap.by, by)
    before = exp.Window(
        this=fragment("lag(:m)", m=moment),
        partition_by=[per.copy()],
        order=exp.Order(expressions=[exp.Ordered(this=moment.copy(), nulls_first=False)]),
    )
    seconds = fragment(
        "CAST(date_diff('second', :b, :m) AS DOUBLE) / :u",
        b=before,
        m=moment,
        u=number(_UNIT_SECONDS[gap.unit]),
    )
    value = exp.Case(
        ifs=[
            exp.If(
                this=exp.or_(
                    exp.Is(this=per.copy(), expression=exp.Null()),
                    exp.Is(this=moment.copy(), expression=exp.Null()),
                ),
                true=exp.Null(),
            )
        ],
        default=seconds,
    )
    base = q.aliases[()]
    table = n.gap.by.table
    columns = [c.name for c in table.knowledge.columns]
    inner = exp.Select(
        expressions=[*(aliased(col(base, c), c) for c in columns), aliased(value, GAP)]
    ).from_(source)
    for join in q.joins:
        inner = inner.join(join)
    kept = all_of(q.where)
    if kept is not None:
        inner = inner.where(kept)
    alias = q.names("g")
    q.base = alias
    q.aliases = {(): alias}
    q.joins, q.where = [], []
    for j in joined:
        _join_again(q, j)
    return subquery(inner, alias)


@dataclass(frozen=True)
class Lowered:
    tree: exp.Query
    reads: frozenset[str]
    # The Project's own SELECT, before it is ordered and cut: its outputs in order.
    select: exp.Select


def lower(plan: Plan, *, drop_hidden: bool = False) -> Lowered:
    """The plan as one query; `drop_hidden`: without the rules the person may not see
    (what their scope is checked against, I11)."""
    ctx = _Lowering(Names(), drop_hidden)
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
    positions = {o.name: i + 1 for i, o in enumerate(node.outputs)}
    if layers and isinstance(layers[0], Sort) and layers[0].beyond_first:
        shown, limit, cut = layers
        assert isinstance(shown, Sort) and isinstance(limit, Limit) and isinstance(cut, Sort)

        def keys(sort: Sort) -> list[Key]:
            return [(positions[k.output], k.desc, k.nulls_first) for k in sort.keys.keys]

        query = cut_first(select, keys(cut), keys(shown), limit.n, ctx.names)
        layers = []
    for layer in reversed(layers):
        if isinstance(layer, Sort):
            among = any(k.among for k in layer.keys.keys)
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
    return Lowered(query, frozenset(ctx.reads), select)


def _placed(value: exp.Expr, among: tuple[str, ...]) -> exp.Expr:
    """A value's place among `among` (NULL for any other)."""
    return exp.Case(
        ifs=[
            exp.If(this=exp.EQ(this=value.copy(), expression=string(v)), true=number(i))
            for i, v in enumerate(among)
        ]
    )


# ======================================================================================
# Relations of aggregated figures (M2): each node a SELECT of named columns over the one
# below it, never *
# ======================================================================================

_STEPS = {
    "day": "INTERVAL '1' DAY",
    "week": "INTERVAL '7' DAY",
    "month": "INTERVAL '1' MONTH",
    "year": "INTERVAL '1' YEAR",
}
_COMPARED = {"=": exp.EQ, "!=": exp.NEQ, ">": exp.GT, ">=": exp.GTE, "<": exp.LT, "<=": exp.LTE}
# The columns a calendar carries after the answer's when it reads buckets back: the first
# three groups only those buckets hold, by name, and how many they are.
LOOKBACK_ONLY = ("lb0", "lb1", "lb2", "lbn")
# Last, when groups are compared: how many had a compared figure of no value known.
COMPARED_UNKNOWN = "cmpu"
HAD = "had"
# The rows' first bucket, read by a Trim of the buckets laid before them.
ROWS_FIRST = "rows_first"


def covered_name(figure: str) -> str:
    """The column saying whether the data covers a figure's bucket (1) or not (0)."""
    return f"cv_{figure}"


@dataclass
class _Lowering:
    names: Names
    drop_hidden: bool
    reads: set[str] = field(default_factory=set)


@dataclass(frozen=True)
class _Rel:
    query: exp.Query
    columns: tuple[str, ...]
    # Named queries the relation reads (a funnel's rows and steps), set on the whole.
    ctes: tuple[tuple[str, exp.Query], ...] = ()


def _named(names: list[str] | tuple[str, ...], alias: str | None = None) -> list[exp.Expr]:
    return [col(alias, n) for n in names]


def _over(ctx: _Lowering, rel: _Rel, prefix: str = "q") -> tuple[str, exp.Subquery]:
    alias = ctx.names(prefix)
    return alias, subquery(rel.query, alias)


def _part(ctx: _Lowering, shown: Project) -> _Rel:
    q = _Query(ctx.names, drop_hidden=ctx.drop_hidden)
    select = _select(q, shown)
    ctx.reads |= q.reads
    return _Rel(select, tuple(o.name for o in shown.outputs))


def _relation(ctx: _Lowering, node: Relation) -> _Rel:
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
    if isinstance(node, Funnel):
        return _funnel(ctx, node)
    if isinstance(node, TimeSpine):
        return _spine(ctx, node)
    if isinstance(node, Window):
        return _window(ctx, node)
    if isinstance(node, Trim):
        return _trim(ctx, node)
    if isinstance(node, Derive):
        return _derive(ctx, node)
    if isinstance(node, Rank):
        return _rank(ctx, node)
    if isinstance(node, Keep):
        below = _relation(ctx, node.input)
        compared = all_of([_compared(c) for c in node.compared])
        assert compared is not None
        # How many groups have a compared figure of no value known, counted over every
        # group before the compare keeps any; carried to the end (COMPARED_UNKNOWN).
        read = sorted(
            {c.measure for c in node.compared} | {c.other for c in node.compared if c.other}
        )
        unknown = exp.or_(*(exp.Is(this=col(None, m), expression=exp.Null()) for m in read))
        counted = exp.Window(this=exp.func("count_if", unknown), over="OVER")
        return _where(ctx, _extended(ctx, below, [(COMPARED_UNKNOWN, counted)]), compared)
    raise PlanBug("bug.node", node=type(node).__name__, detail="no lowering")


def _where(ctx: _Lowering, below: _Rel, kept: exp.Expr) -> _Rel:
    _, source = _over(ctx, below)
    return _Rel(
        exp.Select(expressions=_named(below.columns)).from_(source).where(kept), below.columns
    )


def _extended(ctx: _Lowering, below: _Rel, added: list[tuple[str, exp.Expr]]) -> _Rel:
    """`below` with columns added, computed over its rows."""
    _, source = _over(ctx, below)
    items = [*_named(below.columns), *(aliased(v, n) for n, v in added)]
    return _Rel(
        exp.Select(expressions=items).from_(source), (*below.columns, *(n for n, _ in added))
    )


def _day_literal(day: date) -> exp.Expr:
    return cast(string(str(day)), "DATE")


def _sequence(spine: TimeSpine, low: exp.Expr, high: exp.Expr) -> exp.Expr:
    return fragment(f"sequence(:lo, :hi, {_STEPS[spine.grain]})", lo=low, hi=high)


def _calendar(ctx: _Lowering, spine: TimeSpine) -> exp.Query:
    """Every bucket of the grain from the first to the last: one row `d` (a DATE) each."""
    assert spine.start is not None and spine.end is not None
    unnested = ctx.names("u")
    days = fragment(
        f"SELECT {unnested}.d FROM UNNEST(:s) AS {unnested}(d)",
        s=_sequence(spine, _day_literal(spine.start), _day_literal(spine.end)),
    )
    assert isinstance(days, exp.Query)
    return days


def _rows_on_calendar(ctx: _Lowering, spine: TimeSpine, rows: _Rel) -> _Rel:
    """A calendar of one group: every bucket, its row of the figures joined. A row outside
    the calendar (a bucket past the cover the calendar is bounded by: a date other than
    the one the cover is of, 2026-10-07, oracle 1359) or of no date keeps its own bucket:
    the calendar adds buckets, it never takes a row away (D9)."""
    periods, r = ctx.names("c"), ctx.names("r")
    axis = spine.axis
    own = cast(col(r, axis), "DATE")
    on = exp.EQ(this=own.copy(), expression=col(periods, "d"))
    source = (
        exp.Select()
        .from_(subquery(_calendar(ctx, spine), periods))
        .join(subquery(rows.query, r), on=on, join_type="FULL OUTER")
    )
    # No row: a bucket of the calendar the rows do not hold.
    none = exp.and_(
        exp.not_(exp.Is(this=col(periods, "d"), expression=exp.Null())),
        exp.Is(this=col(r, axis), expression=exp.Null()),
    )
    had = exp.Case(ifs=[exp.If(this=none, true=number(0))], default=number(1))
    items = [
        aliased(exp.Coalesce(this=col(periods, "d"), expressions=[own.copy()]), c)
        if c == axis
        else aliased(col(r, c), c)
        for c in rows.columns
    ]
    query = source.select(*items, aliased(had, HAD))
    return _Rel(query, (*rows.columns, HAD))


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


def _asked(ctx: _Lowering, spine: TimeSpine, below: _Rel) -> _Rel:
    """Over a lookback, the groups the question's buckets hold (`asked`), and the first
    three the buckets read back alone hold, by name, and how many those are
    (LOOKBACK_ONLY): what the answer leaves out, said beside it. Windows over the rows,
    no second reading of them."""
    assert spine.question_start is not None
    groups = list(spine.groups)
    by = _named(groups)
    start = _day_literal(spine.question_start)
    asked = exp.Window(
        this=fragment(
            "max(CASE WHEN :t IS NULL OR CAST(:t AS DATE) >= :s THEN 1 ELSE 0 END)",
            t=col(None, spine.axis),
            s=start,
        ),
        partition_by=by,
    )
    flagged = _extended(ctx, below, [("asked", asked)])
    shown = [f"{d}_name" if f"{d}_name" in groups else d for d in groups if not d.endswith("_name")]
    labels: list[exp.Expr] = [
        exp.Coalesce(this=cast(col(None, d), "VARCHAR"), expressions=[string("NULL")])
        for d in shown
    ]
    label = labels[0] if len(labels) == 1 else exp.ConcatWs(expressions=[string(" / "), *labels])
    rank = exp.Window(
        this=exp.Anonymous(this="dense_rank", expressions=[]),
        partition_by=[col(None, "asked")],
        order=exp.Order(
            expressions=[exp.Ordered(this=label.copy()), *(exp.Ordered(this=g) for g in by)]
        ),
    )
    ranked = _extended(ctx, flagged, [("g", label), ("rk", rank)])
    *first, many = LOOKBACK_ONLY
    named = [
        (
            c,
            exp.Window(
                this=fragment("max(CASE WHEN asked = 0 AND rk = :n THEN g END)", n=number(n + 1))
            ),
        )
        for n, c in enumerate(first)
    ]
    counted = exp.Coalesce(
        this=exp.Window(this=fragment("max(CASE WHEN asked = 0 THEN rk END)")),
        expressions=[number(0)],
    )
    said = _extended(ctx, ranked, [*named, (many, counted)])
    kept = _where(ctx, said, exp.EQ(this=col(None, "asked"), expression=number(1)))
    columns = tuple(c for c in kept.columns if c not in ("asked", "g", "rk"))
    _, source = _over(ctx, kept)
    return _Rel(exp.Select(expressions=_named(columns)).from_(source), columns)


def _exploded(ctx: _Lowering, spine: TimeSpine, rows: _Rel) -> tuple[_Rel, tuple[str, ...]]:
    """Every bucket for every group of the rows, read in one pass over them: each group's
    first row carries the calendar, every row its own bucket, and the rows are grouped
    back by group and bucket (a row of no date stays one, off the calendar)."""
    axis = spine.axis
    below = rows
    carried: tuple[str, ...] = ()
    if spine.question_start is not None and spine.groups:
        below = _asked(ctx, spine, rows)
        carried = LOOKBACK_ONLY
    r, unnested = ctx.names("r"), ctx.names("x")
    if spine.start is not None and spine.end is not None:
        low, high = _day_literal(spine.start), _day_literal(spine.end)
    else:
        # No period: from the rows' first bucket to their last.
        whole: list[tuple[str, exp.Expr]] = [
            ("lo", exp.Window(this=fragment("min(CAST(:d AS DATE))", d=col(None, axis)))),
            ("hi", exp.Window(this=fragment("max(CAST(:d AS DATE))", d=col(None, axis)))),
        ]
        below = _extended(ctx, below, whole)
        low, high = col(r, "lo"), col(r, "hi")
        if spine.back_from_rows:
            # The buckets before the rows' first, which a window reads back (cut by Trim).
            low = fragment(
                "date_add(:g, :n, :d)",
                g=string(spine.grain),
                n=number(-spine.back_from_rows),
                d=low,
            )
    first = exp.Window(
        this=exp.RowNumber(),
        partition_by=_named(spine.groups),
        order=exp.Order(expressions=[exp.Ordered(this=col(None, axis))]),
    )
    numbered = _extended(ctx, below, [("rn", first)])
    own = exp.Array(expressions=[col(r, axis)])
    # With no period, a group of rows of no date has no calendar (no first bucket).
    first_row: exp.Expr = exp.EQ(this=col(r, "rn"), expression=number(1))
    if spine.start is None:
        first_row = exp.and_(first_row, exp.not_(exp.Is(this=low.copy(), expression=exp.Null())))
    calendar = fragment(
        "CASE WHEN :first THEN concat(:s, :own) ELSE :own END",
        first=first_row,
        s=_sequence(spine, low, high),
        own=own,
    )
    day = col(unnested, "d")
    matched = exp.NullSafeEQ(this=day.copy(), expression=col(r, axis))
    figures = [c for c in rows.columns if c != axis and c not in spine.groups]
    items: list[exp.Expr] = [
        aliased(cast(day, "DATE"), axis),
        *(aliased(col(r, g), g) for g in spine.groups),
        *(
            aliased(exp.Max(this=exp.Case(ifs=[exp.If(this=matched.copy(), true=col(r, f))])), f)
            for f in figures
        ),
        aliased(
            exp.Max(
                this=exp.Case(ifs=[exp.If(this=matched.copy(), true=number(1))], default=number(0))
            ),
            HAD,
        ),
        *(aliased(exp.Max(this=col(r, c)), c) for c in carried),
    ]
    first_bucket: tuple[str, ...] = ()
    if spine.start is None and spine.back_from_rows:
        items.append(aliased(exp.Max(this=col(r, "lo")), ROWS_FIRST))
        first_bucket = (ROWS_FIRST,)
    unnest = fragment(f"SELECT 1 FROM UNNEST(:a) AS {unnested}(d)", a=calendar).args["from_"].this
    query = (
        exp.Select(expressions=items)
        .from_(subquery(numbered.query, r))
        .join(unnest, join_type="CROSS")
        .group_by(*(number(p) for p in range(1, len(spine.groups) + 2)))
    )
    columns = (axis, *spine.groups, *figures, HAD, *carried, *first_bucket)
    return _Rel(query, columns), (*carried, *first_bucket)


def _taken(ctx: _Lowering, grain: str, coverage: Coverage) -> exp.Query:
    """The buckets a snapshot was taken in (its days), within the days read."""
    day = coverage.taken
    assert day is not None
    table = day.table
    ctx.reads.add(table.id)
    ref = col(None, day.name)
    bucketed = cast(bucket(grain, as_day(day, ref)), "DATE")
    taken = (
        exp.select(aliased(bucketed, "d")).distinct().from_(table_ref(table.database, table.name))
    )
    ranges = [in_period(day, ref, start, end) for start, end in coverage.days]
    if ranges:
        taken = taken.where(any_of(ranges) if len(ranges) > 1 else ranges[0])
    return taken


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
        items.append(
            aliased(exp.Case(ifs=[exp.If(this=none.copy(), true=empty)], default=col(a, c)), c)
        )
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


def _taken_counts(
    spine: TimeSpine, a: str, aliases: list[str], names: tuple[str, ...]
) -> list[exp.Expr]:
    """Over every bucket read (those read back too) of each group, for each snapshot: of
    the buckets within its data, how many it was taken in, how many there are, the first
    and the last (snapshot_taken). A row of no date is no bucket."""
    whole: dict[str, Any] = {"partition_by": [col(a, g) for g in spine.groups]}
    day = col(a, spine.axis)
    counts: list[exp.Expr] = []
    for table, k in zip(spine.taken, aliases, strict=True):
        first, last = held_days(table.knowledge)
        flag: exp.Expr = taken_flag(
            day,
            col(k, "d"),
            bucket_start(first, spine.grain) if first else None,
            bucket_start(last, spine.grain) if last else None,
        )
        flag = exp.Case(
            ifs=[exp.If(this=exp.Is(this=day.copy(), expression=exp.Null()), true=exp.Null())],
            default=flag,
        )
        counts += [exp.Window(this=c, **whole) for c in taken_counts(flag, day)]
    return [aliased(c, n) for c, n in zip(counts, names, strict=True)]


PRESENT = "present"
# Stands for no value when the groups of two parts are joined: NULL meets NULL.
_MISSING = "∅"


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
    lacks is told from its figure unknown), each part's figures where it has no row by
    §2.3's rule, then the ratios of two parts' figures."""
    rels = [_relation(ctx, p) for p in meet.parts]
    marked = [_extended(ctx, r, [(PRESENT, number(1))]) for r in rels]
    aliases = [ctx.names("p") for _ in rels]

    def key(name: str, upto: int) -> exp.Expr:
        values = [col(a, name) for a in aliases[:upto]]
        return (
            values[0] if len(values) == 1 else exp.Coalesce(this=values[0], expressions=values[1:])
        )

    def joined(value: exp.Expr) -> exp.Expr:
        return exp.Coalesce(this=cast(value, "VARCHAR"), expressions=[string(_MISSING)])

    source = exp.Select().from_(subquery(marked[0].query, aliases[0]))
    for k in range(1, len(marked)):
        part = subquery(marked[k].query, aliases[k])
        if meet.on:
            on = all_of(
                [
                    exp.EQ(this=joined(key(n, k)), expression=joined(col(aliases[k], n)))
                    for n in meet.on
                ]
            )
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
        if f.adds:
            kept: list[exp.Expr] = [
                exp.not_(exp.Is(this=key(n, len(aliases)), expression=exp.Null())) for n in f.dated
            ]
            if f.coverage is not None and axis_value is not None and grain is not None:
                covered = _covered(f.coverage, axis_value, taken, grain)
                if covered is not None:
                    kept.append(covered)
            if not f.covered:
                empty = exp.Null()
            elif kept:
                empty = exp.Case(ifs=[exp.If(this=all_of(kept), true=number(0))])
            else:
                empty = number(0)
        value = exp.Case(ifs=[exp.If(this=absent, true=empty)], default=col(here, f.name))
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


def _covered_from(
    spine: TimeSpine, f: SpineFigure, bucket_day: exp.Expr, taken: dict[str, str], a: str
) -> exp.Expr | None:
    """`_covered` on the calendar; a figure whose data's first day is not known does not
    cover the buckets laid before the rows (back_from_rows): before them is not known."""
    covered = _covered(f, bucket_day, taken, spine.grain)
    if not spine.back_from_rows or f.coverage.since is not None or f.coverage.taken is not None:
        return covered
    from_rows = exp.GTE(this=bucket_day.copy(), expression=col(a, ROWS_FIRST))
    return from_rows if covered is None else exp.and_(covered, from_rows)


def _covered(
    f: SpineFigure | Coverage, bucket_day: exp.Expr, taken: dict[str, str], grain: str
) -> exp.Expr | None:
    """Whether the data covers the bucket (None: every bucket)."""
    coverage = f.coverage if isinstance(f, SpineFigure) else f
    if coverage.taken is not None:
        alias = taken[coverage.taken.table.id]
        return exp.not_(exp.Is(this=col(alias, "d"), expression=exp.Null()))
    kept: list[exp.Expr] = []
    if coverage.until is not None:
        kept.append(exp.LTE(this=bucket_day.copy(), expression=_day_literal(coverage.until)))
    if coverage.since is not None:
        first = bucket_start(coverage.since, grain)
        kept.append(exp.GTE(this=bucket_day.copy(), expression=_day_literal(first)))
    return all_of(kept)


def _window(ctx: _Lowering, node: Window) -> _Rel:
    below = _relation(ctx, node.input)
    spine = spine_of(node)
    axis = col(None, spine.axis)
    added = [(f.name, _dated(axis, _along(f, spine))) for f in node.figures]
    return _extended(ctx, below, added)


def _rows_up_to(start: exp.Expr | str) -> exp.WindowSpec:
    return exp.WindowSpec(kind="ROWS", start=start, start_side="PRECEDING", end="CURRENT ROW")


def _along(f: WindowFigure, spine: TimeSpine) -> exp.Expr:
    """The figure within each group of the calendar, in time order."""

    def over(value: exp.Expr, frame: exp.WindowSpec | None = None) -> exp.Window:
        return exp.Window(
            this=value,
            partition_by=_named(spine.groups),
            order=exp.Order(expressions=[exp.Ordered(this=col(None, spine.axis))]),
            **({"spec": frame} if frame is not None else {}),
        )

    of = col(None, f.of)
    if f.op == "previous":
        return over(fragment("lag(:a)", a=of))
    if f.op == "change_rate":
        before = over(fragment("lag(:a)", a=of))
        return fragment("(CAST(:a AS DOUBLE) - :b) / nullif(:b, 0)", a=of, b=before)
    if f.op == "running_total":
        return over(fragment("sum(:a)", a=of), _rows_up_to("UNBOUNDED"))
    assert f.periods is not None
    # Of as many buckets as it says, all of them covered and of a value, or none: a window
    # holding a NULL bucket (an average's empty one) is NULL (§2.3).
    held = over(
        fragment("sum(:a)", a=col(None, covered_name(f.of))), _rows_up_to(number(f.periods - 1))
    )
    valued = over(fragment("count(:a)", a=of.copy()), _rows_up_to(number(f.periods - 1)))
    average = over(fragment("avg(:a)", a=of), _rows_up_to(number(f.periods - 1)))
    whole = exp.and_(
        exp.EQ(this=held, expression=number(f.periods)),
        exp.EQ(this=valued, expression=number(f.periods)),
    )
    return exp.Case(ifs=[exp.If(this=whole, true=average)])


def _dated(axis: exp.Expr, value: exp.Expr) -> exp.Expr:
    """A figure read along time is of a dated row only."""
    return exp.Case(
        ifs=[exp.If(this=exp.Is(this=axis.copy(), expression=exp.Null()), true=exp.Null())],
        default=value,
    )


def _derived(f: DerivedFigure) -> exp.Expr:
    of = col(None, f.of)
    if f.op == "share":
        total = exp.Window(this=fragment("sum(:a)", a=of), partition_by=_named(f.within))
        return fragment("CAST(:a AS DOUBLE) / nullif(:b, 0)", a=of, b=total)
    assert f.other is not None
    other = col(None, f.other)
    if f.op == "difference":
        return exp.Sub(this=of, expression=other)
    if f.op == "sum":
        return exp.Add(this=of, expression=other)
    if f.op == "ratio":
        return fragment("CAST(:a AS DOUBLE) / nullif(:b, 0)", a=of, b=other)
    return fragment("(CAST(:a AS DOUBLE) - :b) / nullif(:b, 0)", a=of, b=other)


def _derive(ctx: _Lowering, node: Derive) -> _Rel:
    below = _relation(ctx, node.input)
    return _extended(ctx, below, [(f.name, _derived(f)) for f in node.figures])


def _rank(ctx: _Lowering, node: Rank) -> _Rel:
    below = _relation(ctx, node.input)
    order = [
        exp.Ordered(this=col(None, node.by), desc=True, nulls_first=False),
        *(exp.Ordered(this=col(None, g)) for g in node.grain),
    ]
    number_of = exp.Window(
        this=exp.RowNumber(),
        partition_by=[col(None, node.per), *([col(None, node.per_kind)] if node.per_kind else [])],
        order=exp.Order(expressions=order),
    )
    ranked = _extended(ctx, below, [("rn", number_of)])
    return _where(ctx, ranked, exp.LTE(this=col(None, "rn"), expression=number(node.n)))


def _compared(c: Compared) -> exp.Expr:
    right = col(None, c.other) if c.other is not None else number(c.value or 0)
    return _COMPARED[c.op](this=col(None, c.measure), expression=right)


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
