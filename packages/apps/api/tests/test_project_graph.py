from datetime import UTC, datetime

from application.documents.document_store import save_analysis, save_segment
from application.projects.access import Role
from application.projects.document_access import ACCESS_EPOCH, CHANGE_PREFIX, PREFIX
from core.documents.model import ClassProposal, Document, DocumentAnalysis, Evidence, Segment
from core.query.firewall import DataScope


def seed(app, project, *, version=1, text="Customers have accounts.", id="guide"):
    evidence = Evidence(segment=0, start=0, end=len(text), quote=text)
    document = Document(
        id=id,
        project_id=project,
        name="Guide",
        media_type="text/plain",
        uploaded_by="alice",
        uploaded_at=datetime.now(UTC),
        status="analyzed",
        analysis_version=version,
        content_version=version,
        segments=1,
    )
    analysis = DocumentAnalysis(
        project_id=project,
        document_id=id,
        version=version,
        content_version=version,
        created_at=datetime.now(UTC),
        model="already-stored",
        prompt_version="already-stored",
        class_proposals=[
            ClassProposal(
                name="customer",
                label="Customer",
                description=text,
                evidence=[evidence],
            )
        ],
    )
    app.state.documents.put(document)
    save_analysis(app.state.document_files, analysis)
    save_segment(
        app.state.document_files, project, id, Segment(index=0, kind="section", text=text), version
    )
    return document


def test_stored_document_is_explorable_without_db_analysis_or_approval(app, client, as_user):
    project = client.post("/projects", json={"name": "Graph"}, headers=as_user("alice")).json()[
        "id"
    ]
    seed(app, project)
    root = f"/projects/{project}/knowledge/project-graph"
    result = client.post(root + "/refresh", json={}, headers=as_user("alice"))
    assert result.status_code == 200, result.text
    assert result.json()["completed"] == 1
    assert result.json()["model_calls"] == result.json()["analysis_jobs"] == 0
    graph = client.get(root, headers=as_user("alice"))
    assert graph.status_code == 200, graph.text
    data = graph.json()
    assert data["counts"] == {"document": 1, "concept": 1}
    assert [node["label"] for node in data["nodes"]] == ["Customer"]
    node = data["nodes"][0]["id"]
    details = client.get(
        root,
        params={
            "manifest": data["basis"]["manifest"],
            "node": node,
        },
        headers=as_user("alice"),
    ).json()
    assert {n["kind"] for n in details["nodes"]} == {"document", "concept"}
    assert details["links"][0]["kind"] == "explains"
    assert any(
        p["quote"] == "Customers have accounts." for n in details["nodes"] for p in n["provenance"]
    )
    assert app.state.knowledge.active(project) is None
    assert app.state.knowledge_changes.pending(project) == []
    assert client.post(root + "/refresh", json={}, headers=as_user("alice")).json()["reused"] == 1


def test_pinned_source_content_is_stable_but_deletion_and_grant_revocation_apply_now(
    app, client, as_user
):
    project = client.post("/projects", json={"name": "Graph"}, headers=as_user("alice")).json()[
        "id"
    ]
    app.state.projects.add_member(project, "scoped", Role.VIEWER)
    app.state.projects.set_scope(project, "scoped", DataScope(tables=frozenset()))
    seed(app, project, text="10 USD")
    root = f"/projects/{project}/knowledge/project-graph"
    client.post(root + "/refresh", json={}, headers=as_user("alice")).raise_for_status()
    assert client.get(root, headers=as_user("scoped")).json()["counts"] == {}
    grant = {
        "target_kind": "document",
        "target_id": "guide",
        "readers": ["scoped"],
        "reason": "Source independently readable",
    }
    assert (
        client.put(root + "/document-access", json=grant, headers=as_user("alice")).status_code
        == 200
    )
    first = client.get(root, headers=as_user("scoped")).json()
    owner_manifest = client.get(root, headers=as_user("alice")).json()["basis"]["manifest"]
    assert first["nodes"][0]["description"] == "10 USD"
    documents = f"/projects/{project}/documents"
    assert client.get(documents + "/guide", headers=as_user("scoped")).status_code == 200
    segment = client.get(documents + "/guide/segments", headers=as_user("scoped"))
    assert segment.status_code == 200, segment.text
    assert segment.json()["segments"][0]["text"] == "10 USD"
    listed = client.get(documents, headers=as_user("scoped")).json()["documents"]
    assert len(listed) == 1 and listed[0]["concepts"] == {}
    assert listed[0]["connections"] == []
    manifest = first["basis"]["manifest"]
    seed(app, project, version=2, text="900 USD")
    client.post(root + "/refresh", json={}, headers=as_user("alice")).raise_for_status()
    assert (
        client.get(root, headers=as_user("scoped")).json()["nodes"][0]["description"] == "900 USD"
    )
    assert (
        client.get(root, params={"manifest": manifest}, headers=as_user("scoped")).json()["nodes"][
            0
        ]["description"]
        == "10 USD"
    )
    client.put(
        root + "/document-access",
        json={**grant, "readers": [], "revision": 1},
        headers=as_user("alice"),
    ).raise_for_status()
    assert (
        client.get(root, params={"manifest": manifest}, headers=as_user("scoped")).status_code
        == 409
    )
    for path in ("/guide", "/guide/segments", "/guide/analysis", "/guide/file"):
        assert client.get(documents + path, headers=as_user("scoped")).status_code == 404
    assert client.get(documents, headers=as_user("scoped")).json()["documents"] == []
    app.state.documents.delete(project, "guide")
    assert (
        client.get(root, params={"manifest": owner_manifest}, headers=as_user("alice")).json()[
            "counts"
        ]
        == {}
    )


def test_failed_document_access_requests_keep_their_status_and_leave_no_audit(app, client, as_user):
    project = client.post("/projects", json={"name": "Access"}, headers=as_user("alice")).json()[
        "id"
    ]
    app.state.projects.add_member(project, "reader", Role.VIEWER)
    seed(app, project)
    url = f"/projects/{project}/knowledge/project-graph/document-access"
    body = {
        "target_kind": "document",
        "target_id": "guide",
        "readers": ["reader"],
        "reason": "Approved",
    }
    records = app.state.expansion_records
    for actor, request, status in [
        ("outsider", body, 404),
        ("reader", body, 403),
        ("alice", {**body, "readers": ["outsider"]}, 422),
        ("alice", {**body, "target_id": "absent"}, 404),
        ("alice", {**body, "target_kind": "collection", "target_id": "absent"}, 404),
    ]:
        response = client.put(url, json=request, headers=as_user(actor))
        assert response.status_code == status, response.text
        assert records.page(project, CHANGE_PREFIX)[0] == []
        assert records.get(project, ACCESS_EPOCH) is None
        assert records.get(project, PREFIX + "document:guide") is None

    client.put(url, json=body, headers=as_user("alice")).raise_for_status()
    before = records.page(project, "")[0]
    for revision in (None, 2):
        response = client.put(
            url, json={**body, "readers": [], "revision": revision}, headers=as_user("alice")
        )
        assert response.status_code == 409, response.text
        assert records.page(project, "")[0] == before


def test_applied_mapping_reuses_unchanged_meaning_but_not_a_changed_definition(
    app, client, as_user
):
    from application.documents.document_store import load_analysis, load_segment
    from application.knowledge.project_graph_mapping import validated
    from core.project_graph.projection import source_projection

    project = client.post("/projects", json={"name": "Mapping"}, headers=as_user("alice")).json()[
        "id"
    ]
    files = app.state.document_files
    first = seed(app, project)
    analysis = load_analysis(files, project, first.id, 1)
    segments = [load_segment(files, project, first.id, 0, 1)]
    app.state.source_knowledge.publish(first, analysis, segments)
    source = source_projection(first, analysis, segments)
    concept = next(n for n in source.nodes if n.kind == "concept")
    mapping = {
        "node": concept.id,
        "document_id": first.id,
        "analysis_version": 1,
        "page": concept.properties["source_page"],
        "concept": "customer",
        "table": "table",
        "columns": ["id"],
        "change_id": "applied",
    }
    second = seed(app, project, version=2)
    next_source = source_projection(
        second,
        load_analysis(files, project, second.id, 2),
        [load_segment(files, project, second.id, 0, 2)],
    )
    assert validated(files, project, second, next_source, [mapping])[0]["analysis_version"] == 2
    changed = seed(app, project, version=3, text="Customers exclude guests.")
    changed_source = source_projection(
        changed,
        load_analysis(files, project, changed.id, 3),
        [load_segment(files, project, changed.id, 0, 3)],
    )
    assert validated(files, project, changed, changed_source, [mapping]) == []
