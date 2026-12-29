"""The interpreter itself, held to the hand-computed values of the phase 1 semantic tests
(test_query_semantics.py: the same knowledge and rows, the values written there by hand)
and to the doc's definition tables. It runs no compiler; it is part of the normal suite."""

import importlib.util
import math
import sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from core.query.held import HeldDefinition
from core.query.spec import (
    ColumnRef,
    Condition,
    ConditionTree,
    Derived,
    Dimension,
    Funnel,
    Gap,
    InnerQuery,
    Measure,
    OneRow,
    Overall,
    Period,
    QuerySpec,
    RowsHaving,
    RowsIn,
    Step,
    Top,
    TopPerGroup,
)
from oracle.interpreter import (
    EMPTY,
    Data,
    Undefined,
    bucket,
    holds,
    interpret,
    kept_by_rules,
    median,
)

_SEMANTICS = Path(__file__).resolve().parent.parent / "test_query_semantics.py"
_loader = importlib.util.spec_from_file_location("_semantics_fixtures", _SEMANTICS)
S = importlib.util.module_from_spec(_loader)
_loader.loader.exec_module(S)


def values(snapshot, spec, rows):
    return [
        tuple(0.0 if v is EMPTY else v for v in r.values)
        for r in interpret(snapshot, spec, rows).rows
        if r.required
    ]


def q(**fields):
    return QuerySpec(answerable=True, **fields)


# A month asked to fill: every month of the calendar a row, one of no rows too. The tests of
# the calendar's own rules (an empty month's 0 or NULL, a month not covered, the month
# before) ask it; unasked, a month is a row only where its group has rows (empty.zero,
# 2026-12-08 user ruling), and the figures along time read the calendar all the same.
FILLED_MONTH = S.BY_MONTH.model_copy(update={"fill": True})


def test_a_breakdown_through_a_parent_counts_each_row_once():
    spec = q(
        measures=[Measure(metric="dw.sales.revenue", label="매출")],
        dimensions=[Dimension(table="meta.country", column="continent_nm", label="대륙")],
    )
    assert sorted(values(S.SHOP, spec, S.SHOP_ROWS), key=str) == sorted(
        [("아시아", 21.0), ("북미", 3.0), (None, 2.0)], key=str
    )


def test_a_period_reads_the_partitions_it_names():
    spec = q(
        measures=[Measure(metric="dw.sales.revenue", label="매출")],
        period=Period(start=date(2026, 7, 28), end=date(2026, 7, 29)),
    )
    assert values(S.SHOP, spec, S.SHOP_ROWS) == [(76.0,)]


def test_distinct_payers_and_shares():
    spec = q(
        measures=[
            Measure(metric="dw.sales.payers", label="결제자"),
            Measure(metric="dw.sales.revenue", label="매출"),
            Measure(label="비중", derive=Derived(op="share", of=1)),
        ],
        dimensions=[Dimension(table="dw.sales", column="country_cd", label="국가")],
    )
    found = {r[0]: r[1:] for r in values(S.SHOP, spec, S.SHOP_ROWS)}
    assert found["KR"][:2] == (2, 14.0)
    assert sum(r[2] for r in found.values()) == pytest.approx(1.0)


def test_figures_of_two_tables_meet_on_the_month():
    spec = q(
        measures=[
            Measure(metric="g.purchases.revenue", label="매출", divide_by="g.campaigns.spend")
        ],
        dimensions=[
            Dimension(table="g.purchases", column="paid_on", label="월", time_grain="month")
        ],
    )
    assert values(S.MARKET, spec, S.MARKET_ROWS) == [
        (date(2026, 7, 1), 2.0),
        (date(2026, 8, 1), 0.5),
    ]


def test_a_funnel_counts_a_step_only_after_the_one_before_it():
    def step(label, action):
        return Step(
            label=label,
            filters=[Condition(table="f.actions", column="action", op="=", value=action)],
        )

    spec = q(
        funnel=Funnel(
            table="f.actions",
            subject="player_id",
            time="done_on",
            steps=[step("가입", "signup"), step("로그인", "login"), step("결제", "pay")],
        ),
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 31)),
    )
    got = values(S.PLAY, spec, S.PLAY_ROWS)
    assert [(r[0], r[1], r[2]) for r in got] == [(1, "가입", 3), (2, "로그인", 2), (3, "결제", 1)]


def test_days_without_rows_are_zero_when_filled():
    spec = q(
        measures=[Measure(aggregation="sum", table="f.actions", column="amount", label="매출")],
        dimensions=[
            Dimension(table="f.actions", column="done_on", label="일", time_grain="day", fill=True)
        ],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 7)),
    )
    got = sorted(values(S.PLAY, spec, S.PLAY_ROWS))
    assert [r[1] for r in got] == [0.0, 5.0, 9.0, 0.0, 0.0, 8.0, 0.0]


def test_the_first_n_of_each_group():
    spec = q(
        measures=[Measure(aggregation="sum", table="f.actions", column="amount", label="매출")],
        dimensions=[
            Dimension(table="f.actions", column="game", label="게임"),
            Dimension(table="f.actions", column="item", label="아이템"),
        ],
        filters=[Condition(table="f.actions", column="action", op="=", value="pay")],
        top_per_group=TopPerGroup(dimension=0, n=1),
    )
    assert sorted(values(S.PLAY, spec, S.PLAY_ROWS)) == [("a", "sword", 9.0), ("b", "bow", 7.0)]


def test_the_top_days_are_the_highest_shown_in_time_order():
    spec = q(
        measures=[Measure(metric="dw.sales.revenue", label="매출")],
        dimensions=[S.BY_DAY],
        period=S.JULY_FIRST_DAYS,
        top=Top(n=2),
    )
    got = values(S.SHOP, spec, S.DAYS)
    assert sorted(got) == [(date(2026, 7, 2), 100.0), (date(2026, 7, 4), 200.0)]
    lowest = spec.model_copy(update={"top": Top(n=2, lowest=True)})
    assert sorted(r[1] for r in values(S.SHOP, lowest, S.DAYS)) == [1.0, 2.0]
    second = spec.model_copy(update={"top": Top(n=1), "offset": 1})
    assert [r[1] for r in values(S.SHOP, second, S.DAYS)] == [100.0]


def _people(*dates):
    """People of a signup date (time), a joined date written as text (time) when asked,
    and a last-seen timestamp of no time role."""
    columns = [
        S.column("person_id", "string", "identifier"),
        S.column("signup_on", "date", "time"),
        *([S.column("joined_txt", "string", "time")] if "joined_txt" in dates else []),
        S.column("seen_at", "timestamp", "attribute"),
    ]
    rows = [
        ("a", date(2026, 7, 2), datetime(2026, 8, 5, 10))
        if "joined_txt" not in dates
        else ("a", date(2026, 7, 2), "2026-07-03", datetime(2026, 8, 5, 10))
    ]
    knowledge = S.snapshot([S.table("dw.people", columns, role="dimension")])
    return knowledge, {"dw.people": rows}


PEOPLE = Measure(table="dw.people", aggregation="count", label="사람")
SUMMER = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))


def test_a_date_of_no_time_role_is_no_candidate_for_a_period_with_no_column():
    """§2.1: the table's one date is of the time role. A timestamp of another role (a
    last-seen time) is not a second candidate, and two of the time role are ambiguous."""
    knowledge, rows = _people()
    assert values(knowledge, q(measures=[PEOPLE], period=SUMMER), rows) == [(1,)]
    knowledge, rows = _people("joined_txt")
    with pytest.raises(Undefined, match=r"time\.ambiguous") as ambiguous:
        interpret(knowledge, q(measures=[PEOPLE], period=SUMMER), rows)
    assert "seen_at" not in str(ambiguous.value)


def test_a_period_is_on_the_table_s_own_time_bucket_whatever_its_column_s_role():
    """§2.1, a time dimension of the same table: broken down by the month of a timestamp of no time
    role, the period is on that timestamp, and the breakdown by it is along the figures'
    own time (seed 7001 of the base world)."""
    knowledge, rows = _people("joined_txt")
    by_seen = Dimension(
        table="dw.people", column="seen_at", label="월", time_grain="month", fill=True
    )
    spec = q(measures=[PEOPLE], dimensions=[by_seen], period=SUMMER)
    # The figures' own time: every bucket of the period is a row, July's of none (§2.3).
    assert values(knowledge, spec, rows) == [(date(2026, 7, 1), 0)]
    august = SUMMER.model_copy(update={"start": date(2026, 8, 1), "end": date(2026, 8, 31)})
    spec = spec.model_copy(update={"period": august})
    assert values(knowledge, spec, rows) == [(date(2026, 8, 1), 1)]


def test_two_figures_of_one_table_each_by_its_own_date():
    spec = q(
        measures=[
            Measure(metric="dw.orders.ordered", label="주문액"),
            Measure(metric="dw.orders.shipped", label="출고 건수"),
        ],
        period=S.JULY,
    )
    assert values(S.TRADE, spec, S.TRADE_ROWS) == [(60.0, 3)]


def test_a_count_on_a_table_of_several_dates_needs_the_date():
    count = q(
        measures=[Measure(table="dw.orders", aggregation="count", label="건수")], period=S.JULY
    )
    with pytest.raises(Undefined, match=r"time\.ambiguous"):
        interpret(S.TRADE, count, S.TRADE_ROWS)
    said = count.model_copy(
        update={
            "period": S.JULY.model_copy(
                update={"column": ColumnRef(table="dw.orders", column="shipped_on")}
            )
        }
    )
    assert values(S.TRADE, said, S.TRADE_ROWS) == [(3,)]
    by_month = count.model_copy(
        update={
            "dimensions": [
                Dimension(
                    table="dw.orders", column="ordered_on", label="주문일", time_grain="month"
                )
            ]
        }
    )
    assert values(S.TRADE, by_month, S.TRADE_ROWS) == [(date(2026, 7, 1), 2)]


@pytest.mark.parametrize("present, players", [(True, 2), (False, 0)])
def test_rows_elsewhere_do_not_hang_on_the_master_row(present, players):
    spec = q(
        measures=[
            Measure(table="g.logins", column="player_id", aggregation="count_distinct", label="n")
        ],
        rows_in=[RowsIn(table="g.purchases", present=present)],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 31)),
    )
    assert values(S.PLAYED, spec, S.PLAYED_ROWS) == [(players,)]


@pytest.mark.parametrize("within, buyers", [("question", 1), ("ever", 2)])
def test_rows_elsewhere_by_that_table_s_rules_and_the_period(within, buyers):
    spec = q(
        measures=[
            Measure(table="g.logins", column="player_id", aggregation="count_distinct", label="n")
        ],
        rows_in=[RowsIn(table="g.purchases", within=within)],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 31)),
    )
    assert values(S.SHOPPING, spec, S.SHOPPING_ROWS) == [(buyers,)]


def _pay(*measures, dimensions=None):
    return q(
        measures=list(measures),
        dimensions=list(dimensions if dimensions is not None else (S.PAY_BY_DAY,)),
        period=S.PAY_DAYS,
    )


@pytest.mark.parametrize(
    "spec",
    [
        _pay(
            Measure(metric="dw.pay.payers", label="결제자"),
            Measure(label="누적", derive=Derived(op="running_total", of=0)),
        ),
        _pay(
            Measure(table="dw.pay", column="guid", aggregation="count_distinct", label="결제자"),
            Measure(label="비중", derive=Derived(op="share", of=0)),
            dimensions=(S.PAY_BY_PLATFORM,),
        ),
        _pay(
            Measure(metric="dw.pay.arppu", label="ARPPU"),
            Measure(label="비중", derive=Derived(op="share", of=0)),
            dimensions=(S.PAY_BY_PLATFORM,),
        ),
        # AOS payers and iOS payers (as test_query_semantics asks it): one person paying
        # on both is not two. Without their conditions they are one figure asked twice.
        _pay(
            Measure(
                metric="dw.pay.payers",
                label="AOS",
                filters=[Condition(table="dw.pay", column="platform", op="=", value="aos")],
            ),
            Measure(
                metric="dw.pay.payers",
                label="iOS",
                filters=[Condition(table="dw.pay", column="platform", op="=", value="ios")],
            ),
            Measure(label="합", derive=Derived(op="sum", of=0, other=1)),
        ),
    ],
)
def test_a_figure_that_does_not_add_up_is_refused(spec):
    with pytest.raises(Undefined, match=r"derive\.not_additive"):
        interpret(S.PAYING, spec, S.PAY_ROWS)


def test_shares_running_totals_and_filled_days():
    shares = _pay(
        Measure(metric="dw.pay.revenue", label="매출"),
        Measure(label="비중", derive=Derived(op="share", of=0)),
        dimensions=(S.PAY_BY_PLATFORM,),
    )
    got = sorted(values(S.PAYING, shares, S.PAY_ROWS))
    assert [(r[0], r[1]) for r in got] == [("aos", 100.0), ("ios", 200.0)]
    assert [r[2] for r in got] == pytest.approx([1 / 3, 2 / 3])
    running = _pay(
        Measure(metric="dw.pay.revenue", label="매출"),
        Measure(label="누적", derive=Derived(op="running_total", of=0)),
    )
    # The empty day between is a row only asked to fill (empty.zero, 2026-12-08 user
    # ruling), its running total unchanged; unasked, the days of rows keep the same totals.
    assert [r[-1] for r in sorted(values(S.PAYING, running, S.PAY_ROWS))] == [200.0, 300.0]
    filled = Dimension(table="dw.pay", column="paid_on", label="일", time_grain="day", fill=True)
    every_day = running.model_copy(update={"dimensions": [filled]})
    assert [r[-1] for r in sorted(values(S.PAYING, every_day, S.PAY_ROWS))] == [200.0, 200.0, 300.0]
    payers = _pay(Measure(metric="dw.pay.payers", label="결제자"), dimensions=(filled,))
    assert [r[1] for r in sorted(values(S.PAYING, payers, S.PAY_ROWS))] == [2, 0, 1]
    average = _pay(
        Measure(table="dw.pay", column="amt", aggregation="avg", label="평균"),
        dimensions=(filled,),
    )
    assert [r[1] for r in sorted(values(S.PAYING, average, S.PAY_ROWS))] == [100.0, None, 100.0]


def _monthly(derived, dimensions=(FILLED_MONTH,)):
    return q(
        measures=[Measure(metric="dw.pay.revenue", label="매출"), derived],
        dimensions=list(dimensions),
        period=S.FEB_TO_APR,
    )


# §2.3 supersedes F3: asked to fill, the empty March the data covers is a row (0), whether
# or not a figure reads back; April's previous is its 0 either way (empty.zero: a figure
# along time reads the calendar, filled or not).


def test_the_month_before_is_the_calendar_month_before():
    spec = _monthly(Measure(label="전월", derive=Derived(op="previous", of=0)))
    assert sorted(values(S.PAYING, spec, S.MONTHLY)) == [
        (date(2026, 2, 1), 100.0, 50.0),
        (date(2026, 3, 1), 0, 100.0),
        (date(2026, 4, 1), 330.0, 0.0),
    ]


def test_a_moving_average_reads_before_the_period_and_the_empty_months():
    spec = _monthly(Measure(label="2", derive=Derived(op="moving_average", of=0, periods=2)))
    assert [r[-1] for r in sorted(values(S.PAYING, spec, S.MONTHLY))] == [75.0, 50.0, 165.0]


def test_the_month_before_within_each_group():
    spec = _monthly(
        Measure(label="전월", derive=Derived(op="previous", of=0)),
        dimensions=(FILLED_MONTH, S.PAY_BY_PLATFORM),
    )
    got = interpret(S.PAYING, spec, S.MONTHLY).rows
    aos = sorted((r.values[0], r.values[2], r.values[3]) for r in got if r.values[1] == "aos")
    assert [(m, 0.0 if a is EMPTY else a, 0.0 if b is EMPTY else b) for m, a, b in aos] == [
        (date(2026, 2, 1), 100.0, 50.0),
        (date(2026, 3, 1), 0, 100.0),
        (date(2026, 4, 1), 300.0, 0.0),
    ]


def test_running_totals_start_with_the_period():
    spec = q(
        measures=[
            Measure(metric="dw.pay.revenue", label="매출"),
            Measure(label="누적", derive=Derived(op="running_total", of=0)),
            Measure(label="2", derive=Derived(op="moving_average", of=0, periods=2)),
        ],
        dimensions=[FILLED_MONTH],
        period=S.FEB_TO_APR,
    )
    got = sorted(values(S.PAYING, spec, S.MONTHLY))
    assert [r[2] for r in got] == [100.0, 100.0, 430.0]  # the empty March a row (0)
    assert [r[3] for r in got] == [75.0, 50.0, 165.0]


def test_days_written_without_dashes():
    july = q(
        measures=[Measure(metric="dw.csales.revenue", label="매출")],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 31)),
    )
    assert values(S.COMPACT_SHOP, july, S.COMPACT_ROWS) == [(30.0,)]
    daily = q(
        measures=[
            Measure(metric="dw.csales.revenue", label="매출"),
            Measure(label="2일", derive=Derived(op="moving_average", of=0, periods=2)),
        ],
        dimensions=[
            Dimension(table="dw.csales", column="paymt_dt", label="일", time_grain="day", fill=True)
        ],
        period=Period(start=date(2026, 7, 2), end=date(2026, 7, 3)),
    )
    # July 3rd has no rows and is a row of 0 (the data covers it); July 1st, read back
    # before the period, is no row.
    assert sorted(values(S.COMPACT_SHOP, daily, S.COMPACT_ROWS)) == [
        (date(2026, 7, 2), 20.0, 15.0),
        (date(2026, 7, 3), 0, 10.0),
    ]


def test_a_snapshot_counts_its_rows_once_not_once_a_day():
    signups = q(
        measures=[Measure(table="dw.daily_users", aggregation="count", label="가입자")],
        dimensions=[
            Dimension(table="dw.daily_users", column="signup_date", label="m", time_grain="month")
        ],
    )
    assert values(S.SNAP, signups, S.SNAP_ROWS) == [(date(2026, 6, 1), 2)]
    vip = q(
        measures=[Measure(table="dw.daily_users", aggregation="count", label="VIP")],
        filters=[Condition(table="dw.daily_users", column="grade", op="=", value="VIP")],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 31)),
    )
    assert values(S.SNAP, vip, S.SNAP_ROWS) == [(2,)]
    by_month = vip.model_copy(
        update={
            "dimensions": [
                Dimension(table="dw.daily_users", column="base_dt", label="월", time_grain="month")
            ]
        }
    )
    assert values(S.SNAP, by_month, S.SNAP_ROWS) == [(date(2026, 7, 1), 2)]
    users = q(
        measures=[
            Measure(table="dw.daily_users", column="guid", aggregation="count_distinct", label="u")
        ],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 31)),
    )
    assert values(S.SNAP, users, S.SNAP_ROWS) == [(2,)]


def test_a_funnel_step_is_its_first_row_after_the_step_before_and_repeats_need_another():
    rows = {
        "f.events": [
            (datetime(2026, 7, 1, 9), "u1", "view"),
            (datetime(2026, 7, 1, 10), "u1", "signup"),
            (datetime(2026, 7, 1, 11), "u1", "view"),
            (datetime(2026, 7, 1, 12), "u1", "purchase"),
            (datetime(2026, 7, 1, 10), "u2", "signup"),
            (datetime(2026, 7, 1, 11), "u2", "view"),
            (datetime(2026, 7, 1, 12), "u2", "purchase"),
            (datetime(2026, 7, 1, 8), "u3", "purchase"),
            (datetime(2026, 7, 1, 10), "u3", "signup"),
        ]
    }
    got = values(S.EVENTED, S._funnel("signup", "view", "purchase"), rows)
    assert [r[2] for r in got] == [3, 2, 2]
    again = {
        "f.events": [
            (datetime(2026, 7, 1, 10), "u1", "purchase"),
            (datetime(2026, 7, 2, 10), "u1", "purchase"),
            (datetime(2026, 7, 1, 10), "u2", "purchase"),
        ]
    }
    assert [r[2] for r in values(S.EVENTED, S._funnel("purchase", "purchase"), again)] == [2, 1]


def test_equals_a_list_and_its_complement():
    spec = q(
        measures=[Measure(metric="dw.pay.revenue", label="매출")],
        filters=[Condition(table="dw.pay", column="platform", op="=", value=["aos", "ios"])],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 3)),
    )
    assert values(S.PAYING, spec, S.PAY_ROWS) == [(300.0,)]
    apart = spec.model_copy(
        update={
            "filters": [Condition(table="dw.pay", column="platform", op="!=", value=["aos", "ios"])]
        }
    )
    # D6 (F2, this module's extension to a total): the period the data covers sums to 0.
    assert interpret(S.PAYING, apart, S.PAY_ROWS).rows[0].values == (0,)


def test_a_drill_across_moving_average_reads_the_month_before():
    spec = S.TWO_FIGURES.model_copy(
        update={
            "measures": [
                *S.TWO_FIGURES.measures,
                Measure(label="환불 2", derive=Derived(op="moving_average", of=1, periods=2)),
            ]
        }
    )
    filled = spec.model_copy(
        update={"dimensions": [d.model_copy(update={"fill": True}) for d in spec.dimensions]}
    )
    got = sorted(values(S.BOTH, filled, S.BOTH_ROWS))
    assert [r[-1] for r in got] == [2.5, 0.0, 3.5]  # the empty month a row asked to fill
    # Unasked, the months of rows alone, each its window over the calendar's months.
    assert [r[-1] for r in sorted(values(S.BOTH, spec, S.BOTH_ROWS))] == [2.5, 3.5]
    top = S.TWO_FIGURES.model_copy(update={"top": Top(n=1)})
    assert [(r[1], r[2]) for r in values(S.BOTH, top, S.BOTH_ROWS)] == [(330.0, 7.0)]


def test_each_figure_receives_the_period_and_is_bucketed_on_its_own_date():
    """D12 (B1, O1; design §2.3): the reviewer's period 1a and 1c. Ordered on o2+o3 in
    July (60), shipped o1, o2, o4 in July (3), whichever date the month is written on."""
    two = [
        Measure(metric="dw.orders.ordered", label="주문액"),
        Measure(metric="dw.orders.shipped", label="출고 건수"),
    ]
    by_ordered = Dimension(table="dw.orders", column="ordered_on", label="월", time_grain="month")
    july = q(measures=two, dimensions=[by_ordered], period=S.JULY)
    assert values(S.TRADE, july, S.TRADE_ROWS) == [(date(2026, 7, 1), 60.0, 3)]
    by_shipped = by_ordered.model_copy(update={"column": "shipped_on"})
    assert values(S.TRADE, july.model_copy(update={"dimensions": [by_shipped]}), S.TRADE_ROWS) == [
        (date(2026, 7, 1), 60.0, 3)
    ]
    june_july = july.model_copy(
        update={"period": Period(start=date(2026, 6, 1), end=date(2026, 7, 31))}
    )
    assert sorted(values(S.TRADE, june_july, S.TRADE_ROWS)) == [
        (date(2026, 6, 1), 90.0, 0),
        (date(2026, 7, 1), 60.0, 3),
    ]


def test_an_ad_hoc_count_keeps_the_breakdown_s_date_when_the_period_names_another():
    """D12 (O1): no metric decides the count's date; the period is on shipped_on, the
    month on ordered_on (the compiler's guard test of the same name)."""
    spec = q(
        measures=[Measure(table="dw.orders", aggregation="count", label="건수")],
        period=Period(
            start=date(2026, 7, 1),
            end=date(2026, 7, 31),
            column=ColumnRef(table="dw.orders", column="shipped_on"),
        ),
        dimensions=[
            Dimension(table="dw.orders", column="ordered_on", label="월", time_grain="month")
        ],
    )
    assert sorted(values(S.TRADE, spec, S.TRADE_ROWS)) == [
        (date(2026, 6, 1), 2),
        (date(2026, 7, 1), 1),
    ]


def test_a_breakdown_by_rows_elsewhere():
    spec = q(
        measures=[
            Measure(table="g.logins", column="player_id", aggregation="count_distinct", label="n")
        ],
        dimensions=[
            Dimension(
                table="g.logins",
                column="player_id",
                label="구매",
                rows_in=RowsIn(table="g.purchases"),
            )
        ],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 31)),
    )
    assert values(S.PLAYED, spec, S.PLAYED_ROWS) == [("있음", 2)]


# The definition tables themselves (§2.1 grains, §2.3 predicates, §2.3 order).


def test_the_grains_of_the_calendar():
    d = date(2026, 7, 5)  # a Sunday
    assert bucket(d, "day") == d
    assert bucket(d, "week") == date(2026, 6, 29)
    assert bucket(d, "month") == date(2026, 7, 1)
    assert bucket(d, "year") == date(2026, 1, 1)


@pytest.mark.parametrize(
    "op, value, literal, kept",
    [
        ("=", "KR", "KR", True),
        ("=", None, "KR", False),
        ("!=", None, "KR", True),  # §2.3: the complement keeps NULL
        ("!=", "KR", "KR", False),
        ("in", None, ["KR"], False),
        ("not in", None, ["KR"], True),
        ("in", "KR", [], False),
        ("not in", "KR", [], True),
        ("like", None, "K%", False),
        ("not like", None, "K%", True),
        ("not like", "KR", "K%", False),
        ("is null", None, None, True),
        ("is not null", None, None, False),
    ],
)
def test_the_predicate_table(op, value, literal, kept):
    from core.knowledge.model import ColumnKnowledge

    col = ColumnKnowledge(name="c", type="string", role="code")
    assert holds(op, col, value, literal) is kept


@pytest.mark.parametrize(
    "op, value, literal, kept",
    [
        ("=", "Overdue   ", "Overdue", True),  # the one stored value it names
        ("=", "Overdue   ", "Overdue ", True),
        ("=", "Overdue", "Overdue", True),  # the same letters stored unpadded too: each
        ("=", "Good", "Good", True),  # stored as written
        ("=", "Overdue   ", "overdue", False),  # a code is its own case
        ("=", "Overdue   ", " Overdue", False),  # no leading pad
        ("=", "Late  ", "Late", False),  # a value of the rows the listing does not hold
        ("!=", "Overdue   ", "Overdue", False),
        ("!=", None, "Overdue", True),
        ("in", "Good", ["Overdue", "Good"], True),
        ("not in", "Overdue", ["Overdue"], False),
        ("like", "Overdue   ", "Overdue", False),  # a pattern is as written
    ],
)
def test_a_value_of_a_column_listing_its_values_names_those_stored_as_it(op, value, literal, kept):
    """D42 (cond.stored_value): a value an exact comparison writes names the listed values
    equal to it but for trailing spaces, each compared exactly; none, as written."""
    from core.knowledge.model import ColumnKnowledge

    col = ColumnKnowledge(
        name="c", type="string", role="dimension", values=["Overdue   ", "Overdue", "Good"]
    )
    assert holds(op, col, value, literal) is kept
    unlisted = ColumnKnowledge(name="c", type="string", role="dimension")
    assert holds("=", unlisted, "Overdue   ", "Overdue") is False  # nothing measured
    time = ColumnKnowledge(name="c", type="string", role="time", values=["2026Q1  "])
    assert holds("=", time, "2026Q1  ", "2026Q1") is False  # a time column's: as written


def test_a_rule_inherited_from_a_parent_leaves_the_child_row_out_and_keeps_an_orphan():
    from core.knowledge.model import ColumnKnowledge

    players = S.table(
        "g.players",
        [
            S.column("player_id", "string", "identifier"),
            ColumnKnowledge(name="test_yn", type="string", role="code", excludes_rows_when="Y"),
        ],
        role="dimension",
    )
    buys = S.table(
        "g.buys",
        [S.column("player_id", "string", "identifier"), S.column("amt", "double", "measure")],
    )
    snap = S.snapshot([players, buys], [S.join("g.buys", "g.players", ("player_id", "player_id"))])
    data = Data(snap, {"g.players": [("u1", "Y"), ("u2", "N")], "g.buys": []})
    assert not kept_by_rules(data, "g.buys", {"player_id": "u1", "amt": 1.0})
    assert kept_by_rules(data, "g.buys", {"player_id": "u2", "amt": 1.0})
    assert kept_by_rules(data, "g.buys", {"player_id": "u9", "amt": 1.0})


def test_rules_come_before_gaps():
    """§2.3 order 1 (k_gap): a row a rule leaves out is never the previous row."""
    from core.knowledge.model import ColumnKnowledge

    pay = S.table(
        "g.pay",
        [
            S.column("paid_on", "date", "time"),
            S.column("player_id", "string", "identifier"),
            ColumnKnowledge(name="status", type="string", role="code", excludes_rows_when="REFUND"),
        ],
    )
    spec = q(
        measures=[
            Measure(
                table="g.pay",
                aggregation="avg",
                label="간격",
                gap=Gap(by="paid_on", per="player_id"),
            )
        ],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 31)),
    )
    rows = {
        "g.pay": [
            (date(2026, 6, 25), "u1", "PAID"),
            (date(2026, 7, 1), "u1", "REFUND"),
            (date(2026, 7, 5), "u1", "PAID"),
        ]
    }
    assert values(S.snapshot([pay]), spec, rows) == [(10.0,)]


def test_rows_of_one_subject_at_one_moment_are_in_no_order_for_a_gap():
    """D13: two rows of one subject at the same moment: either is the one after the row
    before (its gap from it; the other's is 0). Broken down by a column they differ in,
    either reading is the answer, never the one the rows happened to be listed in."""
    from oracle.engine import compare

    pay = S.table(
        "g.pay",
        [
            S.column("paid_on", "date", "time"),
            S.column("player_id", "string", "identifier"),
            S.column("platform", "string", "code"),
        ],
    )
    spec = q(
        measures=[
            Measure(
                table="g.pay",
                aggregation="sum",
                label="간격",
                gap=Gap(by="paid_on", per="player_id"),
            )
        ],
        dimensions=[Dimension(table="g.pay", column="platform", label="플랫폼")],
    )
    rows = {
        "g.pay": [
            (date(2026, 7, 1), "u1", "aos"),
            (date(2026, 7, 5), "u1", "aos"),
            (date(2026, 7, 5), "u1", "ios"),
        ]
    }
    answer = interpret(S.snapshot([pay]), spec, rows)
    # The 4 days fall on aos or on ios; the other is 0 (aos: its first row has no gap).
    assert compare(answer, [("aos", 4.0), ("ios", 0.0)]) is None
    assert compare(answer, [("ios", 4.0), ("aos", 0.0)]) is None  # ranked, highest first
    assert compare(answer, [("aos", 4.0), ("ios", 4.0)]) is not None


def test_two_measures_equal_but_for_their_labels_are_refused():
    spec = _pay(
        Measure(metric="dw.pay.payers", label="AOS"),
        Measure(metric="dw.pay.payers", label="iOS"),
    )
    with pytest.raises(Undefined, match=r"measures\.twice"):
        interpret(S.PAYING, spec, S.PAY_ROWS)
    inside = InnerQuery(measures=spec.measures, dimensions=[S.PAY_BY_PLATFORM])
    outer = Measure(table="over", column="AOS", aggregation="max", label="n")
    with pytest.raises(Undefined, match=r"measures\.twice"):
        interpret(S.PAYING, q(over=inside, measures=[outer], period=S.PAY_DAYS), S.PAY_ROWS)


def test_two_words_of_one_figure_are_each_asked_for_once():
    """D18 is of the question as it is written: what a definition it names turns out to be, and
    what that is made of, is the same figure again and no figure asked twice."""
    people = Measure(table="dw.pay", column="guid", aggregation="count_distinct", label="n")
    rows = Measure(table="dw.pay", aggregation="count", label="of")

    def held(name: str, *measures: Measure) -> HeldDefinition:
        words = {"term": name, "words": name, "whole": True}
        return HeldDefinition(id=name, kind="measures", table="dw.pay", measures=measures, **words)

    def ratio(label: str) -> Measure:
        return Measure(label=label, derive=Derived(op="ratio", of=0, other=1))

    aos = Condition(table="dw.pay", column="platform", op="=", value="aos")
    few = rows.model_copy(update={"filters": [aos]})
    each = [held("doc:a", people), held("doc:b", people)]
    each += [held(name, people, rows, ratio(name)) for name in ("doc:c", "doc:d")]
    each += [held("doc:e", few, rows, ratio("e"))]
    by_id = {d.id: d for d in each}

    def asked(*measures: Measure) -> list[tuple]:
        spec = _pay(*measures, dimensions=())
        [row] = interpret(S.PAYING, spec, S.PAY_ROWS, held=by_id).rows
        return row.values

    a, b, c, d, e = (Measure(definition=name, label=name) for name in by_id)
    [n, of] = asked(people, rows)
    assert asked(a, people) == asked(people, a) == asked(a, b) == (n, n)
    assert asked(c, a)[:2] == asked(c, people)[:2] == (n / of, n)
    assert asked(c, d)[:2] == (n / of, n / of)
    # What is said of the last is its own said again: the number it is, and that is asked twice.
    for twice in ((a, a), (c, c), (a, b, a), (e, e.model_copy(update={"filters": [aos]}))):
        again = [m.model_copy(update={"label": f"{k}"}) for k, m in enumerate(twice)]
        with pytest.raises(Undefined, match=r"measures\.twice"):
            asked(*again)


# Definition table rows_in.range: subjects with rows within [start_days, end_days) of their date.
_SUBJECTS = S.table(
    "x.subjects",
    [
        S.column("subject_id", "string", "identifier"),
        S.column("joined_on", "date", "time"),
    ],
    role="dimension",
    key_columns=["subject_id"],
    key_verified=True,
)
_VISITS = S.table(
    "x.visits",
    [S.column("subject_id", "string", "identifier"), S.column("visited_on", "date", "time")],
)
RANGED = S.snapshot(
    [_SUBJECTS, _VISITS], [S.join("x.visits", "x.subjects", ("subject_id", "subject_id"))]
)
RANGED_ROWS = {
    "x.subjects": [
        ("s1", date(2026, 7, 1)),  # a visit 2 days after: within
        ("s2", date(2026, 7, 1)),  # 7 days after: the end is out
        ("s3", None),  # no date: neither
        ("s4", date(2026, 7, 1)),  # no visit
    ],
    "x.visits": [
        ("s1", date(2026, 7, 3)),
        ("s2", date(2026, 7, 8)),
        ("s3", date(2026, 7, 2)),
        ("s1", date(2026, 6, 30)),  # before its date: not within
    ],
}


def _within_a_week(present: bool) -> RowsIn:
    return RowsIn(
        table="x.visits",
        date="visited_on",
        of=ColumnRef(table="x.subjects", column="joined_on"),
        start_days=0,
        end_days=7,
        present=present,
    )


def test_rows_in_over_a_range_of_days_counts_the_subjects_with_rows_in_it():
    counted = Measure(table="x.subjects", aggregation="count", label="대상")
    within = q(measures=[counted], rows_in=[_within_a_week(True)])
    assert values(RANGED, within, RANGED_ROWS) == [(1,)]
    # Without one: s2 (its visit on the end day) and s4; s3, of no date, is neither.
    without = q(measures=[counted], rows_in=[_within_a_week(False)])
    assert values(RANGED, without, RANGED_ROWS) == [(2,)]
    with pytest.raises(Undefined, match=r"rows_in\.range_order"):
        interpret(
            RANGED,
            q(
                measures=[counted],
                rows_in=[_within_a_week(True).model_copy(update={"end_days": 0})],
            ),
            RANGED_ROWS,
        )


def test_a_population_is_the_subjects_whose_rows_of_its_own_days_come_to_so_much():
    """Definition table rows_in.period, rows_in.having (D29)."""
    counted = Measure(table="x.subjects", aggregation="count", label="대상")
    july = Period(start=date(2026, 7, 1), end=date(2026, 7, 8))

    def picked(op, value, present=True) -> RowsIn:
        having = RowsHaving(aggregation="count", op=op, value=value)
        return RowsIn(table="x.visits", period=july, having=having, present=present)

    # Of their visits of 07-01..07-08: s1 one (06-30 is before), s2 one, s3 one, s4 none.
    assert values(RANGED, q(measures=[counted], rows_in=[picked(">=", 1)]), RANGED_ROWS) == [(3,)]
    # s4 has no visit there and no figure: none of fewer than one, but not in the population.
    assert values(RANGED, q(measures=[counted], rows_in=[picked("<", 1)]), RANGED_ROWS) == [(0,)]
    outside = q(measures=[counted], rows_in=[picked(">=", 1, present=False)])
    assert values(RANGED, outside, RANGED_ROWS) == [(1,)]
    # Every visit, whatever the period: s1 has two.
    twice = RowsHaving(aggregation="count", op=">=", value=2)
    ever = q(measures=[counted], rows_in=[RowsIn(table="x.visits", within="ever", having=twice)])
    assert values(RANGED, ever, RANGED_ROWS) == [(1,)]
    with pytest.raises(Undefined, match=r"rows_in\.period_with"):
        mixed = picked(">=", 1).model_copy(update={"within": "ever"})
        interpret(RANGED, q(measures=[counted], rows_in=[mixed]), RANGED_ROWS)


def test_the_top_percents_of_the_inner_rows_are_ranked_by_each_figure_of_its_own():
    """Definition table over.top_share (D31), on the plan test's rows (test_plan_top_share.py): by
    day, GET ranked a 100, b 50, c 50 (d's 0 not), the top 50% two rows (b of the tie, by who it
    is), USE a's 10 alone (the test member's no one's), and 6/19 b's 30 and no use."""
    from core.query.spec import TopShare

    top = importlib.util.spec_from_file_location(
        "_top_share", Path(__file__).resolve().parent.parent / "test_plan_top_share.py"
    )
    T = importlib.util.module_from_spec(top)
    top.loader.exec_module(T)
    day1, day2 = date(2026, 6, 18), date(2026, 6, 19)
    assert sorted(values(T.KNOWN, T.TOP_BY_DAY, T.ROWS)) == [
        (day1, 50.0, 150.0, 10.0, 2, 1),
        (day1, 100.0, 200.0, 10.0, 3, 1),
        (day2, 50.0, 30.0, 0.0, 1, 0),
        (day2, 100.0, 30.0, 0.0, 1, 0),
    ]
    with pytest.raises(Undefined, match=r"top_share\.percents"):
        interpret(
            T.KNOWN,
            T.TOP_BY_DAY.model_copy(update={"top_share": TopShare(percents=[100.5])}),
            T.ROWS,
        )


def test_a_question_over_an_inner_one_counts_the_inner_rows_again():
    """Definition table over.inner (D20): the phase 1 case, and a count of the inner rows kept."""
    from core.query.spec import InnerQuery

    per_payer = InnerQuery(
        measures=[Measure(table="dw.pay", column="amt", aggregation="sum", label="결제액")],
        dimensions=[Dimension(table="dw.pay", column="guid", label="결제자")],
    )
    averaged = q(
        over=per_payer,
        measures=[Measure(table="over", column="m0", aggregation="avg", label="1인당")],
        period=Period(start=date(2026, 7, 3), end=date(2026, 7, 3)),
    )
    assert values(S.PAYING, averaged, S.PAY_ROWS) == [(100.0,)]
    # Over the three days, u1 paid 200 and u2 100: one payer paid more than 150.
    over_150 = q(
        over=per_payer.model_copy(update={"period": S.PAY_DAYS}),
        measures=[Measure(table="over", aggregation="count", label="대상")],
        filters=[Condition(table="over", column="m0", op=">", value="150")],
    )
    assert values(S.PAYING, over_150, S.PAY_ROWS) == [(1,)]
    with pytest.raises(Undefined, match=r"over\.period"):
        interpret(
            S.PAYING,
            over_150.model_copy(
                update={"period": Period(start=date(2026, 7, 1), end=date(2026, 7, 1))}
            ),
            S.PAY_ROWS,
        )


# §2.3 coverage and buckets: a time bucket asked to fill has every bucket of the period as
# a row (no period: of the range the data covers), unasked the buckets of rows alone
# (empty.zero, 2026-12-08 user ruling); a covered bucket with no rows is 0 for
# sum/count/count_distinct and NULL otherwise; a bucket of the period the data does not
# cover is a NULL row; an average's NULL bucket makes a window over it NULL. Synthetic:
# the payments of test_query_semantics.


def _dated(newest, earliest=None):
    """The payments table read as partitioned by its day, known from `earliest` to
    `newest`."""
    pay = S.PAY.model_copy(
        update={
            "temporal_partition_keys": ["paid_on"],
            "latest_partition": {"paid_on": newest},
            "earliest_partition": {"paid_on": earliest} if earliest else {},
        }
    )
    return S.PAYING.model_copy(update={"tables": [pay]})


def _by_month(*measures, period=S.FEB_TO_APR, fill=True):
    month = FILLED_MONTH if fill else S.BY_MONTH
    return q(measures=list(measures), dimensions=[month], period=period)


REVENUE = Measure(metric="dw.pay.revenue", label="매출")
AVERAGE = Measure(table="dw.pay", column="amt", aggregation="avg", label="평균")


def test_every_covered_month_is_a_row_filled_0_for_a_sum_and_null_for_an_average():
    got = sorted(values(_dated("2026-04-30"), _by_month(REVENUE, AVERAGE), S.MONTHLY))
    assert got == [
        (date(2026, 2, 1), 100.0, 100.0),
        (date(2026, 3, 1), 0, None),  # covered, no rows
        (date(2026, 4, 1), 330.0, 165.0),
    ]
    # Not asked to fill, the months of rows alone (empty.zero, 2026-12-08 user ruling).
    unasked = _by_month(REVENUE, AVERAGE, fill=False)
    assert sorted(values(_dated("2026-04-30"), unasked, S.MONTHLY)) == [
        (date(2026, 2, 1), 100.0, 100.0),
        (date(2026, 4, 1), 330.0, 165.0),
    ]


def test_a_month_of_the_period_the_data_does_not_cover_is_a_null_row():
    """The data ends mid-April: May is in the period but not covered, a NULL row (not 0)."""
    to_may = Period(start=date(2026, 2, 1), end=date(2026, 5, 31))
    got = sorted(values(_dated("2026-04-15"), _by_month(REVENUE, period=to_may), S.MONTHLY))
    assert got == [
        (date(2026, 2, 1), 100.0),
        (date(2026, 3, 1), 0),
        (date(2026, 4, 1), 330.0),
        (date(2026, 5, 1), None),
    ]
    unasked = _by_month(REVENUE, period=to_may, fill=False)
    got = sorted(values(_dated("2026-04-15"), unasked, S.MONTHLY))
    assert got == [(date(2026, 2, 1), 100.0), (date(2026, 4, 1), 330.0)]


def test_with_no_period_the_months_are_those_the_data_covers():
    """No period: from the first partition's month to the newest's, rows or not."""
    whole = q(measures=[REVENUE], dimensions=[FILLED_MONTH])
    got = sorted(values(_dated("2026-05-31", "2026-01-01"), whole, S.MONTHLY))
    assert [m for m, _ in got] == [date(2026, m, 1) for m in (1, 2, 3, 4, 5)]
    assert [v for _, v in got] == [50.0, 100.0, 0, 330.0, 0]
    # Not asked to fill, the months of rows alone.
    unasked = q(measures=[REVENUE], dimensions=[S.BY_MONTH])
    got = sorted(values(_dated("2026-05-31", "2026-01-01"), unasked, S.MONTHLY))
    assert got == [(date(2026, 1, 1), 50.0), (date(2026, 2, 1), 100.0), (date(2026, 4, 1), 330.0)]


def test_a_window_or_a_previous_over_an_average_s_empty_month_is_null():
    """Strict: the average's covered empty March is NULL, so every figure reading it is."""
    spec = _by_month(
        AVERAGE,
        Measure(label="2개월", derive=Derived(op="moving_average", of=0, periods=2)),
        Measure(label="전월", derive=Derived(op="previous", of=0)),
        Measure(label="증감", derive=Derived(op="change_rate", of=0)),
    )
    got = {r[0]: r[1:] for r in values(_dated("2026-04-30"), spec, S.MONTHLY)}
    assert got[date(2026, 3, 1)] == (None, None, 100.0, None)
    assert got[date(2026, 4, 1)] == (165.0, None, None, None)


def test_each_group_of_another_dimension_has_every_covered_month():
    spec = q(
        measures=[REVENUE],
        dimensions=[FILLED_MONTH, S.PAY_BY_PLATFORM],
        period=S.FEB_TO_APR,
    )
    got = sorted(values(_dated("2026-04-30"), spec, S.MONTHLY), key=repr)
    months = {(m, p) for m, p, _ in got}
    assert months == {(date(2026, m, 1), p) for m in (2, 3, 4) for p in ("aos", "ios")}
    # Not asked to fill, each group's months of rows alone.
    unasked = spec.model_copy(update={"dimensions": [S.BY_MONTH, S.PAY_BY_PLATFORM]})
    got = values(_dated("2026-04-30"), unasked, S.MONTHLY)
    assert {(m.month, p) for m, p, _ in got} == {(2, "aos"), (4, "aos"), (4, "ios")}


def test_an_empty_covered_month_ranks_as_its_0_and_an_uncovered_one_last():
    to_may = Period(start=date(2026, 2, 1), end=date(2026, 5, 31))
    lowest = _by_month(REVENUE, period=to_may).model_copy(update={"top": Top(n=1, lowest=True)})
    assert values(_dated("2026-04-15"), lowest, S.MONTHLY) == [(date(2026, 3, 1), 0)]
    highest = lowest.model_copy(update={"top": Top(n=4)})
    ranked = [m.month for m, _ in values(_dated("2026-04-15"), highest, S.MONTHLY)]
    assert sorted(ranked) == [2, 3, 4, 5]


def test_an_unpartitioned_table_is_covered_from_its_measured_first_day():
    """No partitions: the time column's first day (earliest_date, measured with the
    newest) starts the cover; a month of the period before it is a NULL row, and with no
    period the calendar is from that month to the newest's."""
    pay = S.PAY.model_copy(update={"newest_date": "2026-04-30", "earliest_date": "2026-01-10"})
    measured = S.PAYING.model_copy(update={"tables": [pay]})
    from_dec = Period(start=date(2025, 12, 1), end=date(2026, 4, 30))
    got = sorted(values(measured, _by_month(REVENUE, period=from_dec), S.MONTHLY))
    assert got[:2] == [(date(2025, 12, 1), None), (date(2026, 1, 1), 50.0)]  # before: NULL
    whole = interpret(measured, q(measures=[REVENUE], dimensions=[FILLED_MONTH]), S.MONTHLY)
    assert whole.cover == "earliest_date"
    assert sorted(r.values[0].month for r in whole.rows) == [1, 2, 3, 4]  # January has rows
    # Not measured: the calendar is the rows' first to last bucket, said so.
    rows_only = interpret(S.PAYING, q(measures=[REVENUE], dimensions=[FILLED_MONTH]), S.MONTHLY)
    assert rows_only.cover == "rows"


def test_every_group_every_bucket_is_cut_at_the_rows_shown_the_same_way_and_said(monkeypatch):
    """Groups x buckets may pass the rows an answer shows: the newest buckets are kept,
    within the oldest one kept the groups in their order, and the cut is said."""
    from oracle import interpreter

    monkeypatch.setattr(interpreter.contract, "ROWS_SHOWN", 5)
    spec = q(measures=[REVENUE], dimensions=[FILLED_MONTH, S.PAY_BY_PLATFORM], period=S.FEB_TO_APR)
    first = interpret(_dated("2026-04-30"), spec, S.MONTHLY)
    kept = sorted((r.values[0].month, r.values[1]) for r in first.rows)
    assert first.truncated and len(first.rows) == 5
    assert {(m, p) for m, p in kept} == {(4, "aos"), (4, "ios"), (3, "aos"), (3, "ios"), (2, "aos")}
    again = interpret(_dated("2026-04-30"), spec, S.MONTHLY)
    assert [r.values for r in again.rows] == [r.values for r in first.rows]


def test_new_subjects_by_their_first_day_count_each_by_the_min_of_a_date():
    """An inner min of a date column read as the day it is (not a number): the payers of
    each first day (u1 and u2 both first paid July 1st)."""
    from core.query.spec import InnerQuery

    first_day = InnerQuery(
        measures=[Measure(table="dw.pay", column="paid_on", aggregation="min", label="첫날")],
        dimensions=[Dimension(table="dw.pay", column="guid", label="결제자")],
    )
    spec = q(
        over=first_day,
        measures=[Measure(table="over", aggregation="count", label="신규")],
        dimensions=[Dimension(table="over", column="m0", label="첫날", time_grain="day")],
    )
    assert values(S.PAYING, spec, S.PAY_ROWS) == [(date(2026, 7, 1), 2)]


def test_a_cut_takes_the_groups_by_their_values_not_as_text(monkeypatch):
    """Within the oldest bucket kept, groups go by value, NULL last: 30 before 100 (as text
    "100" would come first)."""
    from oracle import interpreter

    monkeypatch.setattr(interpreter.contract, "ROWS_SHOWN", 4)
    by_amount = Dimension(table="dw.pay", column="amt", label="금액")
    spec = q(measures=[REVENUE], dimensions=[FILLED_MONTH, by_amount], period=S.FEB_TO_APR)
    got = interpret(_dated("2026-04-30"), spec, S.MONTHLY)
    kept = {(r.values[0].month, r.values[1]) for r in got.rows}
    # The period's amounts are 30, 100 and 300: April's three, then March's first by value.
    april = {(4, a) for a in (30.0, 100.0, 300.0)}
    assert got.truncated and kept == april | {(3, 30.0)}


def test_a_cut_orders_an_empty_text_group_as_text_beside_another(monkeypatch):
    """An empty string is a value, not NULL: it sorts as text before "abc", and the cut
    compares it with "abc" as text (not as a stand-in 0)."""
    from oracle import interpreter

    monkeypatch.setattr(interpreter.contract, "ROWS_SHOWN", 4)
    rows = {
        "dw.pay": [
            (date(2026, 2, 10), "u1", "", 100.0),
            (date(2026, 3, 10), "u1", "abc", 50.0),
            (date(2026, 4, 10), "u2", "", 30.0),
        ]
    }
    spec = q(measures=[REVENUE], dimensions=[FILLED_MONTH, S.PAY_BY_PLATFORM], period=S.FEB_TO_APR)
    got = interpret(_dated("2026-04-30"), spec, rows)
    kept = {(r.values[0].month, r.values[1]) for r in got.rows}
    assert got.truncated and kept == {(4, ""), (4, "abc"), (3, ""), (3, "abc")}


def test_a_breakdown_beside_the_time_bucket_with_no_group_in_the_period_has_no_row():
    """§2.3 rule 1: each group of the other dimension has every bucket; no group (no rows
    in the period) is no row, not a bucket row without its group."""
    july = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
    spec = q(
        measures=[
            REVENUE,
            Measure(label="2개월", derive=Derived(op="moving_average", of=0, periods=2)),
        ],
        dimensions=[S.BY_MONTH, S.PAY_BY_PLATFORM],
        period=july,
    )
    assert interpret(_dated("2026-07-31"), spec, S.MONTHLY).rows == []


def test_a_group_no_figure_counts_is_a_row_in_every_bucket_as_the_figures_groups_are():
    """§2.3 rule 1: the groups are the question's rows'. A group only the question's
    rows make (its figure's own condition keeps none) is a row in every bucket, its sum
    0, as a group a figure has rows of is."""
    rows = {"dw.pay": [*S.MONTHLY["dw.pay"], (date(2026, 3, 5), "u1", "aos", 20.0)]}
    large = Measure(
        metric="dw.pay.revenue",
        label="큰 결제",
        filters=[Condition(table="dw.pay", column="amt", op=">=", value="100")],
    )
    spec = q(measures=[large], dimensions=[FILLED_MONTH, S.PAY_BY_PLATFORM], period=S.FEB_TO_APR)
    got = interpret(_dated("2026-04-30"), spec, rows).rows
    assert all(r.required for r in got)
    values = {(r.values[0].month, r.values[1]): r.values[2] for r in got}
    assert values == {
        (2, "aos"): 100.0,
        (3, "aos"): 0,
        (4, "aos"): 300.0,
        (2, "ios"): 0,
        (3, "ios"): 0,
        (4, "ios"): 0,
    }


def test_a_snapshot_s_bucket_with_no_day_taken_is_null_with_no_period():
    """§2.3 rule 2 (snap.day): a day the snapshot was not taken is NULL, not 0 users; a
    week none of whose days was taken is NULL with no period as with one."""
    users = S.DAILY_USERS.model_copy(
        update={
            "latest_partition": {"base_dt": "2026-07-20"},
            "earliest_partition": {"base_dt": "2026-07-01"},
        }
    )
    rows = {
        "dw.daily_users": [
            (d, g, date(2026, 6, 20), "VIP") for d in ("2026-07-01", "2026-07-20") for g in ("u1",)
        ]
    }
    weekly = Dimension(
        table="dw.daily_users", column="base_dt", label="주", time_grain="week", fill=True
    )
    spec = q(
        measures=[
            Measure(table="dw.daily_users", column="guid", aggregation="count_distinct", label="u")
        ],
        dimensions=[weekly],
    )
    got = sorted(values(S.snapshot([users]), spec, rows))
    assert got == [
        (date(2026, 6, 29), 1),
        (date(2026, 7, 6), None),
        (date(2026, 7, 13), None),
        (date(2026, 7, 20), 1),
    ]


def test_a_window_of_each_row_against_itself_is_undefined():
    """D25 (5.1.1): the live answer's shape; the oracle had agreed with its tautology."""
    from core.query.spec import ColumnRef, Window

    day = ColumnRef(table="dw.pay", column="paid_on")
    for window in (
        Window(column=day, anchor=day, start_days=-3, end_days=0),
        Window(column=day, anchor=day, anchor_pick="latest", start_days=1, end_days=1),
    ):
        spec = _pay(
            Measure(table="dw.pay", aggregation="count", label="n", window=window), dimensions=()
        )
        with pytest.raises(Undefined, match="window"):
            interpret(S.PAYING, spec, S.PAY_ROWS)


def test_a_compare_reads_a_covered_empty_count_as_zero_and_an_unknown_value_as_nothing():
    """D6: an additive figure of a group with no rows, where coverage is known, is 0 for
    certain, compared as 0 (its row kept, required); a figure whose value is unknown (a
    sum of values all NULL) satisfies no compare, so its row is never kept."""
    from core.query.spec import MeasureCompare

    clubs = S.table(
        "x.clubs",
        [S.column("club_id", "string", "identifier"), S.column("stored", "bigint", "measure")],
        role="dimension",
        grain_columns=["club_id"],
        key_columns=["club_id"],
        key_verified=True,
    )
    members = S.table(
        "x.members",
        [
            S.column("member_id", "string", "identifier"),
            S.column("club_id", "string", "identifier"),
        ],
        grain_columns=["member_id"],
        key_columns=["member_id"],
        key_verified=True,
    )
    known = S.snapshot([clubs, members], [S.join("x.members", "x.clubs", ("club_id", "club_id"))])
    rows = {
        "x.clubs": [("c1", 2), ("c2", None), ("c3", 3)],
        "x.members": [("m1", "c1"), ("m2", "c1"), ("m3", "c2")],
    }
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="x.clubs", column="stored", aggregation="sum", label="저장"),
            Measure(
                table="x.members", column="member_id", aggregation="count_distinct", label="셈"
            ),
        ],
        dimensions=[Dimension(table="x.clubs", column="club_id", label="클럽")],
        compare=[MeasureCompare(measure=0, op="!=", other=1)],
    )
    answer = interpret(known, spec, rows)
    assert [(r.values, r.required) for r in answer.rows] == [(("c3", 3, 0), True)]


# Letters by the box they were posted in, the days the letters' table holds measured from 2026.
BOXES = S.table(
    "post.boxes",
    [S.column("box_id", "string", "identifier"), S.column("opened_on", "date", "time")],
    role="dimension",
    key_columns=["box_id"],
    key_verified=True,
)
LETTERS = S.table(
    "post.letters",
    [
        S.column("letter_id", "string", "identifier"),
        S.column("box_id", "string", "identifier"),
        S.column("posted_on", "date", "time"),
        S.column("sort", "string", "code", values=["card", "parcel"]),
        S.column("weight", "decimal(6,2)", "measure"),
    ],
    key_columns=["letter_id"],
    key_verified=True,
    earliest_date="2026-01-01",
    newest_date="2026-02-28",
)
POSTED = S.snapshot([BOXES, LETTERS], [S.join("post.letters", "post.boxes", ["box_id", "box_id"])])
POSTED_ROWS = {
    "post.boxes": [("b1", date(2026, 3, 5)), ("b2", date(2026, 4, 1))],
    "post.letters": [
        ("l1", "b1", date(2025, 12, 30), "card", Decimal("1.10")),
        ("l2", "b1", date(2026, 1, 10), "card", Decimal("2.20")),
        ("l3", "b1", date(2026, 1, 20), "parcel", Decimal("3.30")),
        ("l4", "b2", date(2026, 2, 2), "parcel", Decimal("4.40")),
    ],
}
OF_BOX = Dimension(table="post.letters", column="box_id", label="상자")
CARDS = Condition(table="post.letters", column="sort", op="=", value="card")
PARCELS = Condition(table="post.letters", column="sort", op="=", value="parcel")


def _letters(**extra) -> Measure:
    return Measure(table="post.letters", aggregation="count", label="편지", **extra)


def test_figures_over_every_row_alone_stand_beside_each_group_of_the_rows_read():
    """D35: with no figure of the groups' own the groups are those of every row the question
    reads, one none of whose rows the figure's own conditions keep too."""
    cards = _letters(filters=[CARDS], overall=Overall())
    every = q(measures=[cards], dimensions=[OF_BOX])
    assert sorted(values(POSTED, every, POSTED_ROWS)) == [("b1", 2), ("b2", 2)]
    # The question's own condition and period choose the rows, and so the groups.
    light = Condition(table="post.letters", column="weight", op="<", value="4")
    read = every.model_copy(update={"filters": [light]})
    assert values(POSTED, read, POSTED_ROWS) == [("b1", 2)]
    february = Period(start=date(2026, 2, 1), end=date(2026, 2, 28))
    read = every.model_copy(update={"period": february})
    assert values(POSTED, read, POSTED_ROWS) == [("b2", 0)]
    # Of each box's rows, beside each sort of them.
    sort = Dimension(table="post.letters", column="sort", label="종류")
    within = q(measures=[_letters(overall=Overall(within=[0]))], dimensions=[OF_BOX, sort])
    assert sorted(values(POSTED, within, POSTED_ROWS)) == [
        ("b1", "card", 3),
        ("b1", "parcel", 3),
        ("b2", "parcel", 1),
    ]


def test_a_bucket_of_the_period_s_rows_counts_0_of_those_a_figure_s_conditions_leave_out():
    """D6, D54: under a period on the boxes' date, the letters of a year before the first day
    measured are of the period, none of them a parcel: 0, as with no period (D59)."""
    year = Dimension(table="post.letters", column="posted_on", label="해", time_grain="year")
    opened = ColumnRef(table="post.boxes", column="opened_on")
    march = Period(start=date(2026, 3, 1), end=date(2026, 3, 31), column=opened)
    asked = q(measures=[_letters(), _letters(filters=[PARCELS])], dimensions=[year], period=march)
    want = [(date(2025, 1, 1), 1, 0), (date(2026, 1, 1), 2, 1)]
    assert sorted(interpreted(asked)) == want
    assert sorted(interpreted(asked.model_copy(update={"period": None}))) == [
        (date(2025, 1, 1), 1, 0),
        (date(2026, 1, 1), 3, 2),
    ]


def test_the_state_of_a_day_is_read_of_days_written_as_text():
    """D60: the last letter of each box by the end of January, its day a text."""
    written = LETTERS.model_copy(
        update={
            "columns": [
                c.model_copy(update={"type": "string"}) if c.name == "posted_on" else c
                for c in LETTERS.columns
            ]
        }
    )
    known = S.snapshot([BOXES, written], POSTED.joins)
    later = ("l5", "b1", date(2026, 2, 9), "card", Decimal("5.50"))
    rows = [*POSTED_ROWS["post.letters"], later, ("l6", "b1", None, "card", Decimal("6.60"))]
    said = [(*r[:2], r[2].isoformat() if r[2] else None, *r[3:]) for r in rows]
    held = {**POSTED_ROWS, "post.letters": said}
    last = OneRow(table="post.letters", each=["box_id"], by="posted_on", as_of=True)
    state = ConditionTree(one_row=last)
    weight = Measure(table="post.letters", column="weight", aggregation="sum", label="무게")
    january = Period(start=date(2026, 1, 1), end=date(2026, 1, 31))
    asked = q(measures=[weight, _letters()], filters=[state], period=january)
    assert values(known, asked, held) == [(Decimal("3.30"), 1)]  # l3; b2 has none by then
    # A period of one day, in which nothing was posted: the state at its end all the same.
    one_day = january.model_copy(update={"start": date(2026, 1, 31)})
    asked = asked.model_copy(update={"period": one_day})
    assert values(known, asked, held) == [(Decimal("3.30"), 1)]
    # Asked as a day's state besides, the same: the period is of one day (D29).
    asked = asked.model_copy(update={"time_sense": "day_state"})
    assert values(known, asked, held) == [(Decimal("3.30"), 1)]
    with pytest.raises(Undefined, match=r"sense\.event_period"):
        interpret(known, asked.model_copy(update={"period": january}), held)


def test_a_running_total_of_exact_amounts_is_exact():
    """D10: a total of decimals is the decimal, no floating-point number near it."""
    month = Dimension(table="post.letters", column="posted_on", label="월", time_grain="month")
    weight = Measure(table="post.letters", column="weight", aggregation="sum", label="무게")
    total = Measure(label="누적", derive=Derived(op="running_total", of=0))
    got = sorted(interpreted(q(measures=[weight, total], dimensions=[month])))
    assert got == [
        (date(2025, 12, 1), Decimal("1.10"), Decimal("1.10")),
        (date(2026, 1, 1), Decimal("5.50"), Decimal("6.60")),
        (date(2026, 2, 1), Decimal("4.40"), Decimal("11.00")),
    ]


def test_what_is_made_of_the_month_before_the_first_is_one_of_two_values():
    """D6, D58: with no first day measured, the month before the first letter is 0 or no value, and
    so is a figure made of two there. What is made of that in turn has those two readings and no
    more, whichever way it was read when it was made."""
    unmeasured = LETTERS.model_copy(update={"earliest_date": None, "newest_date": None})
    month = Dimension(
        table="post.letters", column="posted_on", label="월", time_grain="month", fill=True
    )
    asked = q(
        measures=[
            Measure(table="post.letters", column="weight", aggregation="sum", label="무게"),
            _letters(),
            Measure(label="합", derive=Derived(op="sum", of=0, other=1)),
            Measure(label="전월", derive=Derived(op="previous", of=2)),
            Measure(label="두 달", derive=Derived(op="sum", of=2, other=3)),
        ],
        dimensions=[month],
    )
    known = S.snapshot([BOXES, unmeasured], POSTED.joins)
    first, *later = sorted(values(known, asked, POSTED_ROWS), key=lambda row: row[0])
    assert first[:4] == (date(2025, 12, 1), Decimal("1.10"), 1, 2.1)
    assert (first[4].options, first[5].options) == ((0.0, None), (2.1, None))
    assert later == [
        (date(2026, 1, 1), Decimal("5.50"), 2, 7.5, 2.1, 9.6),
        (date(2026, 2, 1), Decimal("4.40"), 1, 5.4, 7.5, 12.9),
    ]


def interpreted(spec):
    return values(POSTED, spec, POSTED_ROWS)


def test_a_median_is_the_middle_value_or_the_mean_of_the_two_middle_ones():
    """D70 (definition table agg.median): of 4, 1, 3 and 2, 2.5; of 3, 1 and 2, 2; of one
    value, itself; equal values each counted (1, 1, 1 and 9: 1); whole numbers and
    decimals exact (past a double's 2^53, and of 37 digits); of doubles the double nearest
    their exact mean at every magnitude: 1e308 and 1.5e308, 1.25e308 (their sum is past the
    largest double); the smallest double, alone or twice, itself; it and 0, 0.0 (the exact
    mean half the smallest, a tie, to even); of an odd count the middle as it is (-0.0)."""
    assert median([4, 1, 3, 2]) == Decimal("2.5")
    assert median([3, 1, 2]) == 2 and median([5]) == 5
    assert median([1, 1, 1, 9]) == 1
    big = 2**53
    assert median([big + 2, big + 1]) == Decimal(big) + Decimal("1.5")
    low = Decimal("12345678901234567890123456789012345.67")
    high = Decimal("12345678901234567890123456789012345.68")
    assert median([high, low]) == Decimal("12345678901234567890123456789012345.675")
    assert median([0.2, 0.1]) == 0.15000000000000002
    assert median([1e308, 1.5e308]) == 1.25e308
    largest, smallest = sys.float_info.max, 5e-324
    assert median([largest, largest]) == largest and median([-largest, largest]) == 0.0
    assert median([smallest]) == smallest and median([smallest, smallest]) == smallest
    assert median([0.0, smallest]) == 0.0 and median([smallest, 3 * smallest]) == 2 * smallest
    tiny, past = 2.0**-1074, 2.0**-1021 + 2.0**-1073
    assert median([tiny, past]) == 2.0**-1022 + 2.0**-1073  # halved first: 2.0**-1022 + 2.0**-1074
    assert math.copysign(1, median([-0.0])) == -1 and median([-0.0, 0.0]) == 0


def test_a_function_of_a_number_of_a_row_is_its_number_or_none():
    """D73 (definition table expression.applied): of 100, 0, -8 and none, each to 2, 0.5, -1 and
    to none; what a function has no number of is no value, and no infinity."""
    readings = S.table(
        "lab.readings",
        [
            S.column("id", "string", "identifier"),
            S.column("x", "double", "measure"),
            S.column("y", "double", "measure"),
            S.column("cost", "decimal(6,2)", "measure"),
        ],
        key_columns=["id"],
    )
    rows = {
        "lab.readings": [
            ("a", 100.0, 2.0, Decimal("-1.50")),
            ("b", 0.0, -1.0, Decimal("2.00")),
            ("c", -8.0, 0.5, None),
            ("d", None, None, None),
        ]
    }

    def of(name: str, column: str = "x", **by) -> list:
        at = {"column": {"table": "lab.readings", "column": column}}
        figure = Measure.model_validate(
            {
                "table": "lab.readings",
                "aggregation": "max",
                "label": "n",
                "expression": {"applied": {"name": name, "of": at, **by}},
            }
        )
        each = Dimension(table="lab.readings", column="id", label="id")
        found = dict(values(S.snapshot([readings]), q(measures=[figure], dimensions=[each]), rows))
        return [found[name] for name in "abcd"]

    y = {"column": {"table": "lab.readings", "column": "y"}}
    assert of("ln") == [pytest.approx(4.605170185988092), None, None, None]
    assert of("log10") == [2, None, None, None]
    assert of("log2") == [pytest.approx(6.643856189774724), None, None, None]
    assert of("exp", "y") == [
        pytest.approx(7.38905609893065),
        pytest.approx(0.36787944117144233),
        pytest.approx(1.6487212707001282),
        None,
    ]
    assert of("abs") == [100, 0, 8, None]
    # Without its sign a decimal is one still; to a power it is a double.
    assert of("abs", "cost") == [Decimal("1.50"), Decimal("2.00"), None, None]
    assert of("power", "cost", by={"number": 2}) == [2.25, 4.0, None, None]
    kinds = [type(of(name, "cost", **by)[1]) for name, by in (("abs", {}), ("ln", {}))]
    assert kinds == [Decimal, float]
    # To 2; to -1, of 0; to a half, of a number below 0.
    assert of("power", by=y) == [10_000, None, None, None]
    assert of("power", by={"number": 400}) == [None, 0, None, None]  # past every double
    assert of("power", by={"number": -1}) == [0.01, None, -0.125, None]


def test_two_numbers_compare_as_what_they_come_to():
    """D72 (definition table compare.digits): 0.1 and 0.2 come to 0.3, tied with it and not above
    it; a double the data holds is compared as it holds it, and a whole number at every size."""
    readings = S.table(
        "lab.readings",
        [
            S.column("id", "string", "identifier"),
            S.column("x", "double", "measure"),
            S.column("n", "bigint", "measure"),
            S.column("k", "bigint", "measure"),
        ],
    )
    rows = {
        "lab.readings": [
            ("a", 0.1, 2**60, 2**53),
            ("a", 0.2, 0, 0),
            ("b", 0.3, 2**60 + 1, 2**52 + 1),
            ("c", 0.1 + 0.2, 0, 0),
            ("d", 0.8, 0, 0),
        ]
    }

    def of(column: str, aggregation: str, *more: dict, **asks) -> dict:
        figure = {"table": "lab.readings", "column": column, "aggregation": aggregation}
        spec = {"measures": [{**figure, "label": "n"}, *more], **asks}
        spec["dimensions"] = [{"table": "lab.readings", "column": "id", "label": "id"}]
        asked = QuerySpec.model_validate({"answerable": True, **spec})
        return {r[0]: r[1:] for r in values(S.snapshot([readings]), asked, rows)}

    place = {"label": "place", "derive": {"op": "rank", "of": 0, "lowest": False}}
    assert {k: v[1] for k, v in of("x", "sum", place).items()} == {"a": 2, "b": 2, "c": 2, "d": 1}
    assert {k: v[1] for k, v in of("x", "max", place).items()} == {"a": 4, "b": 3, "c": 2, "d": 1}
    assert {k: v[1] for k, v in of("n", "sum", place).items()} == {"a": 2, "b": 1, "c": 3, "d": 3}
    # An average of whole numbers is one quotient: of 2**52 and 2**52 + 1 each its own double.
    assert {k: v[1] for k, v in of("k", "avg", place).items()} == {"a": 2, "b": 1, "c": 3, "d": 3}
    # The first of those tied is the first by who it is.
    first = {"sort": {"measure": 0, "lowest": False}, "top": {"n": 2, "measure": 0}}
    assert set(of("x", "sum", **first)) == {"d", "a"} and set(of("x", "max", **first)) == {"d", "c"}
    # Where that one is asked after another: of b, c and d, one row each, d and then b.
    rows_ = {"table": "lab.readings", "column": None, "aggregation": "count", "label": "rows"}
    after = {"measure": 1, "lowest": False, "then": [{"measure": 0, "lowest": False}]}
    first = {"sort": after, "top": {"n": 3, "measure": 1}}
    assert set(of("x", "sum", rows_, **first)) == {"a", "d", "b"}
    above = {"compare": [{"measure": 0, "op": ">", "value": 0.3}]}
    assert set(of("x", "sum", **above)) == {"d"} and set(of("x", "max", **above)) == {"c", "d"}
    alike = {"compare": [{"measure": 0, "op": "=", "value": 0.3}]}
    assert set(of("x", "sum", **alike)) == {"a", "b", "c"} and set(of("x", "max", **alike)) == {"b"}
