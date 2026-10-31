"""Compact linked detail must not undo the cuts already recorded for that prompt."""

import json
from datetime import UTC, datetime

import pytest

from core.knowledge.model import CodeDomain, MetricKnowledge, TermKnowledge, TermRef
from core.query import direct, intent, sparql, trim
from core.query.context import estimated_tokens
from core.query.linking import Linked, linked, tier0
from core.query.prompt_knowledge import detail
from packages.core.tests.test_query_semantics import column, join, snapshot, table


def knowledge():
    orders = table(
        "d.orders",
        [
            column(
                "id",
                "string",
                "identifier",
                values=["obj-001"],
                synonyms=[f"identifier alias {index}" + "x" * 80 for index in range(30)],
            ),
            column("customer", "string", "identifier"),
            column("state", "string", "code", code_domain="states"),
            column("test_yn", "string", "code", excludes_rows_when="Y"),
            *[
                column(
                    f"noise{index}",
                    "string",
                    "attribute",
                    label=f"Unrelated metadata {index}" + "x" * 110,
                )
                for index in range(90)
            ],
        ],
        key_columns=["id"],
        key_verified=True,
    )
    customers = table(
        "d.customers",
        [column("customer", "string", "identifier")],
        key_columns=["customer"],
        key_verified=True,
    )
    known = snapshot(
        [orders, customers],
        [join(orders.id, customers.id, ("customer", "customer"))],
    )
    known.metrics = [
        MetricKnowledge(
            id="record_count",
            name="count",
            label="Record count",
            table=orders.id,
            aggregation="count",
            target_column=None,
            time_column=None,
            filters=[{"column": "state", "op": "=", "value": "A"}],
        )
    ]
    known.code_domains = [
        CodeDomain(
            id="states",
            table=orders.id,
            code_column="state",
            label_column=None,
            values={"A": "Ready", "B": "Waiting"},
        )
    ]
    known.terms = [
        TermKnowledge(
            term="our tenant",
            meaning="Default tenant",
            refers=[TermRef(table=orders.id, column="customer", values=["tenant-a"])],
            default_filter=True,
            source="synthetic",
            added_by="tester",
            added_at=datetime.now(UTC),
        )
    ]
    return known


@pytest.mark.parametrize("path", ["intent", "direct", "sparql"])
def test_compact_fallback_keeps_recorded_cuts_and_required_scope_fields(monkeypatch, path):
    known = knowledge()
    before = known.model_dump_json()
    question = "Ready records for obj-001"
    selected = {table.id for table in known.tables}
    kinds = (
        trim.TRIM_ORDER
        if path == "intent"
        else tuple(kind for kind in trim.TRIM_ORDER if kind != "alike")
    )
    monkeypatch.setattr(trim, "CODES_KEPT", 1)

    def render(shown, taken):
        if path == "intent":
            value = intent.catalog(shown, alike_grouped="alike" in taken)
        elif path == "direct":
            value = direct.catalog(shown)
        else:
            value = sparql.vocabulary(shown)
        return json.dumps(value, ensure_ascii=False)

    compact = detail(known, selected, question, compact=True)
    trimmed = compact
    full = detail(known, selected, question)
    for kind in kinds:
        step = trim._TAKEN[kind]
        if step is not None:
            trimmed, full = step(trimmed), step(full)
    prefix = "TABLES " + json.dumps(tier0(known), ensure_ascii=False) + trim._LINKED
    target = estimated_tokens(prefix + render(trimmed, frozenset(kinds)))
    assert estimated_tokens(prefix + render(compact, frozenset(kinds))) > target
    assert estimated_tokens(prefix + render(full, frozenset(kinds))) > target
    monkeypatch.setattr(trim, "TARGET_TOKENS", target)
    observed = []

    def record(shown, taken):
        observed.append(shown)
        return render(shown, taken)

    fitted = trim.fit(
        path,
        linked(known, Linked(frozenset(selected), tier0(known), 2, question=question)),
        record,
        "",
        kinds,
    )
    assert fitted.dropped == ("relevant_detail", *kinds, "column_details")
    assert estimated_tokens(fitted.text + fitted.detail) <= target
    final = observed[-1]
    assert {table.id for table in final.tables} == selected
    assert final.joins == known.joins
    assert [metric.id for metric in final.metrics] == ["record_count"]
    assert final.terms == known.terms and final.terms[0].default_filter
    columns = {column.name: column for column in final.table("d.orders").columns}
    assert set(columns) == {"id", "customer", "state", "test_yn"}
    assert columns["id"].values == [] and columns["id"].synonyms == []
    assert columns["test_yn"].excludes_rows_when == "Y"
    assert final.code_domains[0].values == {"A": "Ready"}
    assert known.model_dump_json() == before
