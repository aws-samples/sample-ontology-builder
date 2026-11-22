from datetime import UTC, datetime

from application.documents.document_store import load_analysis, save_analysis
from application.knowledge.knowledge_store import KnowledgeVersion
from application.projects.access import Role
from core.documents.model import Attribute, DocumentEntity, Evidence
from core.knowledge.model import (
    ColumnKnowledge,
    Concept,
    ConceptBinding,
    KnowledgeSnapshot,
    TableKnowledge,
)
from core.query.firewall import DataScope
from packages.apps.api.tests.test_project_graph import seed


def publish_snapshot(app, project, version=1, **extra):
    optional = {"code_domains": [], "metrics": [], **extra}
    snapshot = KnowledgeSnapshot(
        project_id=project,
        version=version,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id="crm.customers",
                source_id="crm",
                database="crm",
                name="customers",
                columns=[ColumnKnowledge(name="id", type="string", values=["C001"])],
            )
        ],
        concepts=[
            Concept(
                name="customer",
                label="Customer",
                synonyms=["Account holder"],
                identifiers=["crm.customers.id"],
                bindings=[ConceptBinding(table="crm.customers", columns=["id"], identity=True)],
            )
        ],
        joins=[],
        **optional,
    )
    key = f"projects/{project}/snapshot-{version}.json"
    app.state.artifacts.put_json(key, snapshot.model_dump_json())
    stored = KnowledgeVersion(
        project_id=project,
        version=version,
        created_at=snapshot.created_at,
        origin="test",
        applied="automatic",
        snapshot_key=key,
        ontology_key="",
        mapping_key="",
        tables=1,
        joins=0,
        metrics=0,
        valid_metrics=0,
    )
    app.state.knowledge.claim(stored)
    app.state.knowledge.activate(stored, version - 1 if version > 1 else None)
    return snapshot


def test_db_derived_attribute_without_literal_source_evidence_is_not_public(app, client, as_user):
    connected = client.post(
        "/projects", json={"name": "Source privacy"}, headers=as_user("alice")
    ).json()["id"]
    actor = "source-reader"
    app.state.projects.add_member(connected, actor, Role.VIEWER)
    app.state.projects.set_scope(connected, actor, DataScope(tables=frozenset()))
    text = "Alice is a customer."
    document = seed(app, connected, text=text)
    proof = Evidence(segment=0, start=0, end=len(text), quote=text)
    analysis = load_analysis(app.state.document_files, connected, document.id, 1)
    save_analysis(
        app.state.document_files,
        analysis.model_copy(
            update={
                "knowledge_version": 1,
                "entities": [
                    DocumentEntity(
                        id="alice",
                        name="Alice",
                        concept="customer",
                        mentions=[proof],
                        attributes=[
                            Attribute(
                                name="confidential_revenue", value="991 million", evidence=proof
                            )
                        ],
                    )
                ],
            }
        ),
    )
    app.state.document_access.set_grant(
        connected, "alice", "document:guide", [actor], "Public original", None
    )
    app.state.project_graph.refresh(connected)
    response = client.get(
        f"/projects/{connected}/knowledge/project-graph",
        params={"query": "991"},
        headers=as_user(actor),
    )
    assert response.status_code == 200, response.text
    assert response.json()["nodes"] == []
    assert response.json()["counts"].get("attribute", 0) == 0
    assert "confidential_revenue" not in response.text


def test_document_permissions_are_read_a_constant_number_of_times(
    app, client, as_user, monkeypatch
):
    project = client.post(
        "/projects", json={"name": "Permission cost"}, headers=as_user("alice")
    ).json()["id"]
    for index in range(1000):
        seed(app, project, id=f"guide-{index}")
    service = app.state.project_graph
    offset, batch = 0, ""
    while True:
        result = service.refresh(project, offset=offset, batch=batch, limit=16)
        if result["next"] is None:
            break
        offset, batch = result["next"], result["batch"]
    calls = {"role": 0, "scope": 0}
    for key, method in (("role", "role_of"), ("scope", "scope_of")):
        original = getattr(app.state.projects, method)

        def counted(*args, _key=key, _original=original):
            calls[_key] += 1
            return _original(*args)

        monkeypatch.setattr(app.state.projects, method, counted)
    response = client.get(f"/projects/{project}/knowledge/project-graph", headers=as_user("alice"))
    assert response.status_code == 200, response.text
    assert calls["role"] <= 6 and calls["scope"] <= 4, calls
    calls.update(role=0, scope=0)
    response = client.get(f"/projects/{project}/documents", headers=as_user("alice"))
    assert response.status_code == 200 and len(response.json()["documents"]) == 1000
    assert calls["role"] <= 3 and calls["scope"] <= 2, calls


def test_db_added_after_document_relinks_without_reanalysis_and_pins_mapping_revisions(
    app, client, as_user
):
    from application.knowledge.change_store import new_change_set
    from core.knowledge.edit import ConceptBind

    project = client.post(
        "/projects", json={"name": "Documents first"}, headers=as_user("alice")
    ).json()["id"]
    document = seed(app, project, text="Customer C001 is Alice.")
    analysis = load_analysis(app.state.document_files, project, document.id, 1)
    save_analysis(
        app.state.document_files,
        analysis.model_copy(
            update={
                "entities": [
                    DocumentEntity(
                        id="alice",
                        name="C001",
                        concept="customer",
                        mentions=analysis.class_proposals[0].evidence,
                    )
                ],
            }
        ),
    )
    service = app.state.project_graph
    service.refresh(project)
    assert not any(
        e["kind"] == "entity_identity" for e in service.read(project, "alice", kind="all")["links"]
    )
    original = app.state.documents.get(project, document.id).model_dump_json()
    publish_snapshot(app, project)
    first = service.read(project, "alice", kind="all")
    assert any(e["kind"] == "entity_identity" for e in first["links"])
    source = next(n for n in first["nodes"] if n["kind"] == "concept" and not n["applied"])
    manifest = first["basis"]["manifest"]
    before = service.read(project, "alice", manifest=manifest, node=source["id"])
    change = new_change_set(
        project,
        [ConceptBind(concept="customer", table="crm.customers", columns=["id"])],
        title="Mapping",
        author="alice",
        base_version=1,
    ).model_copy(update={"status": "applied", "applied_version": 2})
    app.state.knowledge_changes.put(change)
    key = "SOURCE_MAPPING#review"
    mapping = {
        "node": source["id"],
        "document_id": document.id,
        "analysis_version": 1,
        "page": source["properties"]["source_page"],
        "concept": "customer",
        "table": "crm.customers",
        "columns": ["id"],
        "change_id": change.id,
        "base_version": 1,
    }
    app.state.expansion_records.transact(project, {key: None}, {key: mapping})
    publish_snapshot(app, project, 2)
    after = service.read(project, "alice", manifest=manifest, node=source["id"])
    assert before["basis"] == after["basis"] and before["links"] == after["links"]
    fresh = service.read(project, "alice", kind="all")
    assert any(e["kind"] == "concept_correspondence" for e in fresh["links"])
    assert app.state.documents.get(project, document.id).model_dump_json() == original
    app.state.knowledge_changes.put(change.model_copy(update={"status": "discarded"}))
    withdrawn = service.read(
        project, "alice", manifest=fresh["basis"]["manifest"], node=source["id"]
    )
    assert not any(e["kind"] == "concept_correspondence" for e in withdrawn["links"])


def test_cached_snapshot_projection_is_reused_and_loaded_snapshot_hash_is_checked(
    app, client, as_user, monkeypatch
):
    import application.knowledge.project_graph as module

    project = client.post(
        "/projects", json={"name": "Projection cache"}, headers=as_user("alice")
    ).json()["id"]
    publish_snapshot(app, project)
    service = app.state.project_graph
    first = service.read(project, "alice")
    monkeypatch.setattr(
        module, "snapshot_projection", lambda _: (_ for _ in ()).throw(AssertionError("rebuilt"))
    )
    original_put = app.state.artifacts.put_json
    monkeypatch.setattr(
        app.state.artifacts,
        "put_json",
        lambda *_: (_ for _ in ()).throw(AssertionError("rewritten")),
    )
    assert service.read(project, "alice")["basis"] == first["basis"]
    import json

    body = json.loads(
        app.state.artifacts.get_json(service._manifest_key(project, first["basis"]["manifest"]))
    )
    original_put(body["snapshot_ref"], "{}")
    service._cache.clear()
    service._snapshot_models.clear()
    import pytest

    with pytest.raises(ValueError, match="fingerprint"):
        service.read(
            project, "alice", manifest=first["basis"]["manifest"], node=first["nodes"][0]["id"]
        )


def test_cold_overview_reuses_its_checked_result_without_loading_the_whole_snapshot(
    app, client, as_user, monkeypatch
):
    import json

    from application.knowledge.project_graph import ProjectGraph

    project = client.post(
        "/projects", json={"name": "Cold overview"}, headers=as_user("alice")
    ).json()["id"]
    publish_snapshot(app, project)
    service = app.state.project_graph
    first = service.read(project, "alice")
    manifest = json.loads(
        app.state.artifacts.get_json(service._manifest_key(project, first["basis"]["manifest"]))
    )
    original = app.state.artifacts.get_json

    def read(key):
        assert key != manifest["snapshot_ref"]
        assert not key.endswith("/snapshot-1.json")
        return original(key)

    monkeypatch.setattr(app.state.artifacts, "get_json", read)
    cold = ProjectGraph(
        repository=service.repository,
        source_store=service.source,
        visible_documents=service.documents,
        artifacts=service.artifacts,
        knowledge=service.knowledge,
        records=service.records,
        changes=service.changes,
        access=service.access,
        capture=service.capture,
        context=service.context,
    )
    assert cold.read(project, "alice") == first


def test_project_search_includes_terms_code_labels_and_concept_aliases(app, client, as_user):
    from core.knowledge.model import CodeDomain, TermKnowledge, TermRef

    project = client.post(
        "/projects", json={"name": "Search coverage"}, headers=as_user("alice")
    ).json()["id"]
    publish_snapshot(
        app,
        project,
        terms=[
            TermKnowledge(
                term="STARGAME",
                meaning="Project game",
                synonyms=["Our game"],
                refers=[TermRef(table="crm.customers", column="id", values=["C001"])],
                source="user",
                added_by="alice",
                added_at=datetime.now(UTC),
            ),
        ],
        code_domains=[
            CodeDomain(
                id="accounts",
                table="crm.customers",
                code_column="id",
                label_column=None,
                values={"C001": "MerchantAccount"},
            )
        ],
    )
    service = app.state.project_graph
    for query, role in (
        ("STARGAME", "statement"),
        ("Our game", "statement"),
        ("MerchantAccount", "code_value"),
        ("Account holder", "concept"),
    ):
        result = service.read(project, "alice", query=query)
        assert any(n["kind"] == role for n in result["nodes"]), (query, result)


def test_selected_node_evidence_is_returned_even_outside_the_neighbor_page(app, client, as_user):
    project = client.post(
        "/projects", json={"name": "Many neighbors"}, headers=as_user("alice")
    ).json()["id"]
    text = "Customer: " + "; ".join(f"k{i}={i}" for i in range(120))
    doc = seed(app, project, text=text)
    analysis = load_analysis(app.state.document_files, project, doc.id, 1)
    proof = analysis.class_proposals[0].evidence[0]
    save_analysis(
        app.state.document_files,
        analysis.model_copy(
            update={
                "entities": [
                    DocumentEntity(
                        id="person",
                        name="Customer",
                        concept="customer",
                        mentions=[proof],
                        attributes=[
                            Attribute(name=f"k{i}", value=str(i), evidence=proof)
                            for i in range(120)
                        ],
                    )
                ],
            }
        ),
    )
    service = app.state.project_graph
    service.refresh(project)
    from core.documents.source_knowledge import node_id

    root = node_id(f"{project}:{doc.id}", "entity", ["customer", "Customer"])
    first = service.read(project, "alice", node=root, limit=100)
    assert root not in {n["id"] for n in first["nodes"]}
    assert first["focus"]["id"] == root and first["focus"]["provenance"][0]["quote"] == text
    assert first["next"] == 100
    following = service.read(
        project,
        "alice",
        manifest=first["basis"]["manifest"],
        node=root,
        limit=100,
        offset=first["next"],
    )
    assert following["nodes"] and following["next"] is None
    assert following["focus"] == first["focus"]


def test_a_scoped_reader_neither_reads_nor_finds_what_is_withheld_in_another_language(
    app, client, as_user
):
    """A reader kept to part of the data is shown a table's raw name and no descriptions,
    in any language: none is left in a node's searched words (search_text), in what is
    returned or in what a search finds by. A whole reader finds them in every language."""
    from core.knowledge.model import TextForm

    def form(label="", description=""):
        return TextForm(label=label, description=description, origin="generated", basis="b")

    project = client.post("/projects", json={"name": "Scoped words"}, headers=as_user("alice"))
    project = project.json()["id"]
    snapshot = publish_snapshot(app, project)
    table = snapshot.tables[0].model_copy(
        update={
            "label": "고객",
            "description": "고객 원장",
            "synonyms": ["회원표"],
            "i18n": {"en": form("Customer ledger", "Holds every wholesale contract")},
        }
    )
    concept = snapshot.concepts[0].model_copy(
        update={"i18n": {"ja": form("顧客", "契約の当事者である法人")}}
    )
    # The same version's snapshot, its words prepared, before anything has read it.
    app.state.artifacts.put_json(
        f"projects/{project}/snapshot-1.json",
        snapshot.model_copy(update={"tables": [table], "concepts": [concept]}).model_dump_json(),
    )
    app.state.projects.add_member(project, "scoped", Role.VIEWER)
    app.state.projects.set_scope(project, "scoped", DataScope(tables=frozenset({"crm.customers"})))
    root = f"/projects/{project}/knowledge/project-graph"
    withheld = ("Customer ledger", "wholesale", "契約の当事者", "회원표", "고객 원장")

    overview = client.get(root, headers=as_user("scoped"))
    assert overview.status_code == 200, overview.text
    assert overview.json()["nodes"]
    assert not [word for word in withheld if word in overview.text]
    for query in ("wholesale", "契約", "회원표"):
        found = client.get(root, params={"query": query}, headers=as_user("scoped")).json()
        assert found["nodes"] == [], query
    for query, kind in (("wholesale", "table"), ("契約", "concept"), ("회원표", "table")):
        found = client.get(root, params={"query": query}, headers=as_user("alice")).json()
        assert any(n["kind"] == kind for n in found["nodes"]), query
