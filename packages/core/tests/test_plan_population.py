"""A population picked first, then measured elsewhere (COMPILER-DESIGN.md §2.3, definition
table `rows_in.period`, `rows_in.having`, `period.from_day`): the subjects whose rows in other
tables, read in days of their own, meet conditions on what they come to; a figure of
another table, over its own period, of those subjects alone."""

import sys
from datetime import date
from pathlib import Path

import pytest

from core.query.notes import note
from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.nodes import SemiJoin, walk
from core.query.spec import (
    Condition,
    Dimension,
    Measure,
    Period,
    PlanSpec,
    QuerySpec,
    RelativePeriod,
    RowsHaving,
    RowsIn,
)

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _plain, _ran, column, join, loaded, snapshot, table

T = date(2026, 9, 27)
D = date(2026, 6, 22)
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
# A daily snapshot of each member's level.
LEVELS = table(
    "x.levels",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("member_id", "string", "identifier"),
        column("level", "bigint", "measure"),
    ],
    role="snapshot",
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-07-31"},
    earliest_partition={"base_dt": "2026-06-01"},
    key_columns=["base_dt", "member_id"],
    key_verified=True,
)
# A daily snapshot of what each member holds, a row per item.
HOLDINGS = table(
    "x.holdings",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("member_id", "string", "identifier"),
        column("item", "string", "code"),
        column("held", "bigint", "measure"),
    ],
    role="snapshot",
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-07-31"},
    earliest_partition={"base_dt": "2026-06-01"},
    key_columns=["base_dt", "member_id", "item"],
    key_verified=True,
)
GAINS = table(
    "x.gains",
    [
        column("gained_on", "date", "time"),
        column("member_id", "string", "identifier"),
        column("amount", "bigint", "measure"),
    ],
    newest_date="2026-07-31",
)
PAYMENTS = table(
    "x.payments",
    [
        column("paid_on", "date", "time"),
        column("member_id", "string", "identifier"),
        column("amt", "double", "measure"),
    ],
    newest_date="2026-07-31",
)
KNOWN = snapshot(
    [MEMBERS, LEVELS, HOLDINGS, GAINS, PAYMENTS],
    [
        join(t, "x.members", ("member_id", "member_id"))
        for t in ("x.levels", "x.holdings", "x.gains", "x.payments")
    ],
)
DAY = "2026-06-22"
ROWS = {
    "x.members": [("a", "N"), ("b", "N"), ("c", "N"), ("d", "N"), ("e", "Y"), ("f", "N")],
    "x.levels": [
        (DAY, "a", 40),
        (DAY, "b", 40),
        (DAY, "c", 10),  # too low that day
        ("2026-06-21", "c", 50),  # high the day before, not the day asked
        ("2026-06-21", "a", 30),
        (DAY, "d", 40),
        (DAY, "e", 40),  # a test member: no one's
        (DAY, "f", 40),
    ],
    "x.holdings": [
        (DAY, "a", "gem", 300),
        (DAY, "a", "gem2", 300),  # 600 of the two together
        (DAY, "b", "gem", 600),
        (DAY, "b", "coin", 900),  # not one of the items asked
        (DAY, "c", "gem", 900),
        (DAY, "d", "gem", 100),  # too few
        (DAY, "e", "gem", 900),
        (DAY, "f", "gem", None),  # held, but how much is not known
        ("2026-06-21", "d", "gem", 900),  # enough the day before only
    ],
    "x.gains": [
        (date(2026, 4, 1), "a", 40),
        (date(2026, 4, 3), "a", 30),  # 70 over the period
        (date(2026, 4, 2), "b", 50),
        (date(2026, 4, 9), "b", 50),  # after the period
        (date(2026, 4, 2), "d", 90),
    ],
    "x.payments": [
        (date(2026, 6, 8), "a", 10.0),
        (date(2026, 6, 21), "a", 5.0),
        (date(2026, 6, 22), "a", 100.0),  # the day the population is of: not before it
        (date(2026, 6, 7), "b", 100.0),  # before the two weeks
        (date(2026, 6, 10), "b", 20.0),
        (date(2026, 6, 10), "c", 1000.0),
        (date(2026, 6, 10), "d", 1000.0),
        (date(2026, 6, 10), "e", 1000.0),
        (date(2026, 6, 10), "f", 1000.0),
    ],
}
QUESTION = "2026년 6월 22일 기준 레벨 35 이상이고 보석을 500개 이상 가진 회원의 최근 2주 결제액"
ON_D = Period(start=D, end=D, quote="2026년 6월 22일")
LEVELLED = RowsIn(
    table="x.levels",
    filters=[Condition(table="x.levels", column="level", op=">=", value="35")],
    period=ON_D,
)
HOLDING = RowsIn(
    table="x.holdings",
    filters=[Condition(table="x.holdings", column="item", op="in", value=["gem", "gem2"])],
    period=ON_D,
    having=RowsHaving(aggregation="sum", column="held", op=">=", value=500),
)
PAID = Measure(table="x.payments", aggregation="sum", column="amt", label="결제액")
TWO_WEEKS_BEFORE = RelativePeriod(relative="last_n_days", n=14, from_day=ON_D)


def answer(spec: QuerySpec, question: str | None = QUESTION):
    c = compile_plan(KNOWN, spec, today_is=T, question=question)
    return [tuple(_plain(v) for v in r) for r in _ran(loaded(KNOWN, ROWS), c.sql)], c


def population(**extra) -> PlanSpec:
    return PlanSpec(
        answerable=True,
        measures=[PAID],
        rows_in=[LEVELLED, HOLDING],
        period=TWO_WEEKS_BEFORE,
        **extra,
    )


def test_a_population_of_a_day_is_measured_over_the_two_weeks_before_it():
    rows, c = answer(population())
    # a and b: level 40 and 600 of the two items that day. c was high the day before only,
    # d held enough the day before only, e is a test member, f's holding is not known.
    # Their payments of 06-08..06-21: a 10 + 5, b 20 (06-07 and 06-22 are outside).
    assert rows == [(35.0,)]
    assert (c.bound.period.start, c.bound.period.end) == (date(2026, 6, 8), date(2026, 6, 21))
    semis = [n for n in walk(c.plan) if isinstance(n, SemiJoin)]
    assert sorted(s.table.id for s in semis) == ["x.holdings", "x.levels"]
    said = [n.text for n in [*c.head, *c.notes]]
    assert "2026-06-22로부터 최근 14일(2026-06-08~2026-06-21) 기준입니다." in said
    assert "levels의 행은 levels.level >= 35인 것만 봤습니다." in said
    assert "holdings의 행은 holdings.item in gem, gem2인 것만 봤습니다." in said
    assert (
        said.count("holdings의 행은 질문 기간과 따로 2026-06-22~2026-06-22의 것만 봤습니다.") == 1
    )
    assert (
        "holdings의 그 행을 대상마다 모은 holdings.held 합계이(가) >= 500인 대상만 셌습니다."
        in said
    )
    assert "rows_in.within" not in [n.code for n in c.notes]


def test_without_a_period_the_population_is_still_read_on_its_own_day():
    rows, _ = answer(PlanSpec(answerable=True, measures=[PAID], rows_in=[LEVELLED, HOLDING]))
    # Every payment of a and b (a: 115, b: 120).
    assert rows == [(235.0,)]


def test_those_outside_the_population_are_its_complement_with_no_rows_included():
    lacking = HOLDING.model_copy(update={"present": False})
    members = Measure(table="x.members", aggregation="count", label="회원")
    rows, _ = answer(QuerySpec(answerable=True, measures=[members], rows_in=[lacking]))
    # Not holding 500 of the two items on that day: c (900 of gem, in), so of a b c d f:
    # d (100), f (not known), and none held (none: every member has a row but e, no one's).
    assert rows == [(2,)]


def test_a_breakdown_and_one_measure_read_the_population_alike():
    by = Dimension(table="x.payments", column="", label="대상", rows_in=HOLDING)
    rows, c = answer(PlanSpec(answerable=True, measures=[PAID], dimensions=[by]))
    # In: a (115), b (120), c (1000). Out: d, f.
    assert sorted(rows) == [("없음", 2000.0), ("있음", 1235.0)]
    assert "groups.elsewhere" in [n.code for n in c.notes]
    kept = PAID.model_copy(update={"label": "그중", "rows_in": [HOLDING]})
    rows, _ = answer(PlanSpec(answerable=True, measures=[PAID, kept]))
    assert rows == [(3235.0, 1235.0)]


def test_a_population_of_a_period_s_events_counts_what_they_came_to_there():
    gained = RowsIn(
        table="x.gains",
        period=Period(
            start=date(2026, 4, 1), end=date(2026, 4, 4), quote="2026.04.01 ~ 2026.04.04"
        ),
        having=RowsHaving(aggregation="sum", column="amount", op=">=", value=60),
    )
    payers = Measure(
        table="x.payments", aggregation="count_distinct", column="member_id", label="n"
    )
    rows, _ = answer(
        QuerySpec(answerable=True, measures=[payers], rows_in=[gained]),
        "2026.04.01 ~ 2026.04.04 기간 동안 60 이상 얻은 회원 중 결제한 회원 수",
    )
    # a (70) and d (90); b gained 50 in the period.
    assert rows == [(2,)]
    counted = RowsIn(
        table="x.gains",
        period=Period(
            start=date(2026, 4, 1), end=date(2026, 4, 4), quote="2026.04.01 ~ 2026.04.04"
        ),
        having=RowsHaving(aggregation="count", op=">=", value=2),
    )
    rows, c = answer(
        QuerySpec(answerable=True, measures=[payers], rows_in=[counted]),
        "2026.04.01 ~ 2026.04.04 기간 동안 두 번 이상 얻은 회원 중 결제한 회원 수",
    )
    assert rows == [(1,)]
    # Their number, of no column: said and explained as the rows' count.
    [having] = [n for n in c.notes if n.code == "rows_in.having"]
    assert having.params["figure"] == note("having.count")
    assert "모은 행 수이(가) >= 2인 대상만" in having.text
    assert "count(*) >= 2 per subject" in c.explain


def _refused(spec: QuerySpec, question: str | None = QUESTION) -> str:
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(KNOWN, spec, today_is=T, question=question)
    return refused.value.code


def test_what_a_population_cannot_be_is_refused_with_its_code():
    # A snapshot's state summed over several of its days counts it once a day (I8).
    days = HOLDING.model_copy(
        update={"period": Period(start=date(2026, 6, 21), end=D, quote="2026년 6월 22일")}
    )
    assert _refused(QuerySpec(answerable=True, measures=[PAID], rows_in=[days])) == (
        "rows_in.having_days"
    )
    highest = days.model_copy(
        update={"having": RowsHaving(aggregation="max", column="held", op=">=", value=500)}
    )
    rows, _ = answer(QuerySpec(answerable=True, measures=[PAID], rows_in=[highest]))
    # The highest of each one's days: a 300, b 600, c 900, d 900 (06-21), f not known.
    assert rows == [(2120.0,)]
    # Days the data holds none of: whom they held is not known.
    gone = LEVELLED.model_copy(
        update={"period": Period(start=date(2026, 8, 1), end=date(2026, 8, 1), quote="2026년")}
    )
    assert _refused(QuerySpec(answerable=True, measures=[PAID], rows_in=[gone])) == (
        "rows_in.period_no_data"
    )
    # Its own days with every row, or a figure of rows a period later.
    ever = LEVELLED.model_copy(update={"within": "ever"})
    assert _refused(QuerySpec(answerable=True, measures=[PAID], rows_in=[ever])) == (
        "rows_in.period_with"
    )
    # Days the question does not state.
    assert _refused(population(), "회원의 최근 2주 결제액") == "period.quote_not_asked"
    # A figure of a text, or of no column but a count.
    text = HOLDING.model_copy(
        update={"having": RowsHaving(aggregation="sum", column="item", op=">=", value=1)}
    )
    assert _refused(QuerySpec(answerable=True, measures=[PAID], rows_in=[text])) == (
        "rows_in.having_number"
    )
    bare = HOLDING.model_copy(update={"having": RowsHaving(aggregation="sum", op=">=", value=1)})
    assert _refused(QuerySpec(answerable=True, measures=[PAID], rows_in=[bare])) == (
        "rows_in.having_column"
    )


def test_a_relative_period_said_from_a_stated_day_is_one_day_of_the_question_s_words():
    week = RelativePeriod(
        relative="last_n_days", n=7, from_day=Period(start=D, end=date(2026, 6, 23), quote="2026년")
    )
    assert _refused(PlanSpec(answerable=True, measures=[PAID], period=week)) == (
        "period.from_day_range"
    )
    named = RelativePeriod(relative="named", month=6, from_day=ON_D)
    assert _refused(PlanSpec(answerable=True, measures=[PAID], period=named)) == (
        "period.from_day_named"
    )
    yesterday = RelativePeriod(relative="yesterday", from_day=ON_D)
    rows, c = answer(PlanSpec(answerable=True, measures=[PAID], period=yesterday))
    assert rows == [(5.0,)] and c.bound.period.start == date(2026, 6, 21)


def test_a_population_of_the_counted_table_s_own_day_counts_its_rows_of_other_days():
    """Definition table rows_in.own: its own rows of a day of their own ask something of
    each subject (those at a level that day), as a later period does."""
    own = LEVELLED.model_copy(update={"subject": "x.levels"})
    members = Measure(table="x.levels", aggregation="count_distinct", column="member_id", label="n")
    day_before = Period(start=date(2026, 6, 21), end=date(2026, 6, 21), quote="2026년 6월 21일")
    rows, _ = answer(
        QuerySpec(answerable=True, measures=[members], rows_in=[own], period=day_before),
        "2026년 6월 22일 기준 레벨 35 이상인 회원 중 2026년 6월 21일에 기록된 회원 수",
    )
    # Of a, b, d, f (level 40 on 06-22), a has a row of 06-21; c's is of a level of 10.
    assert rows == [(1,)]


# A spec making each refusal of a population or of a period said from a stated day, as
# it is asked (test_plan_check makes every refusal code once).
_ON_TWO_DAYS = Period(start=date(2026, 6, 21), end=D, quote="2026년 6월 22일")
REFUSED = [
    # A snapshot's state summed over several of its days per subject (I8).
    QuerySpec(
        answerable=True,
        measures=[PAID],
        rows_in=[HOLDING.model_copy(update={"period": _ON_TWO_DAYS})],
    ),
    # Days the data holds none of.
    QuerySpec(
        answerable=True,
        measures=[PAID],
        rows_in=[
            LEVELLED.model_copy(
                update={
                    "period": Period(start=date(2026, 8, 1), end=date(2026, 8, 1), quote="2026년")
                }
            )
        ],
    ),
    # Its own days with every row.
    QuerySpec(
        answerable=True, measures=[PAID], rows_in=[LEVELLED.model_copy(update={"within": "ever"})]
    ),
    # A table of no date of its own to read the days on.
    QuerySpec(
        answerable=True,
        measures=[PAID],
        rows_in=[RowsIn(table="x.members", subject="x.members", period=ON_D)],
    ),
    # A figure of a text, a figure of no column.
    QuerySpec(
        answerable=True,
        measures=[PAID],
        rows_in=[
            HOLDING.model_copy(
                update={"having": RowsHaving(aggregation="sum", column="item", op=">=", value=1)}
            )
        ],
    ),
    QuerySpec(
        answerable=True,
        measures=[PAID],
        rows_in=[
            HOLDING.model_copy(update={"having": RowsHaving(aggregation="sum", op=">=", value=1)})
        ],
    ),
    # Its own days not in the question's words.
    QuerySpec(
        answerable=True,
        measures=[PAID],
        rows_in=[LEVELLED.model_copy(update={"period": Period(start=D, end=D)})],
    ),
    # A stated day of two days, and a period by name said from one.
    PlanSpec(
        answerable=True,
        measures=[PAID],
        period=RelativePeriod(relative="last_n_days", n=7, from_day=_ON_TWO_DAYS),
    ),
    PlanSpec(
        answerable=True,
        measures=[PAID],
        period=RelativePeriod(relative="named", month=6, from_day=ON_D),
    ),
]


def test_each_refusal_of_a_population_is_its_own_code():
    codes = [_refused(spec) for spec in REFUSED]
    assert codes == [
        "rows_in.having_days",
        "rows_in.period_no_data",
        "rows_in.period_with",
        "rows_in.period_no_time",
        "rows_in.having_number",
        "rows_in.having_column",
        "rows_in.period_unquoted",
        "period.from_day_range",
        "period.from_day_named",
    ]


def test_of_two_ways_to_the_subject_the_one_to_its_own_key_ties_its_rows():
    """D8: a holding joined to its member by the member's key and, beside it, to the
    member's own reference of one item (an attribute, not who the member is) is tied by
    the key."""
    members = MEMBERS.model_copy(
        update={"columns": [*MEMBERS.columns, column("best_item", "string", "code")]}
    )
    beside = join("x.holdings", "x.members", ("item", "best_item"))
    twice = KNOWN.model_copy(
        update={
            "tables": [members, *KNOWN.tables[1:]],
            "joins": [*KNOWN.joins, beside.model_copy(update={"id": "x.holdings->best"})],
        }
    )
    rows = {**ROWS, "x.members": [(*r, "gem") for r in ROWS["x.members"]]}
    c = compile_plan(twice, population(), today_is=T, question=QUESTION)
    assert [tuple(_plain(v) for v in r) for r in _ran(loaded(twice, rows), c.sql)] == [(35.0,)]
