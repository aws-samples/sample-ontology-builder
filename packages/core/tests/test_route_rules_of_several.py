"""A document's rule of the relation a thing of some rows is read through (route_rules.py) beside
rows that hold several of that thing themselves: a shipment has the depot it leaves from and the one
it goes to, beside the one its order was taken at. A rule of the last says nothing of the others.

2026-12-29: the depots the shipments went to, asked by code and name with every depot shown, were
read by the code of the depot that took the order beside the name of the one they went to, and no
list of every depot could be made of a breakdown by two. Made-up tables only."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.knowledge.model import Concept, ConceptBinding
from core.query.plan import compile_plan
from core.query.route_rules import routed
from core.query.spec import QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _ran, column, join, loaded, snapshot, table


def key(table_id: str, name: str, *more, **extra):
    return table(
        table_id,
        [column(name, "bigint", "identifier"), *more],
        key_columns=[name],
        key_verified=True,
        **extra,
    )


SHIPMENT = key(
    "d.shipment",
    "shipment_id",
    column("order_id", "bigint", "identifier"),
    column("truck_id", "bigint", "identifier"),
    column("from_depot", "bigint", "identifier"),
    column("to_depot", "bigint", "identifier"),
    column("from_dock", "bigint", "identifier"),
)
ORDER = key("d.orders", "order_id", column("taken_at", "bigint", "identifier"))
TRUCK = key("d.truck", "truck_id", column("kept_at", "bigint", "identifier"), role="dimension")
DEPOT = key("d.depot", "depot_id", column("name", "varchar", "attribute"), role="dimension")


def to(child: str, name: str, parent: str, key_: str):
    """The join a table names another by with this column of its own."""
    found = join(child, parent, (name, key_))
    return found.model_copy(update={"id": f"{child}.{name}", "parent_unique": True})


OF_ORDER = to("d.shipment", "order_id", "d.orders", "order_id")
OF_TRUCK = to("d.shipment", "truck_id", "d.truck", "truck_id")
FROM = to("d.shipment", "from_depot", "d.depot", "depot_id")
TO = to("d.shipment", "to_depot", "d.depot", "depot_id")
TAKEN = to("d.orders", "taken_at", "d.depot", "depot_id")
KEPT = to("d.truck", "kept_at", "d.depot", "depot_id")


def known(*held: str, order=ORDER, joins=()):
    """The tables, the concept of a depot held by `held` columns of a shipment, and a document's
    rule: a shipment is the depot's that took its order."""
    of = [("d.shipment", name) for name in held]
    of += [("d.orders", c.name) for c in order.columns if c.name.endswith("_at")]
    of += [("d.truck", "kept_at"), ("d.depot", "depot_id")]
    depot = Concept(
        name="depot",
        label="Depot",
        bindings=[ConceptBinding(table=t, columns=[c], identity=t == "d.depot") for t, c in of],
    )
    all_joins = [OF_ORDER, OF_TRUCK, FROM, TO, TAKEN, KEPT, *joins]
    made = snapshot([SHIPMENT, order, TRUCK, DEPOT], all_joins)
    made = made.model_copy(update={"concepts": [depot]})
    rule = {
        "rows": "d.shipment", "table": "d.orders", "column": "taken_at", "name": "depot in charge",
        "via": [OF_ORDER.id], "concept": "depot",
    }  # fmt: skip
    made._document_definitions = [
        SimpleNamespace(
            usable=True,
            structure={"mapped": True, "reads": [rule]},
            document_name="Handbook",
            document_id="handbook",
        )
    ]
    return made


ROWS = {
    # Order 1 was taken at depot 1, order 2 at depot 2. What goes where is another matter.
    "d.shipment": [
        (1, 1, 1, 1, 2, 7),
        (2, 1, 1, 1, 2, 7),
        (3, 2, 2, 2, 1, 8),
        (4, 2, 2, 3, 2, 8),
    ],
    "d.orders": [(1, 1), (2, 2)],
    "d.truck": [(1, 3), (2, 3)],
    "d.depot": [(1, "North"), (2, "South"), (3, "East")],
}


def of(table_id: str, name: str, *via: str, label: str = "depot", **more) -> dict:
    return {"table": table_id, "column": name, "via": list(via), "label": label, **more}


def asked(*by: dict, **more) -> QuerySpec:
    shipments = {"table": "d.shipment", "aggregation": "count", "label": "shipments"}
    return QuerySpec.model_validate(
        {"answerable": True, "measures": [shipments], "dimensions": list(by), **more}
    )


def counted(knowledge, spec: QuerySpec, held=ROWS) -> tuple[list[tuple], list[str]]:
    """The answer of a question read by the rule where it is of it, and what is said of that."""
    spec, notes = routed(knowledge, spec)
    rows = _ran(loaded(knowledge, held), compile_plan(knowledge, spec).sql)
    return sorted(rows), [n.code for n in notes]


@pytest.mark.parametrize(
    ("name", "way", "there"),
    [
        ("to_depot", TO, [("East", 0), ("North", 1), ("South", 3)]),
        ("from_depot", FROM, [("East", 1), ("North", 2), ("South", 1)]),
    ],
)
def test_one_of_several_depots_the_rows_hold_is_left_beside_a_rule_of_another(name, way, there):
    """By the depot's own key and name, by way of the shipment's column: every depot is shown."""
    both = [of("d.depot", "depot_id", way.id, fill=True), of("d.depot", "name", way.id, label="n")]
    rows, said = counted(known("from_depot", "to_depot"), asked(*both))
    assert sorted((called, n) for _, called, n in rows) == there and said == []
    # And by the column itself.
    held, said = counted(known("from_depot", "to_depot"), asked(of("d.shipment", name)))
    numbers = {"North": 1, "South": 2, "East": 3}
    assert held == sorted((numbers[called], n) for called, n in there if n)
    assert said == []


def test_a_condition_on_one_of_them_is_left_too():
    of_one = {"table": "d.shipment", "column": "to_depot", "op": "=", "value": "2"}
    assert counted(known("from_depot", "to_depot"), asked(filters=[of_one])) == ([(3,)], [])


def test_the_one_depot_the_rows_hold_is_read_as_the_rule_says():
    """A shipment that held one alone would be the depot's the document says it is."""
    by = asked(of("d.shipment", "to_depot"))
    assert counted(known("to_depot"), by) == ([(1, 2), (2, 2)], ["document.route"])


def test_another_column_of_the_rows_that_is_of_no_depot_makes_them_no_more():
    """The dock is none: two columns of a depot are counted, not two of the rows."""
    knowledge = known("to_depot")
    dock = Concept(
        name="dock",
        label="Dock",
        bindings=[ConceptBinding(table="d.shipment", columns=["from_dock"], identity=False)],
    )
    knowledge = knowledge.model_copy(update={"concepts": [*knowledge.concepts, dock]})
    knowledge._document_definitions = known("to_depot")._document_definitions
    by = asked(of("d.shipment", "to_depot"))
    assert counted(knowledge, by) == ([(1, 2), (2, 2)], ["document.route"])


def test_a_depot_of_what_the_rows_refer_to_is_still_read_as_the_rule_says():
    """The truck's own depot is none of those the shipment holds, whatever it holds of its own."""
    by = asked(of("d.truck", "kept_at", OF_TRUCK.id))
    ruled = ([(1, 2), (2, 2)], ["document.route"])
    assert counted(known("from_depot", "to_depot"), by) == ruled
    by_key = asked(of("d.depot", "depot_id", OF_TRUCK.id, KEPT.id))
    assert counted(known("from_depot", "to_depot"), by_key) == ruled


def test_another_depot_of_the_order_is_still_read_as_the_rule_says():
    """Two that the order has are none of the shipment's own, which the rule may be apart from."""
    order = key(
        "d.orders",
        "order_id",
        *(column(n, "bigint", "identifier") for n in ("taken_at", "paid_at")),
    )
    paid = to("d.orders", "paid_at", "d.depot", "depot_id")
    rows = ROWS | {"d.orders": [(1, 1, 3), (2, 2, 3)]}
    by = asked(of("d.orders", "paid_at", OF_ORDER.id))
    knowledge = known("from_depot", "to_depot", order=order, joins=[paid])
    assert counted(knowledge, by, rows) == ([(1, 2), (2, 2)], ["document.route"])


def test_the_rule_s_own_depot_is_still_the_rule_s():
    by = asked(of("d.orders", "taken_at", OF_ORDER.id))
    rows, said = counted(known("from_depot", "to_depot"), by)
    assert rows == [(1, 2), (2, 2)] and said in ([], ["document.route"])


def test_two_of_them_side_by_side_are_two_as_they_were():
    both = asked(of("d.shipment", "from_depot", label="from"), of("d.shipment", "to_depot"))
    rows, said = counted(known("from_depot", "to_depot"), both)
    assert rows == [(1, 2, 2), (2, 1, 1), (3, 2, 1)] and said == []
