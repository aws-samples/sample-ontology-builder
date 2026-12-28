"""What a condition on a row asks of the thing the row is of (definition table cond.thing_rows, plan
node JoinThings): that the thing has, or has not, rows in another table, or that what they come to
is so much; of all of its rows there, or of one day, week or month of it at a time
(thing_rows.bucket).

A question's rows_in keeps the rows of such things and of no others, and one EXISTS says so. Here
the same is one condition among several on a row: one of two of which either is enough ("over 30
loans or 5 renewals"), one a complement is of, or what puts each row in the class its thing is in
("graded A at 95 or more in a hundred, anew each month"). So what each thing's rows come to is read
beside the row: the other table's rows, as they are counted, grouped by the thing they are of (and
by the bucket of their own date), one row a thing, joined LEFT on what says whose the row is. A
condition is then told of the row in three values: a thing of no rows there has a count of 0 and no
other figure, and of a row of no thing (or of no date to find its bucket by) nothing is known, so
that neither the condition nor its complement keeps it.

One table is read once for all that is asked of the same rows of it: the classes of one scale are
as many conditions on two or three figures.
"""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, fields, replace
from functools import partial
from typing import Any

from sqlglot import exp

from core.query.exact_numbers import double_digits
from core.query.plan.bound import (
    BoundComing,
    BoundCompared,
    BoundCondition,
    BoundDimension,
    BoundFigure,
    BoundFormula,
    BoundLabels,
    BoundMeasure,
    BoundOneRow,
    BoundRowsIn,
    BoundThingRows,
    BoundTree,
    FigureOperand,
    TimelessMeasure,
)
from core.query.plan.expression import things_in
from core.query.plan.lower_rows import _COMPARED, _Query, _told, condition, who
from core.query.plan.lower_values import as_day, bucket, formula_sql, labelled
from core.query.plan.nodes import JoinThings, Part, Plan, SemiJoin
from core.query.spec import RowsFigure, RowsIn
from core.sqltree import all_of, any_of, fragment, number, string, subquery
from core.sqltree import column as col


def of_figures(r: RowsIn) -> RowsIn:
    """`r` with what the rows come to said as a number made of figures (rows_in.made): one
    aggregate of a column is the one figure it is made of."""
    h = r.having
    if h is None or h.aggregation == "made":
        return r
    one = RowsFigure(aggregation=h.aggregation, column=h.column)
    made = {"aggregation": "made", "column": None, "figures": [one]}
    return r.model_copy(update={"having": h.model_copy(update=made)})


def asked_of_things(
    filters: Iterable[BoundCondition],
    dimensions: Iterable[BoundDimension],
    measures: Iterable[BoundMeasure],
) -> list[BoundThingRows]:
    """What a question asks of the things its rows are of, wherever a condition on a row stands:
    among its own, in a breakdown's labels, or among a figure's."""
    figures = [x for m in measures for x in (m, m.divided_by) if x is not None]
    conditions = [
        *filters,
        *(c for d in dimensions if d.labels is not None for c, _ in d.labels.branches),
        *(c for m in figures for c in m.filters),
    ]
    return [x for c in conditions for x in things_in(c)]


def with_things(
    rows: Plan, asked: Sequence[BoundThingRows], read: Callable[[BoundRowsIn], SemiJoin]
) -> Plan:
    """The rows with what each of their things comes to beside them, each reading as `read`
    (single.semi_join) reads another table's rows."""
    return JoinThings(input=rows, rows=tuple(read(x.rows) for x in asked)) if asked else rows


# ======================================================================================
# Its SQL
# ======================================================================================

# What a thing's rows are grouped by, each under its name: who it is (k0, k1), and the bucket of
# their days.
type Keyed = Callable[[_Query], list[tuple[str, exp.Expr]]]
# The rows of a reading in those groups, with figures by their names (m0, m1).
type OfEach = Callable[[SemiJoin, Keyed, Sequence[TimelessMeasure]], exp.Select]

_BUCKET = "b"


@dataclass
class _Reading:
    """Rows of one table read once, for all that is asked of them: `alias`, where they are joined
    beside the counted rows, once a condition asks it."""

    alias: str = ""
    figures: list[TimelessMeasure] = field(default_factory=list)

    def place(self, m: TimelessMeasure) -> int:
        """Where a figure of these rows is, wherever the spec writes it: two alike are one."""
        figure = replace(m, index=0, source="", filters=_anywhere(m.filters))
        if figure not in self.figures:
            self.figures.append(figure)
        return self.figures.index(figure)


def _anywhere(x: Any) -> Any:
    """What a plan, or a piece of one, reads, wherever the spec writes it."""
    if isinstance(x, tuple):
        return tuple(map(_anywhere, x))
    if isinstance(x, BoundTree | BoundCompared | BoundOneRow):
        return replace(x, source="")
    if not isinstance(x, Part):
        return x
    read = {f.name: _anywhere(getattr(x, f.name)) for f in fields(x) if f.name != "source"}
    return replace(x, source=frozenset(), **read)


def _placed(e: FigureOperand, at: Sequence[int]) -> FigureOperand:
    """A number made of figures, each at its place among those read."""
    if isinstance(e, BoundFigure):
        return BoundFigure(at[e.measure])
    if isinstance(e, BoundFormula):
        return replace(e, left=_placed(e.left, at), right=_placed(e.right, at))
    return e


def _known(value: exp.Expr) -> exp.Expr:
    return exp.not_(exp.Is(this=value, expression=exp.Null()))


def _own_day(q: _Query, s: SemiJoin) -> exp.Expr | None:
    """The day of a row that says which bucket of its thing's is asked; None: all are."""
    return as_day(s.later.of, q.ref(s.later.of)) if s.later is not None else None


def _grouped_by(s: SemiJoin) -> Keyed:
    def keyed(rows: _Query) -> list[tuple[str, exp.Expr]]:
        found = [(f"k{i}", who(rows, theirs)) for i, theirs in enumerate(s.theirs)]
        if s.later is not None:
            day = as_day(s.later.date, rows.ref(s.later.date))
            found.append((_BUCKET, bucket(s.later.grain, day)))
        return found

    return keyed


def _met_on(q: _Query, s: SemiJoin, alias: str) -> list[exp.Expr]:
    """That a group is of the row's thing, and of the bucket so many after the row's own."""
    on: list[exp.Expr] = [
        exp.EQ(this=col(alias, f"k{i}"), expression=who(q, mine)) for i, mine in enumerate(s.mine)
    ]
    if s.later is not None and (day := _own_day(q, s)) is not None:
        asked = bucket(s.later.grain, day)
        if s.later.after:
            after = number(s.later.after)
            asked = fragment("date_add(:g, :n, :d)", g=string(s.later.grain), n=after, d=asked)
        on.append(exp.EQ(this=col(alias, _BUCKET), expression=asked))
    return on


def come_to(h: BoundComing, alias: str, at: Sequence[int]) -> exp.Expr:
    """The number a group's rows come to, of the select `alias` that holds its figures, each of
    `h` at its place `at` (m0, m1): a count as it is, one computed at the digits a double holds, so
    that 7 of 100, times 100, is not above 7 (definition table rows_in.made)."""
    if h.made is None and h.figures[0].agg in ("count", "count_distinct"):
        return col(alias, f"m{at[0]}")
    return double_digits(formula_sql(_placed(h.made or BoundFigure(0), at), alias))


def join_things(q: _Query, n: JoinThings, of_each: OfEach) -> None:
    """What each condition of `n` says of the row it is asked of, by the place it is written at
    (q.things). What it reads (the module's words) is joined beside the rows once one asks it, and
    once for all that ask the same rows: a figure over every row beside the classes asks none."""
    readings: dict[Any, _Reading] = {}
    for s in n.rows:
        alike = _anywhere(replace(s, having=None, present=True))
        reading = readings.setdefault(alike, _Reading())
        figures = s.having.figures if isinstance(s.having, BoundComing) else ()
        at = [reading.place(m) for m in figures]
        [place] = s.source
        q.things[place] = partial(_told_of, q, s, reading, at, of_each)


def _told_of(
    q: _Query, s: SemiJoin, reading: _Reading, at: Sequence[int], of_each: OfEach
) -> exp.Expr:
    """Whether the row's thing has, or has not, such rows, or rows that come to so much: NULL of a
    row of no thing, or of no day to find the bucket of (Definition table cond.thing_rows)."""
    if not reading.alias:
        rows = of_each(s, _grouped_by(s), reading.figures)
        reading.alias = q.names("h")
        on = all_of(_met_on(q, s, reading.alias))
        q.joins.append(exp.Join(this=subquery(rows, reading.alias), on=on, side="LEFT"))
    there: exp.Expr = exp.paren(_known(col(reading.alias, "k0")))
    if (h := s.having) is not None:
        assert isinstance(h, BoundComing)  # of_figures
        value = come_to(h, reading.alias, at)
        there = exp.func(
            "coalesce", _COMPARED[h.op](this=value, expression=number(h.value)), exp.false()
        )
    day = _own_day(q, s)
    known = [_known(x) for x in (*(who(q, mine) for mine in s.mine), day) if x is not None]
    held = there if s.present else exp.not_(there)
    return exp.Case(ifs=[exp.If(this=all_of(known), true=held)])


def label_chosen(q: _Query, labels: BoundLabels) -> exp.Expr:
    """The label of a row (definition table dim.labels). Where a branch asks something of its
    thing, a row that is not known of has none: `otherwise` is of those every branch is known not
    to hold of."""
    of_things = any(True for c, _ in labels.branches for _ in things_in(c))
    otherwise = None if of_things else labels.otherwise
    chosen = labelled(labels.branches, otherwise, lambda c: condition(q, c))
    if of_things and labels.otherwise is not None:
        any_holds = exp.paren(any_of([_told(q, c) for c, _ in labels.branches]))
        left = exp.If(this=exp.not_(any_holds), true=string(labels.otherwise))
        chosen.append("ifs", left)
    return chosen
