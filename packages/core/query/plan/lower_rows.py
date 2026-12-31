"""The rows one query reads (part of lower): the counted table and the chain of joins each
column is reached by (_Query), the days each table is read on along a join aligned by day,
the rules a table carries and the conditions on its rows, a code set's members on the row's
own day, who each row is, a period's days a row's day is in (during), the newest day a
snapshot was taken on in each bucket, each row's gap (D13), and which row is the one kept of
its thing (cond.one_row).
"""

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from itertools import count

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
    BoundNumber,
    BoundOneRow,
    BoundPredicate,
    BoundRule,
    BoundTable,
    BoundThingRows,
    BoundTree,
    OwnRule,
    ParentRule,
)
from core.query.plan.chosen_dates import chosen_expr
from core.query.plan.date_parts import part_expr, read_as
from core.query.plan.digits import (
    WORKED_OUT,
    Made,
    at_digits,
    column_made,
    compared,
    number_made,
)
from core.query.plan.errors import PlanBug, ResolveError, Unsupported
from core.query.plan.expression import IN_ORDER, compared_by_day, value_kind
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
from core.query.plan.resolve_tables import other_identifier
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
    # A join by day (its id) -> the day it holds until for every member read (Scan.verified_until).
    until: dict[str, date] = field(default_factory=dict)
    # InnerRows' actual projected types override its synthetic binding's broad types.
    input_types: dict[str, str] = field(default_factory=dict)
    # How each figure of InnerRows is made (digits.figures_made), by its column.
    input_made: dict[str, Made] = field(default_factory=dict)
    # A typed relation can project columns of independent scopes under distinct names.
    projected: dict[BoundColumn, str] = field(default_factory=dict)
    # The column that says of each row whether it is the one kept of its thing (told_apart), of
    # the rows a chain of joins reaches.
    marks: dict[tuple[tuple[str, ...], BoundOneRow], str] = field(default_factory=dict)
    # What each condition on the thing a row is of says of the row, by the place it is written at
    # (thing_rows.join_things): what it reads is joined beside the rows once it is asked.
    things: dict[str, Callable[[], exp.Expr]] = field(default_factory=dict)

    def ref(self, column: BoundColumn) -> exp.Expr:
        """The column as these rows read it: a JSON column's field from that column
        (knowledge/json_columns.py), a part of a date from the date (date_parts.py), a date chosen
        among others from those (chosen_dates.py), any other by its name."""
        if column in self.projected:
            return col(self.base, self.projected[column])
        alias = self.aliases[tuple(j.id for j in column.via)]
        if (read := read_as(column)) is not None:
            of, part = read
            return part_expr(of, part, col(alias, of.name))
        chosen = chosen_expr(column, lambda name: col(alias, name))
        if chosen is not None:
            return chosen
        return read_expr(column.table.knowledge, column.name, alias)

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
            found.append((p.start or date.min, p.end or date.max))
        elif isinstance(p, Pin) and p.table.id == table.id:
            pinned = [day_of(v) for c, v in p.values if c.name == key]
            found += [(d, d) for d in pinned if d is not None]
    if not found:
        return None
    # Each a condition the rows meet: they are read on the days all of them keep.
    start, end = max(a for a, _ in found), min(b for _, b in found)
    ends = date.min < start <= end < date.max  # one of no first day, or no last, is not known
    return _Days(key, start, end) if ends else None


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
        if join.verified_days:
            until = q.until.get(join.id, join.verified_until or join.verified_days[1])
            if days is None or days.start < join.verified_days[0] or days.end > until:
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
    each condition holds or does not (a NULL row in a complement's, §2.3). The one row kept of
    each thing, and what the thing has elsewhere, are known of a row or are not (cond.one_row,
    cond.thing_rows): in a complement each is what it is, NULL where a row is of no thing, and only
    the others COALESCEd. Where the one is picked last, that a row can be it."""
    if isinstance(c, BoundPredicate):
        return in_code_set(q, c) if c.code_set is not None else compare(c, _compared_ref(q, c))
    if isinstance(c, BoundCompared):

        def inner(x: BoundCondition) -> exp.Expr:
            return condition(q, x)

        left = expression_sql(q.ref, c.left, inner)
        right = expression_sql(q.ref, c.right, inner)
        if compared_by_day(c):
            assert isinstance(c.left, BoundColumn) and isinstance(c.right, BoundColumn)
            left, right = as_day(c.left, left), as_day(c.right, right)
        else:
            made = (number_made(c.left, q.input_made), number_made(c.right, q.input_made))
            written = c.right.value if isinstance(c.right, BoundNumber) else None
            return compared(c.op, left, right, made, written)
        return _COMPARED[c.op](this=left, expression=right)
    if isinstance(c, BoundOneRow) and c.every:
        its = [exp.not_(exp.Is(this=q.ref(x), expression=exp.Null())) for x in c.each]
        can_be = all_of([*its, *(condition(q, x) for x in c.among)])
        assert can_be is not None
        return can_be
    if isinstance(c, BoundOneRow):
        there = tuple(j.id for j in c.via)
        told = col(q.aliases[there], q.marks[(there, c.mark())])
        return exp.EQ(this=told, expression=number(1))
    if isinstance(c, BoundThingRows):
        if (of_its_thing := q.things.get(c.rows.source)) is None:
            raise PlanBug("bug.node", node="JoinThings", detail=f"{c.rows.source} not read")
        return of_its_thing()
    if isinstance(c, BoundTree):
        told_of = c.kind == "none_of" and _of_a_thing(c)
        items = [_told(q, x) if told_of else condition(q, x) for x in c.items]
        if c.kind == "all_of":
            kept = all_of(items)
            assert kept is not None
            return exp.paren(kept, copy=False)
        either = exp.paren(any_of(items), copy=False)
        if c.kind == "any_of":
            return either
        return exp.not_(either if told_of else exp.func("coalesce", either, exp.false()))
    raise PlanBug("bug.node", node="condition", detail=f"a {type(c).__name__} on a row")


def _compared_ref(q: _Query, p: BoundPredicate) -> exp.Expr:
    """The column a condition compares: an inner query's figure worked out in doubles at its digits
    (definition table compare.digits), but for whether it has a value."""
    ref = q.ref(p.column)
    if not p.values or column_made(p.column, q.input_made) != WORKED_OUT:
        return ref
    return at_digits(ref, WORKED_OUT)


def on_own_rows(names: Names, conditions: Iterable[BoundCondition]) -> list[exp.Expr]:
    """Conditions on a table's own columns, of its rows read alone and by no name."""
    q = _Query(names, aliases={(): ""})
    return [exp.paren(condition(q, c)) for c in conditions]


def _of_a_thing(c: BoundCondition) -> bool:
    """Whether a condition holds, fails or is not known by which row is kept of each thing, or by
    what the thing has elsewhere: it asks it, or a group of it does (a number compared is one or
    none, whatever chose it)."""
    return isinstance(c, BoundOneRow | BoundThingRows) or (
        isinstance(c, BoundTree) and any(_of_a_thing(x) for x in c.items)
    )


def _told(q: _Query, c: BoundCondition) -> exp.Expr:
    """A condition inside a complement that asks which row is kept of each thing, or what the thing
    has elsewhere: what it asks of that in three values, every other as it holds or does not."""
    if not _of_a_thing(c):
        return exp.func("coalesce", condition(q, c), exp.false())
    if isinstance(c, BoundTree) and c.kind != "none_of":
        items = [_told(q, x) for x in c.items]
        joined = all_of(items) if c.kind == "all_of" else any_of(items)
        assert joined is not None
        return exp.paren(joined, copy=False)
    return condition(q, c)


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
    other_identifier(column)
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
    period), of the days its conditions on the parts of the day keep: joined beside, read as the
    row's own day."""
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
    if pick.kept:
        days = days.where(*on_own_rows(q.names, pick.kept))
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
# Whether a figure of gaps' own conditions keep the row (Gaps.among): 1, else 0.
GAP_OWN = "gap_own"
# What each row is of its thing (told_apart): 1 the one kept, 0 another, NULL not known.
ONE_ROW = "one_row"
# Whether it can be the one, told before its place where that takes a subquery to tell.
CAN_BE = "can_be"
# Of a subquery of rows told apart (finish_told_apart): the table's id, the marks whose order no
# key ends, and each of the table's columns with whether rows can be put in order by it.
TOLD_APART = "told_apart"


def join_parent(q: _Query, n: JoinN1) -> None:
    """The parent's row beside each (JoinN1): of a parent whose rows are told apart, its rows
    with what each is of its thing."""
    chain = tuple(j.id for j in n.via)
    child = q.aliases[chain[:-1]]
    parent = q.names("t")
    q.aliases[chain] = parent
    join = n.via[-1]
    q.reads.add(join.parent.id)
    source: exp.Expr = table_ref(join.parent.database, join.parent.name, parent)
    if n.picks:
        own = _Query(q.names, base=parent, aliases={(): parent}, drop_hidden=q.drop_hidden)
        source = told_apart(own, join.parent, n.picks, source, n.rules)
        parent = q.aliases[chain] = own.base
        q.reads |= own.reads
        q.marks |= {(chain, pick): name for (_, pick), name in own.marks.items()}
    q.joins.append(exp.Join(this=source, on=all_of(_join_on(q, join, child, parent)), side="LEFT"))


def _beside_rows(
    q: _Query, table: BoundTable, source: exp.Expr, found: Mapping[str, exp.Expr], prefix: str
) -> exp.Subquery:
    """The rows so far as a subquery the rest reads: every column of `table`, the counted one,
    what is told of each row already (its marks), and each of `found` beside them."""
    told = [name for (there, _), name in q.marks.items() if not there]
    inner = exp.Select(
        expressions=[
            *(aliased(col(q.base, c), c) for c in (*own_columns(table.knowledge), *told)),
            *(aliased(value, name) for name, value in found.items()),
        ]
    ).from_(source)
    for join in q.joins:
        inner = inner.join(join)
    kept = all_of(q.where)
    if kept is not None:
        inner = inner.where(kept)
    q.base = q.names(prefix)
    q.aliases = {(): q.base}
    q.joins, q.where = [], []
    return subquery(inner, q.base)


def told_apart(
    q: _Query,
    table: BoundTable,
    picks: Sequence[BoundOneRow],
    source: exp.Expr,
    rules: Sequence[BoundRule] = (),
) -> exp.Subquery:
    """`table`'s rows with what each is of its thing, for each of `picks` (definition table
    cond.one_row): of the rows alike in every column that says the thing, those that can be the
    one first, then by their order; a row of no value in one of those columns is of no thing. The
    table is read once: a row's place is a window's over its rows. `rules`: a parent's, whose rows
    they leave out cannot be the one (the rows that name such a parent are left out by the same
    rules, which they inherit); the counted table's own are conditions on its rows already."""
    taken = {c.name for c in table.knowledge.columns}

    def named(word: str) -> str:
        name = next(x for i in count() if (x := f"{word}_{i}" if i else word) not in taken)
        taken.add(name)
        return name

    ruled = all_of([_rule(q, r, q.base) for r in rules if not (q.drop_hidden and r.hidden)])
    asked: list[exp.Expr | None] = []
    for p in picks:
        among = [condition(q, c) for c in p.among]
        asked.append(all_of([ruled, *among] if ruled is not None else among))
    if any(x is not None and x.find(exp.Select) is not None for x in asked):
        # What takes a subquery to tell is told of the row first: a window orders by its columns.
        flags = {named(CAN_BE): x for x in asked if x is not None}
        source = _beside_rows(
            q,
            table,
            source,
            {
                name: exp.Case(ifs=[exp.If(this=x, true=number(1))], default=number(0))
                for name, x in flags.items()
            },
            "o",
        )
        read = iter(flags)
        asked = [
            exp.EQ(this=col(q.base, next(read)), expression=number(1)) if x is not None else None
            for x in asked
        ]
    marks: dict[str, exp.Expr] = {}
    for p, one in zip(picks, asked, strict=True):
        each = [q.ref(c) for c in p.each]
        order = [
            exp.Ordered(this=q.ref(c), desc=not least, nulls_first=False) for c, least in p.order
        ]
        if one is not None:
            after = exp.Case(ifs=[exp.If(this=one.copy(), true=number(0))], default=number(1))
            order.insert(0, exp.Ordered(this=after))
        place = exp.Window(
            this=exp.RowNumber(), partition_by=each, order=exp.Order(expressions=order)
        )
        first: exp.Expr = exp.EQ(this=place, expression=number(1))
        if one is not None:
            first = exp.and_(one, first)
        if one is not None and p.or_has_none:
            can = exp.Case(ifs=[exp.If(this=one.copy(), true=number(1))], default=number(0))
            some = exp.Window(this=exp.Max(this=can), partition_by=[x.copy() for x in each])
            first = exp.or_(first, exp.EQ(this=some, expression=number(0)))
        of_none: list[exp.Expr] = [exp.Is(this=x.copy(), expression=exp.Null()) for x in each]
        marks[named(ONE_ROW)] = exp.Case(
            ifs=[
                exp.If(this=any_of(of_none), true=exp.Null()),
                exp.If(this=first, true=number(1)),
            ],
            default=number(0),
        )
    found = _beside_rows(q, table, source, marks, "o")
    q.marks |= {((), p): name for name, p in zip(marks, picks, strict=True)}
    found.meta[TOLD_APART] = (
        table.id,
        tuple(name for name, p in zip(marks, picks, strict=True) if not p.keyed),
        {
            c.name: value_kind(c.type) in IN_ORDER
            for c in table.knowledge.columns
            if c.name in own_columns(table.knowledge)
        },
    )
    return found


def finish_told_apart(query: exp.Expr) -> None:
    """Each read of rows told apart in `query`, as the rest of it reads them: of a table counted
    to hold no key, rows alike in every order are told apart by all the query reads of it, so that
    it picks one row of a thing wherever it reads the table, and those still alike say the same
    (definition table cond.one_row); and no column is carried that nothing reads."""
    told = [s for s in query.find_all(exp.Subquery) if TOLD_APART in s.meta]
    read: defaultdict[str, set[str]] = defaultdict(set)
    for c in query.find_all(exp.Column) if told else ():
        read[c.table].add(c.name)
    alike: dict[str, set[str]] = {}
    for s in told:
        alike.setdefault(s.meta[TOLD_APART][0], set()).update(read[s.alias])
    for s in told:
        table, untold, own = s.meta[TOLD_APART]
        _only(s, read[s.alias])
        below = s.this.args["from_"].this
        ties = sorted(alike[table] & set(own))
        for x in s.this.expressions:
            if x.alias not in untold:
                continue
            if not all(own[name] for name in ties):
                raise Unsupported("plan.unplanned", field="one_row")  # no order is by its values
            order = x.find(exp.Order)
            last = [exp.Ordered(this=col(below.alias, name), nulls_first=False) for name in ties]
            order.set("expressions", [*order.expressions, *last])
        if isinstance(below, exp.Subquery):
            _only(below, {c.name for c in s.this.find_all(exp.Column) if c.table == below.alias})


def _only(rows: exp.Subquery, names: set[str]) -> None:
    """The rows with those columns alone: with none, where they are only counted."""
    kept = [x for x in rows.this.expressions if x.alias in names]
    rows.this.set("expressions", kept or [number(1)])


def _with_gaps(
    q: _Query, source: exp.Expr, n: Gaps, joined: list[JoinN1], own: exp.Expr | None
) -> exp.Expr:
    """The rows so far, each with its gap (D13), as a subquery the rest reads: every
    column of the counted table and the gap; the joins made again after it. `own` (n.among):
    told of each row first, as a window is over columns; the rows it holds of are rows before
    of one another alone."""
    gap = n.gap
    found: dict[str, exp.Expr] = {}
    if own is not None:
        told = exp.Case(ifs=[exp.If(this=own, true=number(1))], default=number(0))
        source = _beside_rows(q, gap.by.table, source, {GAP_OWN: told}, "o")
        found = {GAP_OWN: col(q.base, GAP_OWN)}
    by, per = q.ref(gap.by), q.ref(gap.per)
    moment = _moment(gap.by, by)
    before = exp.Window(
        this=fragment("lag(:m)", m=moment),
        partition_by=[per.copy(), *(x.copy() for x in found.values())],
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
    rows = _beside_rows(q, gap.by.table, source, {GAP: value, **found}, "g")
    for j in joined:
        join_parent(q, j)
    return rows
