"""The authoring prompt exposes the exact relationship IDs accepted by reference via."""

import json
from datetime import UTC, date, datetime

from core.knowledge.model import ColumnKnowledge, JoinKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.firewall import DataScope, visible
from core.query.intent import catalog, fitted_catalog, to_spec, tool_spec
from core.query.linking import Linked, linked
from core.query.row_scope import RowScope


def knowledge():
    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime(2026, 11, 5, tzinfo=UTC),
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id="db.flights",
                source_id="s",
                database="db",
                name="flights",
                role="event",
                columns=[
                    ColumnKnowledge(name=name, type="string", role="identifier")
                    for name in ("departure_id", "arrival_id")
                ],
            ),
            TableKnowledge(
                id="db.airports",
                source_id="s",
                database="db",
                name="airports",
                role="dimension",
                columns=[
                    ColumnKnowledge(name=name, type="string", role="attribute")
                    for name in ("id", "state", "kind")
                ],
            ),
        ],
        joins=[
            JoinKnowledge(
                id="departure_airport",
                child_table="db.flights",
                parent_table="db.airports",
                pairs=[("departure_id", "id")],
                parent_conditions=[("kind", "airport")],
                cardinality="N:1",
                inner_safe=True,
                coverage=0.9991,
            ),
            JoinKnowledge(
                id="arrival_airport",
                child_table="db.flights",
                parent_table="db.airports",
                pairs=[("arrival_id", "id")],
                cardinality="N:1",
                inner_safe=True,
                coverage=0.9993,
            ),
        ],
        code_domains=[],
        concepts=[],
        metrics=[],
    )


def test_catalog_preserves_both_roles_ids_columns_and_parent_conditions():
    snapshot = knowledge()
    before = snapshot.model_dump_json()
    assert catalog(snapshot)["joins"] == [
        {
            "id": "arrival_airport",
            "child": "db.flights",
            "parent": "db.airports",
            "pairs": [["arrival_id", "id"]],
            "cardinality": "N:1",
        },
        {
            "id": "departure_airport",
            "child": "db.flights",
            "parent": "db.airports",
            "pairs": [["departure_id", "id"]],
            "cardinality": "N:1",
            "parent_conditions": [["kind", "airport"]],
        },
    ]
    assert (
        catalog(snapshot)["joins"]
        == catalog(snapshot.model_copy(update={"joins": list(reversed(snapshot.joins))}))["joins"]
    )
    assert snapshot.model_dump_json() == before


def _with_state_scope(state):
    whole = knowledge()
    # The first condition is visible. The second depends on the reader's scope.
    whole.joins[0].parent_conditions.append(("state", "SouthCounty"))
    scope = DataScope(
        rows=(RowScope(table="db.airports", column="state", values=frozenset({state})),)
    )
    return visible(whole, scope)


def test_row_scope_hides_the_whole_join_from_the_writer_without_changing_its_execution():
    snapshot = _with_state_scope("NorthCounty")
    before = snapshot.model_dump_json()
    row_view = snapshot._row_view
    assert [j.id for j in snapshot.joins] == ["departure_airport", "arrival_airport"]
    assert [j["id"] for j in catalog(snapshot)["joins"]] == ["arrival_airport"]
    chosen = linked(snapshot, Linked(frozenset(t.id for t in snapshot.tables), [], 2))
    for prompt in (snapshot, chosen):
        for membership in (False, True):
            fitted = fitted_catalog(prompt, membership=membership)
            sent = json.dumps(fitted.blocks())
            assert "SouthCounty" not in sent
            assert "departure_airport" not in sent
            assert "arrival_airport" in sent
            assert fitted.shown is not None
            assert [j.id for j in fitted.shown.joins] == ["arrival_airport"]

    assert snapshot.model_dump_json() == before
    assert snapshot._row_view is row_view
    assert ("state", "SouthCounty") in snapshot.joins[0].parent_conditions


def test_a_scoped_writer_still_gets_the_join_with_all_its_permitted_conditions():
    snapshot = _with_state_scope("SouthCounty")
    expected = [["kind", "airport"], ["state", "SouthCounty"]]
    assert catalog(snapshot)["joins"][1]["parent_conditions"] == expected
    for membership in (False, True):
        fitted = fitted_catalog(snapshot, membership=membership)
        assert (
            json.loads(fitted.text.removeprefix("CATALOG "))["joins"][1]["parent_conditions"]
            == expected
        )


def test_model_request_carries_join_ids_and_the_rule_for_unstated_roles():
    requests = []

    class Model:
        def converse(self, **request):
            requests.append(request)
            return {
                "output": {
                    "message": {
                        "content": [{"toolUse": {"input": {"answerable": False, "chat": "Hello"}}}]
                    }
                }
            }

    to_spec("Hello", knowledge(), Model(), "test", date(2026, 11, 5))
    system = requests[0]["system"]
    written = next(
        block["text"] for block in system if block.get("text", "").startswith("CATALOG ")
    )
    assert json.loads(written.removeprefix("CATALOG "))["joins"] == catalog(knowledge())["joins"]
    rules = system[0]["text"]
    assert "Use catalog join IDs exactly" in rules
    assert "When the role is not stated, leave `via`" in rules
    assert "Never infer the role from coverage, join order, or path length" in rules


def test_all_reference_types_offer_optional_catalog_join_ids():
    schema = tool_spec()["toolSpec"]["inputSchema"]["json"]
    for name in ("Dimension", "Condition", "ColumnRef"):
        definition = schema["$defs"][name]
        via = definition["properties"]["via"]
        assert via["type"] == "array"
        assert via["items"] == {"type": "string"}
        assert via["default"] == []
        assert via["maxItems"] == 32
        assert "via" not in definition.get("required", [])


def test_compact_requests_and_retries_keep_real_join_ids_when_snapshot_order_changes():
    snapshot = knowledge()
    given = {
        "answerable": True,
        "measures": [{"table": "db.flights", "aggregation": "count", "label": "flights"}],
        "dimensions": [
            {
                "table": "db.airports",
                "column": "state",
                "label": "state",
                "via": ["departure_airport"],
            }
        ],
    }
    requests = []

    class Model:
        def converse(self, **request):
            requests.append(request)
            return {"output": {"message": {"content": [{"toolUse": {"input": given}}]}}}

    spec, _ = to_spec("Departures by state", snapshot, Model(), "test", date(2026, 11, 5))
    reordered = snapshot.model_copy(update={"joins": list(reversed(snapshot.joins))})
    retried, _ = to_spec(
        "Departures by state",
        reordered,
        Model(),
        "test",
        date(2026, 11, 5),
        failed=(spec, "Recheck the requested measure."),
    )
    assert retried.dimensions[0].via == spec.dimensions[0].via == ["departure_airport"]
    sent_back = requests[1]["messages"][-2]["content"][0]["toolUse"]["input"]
    assert sent_back["dimensions"][0]["via"] == ["departure_airport"]
    for request in requests:
        text = next(
            block["text"]
            for block in request["system"]
            if block.get("text", "").startswith("CATALOG ")
        )
        assert '": "' not in text
        assert {join["id"] for join in json.loads(text[8:])["joins"]} == {
            "arrival_airport",
            "departure_airport",
        }


def test_a_dictionary_filtered_on_an_unreadable_value_is_absent_with_its_references():
    from core.knowledge.model import CodeDomain
    from core.query.direct import catalog as direct_catalog

    whole = knowledge()
    table = whole.tables[1]
    domain = CodeDomain(
        id=f"{table.id}:state=SouthCounty",
        table=table.id,
        code_column="id",
        label_column="kind",
        conditions=[("kind", "airport"), ("state", "SouthCounty")],
    )
    whole.code_domains = [domain]
    whole.tables[0].columns[0].code_domain = domain.id
    whole.tables[0].columns[0].role = "code"
    other = whole.model_dump_json()
    for allowed in ("NorthCounty", "SouthCounty"):
        scope = DataScope(
            rows=(RowScope(table=table.id, column="state", values=frozenset({allowed})),)
        )
        for displaying in (True, False):
            seen = visible(whole, scope, for_display=displaying)
            expected = allowed == "SouthCounty"
            assert bool(seen.code_domains) == expected
            assert seen.tables[0].columns[0].code_domain == (domain.id if expected else None)
            if expected:
                assert seen.code_domains[0].conditions == domain.conditions
            else:
                assert "SouthCounty" not in seen.model_dump_json()
                assert "SouthCounty" not in json.dumps(catalog(seen))
                assert "SouthCounty" not in json.dumps(direct_catalog(seen))
                assert "SouthCounty" not in json.dumps(fitted_catalog(seen).blocks())
    assert whole.model_dump_json() == other
