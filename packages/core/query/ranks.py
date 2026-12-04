"""The ranks an answer is cut to, and the first n of each group, in words: what the
answer's reviewer reads against the question (query/review.py)."""

from dataclasses import dataclass

from core.query.spec import QuerySpec


@dataclass(frozen=True)
class RankWindow:
    """The ranked rows an answer keeps: ranks `first` to `last` (None: to the rows an
    answer shows) by the ranked measure (top.measure), the lowest first or the highest."""

    first: int
    last: int | None
    lowest: bool


def rank_window(spec: QuerySpec) -> RankWindow | None:
    """The ranks the rows are cut to (`top`, `offset`); None: no rank cut."""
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
    """The first n of each group (`top_per_group`: ranked by the measure, highest first)
    in words ("게임마다 매출 높은 순 1~3위")."""
    return f"{dimension}마다 {measure} 높은 순 {'1위' if n == 1 else f'1~{n}위'}"
