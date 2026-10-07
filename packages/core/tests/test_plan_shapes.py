"""The figures of other shapes through the plan compiler (M3 part 5): the time since the
row before (a Gaps node below the aggregation), … Each is held to the interpreter by the
oracle; these pin what each plan is made of."""

import sys
from datetime import date
from pathlib import Path

import pytest

from knoria_core.query.plan import PlanRefusal, compile_plan
from knoria_core.query.plan.nodes import EveryPartition, Filter, Gaps, Meet, Pick, walk
from knoria_core.query.spec import (
    Between,
    ColumnRef,
    Condition,
    DatePoint,
    Dimension,
    Gap,
    Measure,
    Period,
    QuerySpec,
    Window,
)

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_resolve import SHOP, T
from test_query_semantics import _plain, _ran, loaded

ROWS = {
    "dw.orders": [
        # base_dt, ordered_on, shipped_on, user_id, status, amt
        ("20260620", date(2026, 6, 20), date(2026, 6, 21), "u1", "OK", 1.0),
        ("20260705", date(2026, 7, 5), date(2026, 7, 6), "u1", "CANCEL", 1.0),
        ("20260710", date(2026, 7, 10), date(2026, 7, 11), "u1", "OK", 1.0),
        ("20260712", date(2026, 7, 12), date(2026, 7, 13), None, "OK", 1.0),
    ],
    "dw.users": [("u1", "g1", date(2026, 1, 1))],
    "dw.guilds": [("g1", "N")],
    "dw.logs": [],
    "dw.daily": [],
}


def test_the_time_since_the_row_before_reads_every_partition_and_reports_the_period_s():
    gap = Measure(
        table="dw.orders",
        aggregation="avg",
        label="간격",
        gap=Gap(by="ordered_on", per="user_id"),
    )
    july = Period(
        start=date(2026, 7, 1),
        end=date(2026, 7, 31),
        column=ColumnRef(table="dw.orders", column="ordered_on"),
    )
    c = compile_plan(SHOP, QuerySpec(answerable=True, measures=[gap], period=july), today_is=T)
    [gaps] = [n for n in walk(c.plan) if isinstance(n, Gaps)]
    below = [n for n in walk(gaps.input) if isinstance(n, Filter)]
    # Every partition read below the gaps, the cancelled row left out before them (a rule).
    assert any(isinstance(f.predicate, EveryPartition) for f in below)
    assert any(f.scope == "rule" for f in below)
    rows = [tuple(_plain(v) for v in r) for r in _ran(loaded(SHOP, ROWS), c.sql)]
    # 7/10 is 20 days after 6/20 (the cancelled 7/5 is no row before); the row of no user
    # has no gap.
    assert rows == [(20.0,)]
    assert "measure.gap" in [n.code for n in c.notes]
    # Beside another figure (2026-10-07): the gaps' rows are its rows, every partition
    # read, the period's reported. 7/10's order and the one of no user are July's.
    count = Measure(table="dw.orders", aggregation="count", label="건수")
    both = QuerySpec(answerable=True, measures=[count, gap], period=july)
    c = compile_plan(SHOP, both, today_is=T)
    assert [tuple(_plain(v) for v in r) for r in _ran(loaded(SHOP, ROWS), c.sql)] == [(2, 20.0)]
    # Its own condition comes before its gaps (a row it leaves out is no row before), so
    # beside a figure whose rows those are not, it is not planned.
    ok = Condition(table="dw.orders", column="status", op="=", value="OK")
    own = both.model_copy(update={"measures": [count, gap.model_copy(update={"filters": [ok]})]})
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(SHOP, own, today_is=T)
    assert refused.value.code == "plan.unplanned"


def test_the_first_value_is_the_one_on_the_earliest_row_even_when_it_is_empty():
    """정의 표 agg.first_last: the row of the smallest `by` is picked, and its NULL is the
    answer (not the next row's value)."""
    rows = {
        **ROWS,
        "dw.orders": [
            ("20260701", date(2026, 7, 1), None, "u1", "OK", 1.0),
            ("20260702", date(2026, 7, 2), date(2026, 7, 3), "u1", "OK", 2.0),
            ("20260703", date(2026, 7, 3), date(2026, 7, 4), "u2", "OK", 3.0),
            ("20260704", None, date(2026, 7, 1), "u2", "OK", 4.0),
        ],
    }
    first = Measure(
        table="dw.orders", aggregation="first", column="shipped_on", by="ordered_on", label="처음"
    )
    spec = QuerySpec(
        answerable=True,
        measures=[first],
        period=Period(
            start=date(2026, 7, 1),
            end=date(2026, 7, 31),
            column=ColumnRef(table="dw.orders", column="ordered_on"),
        ),
        dimensions=[Dimension(table="dw.orders", column="user_id", label="사용자")],
    )
    c = compile_plan(SHOP, spec, today_is=T)
    got = sorted(tuple(_plain(v) for v in r) for r in _ran(loaded(SHOP, rows), c.sql))
    # u1's earliest row has no ship date; u2's row with no order date is never picked.
    assert got == [("u1", None), ("u2", date(2026, 7, 4))]


def test_binned_groups_are_labelled_by_their_range_and_shown_in_range_order():
    """정의 표 dim.bins: [a, b) ranges, a value below the first edge in its own bin, NULL
    in none, and the rows in bin order rather than by label."""
    rows = {
        **ROWS,
        "dw.orders": [
            (f"202607{d:02d}", date(2026, 7, d), None, "u1", "OK", amt)
            for d, amt in ((1, 0.5), (2, 2.0), (3, 9.0), (4, 10.0), (5, 12.0), (6, None))
        ],
    }
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.orders", aggregation="count", label="건수")],
        period=Period(
            start=date(2026, 7, 1),
            end=date(2026, 7, 31),
            column=ColumnRef(table="dw.orders", column="ordered_on"),
        ),
        dimensions=[Dimension(table="dw.orders", column="amt", label="금액대", bins=[2.0, 10.0])],
    )
    c = compile_plan(SHOP, spec, today_is=T)
    got = [tuple(_plain(v) for v in r) for r in _ran(loaded(SHOP, rows), c.sql)]
    assert [n for _, n in got] == [1, 2, 2, 1]
    assert got[0][0] is not None and got[-1][0] is None


SIGNUPS = {
    **ROWS,
    "dw.orders": [
        ("20260625", date(2026, 6, 25), None, "u1", "CANCEL", 1.0),
        ("20260705", date(2026, 7, 5), None, "u1", "OK", 1.0),
        ("20260720", date(2026, 7, 20), None, "u1", "OK", 1.0),
        ("20260711", date(2026, 7, 11), None, "u2", "OK", 1.0),
        ("20260712", date(2026, 7, 12), None, None, "OK", 1.0),
    ],
    "dw.users": [("u1", "g1", date(2026, 6, 1)), ("u2", "g1", date(2026, 7, 1))],
}
JULY_ORDERS = Period(
    start=date(2026, 7, 1),
    end=date(2026, 7, 31),
    column=ColumnRef(table="dw.orders", column="ordered_on"),
)


def test_the_days_between_two_dates_pick_the_first_row_the_rules_keep():
    """정의 표 between, point.pick: from the user's signup (its own column) to the user's
    earliest order, picked among the orders its rules keep in every partition."""
    between = Between(
        start=DatePoint(table="dw.users", column="signup_on"),
        end=DatePoint(table="dw.orders", column="ordered_on", pick="earliest"),
    )
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="dw.users", aggregation="avg", label="첫 주문까지", between=between)
        ],
    )
    c = compile_plan(SHOP, spec, today_is=T)
    [pick] = [n for n in walk(c.plan) if isinstance(n, Pick)]
    assert any(isinstance(f, Filter) and f.scope == "rule" for f in walk(pick.other))
    rows = [tuple(_plain(v) for v in r) for r in _ran(loaded(SHOP, SIGNUPS), c.sql)]
    # u1: 6/1 to 7/5 (the cancelled 6/25 is no order) 34 days; u2: 7/1 to 7/11, 10.
    assert rows == [(22.0,)]
    assert "measure.between" in [n.code for n in c.notes]
    # The date it picks is checked to be held by some row (unit f, 2026-10-07): 1 here.
    [point] = c.points
    assert point.table == "dw.orders" and point.said.code == "point.none_any"
    assert [tuple(r) for r in _ran(loaded(SHOP, SIGNUPS), point.sql)] == [(1,)]
    # None the rules keep holds one: 0, the reason the answer is sent back.
    cancelled = {**SIGNUPS, "dw.orders": [r for r in SIGNUPS["dw.orders"] if "CANCEL" in r]}
    assert [tuple(r) for r in _ran(loaded(SHOP, cancelled), point.sql)] == [(0,)]
    # Its own condition is said by the person's words for it.
    kept = between.model_copy(
        update={
            "end": between.end.model_copy(
                update={
                    "filters": [Condition(table="dw.orders", column="status", op="=", value="OK")]
                }
            )
        }
    )
    named = spec.model_copy(
        update={"measures": [spec.measures[0].model_copy(update={"between": kept})]}
    )
    [point] = compile_plan(SHOP, named, today_is=T).points
    assert point.said.code == "point.none" and "= OK" in point.said.text
    assert point.checked_sql == ""
    # A rule the person may not see among the rows picked from: checked without it too.
    from dataclasses import fields, replace

    from knoria_core.query.plan import _points
    from knoria_core.query.plan.nodes import Part

    def hide(node):
        if isinstance(node, Filter) and node.scope == "rule":
            return replace(node, hidden=True, input=hide(node.input))
        if not isinstance(node, Part):
            return node
        moved = {f.name: hide(getattr(node, f.name)) for f in fields(node)}
        return replace(node, **{k: v for k, v in moved.items() if isinstance(v, Part)})

    [hidden] = _points(replace(pick, other=hide(pick.other)))
    assert hidden.checked_sql and hidden.checked_sql != hidden.sql
    assert '"status"' in hidden.sql and '"status"' not in hidden.checked_sql


def test_rows_within_days_of_a_picked_date_are_the_rows_counted():
    """정의 표 window: orders within 7 days of the user's first kept order; an order of no
    user has no anchor and is not in the window."""
    window = Window(
        column=ColumnRef(table="dw.orders", column="ordered_on"),
        anchor=ColumnRef(table="dw.orders", column="ordered_on"),
        anchor_pick="earliest",
        end_days=7,
    )
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.orders", aggregation="count", label="건수")],
        period=JULY_ORDERS,
        windows=[window],
    )
    c = compile_plan(SHOP, spec, today_is=T)
    rows = [tuple(_plain(v) for v in r) for r in _ran(loaded(SHOP, SIGNUPS), c.sql)]
    # u1's anchor is 7/5 (7/5 in, 7/20 out), u2's 7/11 (in).
    assert rows == [(2,)]
    assert "window.rows_partial" in [n.code for n in c.notes]
    alone = spec.model_copy(
        update={
            "windows": [],
            "measures": [
                *spec.measures,
                Measure(table="dw.orders", aggregation="count", label="그중", window=window),
            ],
        }
    )
    c = compile_plan(SHOP, alone, today_is=T)
    rows = [tuple(_plain(v) for v in r) for r in _ran(loaded(SHOP, SIGNUPS), c.sql)]
    assert rows == [(4, 2)]


def test_a_figure_of_the_previous_period_meets_the_question_s_on_its_breakdown():
    """정의 표 shift.period: July's figure beside June's (a month's period moves by whole
    months), met by user; a group of no June rows is 0 there (the data covers June)."""
    count = Measure(table="dw.orders", aggregation="count", label="건수")
    spec = QuerySpec(
        answerable=True,
        measures=[count, count.model_copy(update={"period_shift": "previous", "label": "전월"})],
        dimensions=[Dimension(table="dw.orders", column="user_id", label="사용자")],
        period=JULY_ORDERS,
    )
    c = compile_plan(SHOP, spec, today_is=T)
    [meet] = [n for n in walk(c.plan) if isinstance(n, Meet)]
    assert meet.shifts == (None, "previous")
    got = sorted(
        (tuple(_plain(v) for v in r) for r in _ran(loaded(SHOP, ROWS), c.sql)),
        key=lambda r: str(r[0]),
    )
    # July: u1's 7/10 (7/5 is cancelled) and the order of no user; June: u1's 6/20.
    assert got == [(None, 1, 0), ("u1", 1, 1)]
    said = {n.code: n.params for n in c.notes}
    assert said["shift.previous"] == {"start": "2026-06-01", "end": "2026-06-30"}


def test_a_calendar_of_a_date_past_the_partitions_cover_loses_no_row():
    """Unit (g), 2026-10-07 (oracle 1359; live too): a day breakdown on a date other than
    the partition key, with no period. The calendar is bounded by the partitions' cover
    (to the newest partition), and a row whose own date lies past it kept its bucket in no
    answer: it was lost. The calendar adds buckets; it never takes a row away (D9)."""
    from knoria_core.query.plan.nodes import TimeSpine

    first = SHOP.table("dw.orders").model_copy(
        update={"earliest_partition": {"base_dt": "20260720"}}
    )
    known = SHOP.model_copy(
        update={"tables": [first if t.id == "dw.orders" else t for t in SHOP.tables]}
    )
    by_shipped = Dimension(table="dw.orders", column="shipped_on", label="일", time_grain="day")
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.orders", aggregation="count", label="건수")],
        dimensions=[by_shipped],
    )
    rows = {
        **ROWS,
        "dw.orders": [
            ("20260728", date(2026, 7, 28), date(2026, 7, 28), "u1", "OK", 1.0),
            # Shipped two weeks after the newest partition (07-29): past the cover.
            ("20260729", date(2026, 7, 29), date(2026, 8, 12), "u1", "OK", 1.0),
        ],
    }
    c = compile_plan(known, spec, today_is=T)
    assert [n for n in walk(c.plan) if isinstance(n, TimeSpine)]
    got = {tuple(_plain(v) for v in r) for r in _ran(loaded(known, rows), c.sql)}
    assert (date(2026, 8, 12), 1) in got and (date(2026, 7, 28), 1) in got
    assert (date(2026, 7, 21), 0) in got  # the calendar's own buckets stay
