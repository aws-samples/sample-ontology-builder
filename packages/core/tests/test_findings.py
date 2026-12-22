"""What the analysis found of a table, a column and a metric is in the SQL writer's catalog beside
it (query/findings.py): asked for alone, and always where that writer may look at the data; the
first thing cut from a catalog past its size; and nothing of it, nor a word about it, is sent
where it is not asked for."""

import json

import pytest
from test_explore import (
    INSPECT,
    PAYMENTS,
    QUESTION,
    TODAY,
    Engine,
    Writer,
    called,
    column,
    record,
    results,
    table,
)
from test_explore import knowing as snapshot_of

from core.analysis.interpret import EmptyMeaning, Outcomes
from core.knowledge.model import MetricKnowledge
from core.query import trim
from core.query.direct import answer_directly, catalog, fitted_catalog
from core.query.explore import Explore
from core.query.findings import SHOWN, rules
from core.query.linking import Linked, linked

COUNTED = "SELECT COUNT(order_no) AS n FROM shop.orders"


def metric(name, **given):
    return MetricKnowledge(
        **{
            "id": f"shop.payments.{name}",
            "name": name,
            "label": name,
            "table": "shop.payments",
            "aggregation": "sum",
            "target_column": "paid",
            "time_column": None,
            **given,
        }
    )


TABLES = [
    table(
        "orders",
        [
            column("order_no", "bigint", label="Order", description="Order."),
            column("weight", label="Weight", description="Padded to 12 characters, in grams."),
            column("made_on", "date", label="Made", time_sense="occurred"),
            column("kept_on", "date", label="Kept", time_sense="record_keeping"),
        ],
        label="Orders",
        description="Orders",
        grain="one row per order and warehouse",
    ),
    table(
        "payments",
        [
            column("order_no", "bigint"),
            column("paid", "bigint", unit="cents"),
            column(
                "returned_at",
                empty_means=EmptyMeaning(rows="payments kept", count_label="kept payments"),
            ),
            column(
                "state",
                outcomes=[Outcomes(operation="charge", success=["OK"], failure=["NO", "LATE"])],
            ),
        ],
        description="One card or bank payment of an order.",
    ),
]
KNOWN = snapshot_of(
    tables=TABLES,
    metrics=[
        metric("paid_total", description="Money paid", unknowns=["mixed currencies", "b", "c", "d"])
    ],
)


def shown(**given):
    return catalog(KNOWN, **given)


def of(entries, name):
    [found] = [e for e in entries if name in (e.get("name"), e.get("table"), e.get("label"))]
    return found


def ask(writer, snapshot=KNOWN, **given):
    return answer_directly(
        QUESTION, snapshot, client=writer, model_id="m", run_sql=Engine(), today=TODAY, **given
    )


def test_each_is_said_beside_what_it_is_of():
    orders, payments = (
        of(shown(findings=True)["tables"], f"shop.{n}") for n in ("orders", "payments")
    )
    assert orders["grain"] == "one row per order and warehouse"
    assert payments["description"] == "One card or bank payment of an order."
    assert of(orders["columns"], "weight")["description"] == "Padded to 12 characters, in grams."
    assert of(payments["columns"], "paid")["unit"] == "cents"
    assert of(payments["columns"], "returned_at")["empty"] == "payments kept"
    assert of(payments["columns"], "state")["outcomes"] == [
        {"operation": "charge", "success": ["OK"], "failure": ["NO", "LATE"]}
    ]
    # When the row was written, not when the order was made: only the first needs saying.
    assert of(orders["columns"], "kept_on")["moment"] == "record_keeping"
    assert "moment" not in of(orders["columns"], "made_on")
    [total] = shown(findings=True)["metrics"]
    assert total["description"] == "Money paid"
    assert total["unsettled"] == ["mixed currencies", "b", "c"]


def test_a_description_that_only_repeats_the_label_is_left_out():
    orders = of(shown(findings=True)["tables"], "shop.orders")
    assert "description" not in orders
    assert "description" not in of(orders["columns"], "order_no")


def test_a_long_description_is_cut():
    long = snapshot_of(tables=[table("orders", [column("memo", description="x" * 2 * SHOWN)])])
    [orders] = catalog(long, findings=True)["tables"]
    assert orders["columns"][0]["description"] == "x" * SHOWN


def test_what_is_beside_them_already_stays_as_it_was():
    """Taken away again, the catalog is the one without them, in the same order."""
    whole, plain = shown(findings=True), shown()
    said = {"grain", "description", "unit", "moment", "empty", "outcomes", "unsettled"}

    def without(entry):
        return {k: v for k, v in entry.items() if k not in said}

    for t in whole["tables"]:
        t["columns"] = [without(c) for c in t["columns"]]
    whole["tables"] = [without(t) for t in whole["tables"]]
    whole["metrics"] = [without(m) for m in whole["metrics"]]
    assert json.dumps(whole) == json.dumps(plain)


def test_none_of_it_is_sent_where_it_is_not_asked_for():
    writer = Writer([record(COUNTED)])
    ask(writer)
    system = json.dumps(writer.sent[0]["system"], ensure_ascii=False)
    assert "Padded to 12" not in system and "one row per order and warehouse" not in system
    assert rules()[:60] not in writer.sent[0]["system"][0]["text"]


@pytest.mark.parametrize("given", [{}, {"explore": Explore()}])
def test_a_writer_told_of_them_is_told_what_they_are(given):
    writer = Writer([record(COUNTED)])
    got = ask(writer, findings=True, **given)
    [request] = writer.sent
    assert got.status == "answered"
    assert rules() in request["system"][0]["text"]
    assert "Padded to 12 characters, in grams." in json.dumps(request["system"])
    # The rules it always had come first, as they were.
    alone = Writer([record(COUNTED)])
    ask(alone)
    assert request["system"][0]["text"].startswith(alone.sent[0]["system"][0]["text"].rstrip())


def test_past_the_target_they_are_the_first_thing_taken_out(monkeypatch):
    plain, whole = fitted_catalog(KNOWN), fitted_catalog(KNOWN, findings=True)
    assert len(whole.text) > len(plain.text) and whole.dropped == ()
    from core.query.direct import BLOCK, _system, tool_spec

    around = (
        _system(KNOWN, "", None, True) + BLOCK["text"] + json.dumps(tool_spec(), ensure_ascii=False)
    )
    monkeypatch.setattr(trim, "TARGET_TOKENS", trim.estimated_tokens(around + plain.text))
    cut = fitted_catalog(KNOWN, findings=True)
    assert cut.dropped == ("findings",) and cut.text == plain.text


def test_a_table_opened_from_the_knowledge_is_opened_with_them():
    lines = [["shop.orders", "Orders"], [PAYMENTS, "Payments"]]
    about = Linked(tables=frozenset({"shop.orders"}), tier0=lines, most=1, question=QUESTION)
    writer = Writer([called(INSPECT, "i", tables=[PAYMENTS])], [record(COUNTED)])
    ask(writer, linked(KNOWN, about), explore=Explore(), findings=True)
    [(_, failed, said)] = results(writer.sent[1])
    [payments] = json.loads(said)["tables"]
    assert not failed and payments["description"] == "One card or bank payment of an order."
