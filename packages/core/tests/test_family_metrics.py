"""One metric contract for a family's members (analysis/family_metrics.py). Synthetic
tables only: three regions' copies of one template, and a table of its own."""

from datetime import UTC, datetime

from core.analysis.family_metrics import align_family_metrics
from core.analysis.interpret import (
    ColumnMeaning,
    Concept,
    InterpretationResult,
    Metric,
    TableInterpretation,
)
from core.sources.catalog import Catalog, Column, Table

TEMPLATE = [
    Column(name="order_id", type="string"),
    Column(name="created_at", type="timestamp"),
    Column(name="updated_at", type="timestamp"),
    Column(name="amount", type="double"),
    *(Column(name=f"attr_{i}", type="string") for i in range(16)),
]


def table(name, extra=()):
    return Table(database="d", name=name, columns=[*TEMPLATE, *extra])


def metric(name, time_column="created_at", aggregation="count_distinct", target="order_id", **more):
    return Metric(
        name=name,
        label=name,
        description="",
        aggregation=aggregation,
        target_column=target,
        time_column=time_column,
        **more,
    )


def interpreted(name, *metrics, role="event"):
    return InterpretationResult(
        database="d",
        table=name,
        status="interpreted",
        interpretation=TableInterpretation(
            description="",
            role=role,
            grain="주문 하나",
            grain_columns=["order_id"],
            concepts=[Concept(name="order", label="주문", identifier_columns=["order_id"])],
            columns=[
                ColumnMeaning(column="order_id", label="주문", description="", role="identifier")
            ],
            metrics=list(metrics),
        ),
    )


def catalog(*tables):
    return Catalog(captured_at=datetime.now(UTC), databases=["d"], tables=list(tables))


def metrics_of(results, table_id):
    meaning = results[table_id].interpretation
    return {m.name: m for m in meaning.metrics}


def test_a_familys_members_get_one_metric_set_and_one_time_column_each():
    tables = catalog(
        table("orders_a", [Column(name="bonus", type="double")]),
        table("orders_b"),
        table("orders_c"),
    )
    results = align_family_metrics(
        tables,
        {
            "d.orders_a": interpreted(
                "orders_a",
                metric("orders"),
                metric("revenue", aggregation="sum", target="amount"),
                metric("bonus_total", aggregation="sum", target="bonus"),
            ),
            # One member read the count on another time column.
            "d.orders_b": interpreted("orders_b", metric("orders", time_column="updated_at")),
            "d.orders_c": interpreted("orders_c", metric("orders")),
        },
    )
    for member in ("d.orders_a", "d.orders_b", "d.orders_c"):
        held = metrics_of(results, member)
        # The time column most members chose; the revenue every member's columns hold.
        assert held["orders"].time_column == "created_at", member
        assert held["revenue"].target_column == "amount", member
    # A metric of a column only one member has stays that member's.
    assert "bonus_total" in metrics_of(results, "d.orders_a")
    assert "bonus_total" not in metrics_of(results, "d.orders_b")
    # The member's own metrics first, as listed; those carried after.
    assert list(metrics_of(results, "d.orders_b")) == ["orders", "revenue"]


def test_a_tie_takes_the_first_members_time_column():
    tables = catalog(table("orders_a"), table("orders_b"))
    results = align_family_metrics(
        tables,
        {
            "d.orders_a": interpreted("orders_a", metric("orders", time_column="updated_at")),
            "d.orders_b": interpreted("orders_b", metric("orders")),
        },
    )
    assert metrics_of(results, "d.orders_b")["orders"].time_column == "updated_at"


def test_one_definition_under_another_name_is_not_carried_twice():
    tables = catalog(table("orders_a"), table("orders_b"))
    results = align_family_metrics(
        tables,
        {
            "d.orders_a": interpreted("orders_a", metric("orders")),
            "d.orders_b": interpreted("orders_b", metric("order_count")),
        },
    )
    assert list(metrics_of(results, "d.orders_a")) == ["orders"]
    assert list(metrics_of(results, "d.orders_b")) == ["order_count"]


def test_a_ratio_is_carried_only_with_its_denominator():
    tables = catalog(table("orders_a", [Column(name="bonus", type="double")]), table("orders_b"))
    results = align_family_metrics(
        tables,
        {
            "d.orders_a": interpreted(
                "orders_a",
                metric("bonus_total", aggregation="sum", target="bonus"),
                metric("revenue", aggregation="sum", target="amount"),
                metric(
                    "bonus_per_revenue", aggregation="sum", target="amount", divide_by="bonus_total"
                ),
            ),
            "d.orders_b": interpreted("orders_b", metric("orders")),
        },
    )
    assert set(metrics_of(results, "d.orders_b")) == {"orders", "revenue"}


def test_tables_of_no_family_or_another_role_are_as_they_were():
    alone = Table(database="d", name="other", columns=TEMPLATE[:6])
    tables = catalog(table("orders_a"), table("orders_b"), alone)
    given = {
        "d.orders_a": interpreted("orders_a", metric("orders")),
        # The same structure read as another role: not one family.
        "d.orders_b": interpreted(
            "orders_b", metric("revenue", aggregation="sum", target="amount"), role="snapshot"
        ),
        "d.other": interpreted("other", metric("orders", time_column="updated_at")),
        "d.failed": InterpretationResult(database="d", table="failed", status="failed"),
    }
    assert align_family_metrics(tables, given) == given
