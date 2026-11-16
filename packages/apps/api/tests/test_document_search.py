from datetime import UTC, datetime

import pytest

from application.documents.document_store import save_segment
from application.projects.access import Role
from application.search.search_index import InMemorySearchIndex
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
    memory = InMemorySearchIndex(2)
    service.index_records = memory.index()
    service.embed = lambda *_: [1.0, 0.0]
    marker = service.index(document, analysis, [segment])
    app.state.documents.put(
        document.model_copy(
            update={"search_indexed": True, "search_index": marker, "processing_version": 1}
        )
    )
    return project, service, memory


def test_semantic_document_search_checks_scope_before_and_after_model_work(app, client, as_user):
    project, service, _ = setup(app, client, as_user)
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


def test_a_member_kept_to_part_of_the_data_queries_no_vectors(app, client, as_user):
    project, service, memory = setup(app, client, as_user)
    app.state.projects.set_scope(project, "reader", DataScope(tables=frozenset({"dw.sales"})))
    service.embed = lambda *_: pytest.fail("Refused before any model work")
    path = f"/projects/{project}/documents/search/meaning"
    refused = client.get(path, params={"query": "등록"}, headers=as_user("reader"))
    assert refused.status_code == 403
    assert memory.queries == []


def test_a_deleted_document_takes_its_vectors_with_it(app, client, as_user):
    project, _, memory = setup(app, client, as_user)
    assert any(key.startswith(f"{project}#document#") for key in memory.items["documents-v1"])
    gone = client.delete(f"/projects/{project}/documents/document", headers=as_user("alice"))
    assert gone.status_code == 204
    assert not memory.items["documents-v1"]


def test_the_api_embeds_a_query_within_its_request_s_time(app):
    from adapters.models.document_embeddings import DocumentEmbeddings

    embed = app.state.document_search.embed
    assert isinstance(embed, DocumentEmbeddings) and embed.interactive
