"""The ranks an answer is said to keep are the rows its SQL keeps: the reader of an answer
takes `read_as.shown` as given (review.py), so the words (order.rank_window) and the cut
(order.finished) are held to one another here, by running the SQL on DuckDB against the
ranks worked out apart in Python: sorted by the first measure, ties by every column before
it in order (as the plan's TotalOrder: the same rows every time).
Synthetic: one payment table of distinct and tied totals."""

import importlib.util
from datetime import date
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from knoria_core.query.compiler.order import RankWindow, rank_window
from knoria_core.query.spec import Dimension, Measure, Period, QuerySpec, Top

_SEMANTICS = Path(__file__).resolve().parent / "test_query_semantics.py"
_loader = importlib.util.spec_from_file_location("_rank_semantics", _SEMANTICS)
S = importlib.util.module_from_spec(_loader)
_loader.loader.exec_module(S)

DAYS = (date(2026, 7, 1), date(2026, 7, 2))
# Twelve payers, each paying on both days: totals distinct, and some tied.
AMOUNTS = [50, 40, 40, 30, 25, 25, 20, 15, 10, 5, 5, 1]
ROWS = {
    "dw.pay": [
        (day, f"g{i:02d}", "aos", float(amount + (3 if day == DAYS[1] else 0) * (i % 2)))
        for i, amount in enumerate(AMOUNTS)
        for day in DAYS
    ]
}
SUM = Measure(table="dw.pay", column="amt", aggregation="sum", label="합")
BY_PAYER = Dimension(table="dw.pay", column="guid", label="결제자")
BY_DAY = Dimension(table="dw.pay", column="paid_on", label="일", time_grain="day")


def kept(rows: list[tuple], window: RankWindow) -> list[tuple]:
    """The rows of ranks first to last, worked out apart from the compiler."""
    ranked = sorted(rows, key=lambda r: r[:-1])  # ties: by every column before the measure
    ranked = sorted(ranked, key=lambda r: r[-1], reverse=not window.lowest)
    return ranked[window.first - 1 : window.last]


def every_row(by_day: bool) -> list[tuple]:
    totals: dict[tuple, float] = {}
    for day, payer, _, amount in ROWS["dw.pay"]:
        key = (payer, day) if by_day else (payer,)
        totals[key] = totals.get(key, 0.0) + amount
    return [(*key, total) for key, total in totals.items()]


@settings(max_examples=60, deadline=None)
@given(
    n=st.one_of(st.none(), st.integers(1, 10)),
    offset=st.integers(0, 10),
    lowest=st.booleans(),
    by_day=st.booleans(),
)
def test_the_ranks_said_are_the_rows_the_sql_keeps(n, offset, lowest, by_day):
    if n is None and offset == 0:
        offset = 1  # an offset without top: some cut by rank
    spec = QuerySpec(
        answerable=True,
        measures=[SUM],
        dimensions=[BY_PAYER, *([BY_DAY] if by_day else [])],
        period=Period(start=DAYS[0], end=DAYS[-1]),
        top=Top(n=n, lowest=lowest) if n is not None else None,
        offset=offset,
    )
    window = rank_window(spec)
    assert window == RankWindow(
        first=offset + 1,
        last=offset + n if n is not None else None,
        lowest=lowest and n is not None,
    )
    got = S.run(S.PAYING, spec, ROWS)
    assert sorted(got, key=repr) == sorted(kept(every_row(by_day), window), key=repr)


# Two platforms, payers tied within each: the first n of each platform, ties by payer.
PLATFORMS = {
    "dw.pay": [
        (DAYS[0], f"g{i:02d}", "aos" if i % 2 else "ios", float(amount))
        for i, amount in enumerate([30, 30, 20, 20, 20, 20, 10, 10, 5, 5])
    ]
}
BY_PLATFORM = Dimension(table="dw.pay", column="platform", label="플랫폼")


@settings(max_examples=20, deadline=None)
@given(n=st.integers(1, 5))
def test_the_first_n_of_each_group_are_the_same_rows_every_time(n):
    """top_per_group ranks within each group by the measure, highest first, ties by the
    other columns in order: what `shown` says ("플랫폼마다 합 높은 순 1~n위")."""
    from knoria_core.query.spec import TopPerGroup

    spec = QuerySpec(
        answerable=True,
        measures=[SUM],
        dimensions=[BY_PLATFORM, BY_PAYER],
        period=Period(start=DAYS[0], end=DAYS[0]),
        top_per_group=TopPerGroup(dimension=0, n=n),
    )
    expected = []
    for platform in ("aos", "ios"):
        mine = [(p, g, a) for _, g, p, a in PLATFORMS["dw.pay"] if p == platform]
        expected += sorted(sorted(mine, key=lambda r: r[1]), key=lambda r: -r[2])[:n]
    got = S.run(S.PAYING, spec, PLATFORMS)
    assert sorted(got, key=repr) == sorted(expected, key=repr)
