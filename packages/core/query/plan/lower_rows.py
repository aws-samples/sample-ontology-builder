"""The rows one query reads (part of lower): the counted table and the chain of joins each
column is reached by (_Query), the days each table is read on along a join aligned by day,
the rules a table carries and the conditions on its rows, a code set's members on the row's
own day, who each row is, a period's days a row's day is in (during), the newest day a
snapshot was taken on in each bucket, and each row's gap (D13).
"""

from dataclasses import dataclass, field, replace
from datetime import date

from sqlglot import exp

from core.knowledge.days import day_of
from core.knowledge.json_columns import own_columns, read_expr
from core.knowledge.row_identity import who as row_who
from core.query.plan.bound import (
    BoundColumn,
    BoundCompared,
    BoundCondition,
    BoundInside,
    BoundJoin,
    BoundPredicate,
    BoundTable,
    BoundTree,
    OwnRule,
    ParentRule,
)
from core.query.plan.errors import PlanBug, ResolveError
from core.query.plan.expression import compared_by_day
from core.query.plan.lower_values import (
    _UNIT_SECONDS,
    _moment,
    as_day,
    bucket,
    compare,
    expression_sql,
    in_period,
    typed,
)
from core.query.plan.nodes import (
    Filter,
    Gaps,
    InPeriod,
    JoinN1,
    LastPer,
    PartitionWindow,
    Pin,
)
from core.sqltree import Names, aliased, all_of, any_of, cast, fragment, number, subquery
from core.sqltree import column as col
from core.sqltree import table as table_ref


@dataclass(frozen=True)
class _Days:
    """The days a table's rows are read on, by its dated partition `column`: the first and
    the last (a period's, or the one newest day)."""

    column: str
    start: date
    end: date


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
    # alias -> the days its rows are read on, where known (_Days).
    days: dict[str, _Days] = field(default_factory=dict)
    # InnerRows' actual projected types override its synthetic binding's broad types.
    input_types: dict[str, str] = field(default_factory=dict)
    # A typed relation can project columns of independent scopes under distinct names.
    projected: dict[BoundColumn, str] = field(default_factory=dict)

    def ref(self, column: BoundColumn) -> exp.Expr:
        """The column as these rows read it: a JSON column's field from that column
        (knowledge/json_columns.py), any other by its name."""
        if column in self.projected:
            return col(self.base, self.projected[column])
        chain = tuple(j.id for j in column.via)
        return read_expr(column.table.knowledge, column.name, self.aliases[chain])

    def type_of(self, column: BoundColumn) -> str:
        return self.input_types.get(column.name, column.type) if not column.via else column.type


def days_read(table: BoundTable, filters: list[Filter]) -> _Days | None:
    """The days the counted table's rows are read on, by its dated partition: those its
    partition conditions keep (a period on it, the partitions a period on another date
    can be in, or its newest pinned); None: not known (every partition, or no such key)."""
    if not table.partition_keys:
        return None
    key = table.partition_keys[0]
    found: list[tuple[date, date]] = []
    for f in filters:
        p = f.predicate
        if (isinstance(p, InPeriod) and p.column.name == key and not p.column.via) or (
            isinstance(p, PartitionWindow) and p.key.name == key and not p.key.via
        ):
            found.append((p.start, p.end))
        elif isinstance(p, Pin) and p.table.id == table.id:
            pinned = [day_of(v) for c, v in p.values if c.name == key]
            found += [(d, d) for d in pinned if d is not None]
    if not found:
        return None
    # Each a condition the rows meet: they are read on the days all of them keep.
    start, end = max(a for a, _ in found), min(b for _, b in found)
    return _Days(key, start, end) if start <= end else None


def _join_on(q: _Query, join: BoundJoin, child: str, parent: str) -> list[exp.Expr]:
    """The parent row of a child row: by the join's key, on the child row's own day when the
    join is aligned by day (definition table join.snapshot_day: the parent's partitions read are the
    child's days too, so that they prune; the same rows), else on the parent's newest."""
    from core.query.join_contract import equalities

    on = equalities(join.pairs, child, parent)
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
        days = q.days.get(child)
        if join.verified_days and (
            days is None or days.start < join.verified_days[0] or days.end > join.verified_days[1]
        ):
            raise ResolveError("join.unverified_scope", join=join.id)
        if days is not None and days.column == day_child and join.parent_day is not None:
            # Equal days: a parent row of another day meets no child row read.
            on.append(in_period(join.parent_day, col(parent, day_parent), days.start, days.end))
            q.days[parent] = replace(days, column=day_parent)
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
    on = _join_on(q, rule.join, alias, inner)  # first: the days its own parents are read on
    rows = exp.select("1").from_(table_ref(parent.database, parent.name, inner))
    rows, flags = _beside(q, rows, rule.rules, inner)
    return exp.Exists(this=rows.where(all_of([*on, exp.paren(any_of(flags))])))


def _beside(
    q: _Query, rows: exp.Select, rules: tuple[OwnRule | ParentRule, ...], alias: str
) -> tuple[exp.Select, list[exp.Expr]]:
    """The rows a check reads with the entity's partners joined beside the row `alias`
    names (LEFT: a row with no partner row is checked on its own), and what leaves the
    row out: its rules, and each partner's on the partner's row, in one check."""
    flags: list[exp.Expr] = []
    for r in rules:
        if not (isinstance(r, ParentRule) and r.partner):
            flags.append(_excluded(q, r, alias))
            continue
        inner = q.names("x")
        q.reads.add(r.join.parent.id)
        parent = r.join.parent
        on = _join_on(q, r.join, alias, inner)
        rows = rows.join(
            table_ref(parent.database, parent.name, inner), on=all_of(on), join_type="LEFT"
        )
        rows, more = _beside(q, rows, r.rules, inner)
        flags += more
    return rows, flags


_COMPARED = {
    "=": exp.EQ,
    "!=": exp.NEQ,
    ">": exp.GT,
    ">=": exp.GTE,
    "<": exp.LT,
    "<=": exp.LTE,
}


def condition(q: _Query, c: BoundCondition) -> exp.Expr:
    """A condition on the row as SQL (definition table cond.tree): a column's, compare's or
    a code set's (in_code_set); numbers computed on the row compared, a row of no number on
    either side kept by none (`!=` neither), or two of its columns, by their days where they
    write them apart (cond.columns); every one of a group's (all_of), any (any_of), or none:
    NOT of any, COALESCEd to FALSE, so that a row any one of them is unknown on is in it, as
    each condition holds or does not (a NULL row in a complement's, §2.3)."""
    if isinstance(c, BoundPredicate):
        return in_code_set(q, c) if c.code_set is not None else compare(c, q.ref(c.column))
    if isinstance(c, BoundCompared):

        def inner(x: BoundCondition) -> exp.Expr:
            return condition(q, x)

        left = expression_sql(q.ref, c.left, inner)
        right = expression_sql(q.ref, c.right, inner)
        if compared_by_day(c):
            assert isinstance(c.left, BoundColumn) and isinstance(c.right, BoundColumn)
            left, right = as_day(c.left, left), as_day(c.right, right)
        return _COMPARED[c.op](this=left, expression=right)
    if isinstance(c, BoundTree):
        items = [condition(q, x) for x in c.items]
        if c.kind == "all_of":
            kept = all_of(items)
            assert kept is not None
            return exp.paren(kept, copy=False)
        either = exp.paren(any_of(items), copy=False)
        if c.kind == "any_of":
            return either
        return exp.not_(exp.func("coalesce", either, exp.false()))
    raise PlanBug("bug.node", node="condition", detail=f"a {type(c).__name__} on a row")


def in_code_set(q: _Query, p: BoundPredicate) -> exp.Expr:
    """Definition table cond.code_set: the row's code is a member of the set on the row's own day,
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
    """Definition table during: the row's day from the period's first day to its last, both in; a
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
    columns = own_columns(table.knowledge)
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
