"""A figure's own date, where a question names another: a trend over one date of a table
beside a figure counted by another, the date a question's period is named on, run on rows.

Orders are placed and shipped on different days (test_query_semantics.TRADE): o1 ordered
06-28 shipped 07-02 (10), o2 07-03 / 07-05 (20), o3 07-30 / 08-02 (40), o4 06-20 / 07-09
(80). The amount ordered is counted by ordered_on, the shipments by shipped_on.
"""

import sys
from datetime import date
from pathlib import Path

import pytest

from core.knowledge.model import MetricKnowledge
from core.query.plan import PlanRefusal
from core.query.spec import (
    ColumnRef,
    Condition,
    Derived,
    Dimension,
    Measure,
    Period,
    QuerySpec,
)

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import (
    JULY,
    ORDERED,
    ORDERS,
    SHIPPED,
    TRADE,
    TRADE_ROWS,
    column,
    compiled,
    join,
    run,
    snapshot,
    table,
)

JUNE_JULY = Period(start=date(2026, 6, 1), end=date(2026, 7, 31))
ON_SHIPPED = JULY.model_copy(update={"column": ColumnRef(table="dw.orders", column="shipped_on")})
BOTH = [
    Measure(metric="dw.orders.ordered", label="주문액"),
    Measure(metric="dw.orders.shipped", label="출고 건수"),
]


def by_month(column_name, table_id="dw.orders"):
    return Dimension(table=table_id, column=column_name, label="월", time_grain="month")


def monthly(snap, spec, rows):
    """The rows with their month as its day: figures met on a month carry it as text."""
    return [(str(row[0])[:10], *row[1:]) for row in run(snap, spec, rows)]


@pytest.mark.parametrize("along", ["ordered_on", "shipped_on"])
def test_two_figures_of_one_table_by_month_are_each_bucketed_by_their_own_date(along):
    spec = QuerySpec(answerable=True, measures=BOTH, period=JULY, dimensions=[by_month(along)])
    # July: ordered o2 + o3 = 60; shipped o1, o2, o4 = 3. Nothing outside July.
    assert monthly(TRADE, spec, TRADE_ROWS) == [("2026-07-01", 60.0, 3)]
    notes = [n.code for n in compiled(TRADE, spec).notes]
    assert "measure.bucket_on" in notes


def test_two_figures_by_month_over_two_months_count_a_month_without_shipments_as_zero():
    spec = QuerySpec(
        answerable=True, measures=BOTH, period=JUNE_JULY, dimensions=[by_month("ordered_on")]
    )
    # June: ordered o1 + o4 = 90, shipped none; July: ordered 60, shipped 3.
    assert monthly(TRADE, spec, TRADE_ROWS) == [("2026-06-01", 90.0, 0), ("2026-07-01", 60.0, 3)]


def test_one_figure_by_another_date_of_its_table_is_bucketed_by_its_own():
    spec = QuerySpec(
        answerable=True, measures=[BOTH[1]], period=JULY, dimensions=[by_month("ordered_on")]
    )
    assert monthly(TRADE, spec, TRADE_ROWS) == [("2026-07-01", 3)]
    whole = spec.model_copy(update={"period": None})
    # Every shipment: July o1, o2, o4; August o3.
    assert monthly(TRADE, whole, TRADE_ROWS) == [("2026-07-01", 3), ("2026-08-01", 1)]


def test_a_ratio_of_two_figures_by_month_divides_the_figures_of_their_own_dates():
    ratio = Measure(label="출고당 주문액", derive=Derived(op="ratio", of=0, other=1))
    spec = QuerySpec(
        answerable=True,
        measures=[*BOTH, ratio],
        period=JULY,
        dimensions=[by_month("ordered_on")],
    )
    # July: 60 / 3.
    assert monthly(TRADE, spec, TRADE_ROWS) == [("2026-07-01", 60.0, 3, 20.0)]


PER_SHIPMENT = MetricKnowledge(
    id="dw.orders.per_shipment",
    name="per_shipment",
    label="출고당 주문액",
    table="dw.orders",
    aggregation="sum",
    target_column="amt",
    time_column="ordered_on",
    divide_by="dw.orders.shipped",
)
PER = Measure(metric="dw.orders.per_shipment", label="출고당 주문액")


def test_a_metric_divided_by_one_of_another_date_divides_each_by_its_own_date():
    snap = snapshot([ORDERS], metrics=[ORDERED, SHIPPED, PER_SHIPMENT])
    spec = QuerySpec(
        answerable=True, measures=[PER], period=JULY, dimensions=[by_month("ordered_on")]
    )
    assert monthly(snap, spec, TRADE_ROWS) == [("2026-07-01", 20.0)]
    # Without a trend: July's orders (o2 + o3 = 60) over July's shipments (o1, o2, o4).
    alone = spec.model_copy(update={"dimensions": []})
    assert run(snap, alone, TRADE_ROWS) == [(20.0,)]
    beside = alone.model_copy(update={"measures": [PER, BOTH[1]]})
    assert run(snap, beside, TRADE_ROWS) == [(20.0, 3)]


def test_a_metric_divided_by_one_of_another_date_by_country_divides_each_by_its_own_date():
    orders = table(
        "dw.orders",
        [
            column("order_id", "string", "identifier"),
            column("country_cd", "string", "code"),
            column("ordered_on", "date", "time"),
            column("shipped_on", "date", "time"),
            column("amt", "double", "measure"),
        ],
    )
    snap = snapshot([orders], metrics=[ORDERED, SHIPPED, PER_SHIPMENT])
    rows = {
        "dw.orders": [
            ("o1", "KR", date(2026, 6, 28), date(2026, 7, 2), 10.0),
            ("o2", "KR", date(2026, 7, 3), date(2026, 7, 5), 20.0),
            ("o3", "JP", date(2026, 7, 30), date(2026, 8, 2), 40.0),
            ("o4", "JP", date(2026, 6, 20), date(2026, 7, 9), 80.0),
            ("o5", "JP", date(2026, 7, 15), date(2026, 8, 5), 60.0),
        ]
    }
    spec = QuerySpec(
        answerable=True,
        measures=[PER],
        period=JULY,
        dimensions=[Dimension(table="dw.orders", column="country_cd", label="국가")],
    )
    # KR: ordered in July o2 = 20, shipped in July o1, o2 = 2 -> 10.
    # JP: ordered in July o3 + o5 = 100, shipped in July o4 = 1 -> 100.
    assert sorted(run(snap, spec, rows)) == [("JP", 100.0), ("KR", 10.0)]


def test_the_month_before_of_a_figure_of_its_own_date_is_its_own_month_before():
    previous = Measure(label="지난달 출고", derive=Derived(op="previous", of=1))
    spec = QuerySpec(
        answerable=True,
        measures=[*BOTH, previous],
        period=Period(start=date(2026, 7, 1), end=date(2026, 8, 31)),
        dimensions=[by_month("ordered_on")],
    )
    # Shipped: June 0, July 3, August 1 (o3). Ordered: July 60, August none (0 on the
    # calendar a figure read back is read over).
    assert monthly(TRADE, spec, TRADE_ROWS) == [
        ("2026-07-01", 60.0, 3, 0),
        ("2026-08-01", 0.0, 1, 3),
    ]


def test_a_count_whose_period_is_named_on_one_date_keeps_the_breakdown_s_own_date():
    # No metric decides the count's date: the question names its period's and its
    # breakdown's. Orders shipped in July (o1, o2, o4) by the month they were ordered.
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.orders", aggregation="count", label="건수")],
        period=ON_SHIPPED,
        dimensions=[by_month("ordered_on")],
    )
    assert monthly(TRADE, spec, TRADE_ROWS) == [("2026-06-01", 2), ("2026-07-01", 1)]


RETURNS = table(
    "dw.returns", [column("ret_id", "string", "identifier"), column("returned_on", "date", "time")]
)
RETURNED = snapshot([ORDERS, RETURNS], metrics=[ORDERED, SHIPPED])
RETURNED_ROWS = {
    **TRADE_ROWS,
    "dw.returns": [
        ("r1", date(2026, 6, 30)),
        ("r2", date(2026, 7, 10)),
        ("r3", date(2026, 7, 31)),
        ("r4", date(2026, 8, 1)),
    ],
}
COUNTS = [
    Measure(table="dw.orders", aggregation="count", label="주문 건수"),
    Measure(table="dw.returns", aggregation="count", label="반품 건수"),
]


@pytest.mark.parametrize(
    "along",
    [by_month("returned_on", "dw.returns"), by_month("shipped_on")],
    ids=["returned_on", "shipped_on"],
)
def test_two_tables_by_month_read_each_along_the_date_its_period_is_named_on(along):
    spec = QuerySpec(answerable=True, measures=COUNTS, period=ON_SHIPPED, dimensions=[along])
    # Orders shipped in July: o1, o2, o4; returns in July: r2, r3.
    assert monthly(RETURNED, spec, RETURNED_ROWS) == [("2026-07-01", 3, 2)]


def test_two_tables_by_month_ask_which_date_a_table_of_several_is_read_along():
    spec = QuerySpec(
        answerable=True,
        measures=COUNTS,
        period=JULY,
        dimensions=[by_month("returned_on", "dw.returns")],
    )
    with pytest.raises(PlanRefusal) as refused:
        compiled(RETURNED, spec)
    assert refused.value.code == "time.ambiguous"
    assert refused.value.params["candidates"] == "ordered_on, shipped_on"


def test_a_ratio_of_two_tables_by_month_divides_the_figures_of_their_own_dates():
    ratio = Measure(label="반품률", derive=Derived(op="ratio", of=1, other=0))
    spec = QuerySpec(
        answerable=True,
        measures=[*COUNTS, ratio],
        period=ON_SHIPPED,
        dimensions=[by_month("returned_on", "dw.returns")],
    )
    assert monthly(RETURNED, spec, RETURNED_ROWS) == [("2026-07-01", 3, 2, round(2 / 3, 6))]


def test_a_period_named_on_a_column_that_is_not_a_date_is_refused():
    spec = QuerySpec(
        answerable=True,
        measures=[COUNTS[0]],
        period=JULY.model_copy(update={"column": ColumnRef(table="dw.orders", column="amt")}),
    )
    with pytest.raises(PlanRefusal) as refused:
        compiled(TRADE, spec)
    assert refused.value.code == "period.column_not_time"
    assert refused.value.params["dates"] == "ordered_on, shipped_on"


def test_a_period_named_on_a_parent_s_date_is_of_the_rows_whose_parent_is_dated_in_it():
    """Definition table period.parent. It was refused, the condition on that date named in its
    place: the two are one question (test_plan_period_of_parent)."""
    orders = table(
        "dw.orders2",
        [
            column("order_id", "string", "identifier"),
            column("guid", "string", "identifier"),
            column("ordered_on", "date", "time"),
            column("amt", "double", "measure"),
        ],
    )
    users = table(
        "dw.users",
        [column("guid", "string", "identifier"), column("signup_on", "date", "time")],
        role="dimension",
    )
    snap = snapshot([orders, users], joins=[join("dw.orders2", "dw.users", ("guid", "guid"))])
    rows = {
        "dw.orders2": [
            ("o1", "u1", date(2026, 7, 5), 10.0),
            ("o2", "u2", date(2026, 7, 6), 20.0),
            ("o3", "u1", date(2026, 8, 1), 40.0),
        ],
        "dw.users": [("u1", date(2026, 7, 1)), ("u2", date(2026, 5, 1))],
    }
    amount = Measure(table="dw.orders2", column="amt", aggregation="sum", label="금액")
    named = QuerySpec(
        answerable=True,
        measures=[amount],
        period=JULY.model_copy(update={"column": ColumnRef(table="dw.users", column="signup_on")}),
    )
    # u1's orders, o1 + o3.
    assert run(snap, named, rows) == [(50.0,)]
    # A date the counted rows do not refer to: the users have orders, and none is theirs alone.
    people = Measure(table="dw.users", aggregation="count", label="가입자")
    of_orders = QuerySpec(
        answerable=True,
        measures=[people],
        period=JULY.model_copy(
            update={"column": ColumnRef(table="dw.orders2", column="ordered_on")}
        ),
    )
    with pytest.raises(PlanRefusal) as refused:
        compiled(snap, of_orders)
    assert refused.value.code == "period.column_elsewhere"
    assert refused.value.params["column"] == "dw.orders2.ordered_on"
    # The person is told it by its label, never by a table's id.
    assert refused.value.params["column_label"] == "ordered_on"
    labelled = snap.model_copy(
        update={
            "tables": [
                t.model_copy(
                    update={
                        "columns": [c.model_copy(update={"label": "주문일"}) for c in t.columns]
                    }
                )
                for t in snap.tables
            ]
        }
    )
    with pytest.raises(PlanRefusal) as refused:
        compiled(labelled, of_orders)
    assert refused.value.params["column_label"] == "주문일"
    # The same question said as a condition on the parent's date.
    signed_up = QuerySpec(
        answerable=True,
        measures=[amount],
        filters=[
            Condition(
                table="dw.users",
                column="signup_on",
                op="between",
                value=["2026-07-01", "2026-07-31"],
            )
        ],
    )
    assert run(snap, signed_up, rows) == [(50.0,)]


AMOUNT = Measure(metric="dw.orders.ordered", label="주문액")


@pytest.mark.parametrize(
    "knowledge, measures",
    [
        (TRADE, [AMOUNT]),
        (TRADE, BOTH),
        # Beside another table's figure (a drill-across): the orders' part is the metric's.
        (RETURNED, [AMOUNT, COUNTS[1]]),
    ],
    ids=["alone", "beside its table's other", "beside another table's"],
)
def test_a_period_named_on_a_date_a_metric_does_not_count_by_is_refused(knowledge, measures):
    spec = QuerySpec(answerable=True, measures=measures, period=ON_SHIPPED)
    with pytest.raises(PlanRefusal) as refused:
        compiled(knowledge, spec)
    said = str(refused.value)
    assert "주문액" in said and "ordered_on" in said and "shipped_on" in said
    # Either way it names is answered: by the metric's own date, or by the one named.
    own = spec.model_copy(update={"measures": [AMOUNT], "period": JULY})
    assert run(TRADE, own, TRADE_ROWS) == [(60.0,)]
    shipped = own.model_copy(
        update={
            "period": None,
            "filters": [
                Condition(
                    table="dw.orders",
                    column="shipped_on",
                    op="between",
                    value=["2026-07-01", "2026-07-31"],
                )
            ],
        }
    )
    assert run(TRADE, shipped, TRADE_ROWS) == [(110.0,)]


def test_a_period_named_on_the_date_a_metric_counts_by_is_its_own():
    shipments = QuerySpec(answerable=True, measures=[BOTH[1]], period=ON_SHIPPED)
    assert run(TRADE, shipments, TRADE_ROWS) == [(3,)]


def test_a_figure_by_two_of_its_dates_is_grouped_by_them_without_a_calendar():
    # Which of two dates the count is on is not the breakdown's order (§2.1): neither
    # bucket is the figure's own, and the rows are the groups they hold.
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.orders", aggregation="count", label="건수")],
        dimensions=[by_month("ordered_on"), by_month("shipped_on")],
    )
    assert sorted(run(TRADE, spec, TRADE_ROWS)) == [
        (date(2026, 6, 1), date(2026, 7, 1), 2),
        (date(2026, 7, 1), date(2026, 7, 1), 1),
        (date(2026, 7, 1), date(2026, 8, 1), 1),
    ]


BUYERS = table(
    "dw.buyers",
    [column("buyer", "string", "identifier"), column("joined_on", "date", "time")],
    role="dimension",
    key_columns=["buyer"],
    key_verified=True,
)
BOUGHT = table(
    "dw.bought",
    [
        column("buyer", "string", "identifier"),
        column("paid_on", "date", "time"),
        column("sent_on", "date", "time"),
    ],
)
BUYING = snapshot([BUYERS, BOUGHT], [join("dw.bought", "dw.buyers", ("buyer", "buyer"))])


def test_a_figure_of_two_dates_by_a_parent_s_date_is_answered_by_the_parent_s_months():
    # The count's own date is not decided (two, none named), and no period asks it: the
    # parent's month groups the rows, a calendar of no figure's date.
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.bought", aggregation="count", label="건수")],
        dimensions=[
            Dimension(table="dw.buyers", column="joined_on", label="가입월", time_grain="month")
        ],
    )
    rows = {
        "dw.buyers": [("b1", date(2026, 5, 3)), ("b2", date(2026, 7, 9))],
        "dw.bought": [
            ("b1", date(2026, 7, 1), date(2026, 7, 2)),
            ("b2", date(2026, 7, 10), None),
        ],
    }
    assert run(BUYING, spec, rows) == [(date(2026, 5, 1), 1), (date(2026, 7, 1), 1)]
