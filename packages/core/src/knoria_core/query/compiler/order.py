"""How the rows of an answer are ranked, cut and shown: one rule for every query shape.

The first n asked for (`top`, `offset`) are the first n by the first measure's value,
whatever else orders the rows: a time series is cut by rank first and read in time order
only after. Without them, rows read in time order, else in their bins' order, else by
the first measure; every answer stops at ROWS_SHOWN.
"""

from sqlglot import exp

from knoria_core.query.compiler.result import CompileError
from knoria_core.query.spec import ROWS_SHOWN, QuerySpec
from knoria_core.sqltree import Names, number, subquery


def finished(
    query: exp.Select,
    spec: QuerySpec,
    names: Names,
    *,
    rank: int | None,
    time: int | None = None,
    fallback: list[exp.Ordered] | None = None,
) -> exp.Select:
    """`query` ordered and limited as the answer shows it.

    `rank`: the output position (from 1) of the first measure; None: no measure.
    `time`: the output position of the time dimension the rows read along, if any.
    `fallback`: the order of rows neither cut by rank nor read along time.
    """
    by_rank = (
        exp.Ordered(this=number(rank), desc=spec.order == "desc", nulls_first=False)
        if rank is not None
        else None
    )
    if spec.top or spec.offset:
        if by_rank is None:
            raise CompileError("상위 n개와 건너뛰기는 측정값의 순위로 정합니다: 측정값이 없습니다.")
        # Ties are broken by the rows' first column, so the same rows are cut every time.
        cut = query.order_by(by_rank, exp.Ordered(this=number(1)))
        if spec.offset:
            cut = cut.offset(spec.offset)
        cut = cut.limit(spec.limit)
        if time is None:
            return cut
        shown = exp.select(exp.Star()).from_(subquery(cut, names("ranked")))
        return shown.order_by(exp.Ordered(this=number(time)))
    if time is not None:
        ordered = query.order_by(exp.Ordered(this=number(time)))
    elif fallback:
        ordered = query.order_by(*fallback)
    elif by_rank is not None:
        ordered = query.order_by(by_rank)
    else:
        ordered = query
    return ordered.limit(ROWS_SHOWN)
