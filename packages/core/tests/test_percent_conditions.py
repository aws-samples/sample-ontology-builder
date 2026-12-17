import pytest
from test_query_semantics import column, join, snapshot, table

from core.query.percent_conditions import holds_percentage
from core.query.spec import QuerySpec


@pytest.mark.parametrize(
    "change",
    [
        "none",
        "unit",
        "direction",
        "column",
        "population",
        "overlapping_name",
        "denominator",
        "ambiguous",
        "key",
    ],
)
def test_percentage_requires_the_same_counted_population_and_missing_value_condition(change):
    parent = table("sales.orders", [column("id", "string", "identifier")])
    child = table(
        "sales.status",
        [
            column("order_ref", "string", "identifier"),
            column("ship", "string", "attribute", description="Actual shipment date."),
            column(
                "note",
                "string",
                "attribute",
                description="Shipment date annotation."
                if change == "ambiguous"
                else "Delivery note.",
            ),
        ],
    )
    relation = join(child.id, parent.id, ("order_ref", "id")).model_copy(
        update={"parent_unique": change != "key"}
    )
    known = snapshot([parent, child], [relation])
    condition = {
        "table": child.id,
        "column": "note" if change == "column" else "ship",
        "op": "is not null",
    }
    numerator = {
        "aggregation": "count_distinct",
        "label": "Shipped",
        "table": child.id,
        "column": "order_ref",
        "filters": [condition],
    }
    denominator = {"label": "Orders", "aggregation": "count", "table": parent.id}
    if change == "denominator":
        denominator["filters"] = [{"table": parent.id, "column": "id", "op": "is not null"}]
    spec = QuerySpec.model_validate(
        {
            "answerable": True,
            "over": {
                "dimensions": [{"table": parent.id, "column": "id", "label": "Order"}],
                "measures": [
                    numerator,
                    denominator,
                    {"label": "Share", "derive": {"op": "ratio", "of": 0, "other": 1}},
                ],
                "compare": [
                    {
                        "measure": 2,
                        "op": "<" if change == "direction" else ">",
                        "value": 30 if change == "unit" else 0.3,
                    }
                ],
            },
        }
    )
    population = "receipts" if change == "population" else "orders"
    if change == "overlapping_name":
        population = "preorders"
    clause = f"More than 30% of {population} have a non-null shipment date."
    assert holds_percentage(known, spec, clause, 30) is (change == "none")
