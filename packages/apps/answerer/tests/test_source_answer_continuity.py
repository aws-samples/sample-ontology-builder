import json
from datetime import UTC, datetime

import pytest

from application.documents.collection_store import Collection, CollectionImport
from application.documents.collections import prefix
from application.documents.document_store import outline_key, save_analysis, save_segment
from application.questions.agent_loop import ModelReply
from core.documents.model import (
    Document,
    DocumentAnalysis,
    DocumentSource,
    Outline,
    OutlineItem,
    Segment,
)
from packages.apps.answerer.tests.test_agent import Model, create, run, tool


def project(app, client, as_user):
    app.state.document_chat = True
    return client.post(
        "/projects", json={"name": "Source boundaries"}, headers=as_user("alice")
    ).json()["id"]


def document(app, project, id="price", version=1):
    doc = Document(
        id=id,
        project_id=project,
        name="price.md",
        media_type="text/markdown",
        uploaded_by="alice",
        uploaded_at=datetime.now(UTC),
        status="analyzed",
        analysis_version=version,
        processing_version=version,
        content_version=version,
        segments=1,
        summary="Published price is 10 USD.",
    )
    for number in range(1, version + 1):
        text = f"Published price is {10 if number == 1 else 900} USD."
        save_analysis(
            app.state.document_files,
            DocumentAnalysis(
                project_id=project,
                document_id=id,
                version=number,
                content_version=number,
                created_at=doc.uploaded_at,
                model="test",
                prompt_version="test",
                summary=text,
            ),
        )
        save_segment(
            app.state.document_files,
            project,
            id,
            Segment(index=0, kind="section", text=text),
            number,
        )
        app.state.document_files.put_json(
            outline_key(project, id, number),
            Outline(document_id=id, items=[OutlineItem(index=0, kind="section")]).model_dump_json(),
        )
    app.state.documents.put(doc)
    return doc


def collection(app, project):
    doc = document(app, project)
    doc.source = DocumentSource(collection_id="collection", import_id="import", path="price.md")
    app.state.documents.put(doc)
    svc = app.state.document_collections
    head = svc.records.put(
        Collection(
            id="collection",
            project_id=project,
            name="Prices",
            created_at=doc.uploaded_at,
            created_by="alice",
            active_import="import",
            pending_import="import",
            document_ids=[doc.id],
        ),
        None,
    )
    svc.records.put_import(
        CollectionImport(
            id="import",
            project_id=project,
            collection_id=head.id,
            created_at=doc.uploaded_at,
            created_by="alice",
            phase="review",
            total=1,
            completed=1,
        ),
        None,
    )
    svc.files.put_json(
        prefix(project, head.id, "import") + "/manifest.json",
        json.dumps(
            {
                "units": [{"document_id": doc.id, "path": "price.md", "title": "Prices"}],
                "tables": [],
            }
        ),
    )
    return doc


@pytest.mark.parametrize("part", ["documents", "summary", "proposals"])
def test_collection_tool_withholds_generated_claims_and_records_sources(app, client, as_user, part):
    p = project(app, client, as_user)
    doc = collection(app, p)
    app.state.source_knowledge.block(doc, "rejected", "withdrawn extraction")
    model = Model(
        tool("get_document_collection", {"import_id": "import", "part": part}),
        ModelReply([{"text": "원문을 확인할 수 있습니다."}]),
    )
    receipt = create(client, as_user, p)
    run(app, model, p, receipt["turn"]["id"])
    turn = app.state.agent_service.get(p, receipt["turn"]["id"], "alice")
    assert turn.status == "completed"
    assert doc.summary not in json.dumps(model.requests[1])
    assert turn.source_revisions[doc.id]["claims_withheld"]
    assert turn.collection_revisions == {"collection": "import"}


def test_collection_source_blocked_during_final_response_is_not_published(app, client, as_user):
    p = project(app, client, as_user)
    doc = collection(app, p)

    class Block(Model):
        async def complete(self, *args):
            if self.requests:
                app.state.source_knowledge.block(doc, "rejected", "withdrawn extraction")
            return await super().complete(*args)

    model = Block(
        tool("get_document_collection", {"import_id": "import", "part": "summary"}),
        ModelReply([{"text": doc.summary}]),
    )
    receipt = create(client, as_user, p)
    run(app, model, p, receipt["turn"]["id"])
    turn = app.state.agent_service.get(p, receipt["turn"]["id"], "alice")
    assert doc.id in turn.source_revisions
    assert turn.status == "failed" and turn.text == ""


@pytest.mark.parametrize("deleted", ["before", "during", "never"])
def test_followup_inherits_only_available_source_evidence(app, client, as_user, deleted):
    p = project(app, client, as_user)
    doc = document(app, p)
    document(app, p, "unrelated")
    model = Model(
        tool("get_document_evidence", {"document_id": doc.id, "segment_index": 0}),
        ModelReply([{"text": doc.summary}]),
    )
    first = create(client, as_user, p, question="가격을 알려줘.")
    run(app, model, p, first["turn"]["id"])
    assert app.state.agent_service.get(p, first["turn"]["id"], "alice").status == "completed"

    def remove():
        assert (
            client.delete(f"/projects/{p}/documents/{doc.id}", headers=as_user("alice")).status_code
            == 204
        )

    if deleted == "before":
        remove()

    class Followup(Model):
        async def complete(self, *args):
            if deleted == "during":
                remove()
            return await super().complete(*args)

    followup = Followup(ModelReply([{"text": "후속 답변"}]))
    second = create(
        client,
        as_user,
        p,
        nonce="second-question-001",
        conversation_id=first["turn"]["conversation_id"],
        question="5개는 얼마인가?",
    )
    run(app, followup, p, second["turn"]["id"])
    turn = app.state.agent_service.get(p, second["turn"]["id"], "alice")
    context = json.dumps(followup.requests[0]["messages"])
    assert (doc.summary in context) == (deleted != "before")
    assert (doc.id in turn.source_revisions) == (deleted != "before")
    assert turn.status == ("failed" if deleted == "during" else "completed")
    if deleted == "during":
        assert turn.text == ""


@pytest.mark.parametrize("version", [1, 2])
def test_explicit_historical_evidence_uses_selected_publication(app, client, as_user, version):
    p = project(app, client, as_user)
    doc = document(app, p, version=2)
    model = Model(
        tool(
            "get_document_evidence",
            {"document_id": doc.id, "segment_index": 0, "analysis_version": version},
        ),
        ModelReply([{"text": "과거 자료 기준 답변"}]),
    )
    receipt = create(client, as_user, p)
    run(app, model, p, receipt["turn"]["id"])
    turn = app.state.agent_service.get(p, receipt["turn"]["id"], "alice")
    assert turn.status == "completed", turn.error
    assert turn.source_revisions[doc.id]["analysis_version"] == version
    assert turn.source_revisions[doc.id]["historical"]
    assert f"{10 if version == 1 else 900} USD" in json.dumps(model.requests[1]["messages"])


def test_direct_collection_table_read_is_fenced_when_import_is_cancelled(app, client, as_user):
    p = project(app, client, as_user)
    app.state.agent_chat = True
    svc = app.state.document_collections
    data = b"Product,Hours\nA,2\nA,4\n"
    head, imported, _ = svc.create(p, "Records", "alice", "", [("support.csv", len(data))])
    listing = json.loads(svc.files.get_json(prefix(p, head.id, imported.id) + "/listing.json"))
    svc.files.write(listing["files"][0]["key"], data, "application/octet-stream")
    svc.uploaded(p, imported.id, imported.version)
    svc.prepare({"project_id": p, "import_id": imported.id})

    class Cancel(Model):
        async def complete(self, *args):
            if self.requests:
                svc.cancel(p, imported.id, svc.imported(p, imported.id).version)
            return await super().complete(*args)

    model = Cancel(
        tool(
            "read_collection_table",
            {
                "import_id": imported.id,
                "path": "support.csv",
                "group_by": "Product",
                "aggregate": "average",
                "value_column": "Hours",
            },
        ),
        ModelReply([{"text": "평균 3시간입니다."}]),
    )
    receipt = create(client, as_user, p)
    run(app, model, p, receipt["turn"]["id"])
    turn = app.state.agent_service.get(p, receipt["turn"]["id"], "alice")
    assert turn.collection_revisions == {head.id: imported.id}
    assert turn.status == "failed" and turn.text == ""


@pytest.mark.parametrize("remove", [False, True])
def test_collection_answers_include_retained_members_and_keep_source_protection(
    app, client, as_user, remove
):
    import asyncio

    from knoria_api.auth import Principal
    from knoria_api.mcp_bridge import project_client

    p = project(app, client, as_user)
    svc = app.state.document_collections

    def upload(values, collection_id="", removals=()):
        head, item, _ = svc.create(
            p,
            "Documents",
            "alice",
            collection_id,
            [(path, len(text)) for path, text in values.items()],
        )
        listing = json.loads(svc.files.get_json(prefix(p, head.id, item.id) + "/listing.json"))
        for row in listing["files"]:
            svc.files.write(row["key"], values[row["path"]], "application/octet-stream")
        svc.uploaded(p, item.id, item.version)
        svc.prepare({"project_id": p, "import_id": item.id})
        item = svc.imported(p, item.id)
        for unit in svc.manifest(item)["units"]:
            doc = svc.documents.get(p, unit["document_id"])
            if doc.analysis_version:
                continue
            text = values[unit["path"]].decode()
            doc = doc.model_copy(
                update={
                    "status": "analyzed",
                    "analysis_version": 1,
                    "content_version": 1,
                    "segments": 1,
                    "summary": text,
                }
            )
            svc.documents.put(doc)
            save_analysis(
                svc.files,
                DocumentAnalysis(
                    project_id=p,
                    document_id=doc.id,
                    version=1,
                    content_version=1,
                    created_at=datetime.now(UTC),
                    model="test",
                    prompt_version="test",
                    summary=text,
                ),
            )
            save_segment(svc.files, p, doc.id, Segment(index=0, kind="section", text=text), 1)
        item = svc.confirm(p, item.id, item.version, list(removals))
        for unit in svc.manifest(item)["units"]:
            svc.record_document(
                {
                    "project_id": p,
                    "import_id": item.id,
                    "token": item.run_token,
                    "attempt": item.attempt,
                    "document_id": unit["document_id"],
                }
            )
        svc.finish({"project_id": p, "import_id": item.id, "token": item.run_token})
        return head, item

    head, _ = upload({"one.md": b"First source", "two.md": b"Second retained source"})
    _, second = upload({"one.md": b"First source"}, head.id, ["two.md"] if remove else [])

    async def read():
        async with project_client(app, Principal("alice", "alice"), p) as mcp:
            for part in ("documents", "summary"):
                result = await mcp.call("get_document_collection", import_id=second.id, part=part)
                assert result["total"] == (1 if remove else 2)
                assert {entry["path"] for entry in result["items"]} == (
                    {"one.md"} if remove else {"one.md", "two.md"}
                )
                assert len(result["source_documents"]) == result["total"]
            if not remove:
                page = await mcp.call(
                    "get_document_collection",
                    import_id=second.id,
                    part="summary",
                    offset=1,
                    limit=1,
                )
                assert page["items"][0]["path"] == "two.md" and len(page["source_documents"]) == 1
                doc = svc.documents.get(p, page["items"][0]["document_id"])
                app.state.source_knowledge.block(doc, "rejected", "withdrawn extraction")
                blocked = await mcp.call(
                    "get_document_collection", import_id=second.id, part="summary", query="two"
                )
                assert blocked["total"] == 1
                assert "Second retained source" not in json.dumps(blocked)
                assert blocked["source_documents"][0]["claims_withheld"]

    asyncio.run(read())
