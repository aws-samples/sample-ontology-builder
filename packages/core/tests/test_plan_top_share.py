"""The top percents of an inner query's rows (COMPILER-DESIGN.md §2.3 정의 표
`over.top_share`): each percent a row of the answer, each ranked figure counting only the
inner rows in its own top share, ranked among the rows its conditions keep whose figure is
above 0, the cut rounded up, ties broken by the inner dimensions."""

import sys
from datetime import date, datetime
from pathlib import Path

import pytest

from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.nodes import InnerRows, walk
from core.query.spec import (
    Condition,
    Derived,
    Dimension,
    InnerQuery,
    Measure,
    Period,
    QuerySpec,
    TopShare,
)

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _plain, _ran, column, join, loaded, snapshot, table

T = date(2026, 9, 27)
MEMBERS = table(
    "x.members",
    [
        column("member_id", "string", "identifier"),
        column("test_yn", "string", "code", excludes_rows_when="Y"),
    ],
    role="dimension",
    key_columns=["member_id"],
    key_verified=True,
)
# What each member gained or used, a row a change.
CHANGES = table(
    "x.changes",
    [
        column("logged_at", "timestamp", "time"),
        column("member_id", "string", "identifier"),
        column("kind", "string", "code"),
        column("amount", "bigint", "measure"),
    ],
    newest_date="2026-07-31",
)
KNOWN = snapshot([MEMBERS, CHANGES], [join("x.changes", "x.members", ("member_id", "member_id"))])


def _at(day: int, hour: int = 9) -> datetime:
    return datetime(2026, 6, day, hour)


ROWS = {
    "x.members": [("a", "N"), ("b", "N"), ("c", "N"), ("d", "N"), ("e", "Y")],
    "x.changes": [
        (_at(18), "a", "GET", 60),
        (_at(18, 20), "a", "GET", 40),  # 100 that day
        (_at(18), "b", "GET", 50),
        (_at(18), "c", "GET", 50),  # as much as b: b's place first, by who it is
        (_at(18), "d", "GET", 0),  # a row, of nothing gained: not ranked
        (_at(18), "a", "USE", 10),
        (_at(18), "e", "USE", 999),  # a test member: no one's
        (_at(19), "b", "GET", 30),
    ],
}
DAYS = Period(start=date(2026, 6, 18), end=date(2026, 6, 19), quote="2026-06-18 ~ 2026-06-19")
PER_DAY = InnerQuery(
    measures=[Measure(table="x.changes", column="amount", aggregation="sum", label="양")],
    dimensions=[
        Dimension(table="x.changes", column="logged_at", label="일", time_grain="day"),
        Dimension(table="x.changes", column="member_id", label="회원"),
        Dimension(table="x.changes", column="kind", label="유형"),
    ],
    period=DAYS,
)
QUESTION = "2026-06-18 ~ 2026-06-19 일별 상위 50%, 100% 회원의 획득량, 사용량"


def _of(kind: str) -> Condition:
    return Condition(table="over", column="d2", op="=", value=kind)


def ranked(label: str, kind: str, aggregation: str = "sum") -> Measure:
    return Measure(
        table="over",
        column="m0" if aggregation == "sum" else "d1",
        aggregation=aggregation,
        label=label,
        filters=[_of(kind)],
        ranked_by="m0",
    )


TOP_BY_DAY = QuerySpec(
    answerable=True,
    over=PER_DAY,
    top_share=TopShare(percents=[50, 100]),
    dimensions=[Dimension(table="over", column="d0", label="일")],
    measures=[
        ranked("획득량", "GET"),
        ranked("사용량", "USE"),
        ranked("획득 회원", "GET", "count"),
        ranked("사용 회원", "USE", "count"),
    ],
)


def answer(spec: QuerySpec, question: str | None = QUESTION):
    c = compile_plan(KNOWN, spec, today_is=T, question=question)
    return sorted(tuple(_plain(v) for v in r) for r in _ran(loaded(KNOWN, ROWS), c.sql)), c


def test_each_figure_counts_its_own_top_share_of_each_day_s_rows():
    """GET on 6/18: a 100, b 50, c 50 ranked (d's 0 is not), so the top 50% is ⌈1.5⌉ = 2
    rows (a, then b of the tie, by who it is) and the top 100% all three; USE: a's 10 (the
    test member's is no one's), one row at either percent; 6/19: b's 30, and no use (0)."""
    rows, c = answer(TOP_BY_DAY)
    day1, day2 = date(2026, 6, 18), date(2026, 6, 19)
    assert rows == [
        (day1, 50.0, 150.0, 10.0, 2, 1),
        (day1, 100.0, 200.0, 10.0, 3, 1),
        (day2, 50.0, 30.0, 0.0, 1, 0),
        (day2, 100.0, 30.0, 0.0, 1, 0),
    ]
    [inner] = [n for n in walk(c.plan) if isinstance(n, InnerRows)]
    assert inner.shares is not None and len(inner.shares.ranks) == 2  # one ranking a kind
    said = [n for n in c.notes if n.code == "over.top_share"]
    assert [n.params["measures"] for n in said] == ["획득량, 획득 회원", "사용량, 사용 회원"]
    assert said[0].text == (
        "획득량, 획득 회원: 일마다 안쪽 행 중 양이(가) 0보다 큰 행을 큰 순으로 세워 상위 "
        "50, 100%만 셌습니다. 커트라인은 행 수 * 퍼센트 / 100을 올린 수이고, 같은 값은 "
        "일, 회원, 유형 순으로 끊었습니다."
    )


def test_the_inner_day_bucketed_by_a_day_again_is_that_day():
    by_day = TOP_BY_DAY.model_copy(
        update={"dimensions": [Dimension(table="over", column="d0", label="일", time_grain="day")]}
    )
    assert answer(by_day)[0] == answer(TOP_BY_DAY)[0]


def test_the_cut_is_rounded_up_exactly_and_a_figure_unranked_counts_every_row():
    """Of all the inner rows (no outer breakdown), the GET ones ranked: 4 (a, b, c on 6/18,
    b on 6/19); 25% is exactly one row, 30% ⌈1.2⌉ = 2, 0.5% ⌈0.02⌉ = 1. The rows unranked
    are every inner row (5 members and kinds by 2 days, the calendar's), the same at each."""
    spec = TOP_BY_DAY.model_copy(
        update={
            "top_share": TopShare(percents=[0.5, 25, 30], label="상위"),
            "dimensions": [],
            "measures": [
                ranked("획득량", "GET"),
                Measure(table="over", aggregation="count", label="행"),
            ],
        }
    )
    rows, c = answer(spec)
    assert rows == [(0.5, 100.0, 10), (25.0, 100.0, 10), (30.0, 150.0, 10)]
    assert [d.label for d in c.bound.dimensions] == ["상위"]


def test_a_share_of_the_top_over_all_is_made_after_aggregating():
    spec = TOP_BY_DAY.model_copy(
        update={
            "dimensions": [],
            "top_share": TopShare(percents=[50]),
            "measures": [
                ranked("상위 획득량", "GET"),
                Measure(
                    table="over",
                    column="m0",
                    aggregation="sum",
                    label="획득량",
                    filters=[_of("GET")],
                ),
                Measure(label="비율", derive=Derived(op="ratio", of=0, other=1)),
            ],
        }
    )
    rows, _ = answer(spec)
    # GET ranked: 100, 50, 50, 30: the top 2 are 150 of 230.
    assert rows == [(50.0, 150.0, 230.0, pytest.approx(150 / 230))]


REFUSED = [
    # No inner query to rank the rows of.
    QuerySpec(
        answerable=True,
        top_share=TopShare(percents=[1]),
        measures=[Measure(table="x.changes", column="amount", aggregation="sum", label="양")],
    ),
    # A figure ranked with no percents.
    TOP_BY_DAY.model_copy(update={"top_share": None}),
    # Percents and no figure ranked.
    TOP_BY_DAY.model_copy(
        update={"measures": [Measure(table="over", column="m0", aggregation="sum", label="합")]}
    ),
    # Ranked by an inner breakdown, not a figure.
    TOP_BY_DAY.model_copy(
        update={"measures": [ranked("획득량", "GET").model_copy(update={"ranked_by": "d1"})]}
    ),
    # A percent of nothing, and one twice.
    TOP_BY_DAY.model_copy(update={"top_share": TopShare(percents=[0])}),
    TOP_BY_DAY.model_copy(update={"top_share": TopShare(percents=[5, 5])}),
    # The outer groups a bucket of the inner rows' days.
    TOP_BY_DAY.model_copy(
        update={
            "dimensions": [Dimension(table="over", column="d0", label="월", time_grain="month")]
        }
    ),
    # A condition the ranking would come before.
    TOP_BY_DAY.model_copy(
        update={"filters": [Condition(table="over", column="d1", op="!=", value="d")]}
    ),
    # A share of the group's total: of every percent's rows at once.
    TOP_BY_DAY.model_copy(
        update={
            "measures": [
                ranked("획득량", "GET"),
                Measure(label="비중", derive=Derived(op="share", of=0)),
            ]
        }
    ),
]


def test_each_refusal_of_a_top_share_is_its_own_code():
    codes = []
    for spec in REFUSED:
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(KNOWN, spec, today_is=T, question=QUESTION)
        codes.append(refused.value.code)
    assert codes == [
        "top_share.no_inner",
        "top_share.missing",
        "top_share.unranked",
        "top_share.ranked_by",
        "top_share.percents",
        "top_share.percents",
        "top_share.bucketed",
        "top_share.outer_filter",
        "top_share.along",
    ]
