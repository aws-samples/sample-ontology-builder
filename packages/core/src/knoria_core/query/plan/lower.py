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
    EveryPartition,
    Filter,
    GrainKey,
    InPeriod,
    JoinN1,
    LastPer,
    Limit,
    Pin,
    Plan,
    Project,
    Ratio,
    Scan,
    Sort,
    TimedAgg,
)
from knoria_core.sqltree import Names, aliased, all_of, any_of, cast, fragment, number, string
from knoria_core.sqltree import column as col
from knoria_core.sqltree import table as table_ref

_NUMERIC = ("tinyint", "smallint", "int", "integer", "bigint", "float", "real", "double", "decimal")
_PERCENTILES = {"median": 0.5, "p90": 0.9, "p95": 0.95, "p99": 0.99}
_POSITIVE = {"!=": "=", "not in": "in", "not like": "like"}


# ======================================================================================
# Values, days and predicates
# ======================================================================================


def typed(kind: str, value: str) -> exp.Expression:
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


def _iso_day(ref: exp.Expression) -> exp.Expression:
    return fragment("try(date(substr(CAST(:r AS VARCHAR), 1, 10)))", r=ref)


def _compact_day(ref: exp.Expression) -> exp.Expression:
    return fragment(
        "try(CAST(date_parse(substr(CAST(:r AS VARCHAR), 1, 8), '%Y%m%d') AS DATE))", r=ref
    )


def as_day(column: BoundColumn, ref: exp.Expression) -> exp.Expression:
    """A date or time column as a DATE, however its form writes days."""
    kind = column.type.lower()
    if kind.startswith("date"):
        return ref.copy()
    if kind.startswith("timestamp"):
        return cast(ref, "DATE")
    if column.form in ("iso_date", "iso_time"):
        return _iso_day(ref)
    if column.form in ("compact_date", "compact_time"):
        return _compact_day(ref)
    if column.form == "iso_or_compact":
        return fragment("coalesce(:a, :b)", a=_iso_day(ref), b=_compact_day(ref))
    raise PlanBug("bug.date_form", column=column.name, use="day")


def in_period(column: BoundColumn, ref: exp.Expression, start: date, end: date) -> exp.Expression:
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


def bucket(grain: str, day: exp.Expression) -> exp.Expression:
    return fragment("date_trunc(:g, :d)", g=string(grain), d=day)


def compare(p: BoundPredicate, ref: exp.Expression) -> exp.Expression:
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
    source: exp.Expression | None = None
    joins: list[exp.Join] = field(default_factory=list)
    where: list[exp.Expression] = field(default_factory=list)
    keys: dict[str, exp.Expression] = field(default_factory=dict)
    measures: dict[str, exp.Expression] = field(default_factory=dict)
    reads: set[str] = field(default_factory=set)
    # Without the rules the person may not see (checked_sql).
    drop_hidden: bool = False
    # The rows are grouped (a breakdown): no group is of no rows.
    grouped: bool = False

    def ref(self, column: BoundColumn) -> exp.Column:
        chain = tuple(j.id for j in column.via)
        return col(self.aliases[chain], column.name)


def _join_on(q: _Query, join: BoundJoin, child: str, parent: str) -> list[exp.Expression]:
    on: list[exp.Expression] = [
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


def _rule(q: _Query, rule: OwnRule | ParentRule, alias: str) -> exp.Expression:
    """A rule as the rows it keeps: a row holding no value in the rule's column is not
    the value (kept, as `!=` keeps it)."""
    if isinstance(rule, OwnRule):
        keep = BoundPredicate(rule.column, "!=", (rule.value,))
        return compare(keep, col(alias, rule.column.name))
    return exp.not_(exp.paren(_excluded(q, rule, alias)))


def _excluded(q: _Query, rule: OwnRule | ParentRule, alias: str) -> exp.Expression:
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


def _predicate(q: _Query, f: Filter) -> exp.Expression | None:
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
    if isinstance(p, EveryPartition):
        return None
    if isinstance(p, OwnRule | ParentRule):
        return _rule(q, p, q.base)
    raise PlanBug("bug.node", node="Filter", detail=f"no lowering for {type(p).__name__}")


def _key(q: _Query, k: GrainKey, output_type: str) -> exp.Expression:
    ref = q.ref(k.column)
    value = bucket(k.grain, as_day(k.column, ref)) if k.grain else ref
    return cast(value, output_type)


def _aggregate(kind: str, target: exp.Expression | None) -> exp.Expression:
    if target is None:
        return fragment("count(*)")
    if kind == "count_distinct":
        return exp.Count(this=exp.Distinct(expressions=[target.copy()]))
    if kind in _PERCENTILES:
        return fragment(
            "approx_percentile(:x, 1, :p, 0.0001)", x=target, p=number(_PERCENTILES[kind])
        )
    return fragment(f"{kind}(:x)", x=target)


def _last_day(q: _Query, pick: LastPer) -> exp.Expression:
    """The rows of the newest day the snapshot was taken on in each bucket (in the
    period): joined beside, read as the row's own day."""
    table = pick.day.table
    alias = q.names("l")
    day = col(None, pick.day.name)
    items: list[exp.Expression] = [exp.alias_(fragment("max(:k)", k=day), "last")]
    on: list[exp.Expression] = []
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


def _measure(q: _Query, m: AggMeasure) -> exp.Expression:
    measure = m.measure
    own = [compare(p, q.ref(p.column)) for p in m.own]
    if isinstance(m, TimedAgg):
        if m.period is not None:
            own.append(in_period(m.time_dim, q.ref(m.time_dim), m.period.start, m.period.end))
        if m.pick is not None:
            own.append(_last_day(q, m.pick))
    target = q.ref(measure.target) if measure.target else None
    kept = all_of(own)
    if kept is not None:
        # A figure's own conditions stay inside its aggregate, beside the others.
        target = exp.Case(ifs=[exp.If(this=kept, true=(target or number(1)).copy())])
    return _empty_as_said(q, m, _aggregate(measure.agg, target), kept)


def _empty_as_said(
    q: _Query, m: AggMeasure, figure: exp.Expression, kept: exp.Expression | None
) -> exp.Expression:
    """§2.3: an adding figure over no rows of its group is 0 where the data covers the
    group, NULL where it does not; SQL's own (NULL for a sum) is replaced."""
    empty = m.empty
    agg = m.measure.agg
    if agg not in ("sum", "count", "count_distinct") or (kept is None and q.grouped):
        return figure  # a group of no rows is none: every group has its rows
    zero_when: list[exp.Expression] = [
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
        when_empty: exp.Expression = exp.Null()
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


def _output(q: _Query, value: str | Ratio) -> exp.Expression:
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


def _rows(q: _Query, plan: Plan) -> exp.Expression:
    """FROM, joins and WHERE of the rows below an Aggregate, in the plan's order."""
    below: list[Plan] = []
    node = plan
    while not isinstance(node, Scan):
        below.append(node)
        node = node.input  # type: ignore[union-attr]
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
    q = _Query(Names(), drop_hidden=drop_hidden)
    layers: list[Sort | Limit] = []
    node = plan
    while isinstance(node, Sort | Limit):
        layers.append(node)
        node = node.input
    if not isinstance(node, Project):
        raise Unsupported("plan.unplanned", field=type(node).__name__)
    select = _select(q, node)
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
                        alias=exp.TableAlias(this=exp.to_identifier(q.names("s"), quoted=False)),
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
    return Lowered(query, frozenset(q.reads), select)
