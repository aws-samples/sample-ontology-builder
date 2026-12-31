"""A QuerySpec request names generated ids by short aliases and its answer is read back
to the ids; a SPARQL request its graph's IRIs too (query/prompt_aliases.py). Synthetic tables
only; the model is a fake."""

import json
import re
import sys
from datetime import UTC, date, datetime
from pathlib import Path

from core.knowledge.model import (
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from core.knowledge.rdf import column_property, join_property, table_class
from core.query.intent import to_spec
from core.query.prompt_aliases import GENERATED, NONE, aliases, graph_aliases
from core.query.sparql import to_sparql

sys.path.insert(0, str(Path(__file__).parent))
from test_query import FakeModel

ORDERS = "table_" + "a" * 32
SHOPS = "table_" + "b" * 32
REVENUE = "metric_" + "c" * 32
IN_SHOP = "join_" + "d" * 32


def table(id: str, name: str) -> TableKnowledge:
    return TableKnowledge(
        id=id, source_id="s", database="dw", name=name, role="event", label=name,
        columns=[
            ColumnKnowledge(name="id", type="string", role="identifier"),
            ColumnKnowledge(name="grade", type="string", role="dimension", values=["@T1", "A"]),
            ColumnKnowledge(name="amount", type="double", role="measure"),
        ],
    )  # fmt: skip


def known() -> KnowledgeSnapshot:
    return KnowledgeSnapshot(
        project_id="p", version=1, created_at=datetime.now(UTC), analysis_runs=[],
        identifier_format="scoped-v1",
        tables=[table(ORDERS, "orders"), table(SHOPS, "shops")], joins=[], code_domains=[],
        concepts=[], terms=[],
        metrics=[
            MetricKnowledge(
                id=REVENUE, name="revenue", label="매출", table=ORDERS, aggregation="sum",
                target_column="amount", time_column=None,
            )
        ],
    )  # fmt: skip


def test_ids_are_minted_by_kind_and_place_and_read_back():
    names = aliases(known())
    assert names.alias == {ORDERS: "@T0", SHOPS: "@T1", REVENUE: "@M0"}
    text = f"{ORDERS}.amount, {REVENUE} of {SHOPS}; table_{'d' * 32} is no item"
    assert names.mint(text) == f"@T0.amount, @M0 of @T1; table_{'d' * 32} is no item"
    answer = {
        "measures": [{"metric": "@M0", "table": "@T0"}],
        "filters": [{"table": "@T1", "column": "grade", "value": "@T1"}],
        "reason": "@T0 by @T9",
    }
    assert names.unmint(answer) == {
        "measures": [{"metric": REVENUE, "table": ORDERS}],
        # A value is the data's own word; an alias no item has is left as written.
        "filters": [{"table": SHOPS, "column": "grade", "value": "@T1"}],
        "reason": f"{ORDERS} by @T9",
    }


def test_a_readable_catalog_is_left_as_it_is():
    readable = known().model_copy(update={"identifier_format": None})
    assert aliases(readable).alias == {}


def test_the_request_holds_no_generated_id_and_the_spec_holds_the_ids():
    model = FakeModel(
        {
            "answerable": True,
            "records_from": None,
            "measures": [{"metric": "@M0", "label": "매출"}],
            "reason": "@M0 합계",
        }
    )
    spec, _ = to_spec("매출 합계", known(), model, "m", date(2026, 11, 18))
    request = json.dumps(
        {"system": model.calls[0]["system"], "messages": model.calls[0]["messages"]},
        ensure_ascii=False,
    )
    assert not GENERATED.search(request)
    assert "@T0" in request and "@M0" in request
    assert spec.measures[0].metric == REVENUE
    assert re.search(REVENUE, spec.reason or "")


def test_an_agent_s_calculation_is_sent_the_person_s_own_words():
    from core.query.service_choice import asked_by_person

    model = FakeModel({"answerable": True, "measures": [{"metric": "@M0", "label": "매출"}]})
    with asked_by_person("어제(2026-07-31) 매출"):
        to_spec("어제 매출", known(), model, "m", date(2026, 10, 14))
        to_spec("어제(2026-07-31) 매출", known(), model, "m", date(2026, 10, 14))
    first, same = (json.loads(c["messages"][-1]["content"][0]["text"]) for c in model.calls)
    assert first["person_said"]["words"] == "어제(2026-07-31) 매출"
    assert "person_said" not in same


# ----- A SPARQL request names the published graph ---------------------------------------


def graph() -> KnowledgeSnapshot:
    """The two tables, each named by its key, and an order's shop."""
    key = {"key_columns": ["id"], "key_verified": True}
    return known().model_copy(
        update={
            "tables": [t.model_copy(update=key) for t in known().tables],
            "joins": [
                JoinKnowledge(
                    id=IN_SHOP, child_table=ORDERS, parent_table=SHOPS,
                    pairs=[("grade", "id")], cardinality="N:1", inner_safe=True,
                )
            ],
        }
    )  # fmt: skip


def full(sparql: str) -> str:
    """`sparql` with every alias as the IRI the graph has, written out here by hand."""
    known = graph()
    for alias, iri in {
        "@T0/grade": column_property(known, ORDERS, "grade"),
        "@T0/amount": column_property(known, ORDERS, "amount"),
        "@T1/id": column_property(known, SHOPS, "id"),
        "@T0": table_class(known, ORDERS),
        "@T1": table_class(known, SHOPS),
        "@J0": join_property(known, IN_SHOP),
    }.items():
        sparql = sparql.replace(f"<{alias}>", f"<{iri}>")
    return sparql


SHORT = (
    "SELECT ?s (SUM(?a) AS ?total) WHERE { ?o a <@T0> ; <@T0/amount> ?a ; <@J0> ?shop . "
    "?shop a <@T1> ; <@T1/id> ?s } GROUP BY ?s"
)


class Writer:
    """Records each SPARQL it is given to say, in turn."""

    def __init__(self, *said: dict):
        self.said, self.calls = list(said), []

    def converse(self, **request):
        self.calls.append(json.loads(json.dumps(request, ensure_ascii=False)))
        tool = {"toolUse": {"name": "record_sparql", "input": self.said.pop(0)}}
        return {
            "output": {"message": {"content": [tool]}},
            "usage": {"inputTokens": 1, "outputTokens": 1},
            "stopReason": "tool_use",
        }


def sent(request: dict) -> str:
    return json.dumps([request["system"], request["messages"]], ensure_ascii=False)


def test_a_sparql_request_names_its_graph_by_aliases_and_the_query_is_read_back():
    model = Writer({"answerable": True, "sparql": SHORT, "reason": "@T0 의 합계"})
    written, _ = to_sparql("매장별 매출", graph(), model, "m", date(2026, 11, 18))
    # What runs, and all that reads it, has the graph's own names.
    assert written.sparql == full(SHORT) and "@" not in written.sparql
    assert written.reason == f"{ORDERS} 의 합계"
    [request] = model.calls
    words = sent(request)
    assert "urn:knoria" not in words and "/v1/" not in words and not GENERATED.search(words)
    offered = json.loads(request["system"][2]["text"].removeprefix("VOCABULARY "))
    orders, shops = offered["tables"]
    assert (orders["table"], orders["class"]) == ("@T0", "@T0") and shops["class"] == "@T1"
    assert [c["property"] for c in orders["columns"]] == ["@T0/id", "@T0/grade", "@T0/amount"]
    assert orders["joins"] == [{"property": "@J0", "to": "@T1"}]


def test_what_it_is_asked_again_with_is_short_too():
    """Its own query and what is wrong with it: the class written where a property goes."""
    wrong = "SELECT ?a WHERE { ?o <@T0> ?a }"
    model = Writer({"answerable": True, "sparql": wrong}, {"answerable": True, "sparql": SHORT})
    written, _ = to_sparql("매장별 매출", graph(), model, "m", date(2026, 11, 18))
    assert written.sparql == full(SHORT) and len(model.calls) == 2
    before, told = (m["content"][0]["text"] for m in model.calls[1]["messages"][-2:])
    assert before == wrong
    assert "@T0" in told and "urn:knoria" not in told
    # As is a query another part of the path sends back (paths.py's repair).
    again = Writer({"answerable": True, "sparql": SHORT})
    repair = (full(wrong), f"빠진 조건: <{column_property(graph(), ORDERS, 'grade')}>")
    to_sparql("매장별 매출", graph(), again, "m", date(2026, 11, 18), repair=repair)
    assert "<@T0/grade>" in sent(again.calls[0]) and "urn:knoria" not in sent(again.calls[0])


def test_an_alias_is_an_iri_in_its_brackets_and_data_anywhere_else_in_a_query():
    names = graph_aliases(graph())
    query = 'SELECT * { ?o <@T0/grade> "@T1" , "<@T9>" ; <@T9/x> ?x ; <@J0/x> ?y ; <@J7> ?z }'
    known_part = str(column_property(graph(), ORDERS, "grade"))
    read = names.unmint({"sparql": query, "restricting": [{"words": "w", "by": ["@T0/grade"]}]})
    # A value is the data's; an alias of nothing the snapshot has is left as written.
    assert read["sparql"] == query.replace("@T0/grade", known_part)
    # What a word is kept by is the column's own name, as its condition is read.
    assert read["restricting"] == [{"words": "w", "by": [known_part]}]
    assert names.unmint({"sparql": None, "reason": "@M0, @J0"}) == {
        "sparql": None,
        "reason": f"{REVENUE}, {IN_SHOP}",
    }


def test_minting_and_reading_back_give_the_query_as_it_was():
    names, query = graph_aliases(graph()), full(SHORT)
    assert names.mint(query) == SHORT
    assert names.unmint({"sparql": names.mint(query)}) == {"sparql": query}
    other = f"<urn:knoria:q:table/v1/{'ab' * 38}>"  # another project's: no item here
    assert names.mint(other) == other


def test_a_readable_graph_keeps_its_own_names():
    readable = graph().model_copy(update={"identifier_format": None})
    assert graph_aliases(readable) is NONE
    query = f"SELECT (COUNT(?o) AS ?n) WHERE {{ ?o a <{table_class(readable, ORDERS)}> }}"
    model = Writer({"answerable": True, "sparql": query})
    written, _ = to_sparql("주문 수", readable, model, "m", date(2026, 11, 18))
    assert written.sparql == query and str(table_class(readable, ORDERS)) in sent(model.calls[0])
