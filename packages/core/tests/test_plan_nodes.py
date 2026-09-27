"""The invariants that are types: a constructor refuses the plan that breaks one
(COMPILER-DESIGN.md §2.2, §2.4: I2, I4, I7, I8), and what a plan consumed is read from
its nodes' sources."""

import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from knoria_core.query.plan.bound import BoundPredicate, JoinEvidence, OwnRule
from knoria_core.query.plan.errors import PlanBug
from knoria_core.query.plan.nodes import (
    NOT_SNAPSHOT,
    Aggregate,
    Each,
    Filter,
    GrainKey,
    InPeriod,
    JoinN1,
    Limit,
    Newest,
    Output,
    Project,
    Scan,
    Sort,
    SortKey,
    TimedAgg,
    TimeSpine,
    TotalOrder,
    Window,
    Within,
    consumed,
)
from knoria_core.query.plan.resolve import resolve
from knoria_core.query.spec import Dimension, Measure, Period, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_resolve import DAILY, SHOP, T

JULY = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))


def _bound(**spec):
    return resolve(SHOP, QuerySpec(answerable=True, **spec), today=T)


AMOUNT = Measure(table="dw.orders", aggregation="sum", column="amt", label="금액")
TIMED = _bound(measures=[Measure(metric="dw.orders.ordered", label="주문액")], period=JULY)
[ORDERED] = TIMED.measures
ORDERS = ORDERED.table
DAILY_TABLE = _bound(
    measures=[Measure(table="dw.daily", aggregation="count", label="유저")]
).tables[0]


def refuses(make, what: str):
    with pytest.raises(PlanBug) as refused:
        make()
    assert refused.value.code == "bug.node" and what in refused.value.text, refused.value


def test_i2_a_measure_that_takes_a_period_cannot_be_made_without_its_time_dimension():
    with pytest.raises(TypeError):
        TimedAgg(name="m0", measure=ORDERED)  # type: ignore[call-arg]
    refuses(lambda: TimedAgg(name="m0", measure=ORDERED, time_dim=None), "time dimension")
    shipped = replace(ORDERED.time, name="shipped_on")
    refuses(
        lambda: TimedAgg(
            name="m0",
            measure=ORDERED,
            time_dim=ORDERED.time,
            period=InPeriod(shipped, JULY.start, JULY.end),
        ),
        "own time dimension",
    )


def _shown():
    scan = Scan(table=ORDERS, days=NOT_SNAPSHOT)
    grouped = Aggregate(
        input=scan,
        grain=(),
        measures=(TimedAgg(name="m0", measure=ORDERED, time_dim=ORDERED.time),),
    )
    return Project(
        input=grouped,
        outputs=(Output(name="m0", label="주문액", sql_type="DOUBLE", value="m0"),),
    )


def test_i4_a_limit_cannot_be_made_over_anything_but_a_sort_of_a_total_order():
    shown = _shown()
    refuses(lambda: Limit(input=shown, n=5), "sorted plan")
    refuses(lambda: TotalOrder((SortKey("m0"),), ("d0",)), "not total")
    refuses(lambda: Sort(input=shown, keys=(SortKey("m0"),)), "TotalOrder")
    ordered = Sort(input=shown, keys=TotalOrder((SortKey("m0", desc=True),), ()))
    assert Limit(input=ordered, n=5).input is ordered


def test_i7_a_time_ordered_window_cannot_be_made_over_anything_but_a_calendar():
    shown = _shown()
    refuses(lambda: Window(input=shown.input, op="previous"), "SpineAligned")
    spine = TimeSpine(input=shown.input, grain="month", start=JULY.start, end=JULY.end)
    assert Window(input=spine, op="previous").input is spine


def test_i8_a_scan_cannot_be_made_without_the_days_it_reads():
    with pytest.raises(TypeError):
        Scan(table=ORDERS)  # type: ignore[call-arg]
    refuses(lambda: Scan(table=ORDERS, days="newest"), "DaySelection")
    refuses(lambda: Scan(table=DAILY_TABLE, days=NOT_SNAPSHOT), "snapshot names its days")
    refuses(lambda: Scan(table=ORDERS, days=Newest()), "NOT_SNAPSHOT")
    for days in (Newest(), Within(JULY.start, JULY.end), Each()):
        assert Scan(table=DAILY_TABLE, days=days).days == days
    assert DAILY.role == "snapshot"


def test_a_filter_and_a_join_cannot_be_made_of_the_wrong_kind():
    scan = Scan(table=ORDERS, days=NOT_SNAPSHOT)
    [rule, *_] = TIMED.rules_of("dw.orders")
    assert isinstance(rule, OwnRule)
    refuses(lambda: Filter(input=scan, predicate=rule, scope="row"), "rules and only rules")
    condition = BoundPredicate(rule.column, "=", ("OK",))
    refuses(lambda: Filter(input=scan, predicate=condition, scope="rule"), "rules and only rules")
    refuses(lambda: Filter(input=scan, predicate=condition, scope="partition"), "partition filter")
    refuses(lambda: Filter(input=scan, predicate=condition, scope="row", hidden=True), "hidden")
    through = (
        _bound(
            measures=[AMOUNT],
            dimensions=[Dimension(table="dw.users", column="signup_on", label="가입")],
        )
        .dimensions[0]
        .column.via
    )
    repeated = replace(through[0], evidence=JoinEvidence("N:1", 1.0, False, True))
    refuses(lambda: JoinN1(input=scan, via=(repeated,)), "one row per key")
    assert JoinN1(input=scan, via=through).via == through


def test_what_a_plan_consumed_is_every_source_its_nodes_and_parts_carry():
    scan = Scan(table=ORDERS, days=NOT_SNAPSHOT, source=frozenset({"period"}))
    key = GrainKey(
        name="d0",
        label="월",
        column=ORDERED.time,
        grain="month",
        dimension=0,
        source=frozenset({"dimensions[0]"}),
    )
    measure = TimedAgg(
        name="m0", measure=ORDERED, time_dim=ORDERED.time, source=frozenset({"measures[0]"})
    )
    grouped = Aggregate(input=scan, grain=(key,), measures=(measure,))
    shown = Project(
        input=grouped,
        outputs=(Output(name="d0", label="월", sql_type="DATE", value="d0"),),
    )
    top = Limit(
        input=Sort(input=shown, keys=TotalOrder((SortKey("d0"),), ("d0",))),
        n=3,
        source=frozenset({"top"}),
    )
    assert consumed(top) == {"period", "dimensions[0]", "measures[0]", "top"}
