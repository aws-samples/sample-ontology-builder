"""A concept defined in words, drafted through the API (concept_definitions.py): read onto
the catalog the asker may read, one model call, nothing kept; confirmed, it is a term."""

import json

from application.projects.access import Role
from core.query.firewall import DataScope
from packages.apps.api.tests.test_project_graph_review import publish_snapshot


class Recorder:
    """The model reading the definition: it records the structure it is told to."""

    def __init__(self, said):
        self.said, self.asked = said, []

    def converse(self, **request):
        self.asked.append(request)
        return {
            "output": {
                "message": {
                    "content": [{"toolUse": {"name": "record_definition", "input": self.said}}]
                }
            },
            "usage": {"inputTokens": 1, "outputTokens": 1},
        }


def project(client, as_user):
    return client.post("/projects", json={"name": "Definitions"}, headers=as_user("alice")).json()[
        "id"
    ]


def test_a_sentence_is_drafted_onto_the_catalog_and_confirmed_as_a_term(app, client, as_user):
    pid = project(client, as_user)
    publish_snapshot(app, pid)
    model = Recorder(
        {
            "name": "VIP 고객",
            "mapped": True,
            "table": "crm.customers",
            "aggregation": "count",
            "conditions": [
                {"table": "crm.customers", "column": "id", "op": "in", "value": ["C001"]}
            ],
        }
    )
    app.state.question_runner.model_client = lambda: model
    root = f"/projects/{pid}/knowledge/definitions/draft"
    got = client.post(
        root, json={"text": "VIP 고객은 Customer 중 C001인 고객"}, headers=as_user("alice")
    )
    assert got.status_code == 200, got.text
    drafted = got.json()
    assert drafted["name"] == "VIP 고객"
    assert drafted["parent"] == {"kind": "concept", "id": "customer", "label": "Customer"}
    assert drafted["refers"] == [{"table": "crm.customers", "column": "id", "values": ["C001"]}]
    # The catalog it was read against is in what the model was told; one call.
    [asked] = model.asked
    assert "crm.customers" in json.dumps(asked["system"], ensure_ascii=False)
    # The name is the model's structured output, asked in the same call: no name was sent.
    [tool] = asked["toolConfig"]["tools"]
    assert "name" in tool["toolSpec"]["inputSchema"]["json"]["properties"]
    assert json.loads(asked["messages"][0]["content"][0]["text"])["word"] == ""
    # Confirmed: a term of the change sets, its refers made from its structure.
    term = {
        "term": drafted["name"],
        "meaning": drafted["meaning"],
        "structure": drafted["structure"],
        "source": "person",
        "added_by": "alice",
        "added_at": "2026-11-24T00:00:00Z",
    }
    made = client.post(
        f"/projects/{pid}/knowledge/changes",
        json={"title": "VIP 고객", "changes": [{"kind": "term.add", "term": term}]},
        headers=as_user("alice"),
    )
    assert made.status_code == 201, made.text
    [change] = made.json()["changes"]
    assert change["term"]["structure"]["conditions"][0]["column"] == "id"


def test_a_reader_kept_to_part_of_the_data_drafts_against_that_part_alone(app, client, as_user):
    pid = project(client, as_user)
    publish_snapshot(app, pid)
    app.state.projects.add_member(pid, "vera", Role.VIEWER)
    app.state.projects.set_scope(pid, "vera", DataScope(tables=frozenset()))
    model = Recorder({"name": "VIP 고객", "mapped": False, "unmapped": ["Customer 중 C001"]})
    app.state.question_runner.model_client = lambda: model
    got = client.post(
        f"/projects/{pid}/knowledge/definitions/draft",
        json={"text": "VIP 고객은 Customer 중 C001인 고객"},
        headers=as_user("vera"),
    )
    # No table of theirs: the sentence read for its name alone, no table offered to the model.
    assert got.status_code == 200, got.text
    [asked] = model.asked
    assert "crm.customers" not in json.dumps(asked["system"], ensure_ascii=False)
    assert got.json()["name"] == "VIP 고객"
    assert got.json()["structure"]["unmapped"] == ["Customer 중 C001"]
    outsider = client.post(
        f"/projects/{pid}/knowledge/definitions/draft",
        json={"text": "VIP 고객은 C001"},
        headers=as_user("mallory"),
    )
    assert outsider.status_code in {403, 404}


def test_the_concepts_defined_say_of_one_another_what_the_engine_reads(app, client, as_user):
    from datetime import UTC, datetime

    from core.knowledge.model import DefinitionCondition, DefinitionStructure, TermKnowledge

    def defined(name, values):
        return TermKnowledge(
            term=name, meaning=name, source="person", added_by="alice",
            added_at=datetime.now(UTC),
            structure=DefinitionStructure(
                table="crm.customers",
                conditions=[
                    DefinitionCondition(table="crm.customers", column="id", op="in", value=values)
                ],
            ),
        )  # fmt: skip

    pid = project(client, as_user)
    publish_snapshot(
        app, pid, terms=[defined("VIP", ["C001"]), defined("주요 고객", ["C001", "C002"])]
    )
    url = f"/projects/{pid}/knowledge/definitions/inferences"
    got = client.post(url, json={}, headers=as_user("alice"))
    assert got.status_code == 200, got.text
    assert got.json() == [{"kind": "kind_of", "term": "VIP", "other": "주요 고객", "why": []}]
    # Review R03: VIP defined again in the draft, wider: read as it is now, the other way.
    again = defined("VIP", ["C001", "C002", "C003"]).model_dump(mode="json")
    got = client.post(url, json={"drafted": [again]}, headers=as_user("alice"))
    assert got.json() == [{"kind": "kind_of", "term": "주요 고객", "other": "VIP", "why": []}]
    outsider = client.post(url, json={}, headers=as_user("mallory"))
    assert outsider.status_code in {403, 404}


def test_the_concepts_defined_are_served_as_owl_and_shacl_of_what_the_asker_reads(
    app, client, as_user
):
    from datetime import UTC, datetime

    from core.knowledge.model import DefinitionCondition, DefinitionStructure, TermKnowledge

    pid = project(client, as_user)
    vip = TermKnowledge(
        term="VIP", meaning="VIP", source="person", added_by="alice", added_at=datetime.now(UTC),
        structure=DefinitionStructure(
            table="crm.customers",
            conditions=[
                DefinitionCondition(table="crm.customers", column="id", op="=", value="C001")
            ],
        ),
    )  # fmt: skip
    publish_snapshot(app, pid, terms=[vip])
    root = f"/projects/{pid}/knowledge/definitions/export"
    owl = client.get(root, headers=as_user("alice"))
    assert owl.status_code == 200 and owl.headers["content-type"].startswith("text/turtle")
    assert "owl:equivalentClass" in owl.text and "C001" in owl.text
    shacl = client.get(f"{root}?form=shacl", headers=as_user("alice"))
    assert shacl.status_code == 200
    assert client.get(root, headers=as_user("mallory")).status_code in {403, 404}
    # The whole ontology for an ontology tool, and the shapes its graph is checked against.
    whole = client.get(f"{root}?form=ontology", headers=as_user("alice"))
    assert whole.status_code == 200 and "owl:Class" in whole.text and "skos:" in whole.text
    quality = client.get(f"{root}?form=quality", headers=as_user("alice"))
    assert quality.status_code == 200 and "sh:NodeShape" in quality.text
    assert client.get(f"{root}?form=ontology", headers=as_user("mallory")).status_code in {403, 404}


def test_a_drafted_definition_the_query_cannot_read_is_read_as_nothing_not_a_server_error(
    app, client, as_user
):
    from datetime import UTC, datetime

    from core.knowledge.model import DefinitionCondition, DefinitionStructure, TermKnowledge

    pid = project(client, as_user)
    publish_snapshot(app, pid, terms=[])
    odd = TermKnowledge(
        term="이상", meaning="이상", source="person", added_by="alice", added_at=datetime.now(UTC),
        structure=DefinitionStructure(
            table="crm.customers",
            conditions=[DefinitionCondition(table="crm.customers", column="id", op=">=", value=[])],
        ),
    )  # fmt: skip
    # Review E06, N06: an IndexError (500) before; one such is read as nothing, the rest are.
    got = client.post(
        f"/projects/{pid}/knowledge/definitions/inferences",
        json={"drafted": [odd.model_dump(mode="json")]},
        headers=as_user("alice"),
    )
    assert got.status_code == 200, got.text
    assert got.json() == []
