from datetime import UTC, datetime

from application.documents.document_store import save_segment
from application.projects.access import Role
from core.documents.model import Document, DocumentAnalysis, Segment
from core.query.firewall import DataScope


def setup(app, client, as_user):
    project = client.post("/projects", json={"name": "documents"}, headers=as_user("alice")).json()[
        "id"
    ]
    app.state.projects.add_member(project, "reader", Role.VIEWER)
    document = Document(
        id="document",
        project_id=project,
        name="policy.txt",
        media_type="text/plain",
        uploaded_by="alice",
        uploaded_at=datetime.now(UTC),
        status="analyzed",
        analysis_version=1,
        content_version=1,
        segments=1,
    )
    segment = Segment(index=0, kind="section", text="A license can precede enrollment.")
    save_segment(app.state.document_files, project, document.id, segment, 1)
    analysis = DocumentAnalysis(
        project_id=project,
        document_id=document.id,
        version=1,
        created_at=datetime.now(UTC),
        model="test",
        prompt_version="test",
        content_version=1,
    )
    service = app.state.document_search
    service.dimensions = 2
    service.embed = lambda *_: [1.0, 0.0]
    service.index(document, analysis, [segment])
    app.state.documents.put(document.model_copy(update={"search_indexed": True}))
    return project, service


def test_semantic_document_search_checks_scope_before_and_after_model_work(app, client, as_user):
    project, service = setup(app, client, as_user)
    path = f"/projects/{project}/documents/search/meaning"
    calls = []

    def embedding(text, purpose):
        calls.append((text, purpose))
        return [1.0, 0.0]

    service.embed = embedding
    denied = client.get(path, params={"query": "등록"}, headers=as_user("outsider"))
    assert denied.status_code in {403, 404}
    assert not calls
    found = client.get(path, params={"query": "등록"}, headers=as_user("reader"))
    assert found.status_code == 200
    assert found.json()["matches"][0]["evidence"]["quote"] == "A license can precede enrollment."

    def revoked(text, purpose):
        app.state.projects.set_scope(project, "reader", DataScope(tables=frozenset()))
        return [1.0, 0.0]

    service.embed = revoked
    changed = client.get(path, params={"query": "다른 질문"}, headers=as_user("reader"))
    assert changed.status_code == 403
    assert "matches" not in changed.json()
