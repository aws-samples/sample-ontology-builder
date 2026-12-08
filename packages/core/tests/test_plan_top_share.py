"""The top percents of an inner query's rows (COMPILER-DESIGN.md §2.3, definition table
`over.top_share`): each percent a row of the answer, each ranked figure counting only the
inner rows in its own top share, ranked among the rows its conditions keep whose figure is
above 0, the cut rounded up, ties broken by the inner dimensions."""

import re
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
    are every inner row, the same at each: the member, kind and day the rows have (a, b, c,
    d GET and a USE on 6/18, b GET on 6/19), not each pair on each day of the calendar (10)
    since empty.zero (2026-12-08 user ruling): an inner day not asked to fill is a row only
    where it has rows."""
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
    assert rows == [(0.5, 100.0, 6), (25.0, 100.0, 6), (30.0, 150.0, 6)]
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


# Ties at the cut and figures of 1: a 50 in one row, b 50 in two, a member of no id 50 in
# one, c 10 in one, all gained on 6/18.
TIES = {
    "x.members": ROWS["x.members"],
    "x.changes": [
        (_at(18), "a", "GET", 50),
        (_at(18), "b", "GET", 20),
        (_at(18, 10), "b", "GET", 30),
        (_at(18), None, "GET", 50),
        (_at(18), "c", "GET", 4),
        (_at(18, 10), "c", "GET", 6),
    ],
}
PER_MEMBER = InnerQuery(
    measures=[
        Measure(table="x.changes", column="amount", aggregation="sum", label="양"),
        Measure(table="x.changes", aggregation="count", label="건수"),
    ],
    dimensions=[
        Dimension(table="x.changes", column="member_id", label="회원"),
        Dimension(table="x.changes", column="kind", label="유형"),
    ],
    period=Period(start=date(2026, 6, 18), end=date(2026, 6, 18), quote="2026-06-18"),
)


def test_a_tie_at_the_cut_is_broken_by_the_inner_breakdown_with_no_value_last():
    """By what was gained (m0): a, b and the member of no id tie at 50 and are ranked a, b,
    then the one of no id (NULL last), then c (10); the top 25.1% of 4 is ceil(1.004) = 2
    rows (a, b: 1 + 2 changes), 50% 2, all 6. By the number of changes (m1, figures of 1
    ranked too): b and c tie at 2 (b first), then a, the one of no id: what the top two
    gained is 60, of all 160, and the members counted 2, 2 and 3 (no id is no one's)."""
    spec = QuerySpec(
        answerable=True,
        over=PER_MEMBER,
        top_share=TopShare(percents=[25.1, 50, 100]),
        measures=[
            Measure(table="over", column="m1", aggregation="sum", label="건수", ranked_by="m0"),
            Measure(table="over", column="m0", aggregation="sum", label="양", ranked_by="m1"),
            Measure(table="over", column="d0", aggregation="count", label="회원", ranked_by="m1"),
        ],
    )
    c = compile_plan(KNOWN, spec, today_is=T, question=QUESTION)
    rows = sorted(tuple(_plain(v) for v in r) for r in _ran(loaded(KNOWN, TIES), c.sql))
    assert rows == [(25.1, 3.0, 60.0, 2), (50.0, 3.0, 60.0, 2), (100.0, 6.0, 160.0, 3)]
    # Each scope one source, the inner rows' and then the ranked ones, aliased (Trino needs
    # its VALUES so); the percents read beside every row; each ranking's share a truth.
    shape = (
        r'FROM \(SELECT \*, .* FROM \(.*\) AS \w+\) AS \w+ CROSS JOIN \(VALUES .*\) AS \w+\("p"\)'
    )
    assert re.search(shape, c.sql) and '"s0" = TRUE' in c.sql


def test_the_ranking_is_within_every_outer_breakdown_and_says_so():
    by_kind = TOP_BY_DAY.model_copy(
        update={
            "dimensions": [
                Dimension(table="over", column="d0", label="일"),
                Dimension(table="over", column="d2", label="유형"),
            ]
        }
    )
    _, c = answer(by_kind)
    said = next(n for n in c.notes if n.code == "over.top_share")
    assert said.text.startswith("획득량, 획득 회원: 일, 유형마다 안쪽 행 중")
    assert "s0: m0 desc within d0, d2 of" in c.explain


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
    # A percent over all, a figure ranked by that is none of the inner ones, one of a
    # date, an inner breakdown however numeric.
    TOP_BY_DAY.model_copy(update={"top_share": TopShare(percents=[100.5])}),
    TOP_BY_DAY.model_copy(
        update={"measures": [ranked("획득량", "GET").model_copy(update={"ranked_by": "m5"})]}
    ),
    TOP_BY_DAY.model_copy(
        update={
            "over": PER_DAY.model_copy(
                update={
                    "measures": [
                        *PER_DAY.measures,
                        Measure(
                            table="x.changes", column="logged_at", aggregation="max", label="끝"
                        ),
                    ]
                }
            ),
            "measures": [ranked("획득량", "GET").model_copy(update={"ranked_by": "m1"})],
        }
    ),
    TOP_BY_DAY.model_copy(
        update={
            "over": PER_DAY.model_copy(
                update={
                    "dimensions": [
                        *PER_DAY.dimensions,
                        Dimension(table="x.changes", column="amount", label="양"),
                    ]
                }
            ),
            "measures": [ranked("획득량", "GET").model_copy(update={"ranked_by": "d3"})],
        }
    ),
    # The outer groups ranges of an inner figure, or one bucketed as a day.
    TOP_BY_DAY.model_copy(
        update={"dimensions": [Dimension(table="over", column="m0", label="구간", bins=[10])]}
    ),
    TOP_BY_DAY.model_copy(
        update={"dimensions": [Dimension(table="over", column="m0", label="일", time_grain="day")]}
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
        "top_share.percents",
        "top_share.ranked_by",
        "top_share.ranked_by",
        "top_share.ranked_by",
        "top_share.bucketed",
        "top_share.bucketed",
        "top_share.along",
    ]
