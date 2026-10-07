"""Release 1.1: the definitions of COMPILER-DESIGN.md §2.3 the deployed release answered
with other numbers, run on rows. A table's rules and the ones it inherits, a group or a
total of no rows, a sum of unknown values, the time since a subject's row before, a
period on another date than the partition key, and whether a counted row's subject has
rows of its own table.
"""

import sys
from datetime import date, datetime
from pathlib import Path

import pytest

from knoria_core.knowledge.model import MetricKnowledge
from knoria_core.query.spec import (
    ColumnRef,
    Condition,
    Derived,
    Dimension,
    Gap,
    Measure,
    Period,
    QuerySpec,
    RowsIn,
)

sys.path.insert(0, str(Path(__file__).parent))
from aliases import repeated_checks
from test_query_semantics import column, compiled, join, run, snapshot, table

from knoria_core.query.plan import PlanRefusal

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


# Phase 1 checked an ancestor's rule once, along the shortest chain to it; the plan checks
# it along every chain the counted rows reach it by (a cost, not a number: the answers hold).
UNIT_L = "unit (l, perf): an ancestor's rule checked once along its shortest chain"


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
    # The days of July after them, of no purchase, are 0 of both (§2.3).
    assert sorted(run(PAYING, spec, PAYING_ROWS)) == [
        (date(2026, 7, 1), 0.0, 1),
        (date(2026, 7, 2), 3.0, 2),
        (date(2026, 7, 3), None, 1),
        *[(date(2026, 7, d), 0.0, 0) for d in range(4, 32)],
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
    plan = compiled(newest, spec)
    assert "period.no_data" in [n.code for n in [*plan.head, *plan.notes]]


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


def test_a_total_so_far_along_a_parent_s_date_is_not_computed():
    """A running total reads along the counted table's own time (D9). A parent's date
    bucketed (a signup month) is no axis of its rows: the definition leaves it uncovered
    (the interpreter's running_total.no_time), and the plan does not compute it, for the
    path to pass on. (Phase 1 answered it, a group of no month a row of no total.)"""
    spec = QuerySpec(
        answerable=True,
        measures=[PAID, Measure(label="누적", derive=Derived(op="running_total", of=0))],
        dimensions=[
            Dimension(table="g.members", column="signup_on", label="가입월", time_grain="month")
        ],
        period=JULY,
    )
    with pytest.raises(PlanRefusal) as refused:
        run(PAYING, spec, PAYING_ROWS)
    assert refused.value.code == "plan.unplanned"


@pytest.mark.parametrize("fill", [False, True])
def test_a_sum_of_rows_of_no_value_is_empty_on_the_calendar_or_off_it(fill):
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="g.pay", aggregation="sum", column="amt", label="매출")],
        dimensions=[BY_DAY.model_copy(update={"fill": fill})],
        period=Period(start=date(2026, 7, 3), end=date(2026, 7, 4)),
    )
    # 7/3 has a purchase of no amount: not known, not 0; 7/4 has none: 0. Each day of the
    # period is a row, filled or not (§2.3).
    assert run(PAYING, spec, PAYING_ROWS) == [(date(2026, 7, 3), None), (date(2026, 7, 4), 0.0)]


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
    assert "measure.gap_no_subject" in [n.code for n in compiled(PAYING, spec).notes]


# Sales land in the next day's partition when paid late at night.
LANDED = table(
    "dw.sales",
    [
        column("base_dt", "string", "other", partition_key=True),
        column("paid_at", "timestamp", "time"),
        column("guid", "string", "identifier"),
        column("amt", "double", "measure"),
    ],
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-08-01"},
)
LANDED_ROWS = {
    "dw.sales": [
        ("2026-07-31", datetime(2026, 7, 31, 10, 0), "u1", 10.0),
        ("2026-08-01", datetime(2026, 7, 31, 23, 50), "u2", 20.0),
        ("2026-08-01", datetime(2026, 8, 1, 9, 0), "u1", 40.0),
    ]
}
PAID_AT = MetricKnowledge(
    id="dw.sales.revenue",
    name="revenue",
    label="매출",
    table="dw.sales",
    aggregation="sum",
    target_column="amt",
    time_column="paid_at",
)


def notes_of(shop, spec) -> list[str]:
    plan = compiled(shop, spec)
    return [n.code for n in [*plan.head, *plan.notes, *plan.basis]]


def test_a_period_on_the_payment_time_of_an_unmeasured_lag_reads_every_partition_and_says_so():
    spec = QuerySpec(
        answerable=True, measures=[Measure(metric=PAID_AT.id, label="매출")], period=JULY
    )
    shop = snapshot([LANDED], metrics=[PAID_AT])
    # Until the partitions' lag is measured, every partition is read: the 31st's late
    # payment in the next day's partition is July's, and the answer says why it read all.
    assert run(shop, spec, LANDED_ROWS) == [(30.0,)]
    assert "period.lag_unmeasured" in notes_of(shop, spec)


# Payments partitioned by the day paid, each shipped on a day of its own.
SHIPPED = table(
    "o.ppay",
    [
        column("paid_on", "string", "time", partition_key=True),
        column("shipped_on", "date", "time"),
        column("platform", "string", "code"),
        column("amt", "double", "measure"),
    ],
    temporal_partition_keys=["paid_on"],
    latest_partition={"paid_on": "2026-07-31"},
)
SHIPPED_ROWS = {
    "o.ppay": [
        ("2026-06-30", date(2026, 7, 2), "aos", 1.0),
        ("2026-07-01", date(2026, 7, 1), "ios", 2.0),
        ("2026-06-20", date(2026, 6, 25), "web", 4.0),
    ]
}
ON_SHIPPED = JULY.model_copy(update={"column": ColumnRef(table="o.ppay", column="shipped_on")})


def test_a_period_on_another_date_than_the_partition_key_reads_the_partitions_outside_it():
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="o.ppay", aggregation="count", label="건수")],
        period=ON_SHIPPED,
    )
    # Shipped in July: the one paid on 6/30, in a partition outside July's range, too.
    assert run(snapshot([SHIPPED]), spec, SHIPPED_ROWS) == [(2,)]
    assert "period.lag_unmeasured" in notes_of(snapshot([SHIPPED]), spec)


def test_a_table_of_a_partition_key_and_one_event_date_is_counted_by_the_event_date():
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="o.ppay", aggregation="count", label="건수")],
        period=JULY,
    )
    # Paid on the 31st, shipped in August: not a July row, though its partition is.
    rows = {"o.ppay": [*SHIPPED_ROWS["o.ppay"], ("2026-07-31", date(2026, 8, 2), "ios", 8.0)]}
    assert run(snapshot([SHIPPED]), spec, rows) == [(2,)]


def test_figures_of_two_dates_keep_no_group_of_neither_and_read_the_partitions_outside():
    by_paid = MetricKnowledge(
        id="o.ppay.paid",
        name="paid",
        label="결제",
        table="o.ppay",
        aggregation="count",
        target_column=None,
        time_column="paid_on",
    )
    by_shipped = by_paid.model_copy(
        update={
            "id": "o.ppay.shipped",
            "name": "shipped",
            "label": "출고",
            "time_column": "shipped_on",
        }
    )
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(metric=by_paid.id, label="결제"),
            Measure(metric=by_shipped.id, label="출고"),
        ],
        dimensions=[Dimension(table="o.ppay", column="platform", label="플랫폼")],
        period=JULY,
    )
    shop = snapshot([SHIPPED], metrics=[by_paid, by_shipped])
    rows = {"o.ppay": [*SHIPPED_ROWS["o.ppay"], ("2026-07-31", date(2026, 8, 2), "ios", 8.0)]}
    # The web payment is of June on both dates: no group. The one paid on 6/30 and
    # shipped in July is in a partition outside July's range: read, and said why.
    assert sorted(run(shop, spec, rows)) == [("aos", 0, 1), ("ios", 2, 1)]
    assert "period.lag_unmeasured" in notes_of(shop, spec)


LOGINS_LANDED = table(
    "g.logins",
    [
        column("base_dt", "string", "other", partition_key=True),
        column("login_at", "timestamp", "time"),
        column("player_id", "string", "identifier"),
    ],
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-08-01"},
)


@pytest.mark.parametrize("period, buyers", [(JULY, 2), (None, 1)])
def test_players_with_logins_are_read_on_the_login_time_or_on_the_newest_partition(period, buyers):
    shop = snapshot(
        [MEMBERS, PAY, LOGINS_LANDED],
        [
            join("g.pay", "g.members", ("player_id", "player_id")),
            join("g.logins", "g.members", ("player_id", "player_id")),
        ],
    )
    rows = {
        "g.members": [("p1", None), ("p2", None)],
        "g.pay": [(date(2026, 7, 2), "p1", "ios", 1.0), (date(2026, 7, 3), "p2", "ios", 1.0)],
        "g.logins": [
            ("2026-07-31", datetime(2026, 7, 31, 9, 0), "p1"),
            ("2026-08-01", datetime(2026, 7, 31, 23, 50), "p2"),
        ],
    }
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="g.pay", aggregation="count_distinct", column="player_id", label="구매자")
        ],
        rows_in=[RowsIn(table="g.logins")],
        period=period,
    )
    # July: p1, and p2, who logged in late on the 31st, in the next day's partition (the
    # lag unmeasured, every partition is read, said). No period: only the newest, p2's.
    assert run(shop, spec, rows) == [(buyers,)]
    if period is None:
        assert "rows_in.latest" in notes_of(shop, spec)
    else:
        LOGINS_ASKED.append((shop, spec))


LOGINS_ASKED: list = []


@pytest.mark.xfail(
    strict=True,
    reason="unit (h): the plan reads every partition of the rows_in's table, and does not say why",
)
def test_the_rows_in_table_read_in_every_partition_says_its_lag_was_not_measured():
    if not LOGINS_ASKED:
        test_players_with_logins_are_read_on_the_login_time_or_on_the_newest_partition(JULY, 2)
    shop, spec = LOGINS_ASKED[0]
    assert "period.lag_unmeasured" in notes_of(shop, spec)


@pytest.mark.parametrize("gap", [False, True])
def test_rows_of_the_counted_table_itself_keep_only_rows_of_a_subject(gap):
    rows = {
        "g.members": [("p1", date(2026, 1, 1))],
        "g.pay": [
            (date(2026, 7, 1), "p1", "ios", 1.0),
            (date(2026, 7, 3), "p1", "ios", 1.0),
            (date(2026, 7, 1), None, "ios", 2.0),
        ],
    }
    days = Measure(
        table="g.pay", aggregation="sum", label="간격", gap=Gap(by="paid_on", per="player_id")
    )
    revenue = Measure(table="g.pay", aggregation="sum", column="amt", label="매출")
    spec = QuerySpec(
        answerable=True,
        measures=[days, PAID] if gap else [revenue],
        rows_in=[RowsIn(table="g.pay")],
        period=JULY,
    )
    # A purchase of no player is neither a player's with purchases nor one's without.
    assert run(PAYING, spec, rows) == ([(2, 2)] if gap else [(2.0,)])


def test_a_period_named_on_a_date_no_figure_is_counted_by_is_refused():
    on_logins = JULY.model_copy(update={"column": ColumnRef(table="g.logins", column="login_on")})
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="g.pay", aggregation="count", label="건수")],
        rows_in=[RowsIn(table="g.logins")],
        period=on_logins,
    )
    # Purchases would be counted in every period, the logins' date left to the rows_in.
    with pytest.raises(PlanRefusal) as refused:
        compiled(PAYING, spec)
    assert refused.value.code == "period.column_elsewhere"
    assert refused.value.params["column"] == "g.logins.login_on"


def test_a_count_bucketed_by_two_dates_of_its_table_is_asked_which_the_period_is_on():
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="o.ppay", aggregation="count", label="건수")],
        dimensions=[
            Dimension(table="o.ppay", column="paid_on", label="결제월", time_grain="month"),
            Dimension(table="o.ppay", column="shipped_on", label="출고월", time_grain="month"),
        ],
        period=JULY,
    )
    with pytest.raises(PlanRefusal) as refused:
        compiled(snapshot([SHIPPED]), spec)
    assert refused.value.code == "time.ambiguous"
    named = spec.model_copy(update={"period": ON_SHIPPED})
    # Shipped in July, in any partition: one paid in June, one in July.
    assert sorted(run(snapshot([SHIPPED]), named, SHIPPED_ROWS)) == [
        (date(2026, 6, 1), date(2026, 7, 1), 1),
        (date(2026, 7, 1), date(2026, 7, 1), 1),
    ]


def test_a_rows_in_of_a_table_the_question_reads_along_its_partitions_reads_every_one():
    paying = table(
        "g.ppay",
        [
            column("paid_on", "string", "time", partition_key=True),
            column("player_id", "string", "identifier"),
            column("amt", "double", "measure"),
        ],
        temporal_partition_keys=["paid_on"],
        latest_partition={"paid_on": "2026-07-02"},
    )
    shop = snapshot(
        [MEMBERS, paying, LOGINS],
        [
            join("g.ppay", "g.members", ("player_id", "player_id")),
            join("g.logins", "g.members", ("player_id", "player_id")),
        ],
    )
    rows = {
        "g.members": [("p1", None), ("p2", None)],
        "g.ppay": [("2026-07-01", "p1", 1.0), ("2026-07-02", "p2", 2.0)],
        "g.logins": [(date(2026, 7, 1), "p1"), (date(2026, 7, 2), "p1"), (date(2026, 7, 1), "p2")],
    }
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="g.ppay", aggregation="sum", column="amt", label="매출"),
            Measure(
                table="g.logins",
                aggregation="count",
                label="구매자 접속",
                rows_in=[RowsIn(table="g.ppay")],
            ),
        ],
        dimensions=[Dimension(table="g.ppay", column="paid_on", label="일", time_grain="day")],
    )
    # Purchases are read on every day: p1's of the 1st is a purchase too, not only the
    # newest partition's.
    assert sorted((str(d)[:10], a, n) for d, a, n in run(shop, spec, rows)) == [
        ("2026-07-01", 1.0, 2),
        ("2026-07-02", 2.0, 1),
    ]


# Characters of users; a user and its business record are one to one, joined both ways;
# a user belongs to a group. Each marks its own test rows.
CHARACTERS = table(
    "g.characters",
    [
        column("client_ref", "string", "identifier"),
        column("guid", "string", "identifier"),
        column("is_test", "string", "code", excludes_rows_when="Y"),
    ],
    role="dimension",
    key_columns=["client_ref"],
    key_verified=True,
)
USERS = table(
    "g.users",
    [
        column("guid", "string", "identifier"),
        column("group_id", "string", "identifier"),
        column("is_test", "string", "code", excludes_rows_when="Y"),
    ],
    role="dimension",
    key_columns=["guid"],
    key_verified=True,
)
BUSINESS = table(
    "g.business",
    [
        column("guid", "string", "identifier"),
        column("is_test", "string", "code", excludes_rows_when="Y"),
    ],
    role="dimension",
    key_columns=["guid"],
    key_verified=True,
)
GROUPS = table(
    "g.groups",
    [
        column("group_id", "string", "identifier"),
        column("is_test", "string", "code", excludes_rows_when="Y"),
    ],
    role="dimension",
    key_columns=["group_id"],
    key_verified=True,
)
ENTITIES = snapshot(
    [CHARACTERS, USERS, BUSINESS, GROUPS],
    [
        join("g.characters", "g.users", ("guid", "guid")),
        join("g.characters", "g.business", ("guid", "guid")),
        join("g.users", "g.business", ("guid", "guid")),
        join("g.business", "g.users", ("guid", "guid")),
        join("g.users", "g.groups", ("group_id", "group_id")),
    ],
)
ENTITY_ROWS = {
    "g.characters": [
        ("c1", "u1", "N"),
        ("c2", "u2", "N"),
        ("c3", "u3", "N"),
        ("c4", "u4", "N"),
        ("c5", "u1", "Y"),
    ],
    "g.users": [("u1", "g1", "N"), ("u2", "g1", "Y"), ("u3", "g1", "N"), ("u4", "g2", "N")],
    "g.business": [("u1", "N"), ("u2", "N"), ("u3", "Y"), ("u4", "N")],
    "g.groups": [("g1", "N"), ("g2", "Y")],
}


@pytest.mark.parametrize(
    "counted, kept, checks",
    [
        # Its own rule, the user and business as one entity, the group: two checks.
        pytest.param("g.characters", 1, 2, marks=pytest.mark.xfail(strict=True, reason=UNIT_L)),
        # The business record is the user's own entity; the group is one check more.
        ("g.users", 1, 2),
    ],
)
def test_each_ancestor_entity_s_rule_is_checked_once_along_its_shortest_chain(
    counted, kept, checks
):
    spec = QuerySpec(
        answerable=True, measures=[Measure(table=counted, aggregation="count", label="수")]
    )
    # c1 (u1) alone is kept: c2's user, c3's business record, c4's group and c5 itself
    # are marked; of the users, u1.
    assert run(ENTITIES, spec, ENTITY_ROWS) == [(kept,)]
    sql = compiled(ENTITIES, spec).sql
    assert sql.count("EXISTS") == checks
    assert not repeated_checks(sql)


# Purchases, marked refunded row by row, of players marked test; refunds refer to the
# purchase they return.
BUYERS = table(
    "s.players",
    [
        column("player_id", "string", "identifier"),
        column("is_test", "string", "code", excludes_rows_when="Y"),
    ],
    role="dimension",
    key_columns=["player_id"],
    key_verified=True,
)
BOUGHT = table(
    "s.purchases",
    [
        column("purchase_id", "string", "identifier"),
        column("player_id", "string", "identifier"),
        column("status", "string", "code", excludes_rows_when="REFUND"),
    ],
    key_columns=["purchase_id"],
    key_verified=True,
)
REFUNDS = table(
    "s.refunds",
    [column("refund_id", "string", "identifier"), column("purchase_id", "string", "identifier")],
    key_columns=["refund_id"],
    key_verified=True,
)


def test_a_row_rule_stays_with_its_table_and_an_entity_rule_passes_through_it():
    shop = snapshot(
        [BUYERS, BOUGHT, REFUNDS],
        [
            join("s.purchases", "s.players", ("player_id", "player_id")),
            join("s.refunds", "s.purchases", ("purchase_id", "purchase_id")),
        ],
    )
    rows = {
        "s.players": [("u1", "N"), ("qa", "Y")],
        "s.purchases": [("b1", "u1", "REFUND"), ("b2", "u1", "REFUND"), ("b3", "qa", "REFUND")],
        "s.refunds": [("r1", "b1"), ("r2", "b2"), ("r3", "b3")],
    }
    spec = QuerySpec(
        answerable=True, measures=[Measure(table="s.refunds", aggregation="count", label="환불")]
    )
    # A refunded purchase is left out of purchases, not its refund; a test player's
    # refund is left out through its purchase.
    assert run(shop, spec, rows) == [(2,)]


PRODUCTS = table(
    "s.products",
    [
        column("product_id", "string", "identifier"),
        column("discontinued", "string", "code", excludes_rows_when="Y"),
    ],
    role="dimension",
    key_columns=["product_id"],
    key_verified=True,
)
SALES = table(
    "s.sales",
    [column("product_id", "string", "identifier"), column("amt", "double", "measure")],
)


@pytest.mark.parametrize("scope, revenue", [(None, 10.0), ("entity", 10.0), ("row", 15.0)])
def test_a_master_s_rule_passes_down_unless_a_person_confirmed_it_is_of_its_rows(scope, revenue):
    products = PRODUCTS.model_copy(
        update={
            "columns": [
                c.model_copy(update={"exclusion_scope": scope}) if c.excludes_rows_when else c
                for c in PRODUCTS.columns
            ]
        }
    )
    shop = snapshot(
        [products, SALES], [join("s.sales", "s.products", ("product_id", "product_id"))]
    )
    rows = {"s.products": [("p1", "N"), ("p2", "Y")], "s.sales": [("p1", 10.0), ("p2", 5.0)]}
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="s.sales", aggregation="sum", column="amt", label="매출")],
    )
    # Proposed: a master's attribute is about the product, so its sales go; a person who
    # says a discontinued product is a state of its row keeps its past sales.
    assert run(shop, spec, rows) == [(revenue,)]


def one_to_one(child, parent, *pairs):
    return join(child, parent, *pairs).model_copy(update={"cardinality": "1:1"})


# Users point at their top character (unique on both sides, measured 1:1); characters,
# goods and goods of a user refer to their user, goods of a character to it.
TOPPED = snapshot(
    [
        CHARACTERS,
        USERS.model_copy(
            update={"columns": [*USERS.columns, column("top_cuid", "string", "identifier")]}
        ),
        BUSINESS,
        table(
            "g.goods",
            [column("client_ref", "string", "identifier"), column("guid", "string", "identifier")],
        ),
        table("g.user_goods", [column("guid", "string", "identifier")]),
    ],
    [
        join("g.characters", "g.users", ("guid", "guid")),
        one_to_one("g.users", "g.business", ("guid", "guid")),
        one_to_one("g.business", "g.users", ("guid", "guid")),
        one_to_one("g.users", "g.characters", ("top_cuid", "client_ref")),
        one_to_one("g.characters", "g.users", ("client_ref", "top_cuid")),
        join("g.goods", "g.characters", ("client_ref", "client_ref")),
        join("g.goods", "g.users", ("guid", "guid")),
        join("g.user_goods", "g.users", ("guid", "guid")),
    ],
)
TOPPED_ROWS = {
    # c2, u2's top character, is marked; u2 itself is not.
    "g.characters": [("c1", "u1", "N"), ("c2", "u2", "Y"), ("c3", "u2", "N")],
    "g.users": [("u1", None, "N", "c1"), ("u2", None, "N", "c2")],
    "g.business": [("u1", "N"), ("u2", "N")],
    "g.goods": [("c1", "u1"), ("c2", "u2"), ("c3", "u2")],
    "g.user_goods": [("u1",), ("u2",)],
}


@pytest.mark.parametrize(
    "counted, kept, checks",
    [
        # A user whose top character is marked is no marked user: the pointer carries no rule.
        ("g.users", 2, 1),
        ("g.business", 2, 1),
        pytest.param("g.user_goods", 2, 1, marks=pytest.mark.xfail(strict=True, reason=UNIT_L)),
        # Goods of the marked character are its rows: left out, through the character
        # (its user by the goods' guid, and by the character's: two references more).
        pytest.param("g.goods", 2, 3, marks=pytest.mark.xfail(strict=True, reason=UNIT_L)),
        pytest.param("g.characters", 2, 1, marks=pytest.mark.xfail(strict=True, reason=UNIT_L)),
    ],
)
def test_a_character_s_rule_reaches_its_own_rows_and_not_the_user_it_is_the_top_of(
    counted, kept, checks
):
    spec = QuerySpec(
        answerable=True, measures=[Measure(table=counted, aggregation="count", label="수")]
    )
    assert run(TOPPED, spec, TOPPED_ROWS) == [(kept,)]
    sql = compiled(TOPPED, spec).sql
    assert sql.count("EXISTS") == checks
    assert not repeated_checks(sql)


def test_every_reference_to_one_entity_is_a_path_of_its_own():
    trades = table(
        "s.trades",
        [
            column("buyer_id", "string", "identifier"),
            column("seller_id", "string", "identifier"),
            column("amt", "double", "measure"),
        ],
    )
    shop = snapshot(
        [BUYERS, trades],
        [
            join("s.trades", "s.players", ("buyer_id", "player_id")),
            join("s.trades", "s.players", ("seller_id", "player_id")),
        ],
    )
    shop = shop.model_copy(
        update={
            "joins": [j.model_copy(update={"id": f"{j.id}.{j.pairs[0][0]}"}) for j in shop.joins]
        }
    )
    rows = {
        "s.players": [("u1", "N"), ("u2", "N"), ("qa", "Y")],
        "s.trades": [("u1", "u2", 1.0), ("u1", "qa", 10.0), ("qa", "u2", 100.0)],
    }
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="s.trades", aggregation="sum", column="amt", label="거래액")],
    )
    # A test player buying or selling: either way the trade is left out.
    assert run(shop, spec, rows) == [(1.0,)]
