"""How the rows of an answer are ranked, cut and shown: one rule for every query shape.

The first n asked for (`top`, `offset`) are the first n by the first measure's value,
whatever else orders the rows: a time series is cut by rank first and read in time order
only after. Without them, rows read in time order, else in their bins' order, else by
the first measure; every answer stops at ROWS_SHOWN, a time series at its newest rows
(COMPILER-DESIGN §2.3 rule 1). One row more than that is read, so that the answer cuts
it, and says so, only when there were more.
"""

from dataclasses import dataclass

from sqlglot import exp

from knoria_core.query.compiler.result import CompileError
from knoria_core.query.spec import ROWS_SHOWN, QuerySpec
from knoria_core.sqltree import Names, cut_first, number, subquery

# Marks a query cut to its newest periods (`newest_kept`).
_NEWEST = "newest_kept"
# Read beyond the rows an answer shows: whether there were more is then known.
READ = ROWS_SHOWN + 1


def newest_kept(query: exp.Expression) -> bool:
    """Whether `finished` kept a time series' newest rows when it is longer than an answer."""
    return bool(query.meta.get(_NEWEST))


@dataclass(frozen=True)
class RankWindow:
    """The ranked rows `finished` keeps: ranks `first` to `last` (None: to the rows an
    answer shows) by the first measure, the lowest first or the highest."""

    first: int
    last: int | None
    lowest: bool


def rank_window(spec: QuerySpec) -> RankWindow | None:
    """The ranks `finished` cuts the rows to (`top`, `offset`); None: no rank cut."""
    if not (spec.top or spec.offset):
        return None
    last = spec.offset + spec.top.n if spec.top else None
    return RankWindow(first=spec.offset + 1, last=last, lowest=spec.order == "asc")


def ranks_said(window: RankWindow, label: str) -> str:
    """A rank window in words ("매출 높은 순 3~5위"): what a reader judges against the
    question, never the LIMIT and OFFSET it is written in."""
    by = f"{label} {'낮은' if window.lowest else '높은'} 순"
    if window.last is None:
        return f"{by} {window.first}위부터"
    if window.first == window.last:
        return f"{by} {window.first}위"
    return f"{by} {window.first}~{window.last}위"


def groups_said(dimension: str, measure: str, n: int) -> str:
    """The first n of each group (`top_per_group`, post.py: ranked by the measure, highest
    first) in words ("게임마다 매출 높은 순 1~3위")."""
    return f"{dimension}마다 {measure} 높은 순 {'1위' if n == 1 else f'1~{n}위'}"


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
        # Ties are broken by every column before the measure, in order (the plan's
        # TotalOrder over the grain): the same rows are cut every time, of any breakdown.
        ties = [exp.Ordered(this=number(p)) for p in range(1, rank)] or [
            exp.Ordered(this=number(1))
        ]
        cut = query.order_by(by_rank, *ties)
        if spec.offset:
            cut = cut.offset(spec.offset)
        # The first n asked are all there is to show; skipped rows alone are an answer.
        cut = cut.limit(spec.top.n if spec.top else READ)
        if time is None:
            return cut
        shown = exp.select(exp.Star()).from_(subquery(cut, names("ranked")))
        return shown.order_by(exp.Ordered(this=number(time)))
    if time is not None:
        # A series longer than an answer keeps its newest periods, in the oldest period kept
        # its groups in their order, and the rows of no date only after every period's: the
        # same rows every time. It is shown in time order, the rows of no date last.
        others = [p for p in range(1, rank or 1) if p != time]
        shown = cut_first(
            query,
            cut=[(time, True, False), *((p, False, False) for p in others)],
            shown=[(p, False, False) for p in [time, *others]],
            read=READ,
            names=names,
        )
        shown.meta[_NEWEST] = True
        return shown
    if fallback:
        ordered = query.order_by(*fallback)
    elif by_rank is not None:
        ordered = query.order_by(by_rank)
    else:
        ordered = query
    return ordered.limit(READ)
