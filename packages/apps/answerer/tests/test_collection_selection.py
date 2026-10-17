import asyncio
import json
from datetime import UTC, datetime

import pytest

from application.documents.collections import prefix
from application.documents.document_store import outline_key, save_analysis, save_segment
from core.documents.model import (
    DocumentAnalysis,
    DocumentStatement,
    Evidence,
    Outline,
    OutlineItem,
    Segment,
)
from knoria_api.auth import Principal
from knoria_api.mcp_bridge import project_client
from packages.apps.answerer.tests.test_source_answer_continuity import project


def upload(svc, p, values, collection_id="", pending=()):
    head, item, _ = svc.create(
        p, "Documents", "alice", collection_id, [(path, len(text)) for path, text in values.items()]
    )
    listing = json.loads(svc.files.get_json(prefix(p, head.id, item.id) + "/listing.json"))
    for row in listing["files"]:
        svc.files.write(row["key"], values[row["path"]], "application/octet-stream")
    svc.uploaded(p, item.id, item.version)
    svc.prepare({"project_id": p, "import_id": item.id})
    item = svc.imported(p, item.id)
    for unit in svc.manifest(item)["units"]:
        doc = svc.documents.get(p, unit["document_id"])
        if doc.analysis_version or unit["path"] in pending:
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
        proof = Evidence(segment=0, quote=text, start=0, end=len(text))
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
                statements=[DocumentStatement(id="price", kind="fact", text=text, evidence=proof)],
            ),
        )
        save_segment(svc.files, p, doc.id, Segment(index=0, kind="section", text=text), 1)
        svc.files.put_json(
            outline_key(p, doc.id, 1),
            Outline(
                document_id=doc.id, items=[OutlineItem(index=0, kind="section")]
            ).model_dump_json(),
        )
    item = svc.confirm(p, item.id, item.version, [])
    for unit in svc.manifest(item)["units"]:
        if unit["path"] not in pending:
            svc.record_document(
                {
                    "project_id": p,
                    "import_id": item.id,
                    "token": item.run_token,
                    "attempt": item.attempt,
                    "document_id": unit["document_id"],
                }
            )
    if not pending:
        svc.finish({"project_id": p, "import_id": item.id, "token": item.run_token})
    return svc.head(p, head.id), svc.imported(p, item.id)


@pytest.mark.parametrize("end", ["cancel", "fail"])
def test_reverted_complete_page_is_current_across_answers_search_and_graph(
    app, client, as_user, end
):
    p = project(app, client, as_user)
    svc = app.state.document_collections
    head, _ = upload(svc, p, {"price.md": b"Price 10 USD"})
    original = svc.documents.get(p, head.document_ids[0])
    head, _ = upload(svc, p, {"price.md": b"Price 900 USD"}, head.id)
    replacement = svc.documents.get(p, head.document_ids[0])
    head, item = upload(
        svc, p, {"price.md": b"Price 10 USD", "slow.md": b"Waiting"}, head.id, pending=("slow.md",)
    )
    assert original.uploaded_at < replacement.uploaded_at
    assert item.completed == 1 and item.total == 2

    async def check(expected, price):
        async with project_client(app, Principal("alice", "alice"), p) as mcp:
            for part in ("documents", "summary"):
                result = await mcp.call("get_document_collection", import_id=item.id, part=part)
                shown = next(row for row in result["items"] if row["path"] == "price.md")
                assert shown["document_id"] == expected
                assert price in shown["document"]["summary"]
                assert {d["id"] for d in result["source_documents"]} == {expected}
            listed = await mcp.call("list_documents")
            assert [d["id"] for d in listed["documents"]] == [expected]
            found = await mcp.call("search_documents", query="USD")
            assert [hit["document_id"] for hit in found["matches"]] == [expected]
        assert [d.id for d in svc.searchable(p, head.id)] == [expected]
        assert app.state.source_knowledge.page(p)["source_revisions"][0]["document_id"] == expected

    asyncio.run(check(original.id, "10 USD"))
    if end == "cancel":
        svc.cancel(p, item.id, item.version)
        # A cancelled import is not an answer resource; the accepted source is still B.
        assert [d.id for d in app.state.document_reads.list(p)] == [replacement.id]
        assert [d.id for d in svc.searchable(p, head.id)] == [replacement.id]
    else:
        svc.fail(
            {
                "project_id": p,
                "import_id": item.id,
                "token": item.run_token,
                "error": "Remaining page failed",
            }
        )
        asyncio.run(check(replacement.id, "900 USD"))
    assert (
        app.state.source_knowledge.page(p)["source_revisions"][0]["document_id"] == replacement.id
    )
