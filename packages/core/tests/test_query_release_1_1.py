"""Release 1.1: the definitions of COMPILER-DESIGN.md §2.3 the deployed release answered
with other numbers, run on rows. A table's rules and the ones it inherits, a group or a
total of no rows, a sum of unknown values, the time since a subject's row before, a
period on another date than the partition key, and whether a counted row's subject has
rows of its own table.
"""

import sys
from datetime import date
from pathlib import Path

import pytest

from knoria_core.query.compiler import compile_spec
from knoria_core.query.spec import Condition, Dimension, Gap, Measure, Period, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, join, run, snapshot, table

JULY = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))

PLAYERS = table(
    "g.players",
    [
        column("player_id", "string", "identifier"),
        column("is_test", "string", "code", excludes_rows_when="Y"),
    ],
    role="dimension",
    key_columns=["player_id"],
    key_verified=True,
)
ACCOUNTS = table(
    "g.accounts",
    [column("account_id", "string", "identifier"), column("player_id", "string", "identifier")],
    role="dimension",
    key_columns=["account_id"],
    key_verified=True,
)


def purchases(*, marks_refunds: bool, key: str = "player_id"):
    return table(
        "g.purchases",
        [
            column("paid_on", "date", "time"),
            column(key, "string", "identifier"),
            column(
                "status",
                "string",
                "code",
                excludes_rows_when="REFUND" if marks_refunds else None,
            ),
            column("amt", "double", "measure"),
        ],
    )


REVENUE = QuerySpec(
    answerable=True,
    measures=[Measure(table="g.purchases", column="amt", aggregation="sum", label="매출")],
    period=JULY,
)


@pytest.mark.parametrize("marks_refunds, revenue", [(False, 15.0), (True, 10.0)])
def test_a_table_s_own_rule_keeps_the_rule_it_inherits(marks_refunds, revenue):
    # qa1 is a test player: its purchase is no purchase whether or not refunds are marked.
    shop = snapshot(
        [PLAYERS, purchases(marks_refunds=marks_refunds)],
        [join("g.purchases", "g.players", ("player_id", "player_id"))],
    )
    rows = {
        "g.players": [("u1", "N"), ("qa1", "Y")],
        "g.purchases": [
            (date(2026, 7, 6), "u1", "PAID", 10.0),
            (date(2026, 7, 6), "qa1", "PAID", 1000.0),
            (date(2026, 7, 6), "u1", "REFUND", 5.0),
        ],
    }
    assert run(shop, REVENUE, rows) == [(revenue,)]


@pytest.mark.parametrize("marks_refunds", [False, True])
def test_a_grandparent_s_rule_reaches_the_rows_of_its_grandchildren(marks_refunds):
    # A purchase is of an account, an account of a player: a test player's accounts buy
    # nothing, through a table that marks nothing itself.
    shop = snapshot(
        [PLAYERS, ACCOUNTS, purchases(marks_refunds=marks_refunds, key="account_id")],
        [
            join("g.purchases", "g.accounts", ("account_id", "account_id")),
            join("g.accounts", "g.players", ("player_id", "player_id")),
        ],
    )
    rows = {
        "g.players": [("u1", "N"), ("qa1", "Y")],
        "g.accounts": [("a1", "u1"), ("a2", "qa1"), ("a3", None)],
        "g.purchases": [
            (date(2026, 7, 6), "a1", "PAID", 10.0),
            (date(2026, 7, 6), "a2", "PAID", 1000.0),
            (date(2026, 7, 6), "a3", "PAID", 3.0),
        ],
    }
    assert run(shop, REVENUE, rows) == [(13.0,)]


def test_every_parent_a_key_points_at_excludes_its_own_rows():
    # Two tables of players by the same key, each marking test players its own way.
    staff = table(
        "g.staff",
        [
            column("player_id", "string", "identifier"),
            column("is_staff", "string", "code", excludes_rows_when="Y"),
        ],
        role="dimension",
        key_columns=["player_id"],
        key_verified=True,
    )
    shop = snapshot(
        [PLAYERS, staff, purchases(marks_refunds=False)],
        [
            join("g.purchases", "g.players", ("player_id", "player_id")),
            join("g.purchases", "g.staff", ("player_id", "player_id")),
        ],
    )
    rows = {
        "g.players": [("u1", "N"), ("qa1", "Y"), ("s1", "N")],
        "g.staff": [("u1", "N"), ("qa1", "N"), ("s1", "Y")],
        "g.purchases": [
            (date(2026, 7, 6), "u1", "PAID", 10.0),
            (date(2026, 7, 6), "qa1", "PAID", 1000.0),
            (date(2026, 7, 6), "s1", "PAID", 100.0),
        ],
    }
    assert run(shop, REVENUE, rows) == [(10.0,)]


# Purchases by platform, and logins, of players with a signup day (p3's is not known).
MEMBERS = table(
    "g.members",
    [column("player_id", "string", "identifier"), column("signup_on", "date", "time")],
    role="dimension",
    key_columns=["player_id"],
    key_verified=True,
)
PAY = table(
    "g.pay",
    [
        column("paid_on", "date", "time"),
        column("player_id", "string", "identifier"),
        column("platform", "string", "code"),
        column("amt", "double", "measure"),
    ],
)
LOGINS = table(
    "g.logins",
    [column("login_on", "date", "time"), column("player_id", "string", "identifier")],
)
PAYING = snapshot(
    [MEMBERS, PAY, LOGINS],
    [
        join("g.pay", "g.members", ("player_id", "player_id")),
        join("g.logins", "g.members", ("player_id", "player_id")),
    ],
)
PAYING_ROWS = {
    "g.members": [("p1", date(2026, 7, 1)), ("p2", date(2026, 6, 1)), ("p3", None)],
    "g.pay": [
        (date(2026, 7, 1), "p1", "ios", 5.0),
        (date(2026, 7, 2), "p1", "aos", 3.0),
        (date(2026, 7, 2), "p3", "ios", 4.0),
        (date(2026, 7, 3), "p2", "aos", None),
    ],
    "g.logins": [(date(2026, 7, 1), "p1"), (date(2026, 7, 1), "p2")],
}
AOS = Condition(table="g.pay", column="platform", op="=", value="aos")
AOS_SUM = Measure(table="g.pay", aggregation="sum", column="amt", label="aos", filters=[AOS])
AOS_COUNT = Measure(table="g.pay", aggregation="count", label="aos 건수", filters=[AOS])
PAID = Measure(table="g.pay", aggregation="count", label="건수")
BY_DAY = Dimension(table="g.pay", column="paid_on", label="일", time_grain="day")


def test_a_day_of_rows_none_of_a_figure_counts_is_0_for_its_sum():
    spec = QuerySpec(answerable=True, measures=[AOS_SUM, PAID], dimensions=[BY_DAY], period=JULY)
    # 7/1 has an iOS purchase only: no AOS purchase, 0; 7/3's AOS purchase has no amount.
    assert sorted(run(PAYING, spec, PAYING_ROWS)) == [
        (date(2026, 7, 1), 0.0, 1),
        (date(2026, 7, 2), 3.0, 2),
        (date(2026, 7, 3), None, 1),
    ]


@pytest.mark.parametrize(
    "measures, total",
    [([AOS_SUM], (0.0,)), ([AOS_COUNT], (0,)), ([AOS_SUM, PAID], (0.0, 0))],
)
def test_a_total_of_no_rows_in_a_period_the_data_covers_is_0(measures, total):
    june = Period(start=date(2026, 6, 1), end=date(2026, 6, 30))
    spec = QuerySpec(answerable=True, measures=measures, period=june)
    assert run(PAYING, spec, PAYING_ROWS) == [total]


def test_a_total_of_a_period_after_the_newest_day_is_empty_and_says_so():
    newest = PAYING.model_copy(
        update={
            "tables": [
                t.model_copy(update={"newest_date": "2026-07-31"}) if t.id == "g.pay" else t
                for t in PAYING.tables
            ]
        }
    )
    august = Period(start=date(2026, 8, 1), end=date(2026, 8, 31))
    spec = QuerySpec(answerable=True, measures=[AOS_SUM, PAID], period=august)
    assert run(newest, spec, PAYING_ROWS) == [(None, None)]
    assert "period.no_data" in [n.code for n in compile_spec(newest, spec).notes]


def test_a_group_of_no_time_a_figure_has_no_rows_of_is_0_beside_another_table_s():
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="g.pay", aggregation="sum", column="amt", label="매출"),
            Measure(table="g.logins", aggregation="count", label="접속"),
        ],
        dimensions=[Dimension(table="g.members", column="player_id", label="유저")],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 2)),
    )
    # p2 logged in and bought nothing on those days; p3 bought and never logged in.
    assert sorted(run(PAYING, spec, PAYING_ROWS)) == [
        ("p1", 8.0, 1),
        ("p2", 0.0, 1),
        ("p3", 4.0, 0),
    ]


def test_a_group_of_no_date_is_in_no_period_the_data_covers():
    spec = QuerySpec(
        answerable=True,
        measures=[AOS_COUNT, PAID],
        dimensions=[
            Dimension(table="g.members", column="signup_on", label="가입월", time_grain="month")
        ],
        period=JULY,
    )
    # p3's signup is not known: its month is no month, and its AOS count is not 0.
    assert sorted(run(PAYING, spec, PAYING_ROWS), key=repr) == [
        (None, None, 1),
        (date(2026, 6, 1), 1, 1),
        (date(2026, 7, 1), 1, 2),
    ]


@pytest.mark.parametrize("fill", [False, True])
def test_a_sum_of_rows_of_no_value_is_empty_on_the_calendar_or_off_it(fill):
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="g.pay", aggregation="sum", column="amt", label="매출")],
        dimensions=[BY_DAY.model_copy(update={"fill": fill})],
        period=Period(start=date(2026, 7, 3), end=date(2026, 7, 4)),
    )
    # 7/3 has a purchase of no amount: not known, not 0; 7/4 has none: 0.
    days = [(date(2026, 7, 3), None), (date(2026, 7, 4), 0.0)]
    assert run(PAYING, spec, PAYING_ROWS) == (days if fill else days[:1])


def test_rows_of_no_subject_are_no_subject_s_rows_before_or_after():
    rows = {
        "g.members": [("p1", date(2026, 1, 1))],
        "g.pay": [
            (date(2026, 7, 1), None, "ios", 1.0),
            (date(2026, 7, 9), None, "ios", 1.0),
            (date(2026, 7, 2), "p1", "ios", 1.0),
            (date(2026, 7, 4), "p1", "ios", 1.0),
        ],
    }
    gap = Measure(
        table="g.pay",
        aggregation="avg",
        label="간격",
        gap=Gap(by="paid_on", per="player_id"),
    )
    spec = QuerySpec(answerable=True, measures=[gap], period=JULY)
    # p1 paid again 2 days later; the two purchases of no player are no one's.
    assert run(PAYING, spec, rows) == [(2.0,)]
    assert "measure.gap_no_subject" in [n.code for n in compile_spec(PAYING, spec).notes]
