"""What each figure and group key means as SQL (part of lower): a key as shown (who the row
is, bins, an identifier's name), an aggregate (counts, sums, percentiles, first and last; a
median is a query of its own, plan/median.py), its value over no rows by §2.3, a ratio of
two; after aggregating, a figure along time (previous, change rate, running total, moving
average), one derived from two, and a figure compared.
"""

from collections.abc import Mapping
from dataclasses import replace

from sqlglot import exp

from core.knowledge.row_identity import is_text, marker_literal, row_identity_of
from core.query.plan.bound import BoundColumn
from core.query.plan.digits import Made, compared, compared_with, ordered_by
from core.query.plan.errors import PlanBug
from core.query.plan.lower_relations import HAD, _named, covered_name
from core.query.plan.lower_rows import _Query
from core.query.plan.lower_values import _day_literal, formula_sql
from core.query.plan.nodes import (
    AggMeasure,
    Combine,
    Compared,
    DerivedFigure,
    Meet,
    Ratio,
    TimeSpine,
    WindowFigure,
)
from core.query.plan.periods import buckets_in
from core.query.spec import SPREADS
from core.sqltree import all_of, cast, fragment, number, string
from core.sqltree import column as col


def who_shown(q: _Query, column: BoundColumn, part: str, output_type: str) -> exp.Expr:
    """Definition table id.per_group, shown: who the row is as the identifier's own value ("value")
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


def _bins(ref: exp.Expr, edges: tuple[float, ...]) -> exp.Expr:
    """A number as the range among the edges it falls in (definition table dim.bins)."""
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


# A percentile at accuracy 0.0001, each value of weight 1, is the value at its rank: the default
# accuracy drifts between runs. A median is exact, counted in a query of its own
# (plan/median.median_query): no one aggregate of the values.
_PERCENTILES = {"p90": 0.9, "p95": 0.95, "p99": 0.99}


def _aggregate(
    kind: str,
    target: exp.Expr | None,
    by: exp.Expr | None = None,
    *,
    input_type: str = "",
    descending: bool = False,
    separator: str = ", ",
) -> exp.Expr:
    if kind == "list":
        return _joined(target, by, descending, separator)
    if kind in ("first", "last"):
        # The value on the row of the smallest (largest) `by` (definition table agg.first_last).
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
    if kind == "median":
        raise PlanBug("bug.node", node="Aggregate", detail="a median is a query of its own")
    if kind in _PERCENTILES:
        return fragment(
            "approx_percentile(:x, 1, :p, 0.0001)", x=target, p=number(_PERCENTILES[kind])
        )
    if kind == "avg" and input_type.lower().split("(")[0].strip() == "decimal":
        # Native decimal AVG rounds at its input scale. Conversion must happen
        # before averaging; casting its rounded result cannot recover the fraction.
        return fragment("avg(CAST(:x AS DOUBLE))", x=target)
    if kind in SPREADS:
        # Definition table agg.spread. Trino keeps a running average and the squares of the
        # distances from it, so values far from 0 and near one another lose no digits; of a
        # REAL it answers a REAL, of fewer.
        return fragment(f"{kind}(CAST(:x AS DOUBLE))", x=target)
    return fragment(f"{kind}(:x)", x=target)


def _joined(
    target: exp.Expr | None, by: exp.Expr | None, descending: bool, separator: str
) -> exp.Expr:
    """Definition table agg.list: every row's value written as text, joined by `separator`
    in the order of `by` (from the largest when `descending`, NULL last), equal ones and an
    unsaid order by the value itself; a row of no value is left out, and a group of none
    is NULL (array_agg of no rows, not an empty text)."""
    assert target is not None
    order = (
        f"{':o DESC' if descending else ':o ASC'} NULLS LAST, :x ASC"
        if by is not None
        else ":x ASC"
    )
    return fragment(
        f"array_join(array_agg(CAST(:x AS VARCHAR) ORDER BY {order}) "
        "FILTER (WHERE :x IS NOT NULL), :s)",
        x=target,
        o=by if by is not None else exp.Null(),
        s=string(separator),
    )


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


def _output(values: Mapping[str, exp.Expr], value: str | Ratio) -> exp.Expr:
    """An output of an Aggregate, of its keys' and figures' values by name: one of them, or a
    ratio of two figures."""
    if isinstance(value, Ratio):
        return fragment(
            "CAST(:a AS DOUBLE) / nullif(:b, 0)", a=values[value.above], b=values[value.below]
        )
    return values[value]


def _rows_up_to(start: exp.Expr | str) -> exp.WindowSpec:
    return exp.WindowSpec(kind="ROWS", start=start, start_side="PRECEDING", end="CURRENT ROW")


def _spine_type(spine: TimeSpine, name: str) -> str:
    """A window reads a base figure's declared output, including a met ratio."""
    source = spine.input
    if isinstance(source, Meet):
        if any(r.name == name for r in source.ratios):
            return "DOUBLE"
        parts = source.parts
    else:
        parts = (source,)
    types = {
        output.sql_type
        for part in parts
        for output in (part.question if isinstance(part, Combine) else part).outputs
        if output.name == name
    }
    if len(types) != 1:
        raise PlanBug("bug.node", node="Window", detail="window input has no single declared type")
    return next(iter(types))


def _along(f: WindowFigure, spine: TimeSpine) -> exp.Expr:
    """The figure within each group of the calendar, in time order."""

    def over(value: exp.Expr, frame: exp.WindowSpec | None = None) -> exp.Window:
        return exp.Window(
            this=value,
            partition_by=_named(spine.groups),
            order=exp.Order(expressions=[exp.Ordered(this=col(None, spine.axis))]),
            **({"spec": frame} if frame is not None else {}),
        )

    def in_step(k: int) -> exp.Expr | None:
        """That the row `k` before is of the bucket `k` before. On a calendar it always is
        (None); a row outside it may follow one of long before (definition table
        spine.beyond)."""
        if not spine.beyond or not k:
            return None
        axis = col(None, spine.axis)
        return _buckets_apart(spine, over(fragment("lag(:a, :k)", a=axis, k=number(k))), axis, k)

    of = col(None, f.of)
    if f.op in ("previous", "change_rate"):
        before: exp.Expr = over(fragment("lag(:a)", a=of))
        if (next_to_it := in_step(1)) is not None:
            before = exp.Case(ifs=[exp.If(this=next_to_it, true=before)])
        if f.op == "previous":
            return before
        return fragment("(CAST(:a AS DOUBLE) - :b) / nullif(:b, 0)", a=of, b=before)
    if f.op == "running_total":
        held_rows = exp.EQ(this=col(None, HAD), expression=number(1))
        own = exp.Case(ifs=[exp.If(this=held_rows, true=of)]) if f.observed else of
        return over(fragment("sum(:a)", a=own), _rows_up_to("UNBOUNDED"))
    assert f.periods is not None
    # Of as many buckets as it says, all of them covered and of a value, or none: a window
    # holding a NULL bucket (an average's empty one) is NULL (§2.3).
    held = over(fragment("sum(:a)", a=_covers(f)), _rows_up_to(number(f.periods - 1)))
    valued = over(fragment("count(:a)", a=of.copy()), _rows_up_to(number(f.periods - 1)))
    # A figure computed on the row is averaged as a DOUBLE, whatever it is made of.
    read = "DECIMAL" if f.counted else _spine_type(spine, f.of)
    average = over(_aggregate("avg", of, input_type=read), _rows_up_to(number(f.periods - 1)))
    whole: list[exp.Expr] = [
        exp.EQ(this=held, expression=number(f.periods)),
        exp.EQ(this=valued, expression=number(f.periods)),
    ]
    if (one_after_another := in_step(f.periods - 1)) is not None:
        whole.append(one_after_another)
    return exp.Case(ifs=[exp.If(this=exp.and_(*whole), true=average)])


def _buckets_apart(spine: TimeSpine, earlier: exp.Expr, axis: exp.Expr, k: int) -> exp.Expr:
    """That the bucket `earlier` is the one `k` before the row's own, those of the runs the
    question leaves out between the two not counted (TimeSpine.skipped)."""
    if not spine.skipped:
        back = fragment("date_add(:g, :n, :d)", g=string(spine.grain), n=number(-k), d=axis)
        return exp.EQ(this=earlier, expression=back)
    between = fragment("date_diff(:g, :a, :b)", g=string(spine.grain), a=earlier, b=axis)
    for first, last in spine.skipped:
        run = _day_literal(first)
        left_out = exp.and_(
            exp.LT(this=earlier.copy(), expression=run), exp.GT(this=axis.copy(), expression=run)
        )
        many = number(buckets_in(first, last, spine.grain))
        skipped = exp.Case(ifs=[exp.If(this=left_out, true=many)], default=number(0))
        between = exp.Sub(this=between, expression=skipped)
    return exp.EQ(this=between, expression=number(k))


def _covers(f: WindowFigure) -> exp.Expr:
    """1 where the data covers the bucket for the figure, else 0: for one computed on the row,
    where it does for every figure that comes to (definition table derive.chain)."""
    flags: list[exp.Expr] = [
        exp.EQ(this=col(None, covered_name(x)), expression=number(1)) for x in f.counted
    ]
    if (every := all_of(flags)) is None:
        return col(None, covered_name(f.of))
    return exp.Case(ifs=[exp.If(this=every, true=number(1))], default=number(0))


def _dated(axis: exp.Expr, value: exp.Expr) -> exp.Expr:
    """A figure read along time is of a dated row only."""
    return exp.Case(
        ifs=[exp.If(this=exp.Is(this=axis.copy(), expression=exp.Null()), true=exp.Null())],
        default=value,
    )


# Definition table derive.rank: the window function of each place but an ntile's.
_PLACES: dict[str, type[exp.Func]] = {
    "rank": exp.Rank,
    "dense_rank": exp.DenseRank,
    "percent_rank": exp.PercentRank,
    "cume_dist": exp.CumeDist,
}


def _placed(f: DerivedFigure, made: Mapping[str, Made]) -> exp.Expr:
    """Definition table derive.rank: the row's place among the rows alike in `within` that
    hold a value of `of`, by it in the direction asked (compare.digits: `made`); a row of none is
    placed nowhere, a partition of its own, so that no row placed counts it. An ntile's rows tied on
    `of` fill its buckets in the order of their keys (`ties`, ascending, none last)."""
    of = col(None, f.of)
    unvalued = exp.Is(this=of.copy(), expression=exp.Null())
    if f.buckets is not None:
        place: exp.Expr = exp.Ntile(this=number(f.buckets))
    else:
        place = _PLACES[f.op]()
    order = [
        exp.Ordered(this=ordered_by(of.copy(), made[f.of]), desc=not f.lowest, nulls_first=False),
        *(exp.Ordered(this=col(None, t), nulls_first=False) for t in f.ties),
    ]
    window = exp.Window(
        this=place,
        partition_by=[*_named(f.within), exp.Paren(this=unvalued.copy())],
        order=exp.Order(expressions=order),
    )
    return exp.Case(ifs=[exp.If(this=unvalued, true=exp.Null())], default=window)


def _derived(f: DerivedFigure, made: Mapping[str, Made]) -> exp.Expr:
    if f.places:
        return _placed(f, made)
    if f.formula is not None:
        return formula_sql(f.formula)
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


def _compared(c: Compared, made: Mapping[str, Made]) -> exp.Expr:
    """A group's figure compared with a number or another of its figures (compare.digits)."""
    figure = col(None, c.measure)
    if c.other is not None:
        return compared(c.op, figure, col(None, c.other), (made[c.measure], made[c.other]))
    return compared_with(c.op, figure, made[c.measure], c.value or 0)
