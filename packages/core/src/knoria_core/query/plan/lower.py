"""lower: LogicalPlan -> one sqlglot tree (COMPILER-DESIGN.md §2.6).

One function per node kind, aliases from one Names issuer walked in the plan's order
(the same plan, the same SQL), output positions counted from the Project's outputs, and
every output CAST to the type the Project declares (I14). Predicates follow §2.3 as the
spec interpreter does: the complements (`!=`, `not in`, `not like`) keep NULL rows.
"""

from dataclasses import dataclass, field
from datetime import date

from sqlglot import exp

from knoria_core.query.plan.bound import BoundColumn, BoundJoin, BoundPredicate, OwnRule, ParentRule
from knoria_core.query.plan.errors import PlanBug, Unsupported
from knoria_core.query.plan.nodes import (
    AggMeasure,
    Aggregate,
    AnyInPeriod,
    Combine,
    Compared,
    Derive,
    DerivedFigure,
    EveryPartition,
    Filter,
    GrainKey,
    InPeriod,
    JoinN1,
    Keep,
    LastPer,
    Limit,
    PartitionWindow,
    Pin,
    Plan,
    Project,
    Rank,
    Ratio,
    Relation,
    Rows,
    Scan,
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
from knoria_core.sqltree import (
    Names,
    aliased,
    all_of,
    any_of,
    cast,
    compact_day,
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


def _predicate(q: _Query, f: Filter) -> exp.Expr | None:
    p = f.predicate
    if isinstance(p, BoundPredicate):
        return compare(p, q.ref(p.column))
    if isinstance(p, InPeriod):
        return in_period(p.column, q.ref(p.column), p.start, p.end)
    if isinstance(p, AnyInPeriod):
        return exp.paren(
            any_of([in_period(x.column, q.ref(x.column), x.start, x.end) for x in p.parts])
        )
    if isinstance(p, Pin):
        return all_of([exp.EQ(this=q.ref(c), expression=typed(c.type, v)) for c, v in p.values])
    if isinstance(p, PartitionWindow):
        return in_period(p.key, q.ref(p.key), p.start, p.end)
    if isinstance(p, EveryPartition):
        return None
    if isinstance(p, OwnRule | ParentRule):
        return _rule(q, p, q.base)
    raise PlanBug("bug.node", node="Filter", detail=f"no lowering for {type(p).__name__}")


def _key(q: _Query, k: GrainKey, output_type: str) -> exp.Expr:
    ref = q.ref(k.column)
    value = bucket(k.grain, as_day(k.column, ref)) if k.grain else ref
    return cast(value, output_type)


def _aggregate(kind: str, target: exp.Expr | None) -> exp.Expr:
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
    own = [compare(p, q.ref(p.column)) for p in m.own]
    if isinstance(m, TimedAgg):
        if m.period is not None:
            own.append(in_period(m.time_dim, q.ref(m.time_dim), m.period.start, m.period.end))
        if m.pick is not None:
            own.append(_last_day(q, m.pick))
    target: exp.Expr | None = q.ref(measure.target) if measure.target else None
    kept = all_of(own)
    if kept is not None:
        # A figure's own conditions stay inside its aggregate, beside the others.
        target = exp.Case(ifs=[exp.If(this=kept, true=(target or number(1)).copy())])
    return _empty_as_said(q, m, _aggregate(measure.agg, target), kept)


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
    while not isinstance(node, Scan):
        if not isinstance(node, JoinN1 | Filter):
            raise Unsupported("plan.unplanned", field=type(node).__name__)
        below.append(node)
        node = node.input
    q.base = q.names("t")
    q.aliases[()] = q.base
    q.reads.add(node.table.id)
    source = table_ref(node.table.database, node.table.name, q.base)
    for n in reversed(below):
        if isinstance(n, JoinN1):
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
    for layer in reversed(layers):
        if isinstance(layer, Sort):
            if (
                isinstance(query, exp.Select)
                and not query.args.get("limit")
                and not query.args.get("order")
            ):
                target = query
            else:
                target = exp.select(exp.Star()).from_(
                    exp.Subquery(
                        this=query,
                        alias=exp.TableAlias(this=exp.to_identifier(ctx.names("s"), quoted=False)),
                    )
                )
            query = target.order_by(
                *(
                    exp.Ordered(
                        this=number(positions[k.output]), desc=k.desc, nulls_first=k.nulls_first
                    )
                    for k in layer.keys.keys
                )
            )
        else:
            if layer.offset:
                query = query.offset(layer.offset)
            query = query.limit(layer.n)
    return Lowered(query, frozenset(ctx.reads), select)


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
HAD = "had"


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
    if isinstance(node, TimeSpine):
        return _spine(ctx, node)
    if isinstance(node, Window):
        return _window(ctx, node)
    if isinstance(node, Trim):
        below = _relation(ctx, node.input)
        axis = spine_of(node).axis
        kept = exp.or_(
            exp.GTE(this=col(None, axis), expression=_day_literal(node.start)),
            exp.Is(this=col(None, axis), expression=exp.Null()),
        )
        return _where(ctx, below, kept)
    if isinstance(node, Rows):
        below = _relation(ctx, node.input)
        return _where(ctx, below, exp.EQ(this=col(None, HAD), expression=number(1)))
    if isinstance(node, Derive):
        return _derive(ctx, node)
    if isinstance(node, Rank):
        return _rank(ctx, node)
    if isinstance(node, Keep):
        below = _relation(ctx, node.input)
        compared = all_of([_compared(c) for c in node.compared])
        assert compared is not None
        return _where(ctx, below, compared)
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


def _calendar(ctx: _Lowering, spine: TimeSpine, rows: _Rel) -> exp.Query:
    """Every bucket of the grain from the first to the last: one row `d` (a DATE) each."""
    step = _STEPS[spine.grain]
    unnested = ctx.names("u")
    if spine.start is not None and spine.end is not None:
        days = fragment(
            f"SELECT {unnested}.d FROM UNNEST(sequence(:lo, :hi, {step})) AS {unnested}(d)",
            lo=_day_literal(spine.start),
            hi=_day_literal(spine.end),
        )
        assert isinstance(days, exp.Query)
        return days
    alias, source = _over(ctx, rows, "r")
    bounds = exp.select(
        exp.alias_(fragment("min(CAST(:d AS DATE))", d=col(alias, spine.axis)), "low"),
        exp.alias_(fragment("max(CAST(:d AS DATE))", d=col(alias, spine.axis)), "high"),
    ).from_(source)
    ends = ctx.names("b")
    days = fragment(
        f"SELECT {unnested}.d FROM {ends} CROSS JOIN "
        f"UNNEST(sequence({ends}.low, {ends}.high, {step})) AS {unnested}(d)"
    )
    found = days.find(exp.Table)
    assert found is not None and isinstance(days, exp.Query)
    found.replace(subquery(bounds, ends))
    return days


def _groups(ctx: _Lowering, spine: TimeSpine, rows: _Rel) -> tuple[exp.Query, tuple[str, ...]]:
    """The groups of the rest of the grain the question's rows hold; over a lookback,
    each with the first three the buckets read back alone hold, by name, and how many
    those are (LOOKBACK_ONLY): what the answer leaves out, said beside it."""
    others = list(spine.groups)
    _, source = _over(ctx, rows)
    if spine.question_start is None:
        return exp.select(*_named(others)).distinct().from_(source), ()
    start = _day_literal(spine.question_start)
    asked = fragment(
        "max(CASE WHEN :t IS NULL OR CAST(:t AS DATE) >= :s THEN 1 ELSE 0 END)",
        t=col(None, spine.axis),
        s=start,
    )
    flagged = (
        exp.select(*_named(others), aliased(asked, "asked"))
        .from_(source)
        .group_by(*(number(p) for p in range(1, len(others) + 1)))
    )
    shown = [f"{d}_name" if f"{d}_name" in others else d for d in others if not d.endswith("_name")]
    labels: list[exp.Expr] = [
        exp.Coalesce(this=cast(col(None, d), "VARCHAR"), expressions=[string("NULL")])
        for d in shown
    ]
    label = labels[0] if len(labels) == 1 else exp.ConcatWs(expressions=[string(" / "), *labels])
    ranked = exp.select(
        *_named(others),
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
    ).from_(subquery(flagged, ctx.names("q")))
    *first, many = LOOKBACK_ONLY
    named = exp.select(
        *_named(others),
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
    ).from_(subquery(ranked, ctx.names("q")))
    groups = (
        exp.select(*_named([*others, *LOOKBACK_ONLY]))
        .from_(subquery(named, ctx.names("q")))
        .where(exp.EQ(this=col(None, "asked"), expression=number(1)))
    )
    return groups, LOOKBACK_ONLY


def _taken(ctx: _Lowering, spine: TimeSpine, figure: SpineFigure) -> exp.Query:
    """The buckets a snapshot was taken in (its days), within the days read."""
    day = figure.coverage.taken
    assert day is not None
    table = day.table
    ctx.reads.add(table.id)
    ref = col(None, day.name)
    bucketed = cast(bucket(spine.grain, as_day(day, ref)), "DATE")
    taken = (
        exp.select(aliased(bucketed, "d")).distinct().from_(table_ref(table.database, table.name))
    )
    ranges = [in_period(day, ref, start, end) for start, end in figure.coverage.days]
    if ranges:
        taken = taken.where(any_of(ranges) if len(ranges) > 1 else ranges[0])
    return taken


def _spine(ctx: _Lowering, spine: TimeSpine) -> _Rel:
    """Every bucket for every group, the figures of the rows below LEFT JOINed on it;
    where a figure has no row, §2.3's rule: 0 for an adding figure the data covers,
    else NULL. A row of no date is kept after the calendar's."""
    rows = _relation(ctx, spine.input)
    axis = spine.axis
    periods = ctx.names("c")
    source = exp.Select().from_(subquery(_calendar(ctx, spine, rows), periods))
    r = ctx.names("r")
    on: list[exp.Expr] = [exp.EQ(this=cast(col(r, axis), "DATE"), expression=col(periods, "d"))]
    carried: tuple[str, ...] = ()
    groups = ctx.names("o")
    if spine.groups:
        values, carried = _groups(ctx, spine, rows)
        source = source.join(subquery(values, groups), join_type="CROSS")
        on += [exp.NullSafeEQ(this=col(r, g), expression=col(groups, g)) for g in spine.groups]
    source = source.join(subquery(rows.query, r), on=exp.and_(*on), join_type="LEFT")
    taken: dict[str, str] = {}
    for f in spine.figures:
        day = f.coverage.taken
        if day is not None and day.table.id not in taken:
            alias = taken[day.table.id] = ctx.names("k")
            source = source.join(
                subquery(_taken(ctx, spine, f), alias),
                on=exp.EQ(this=col(alias, "d"), expression=col(periods, "d")),
                join_type="LEFT",
            )
    none = exp.Is(this=col(r, axis), expression=exp.Null())
    figures = {f.name: f for f in spine.figures}
    items: list[exp.Expr] = []
    for c in rows.columns:
        if c == axis:
            items.append(aliased(col(periods, "d"), c))
        elif c in spine.groups:
            items.append(aliased(col(groups, c), c))
        elif c in figures:
            f = figures[c]
            covered = _covered(f, col(periods, "d"), taken)
            empty: exp.Expr = exp.Null()
            if f.adds:
                empty = (
                    number(0)
                    if covered is None
                    else exp.Case(ifs=[exp.If(this=covered, true=number(0))])
                )
            items.append(
                aliased(exp.Case(ifs=[exp.If(this=none.copy(), true=empty)], default=col(r, c)), c)
            )
        else:
            raise PlanBug("bug.node", node="TimeSpine", detail=f"{c} is no key and no figure")
    flags = [
        aliased(
            number(1)
            if (covered := _covered(f, col(periods, "d"), taken)) is None
            else exp.Case(ifs=[exp.If(this=covered, true=number(1))], default=number(0)),
            covered_name(f.name),
        )
        for f in spine.figures
    ]
    had = exp.Case(ifs=[exp.If(this=none.copy(), true=number(0))], default=number(1))
    items += [*flags, aliased(had, HAD), *(aliased(col(groups, c), c) for c in carried)]
    columns = (*rows.columns, *(covered_name(f.name) for f in spine.figures), HAD, *carried)
    query: exp.Query = source.select(*items)
    if spine.start is None:
        # The rows of no date, off the calendar: answer rows all the same.
        dateless = ctx.names("r")
        undated = exp.select(
            *_named(rows.columns, dateless),
            *(aliased(number(1), covered_name(f.name)) for f in spine.figures),
            aliased(number(1), HAD),
            *(aliased(exp.Null(), c) for c in carried),
        ).from_(subquery(rows.query, dateless))
        undated = undated.where(exp.Is(this=col(dateless, axis), expression=exp.Null()))
        query = exp.union(query, undated, distinct=False)
    return _Rel(query, columns)


def _covered(f: SpineFigure, bucket_day: exp.Expr, taken: dict[str, str]) -> exp.Expr | None:
    """Whether the data covers the bucket (None: every bucket)."""
    coverage = f.coverage
    if coverage.taken is not None:
        alias = taken[coverage.taken.table.id]
        return exp.not_(exp.Is(this=col(alias, "d"), expression=exp.Null()))
    if coverage.until is not None:
        return exp.LTE(this=bucket_day.copy(), expression=_day_literal(coverage.until))
    return None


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
    # Of as many buckets as it says, all of them covered, or none (§2.3).
    held = over(
        fragment("sum(:a)", a=col(None, covered_name(f.of))), _rows_up_to(number(f.periods - 1))
    )
    average = over(fragment("avg(:a)", a=of), _rows_up_to(number(f.periods - 1)))
    return exp.Case(
        ifs=[exp.If(this=exp.EQ(this=held, expression=number(f.periods)), true=average)]
    )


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
        this=exp.RowNumber(), partition_by=[col(None, node.per)], order=exp.Order(expressions=order)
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
    return exp.Select(expressions=items).from_(source)
