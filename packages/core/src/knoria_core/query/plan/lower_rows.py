"""The rows one query reads (part of lower): the counted table and the chain of joins each
column is reached by (_Query), the rules a table carries and the conditions on its rows, a
code set's members on the row's own day, who each row is, a period's days a row's day is in
(during), the newest day a snapshot was taken on in each bucket, and each row's gap (D13).
"""

from dataclasses import dataclass, field, replace

from sqlglot import exp

from knoria_core.knowledge.row_identity import who as row_who
from knoria_core.query.plan.bound import (
    BoundColumn,
    BoundInside,
    BoundJoin,
    BoundPredicate,
    OwnRule,
    ParentRule,
)
from knoria_core.query.plan.lower_values import (
    _UNIT_SECONDS,
    _moment,
    as_day,
    bucket,
    compare,
    in_period,
    typed,
)
from knoria_core.query.plan.nodes import Gaps, JoinN1, LastPer
from knoria_core.sqltree import Names, aliased, all_of, any_of, cast, fragment, number, subquery
from knoria_core.sqltree import column as col
from knoria_core.sqltree import table as table_ref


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


def who(q: _Query, column: BoundColumn) -> exp.Expr:
    """A column a count, a breakdown or a tie of subjects reads, as who each row is
    (row_identity.who: another identifier where this one holds its placeholder)."""
    return row_who(
        column.table.knowledge, column.name, lambda name: q.ref(replace(column, name=name))
    )


def _inside(inside: BoundInside, own: exp.Expr, start: exp.Expr, end: exp.Expr) -> list[exp.Expr]:
    """정의 표 during: the row's day from the period's first day to its last, both in; a
    NULL on any side holds no row."""
    day = as_day(inside.own, own)
    return [
        exp.GTE(this=day, expression=as_day(inside.start, start)),
        exp.LTE(this=day.copy(), expression=as_day(inside.end, end)),
    ]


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


GAP = "gap_value"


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
