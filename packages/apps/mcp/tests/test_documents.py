import asyncio
from datetime import UTC, datetime

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError
from mcp_contract.api import ApiError, KnoriaApi
from mcp_contract.documents import (
    evidence,
    knowledge,
    listed,
    revision,
    search,
    semantic_search,
    version_revision,
)

from application.documents.document_store import outline_key, save_analysis, save_segment
from core.documents.model import DocumentAnalysis, Outline, OutlineItem, Segment


def run(api_app, use, user="alice"):
    async def call():
        async with httpx.AsyncClient(
            base_url="http://test",
            transport=httpx.ASGITransport(app=api_app),
            headers={"Authorization": f"Bearer {user}"},
        ) as client:
            return await use(KnoriaApi(client))

    return asyncio.run(call())


def test_document_search_quotes_are_source_substrings_and_evidence_keeps_the_revision(api_app):
    found = run(api_app, lambda api: search(api, "alpha", "refunds", None, 10, ""))
    [hit] = found["matches"]
    assert hit["location"]["page"] == 1
    assert hit["quote"] == "alpha source. Refunds are allowed within seven days."
    source = run(
        api_app,
        lambda api: evidence(
            api,
            "alpha",
            "policy",
            hit["location"]["index"],
            hit["start"],
            hit["end"] - hit["start"],
            hit["source_revision"],
        ),
    )
    assert source["text"] == hit["quote"]
    assert source["uri"] == hit["uri"] and source["untrusted_content"]
    assert "original-alpha" not in source["uri"]
    assert found["complete"] and found["next_cursor"] is None


def test_metadata_and_extracted_statements_are_distinct_from_operational_knowledge(api_app):
    meta = run(api_app, lambda api: listed(api, "alpha", "refund", 0, 20))
    assert meta["documents"][0]["name"] == "alpha-policy.pdf"
    found = run(api_app, lambda api: knowledge(api, "alpha", "policy", "statements", 0, 10))
    assert found["authority"] == "document_assertion"
    assert found["items"][0]["evidence"]["quote"] == "Refunds are allowed within seven days."
    assert found["analysis_version"] == 1


def test_changed_documents_reject_old_citations(api_app):
    doc = api_app.state.documents.get("alpha", "policy")
    old = revision(doc.model_dump(mode="json"))
    api_app.state.documents.put(doc.model_copy(update={"analysis_version": 2}))
    with pytest.raises(Exception, match="changed"):
        run(api_app, lambda api: evidence(api, "alpha", "policy", 0, 0, 300, old))


@pytest.mark.parametrize("user", ["bob", "limited"])
def test_document_search_exposes_only_the_api_permitted_documents(api_app, user):
    if user == "limited":
        result = run(api_app, lambda api: search(api, "alpha", "refund", None, 10, ""), user)
        assert result["matches"] == []
        assert "alpha-policy" not in str(result)
        return
    with pytest.raises(ApiError) as refused:
        run(api_app, lambda api: search(api, "alpha", "refund", None, 10, ""), user)
    assert refused.value.status == 404
    assert "alpha-policy" not in str(refused.value)


def test_full_text_search_continues_after_its_scan_budget_without_duplicates(api_app, monkeypatch):
    from mcp_contract import documents

    monkeypatch.setattr(documents, "SCAN_SEGMENTS", 2)
    first = run(api_app, lambda api: search(api, "alpha", "team", None, 10, ""))
    assert not first["complete"] and first["matches"] == [] and first["next_cursor"]
    second = run(api_app, lambda api: search(api, "alpha", "team", None, 10, first["next_cursor"]))
    assert second["complete"]
    assert [hit["location"]["index"] for hit in second["matches"]] == [2]
    with pytest.raises(Exception, match="cursor"):
        run(api_app, lambda api: search(api, "alpha", "fees", None, 10, first["next_cursor"]))
    with pytest.raises(ToolError):
        run(api_app, lambda api: search(api, "beta", "team", None, 10, first["next_cursor"]), "bob")


def test_a_stale_catalog_cursor_is_refused_after_reanalysis(api_app, monkeypatch):
    from mcp_contract import documents

    monkeypatch.setattr(documents, "SCAN_SEGMENTS", 1)
    first = run(api_app, lambda api: search(api, "alpha", "team", None, 10, ""))
    doc = api_app.state.documents.get("alpha", "policy")
    api_app.state.documents.put(doc.model_copy(update={"analysis_version": 2}))
    with pytest.raises(Exception, match="cursor"):
        run(api_app, lambda api: search(api, "alpha", "team", None, 10, first["next_cursor"]))


def test_evidence_pages_long_unicode_text_without_changing_offsets(api_app):
    text = "한글🙂Straße " * 500
    save_segment(
        api_app.state.document_files,
        "alpha",
        "policy",
        Segment(index=0, kind="page", page=1, text=text),
    )
    found = run(api_app, lambda api: evidence(api, "alpha", "policy", 0, 20, 100, ""))
    assert found["text"] == text[20:120]
    assert found["start"] == 20 and found["end"] == found["next_start"] == 120
    assert found["offset_unit"] == "unicode_codepoints"


def test_unread_source_gaps_are_not_lost_on_later_search_pages(api_app, monkeypatch):
    from mcp_contract import documents

    monkeypatch.setattr(documents, "SCAN_SEGMENTS", 1)
    save_segment(
        api_app.state.document_files,
        "alpha",
        "policy",
        Segment(index=0, kind="page", page=1, text="", unread=True),
    )
    found = run(api_app, lambda api: search(api, "alpha", "team", None, 10, ""))
    assert not found["complete"] and found["unread_segments"] == 1
    while found["next_cursor"]:
        cursor = found["next_cursor"]
        found = run(
            api_app, lambda api, cursor=cursor: search(api, "alpha", "team", None, 10, cursor)
        )
    assert found["scan_complete"] and not found["complete"]


def test_versioned_evidence_survives_reanalysis_and_never_reads_unpublished_artifacts(api_app):
    document = api_app.state.documents.get("alpha", "policy").model_copy(
        update={
            "id": "versioned",
            "name": "versioned.txt",
            "analysis_version": 2,
            "content_version": 2,
            "segments": 1,
            "status": "processing",
        }
    )
    api_app.state.documents.put(document)
    for version in (1, 2, 3):
        save_segment(
            api_app.state.document_files,
            "alpha",
            "versioned",
            Segment(index=0, kind="section", text=f"Evidence version {version}"),
            version,
        )
        save_analysis(
            api_app.state.document_files,
            DocumentAnalysis(
                project_id="alpha",
                document_id="versioned",
                version=version,
                created_at=datetime.now(UTC),
                model="test",
                prompt_version="test",
                summary=f"Summary {version}",
                content_version=version,
            ),
        )
        api_app.state.document_files.put_json(
            outline_key("alpha", "versioned", version),
            Outline(
                document_id="versioned",
                analysis_version=version,
                items=[OutlineItem(index=0, kind="section")],
            ).model_dump_json(),
        )
    stamp = version_revision(document.model_dump(mode="json"), 1)
    found = run(api_app, lambda api: evidence(api, "alpha", "versioned", 0, 0, 200, stamp, 1))
    assert found["text"] == "Evidence version 1"
    assert found["document"]["analysis_version"] == 1
    assert found["document"]["summary"] == "Summary 1"
    assert not found["document"]["is_current_analysis"]
    assert "/analyses/1/" in found["uri"]
    with pytest.raises(ApiError) as refused:
        run(api_app, lambda api: evidence(api, "alpha", "versioned", 0, 0, 200, "", 3))
    assert refused.value.status == 404


def semantic_index(api_app):
    """Both projects' policy, indexed as the worker indexes it, the vectors in memory."""
    from application.documents.document_store import load_analysis, load_segment
    from application.documents.document_vectors import InMemoryDocumentVectors

    memory = InMemoryDocumentVectors(2)
    search = api_app.state.document_search
    search.dimensions, search.vectors, search.embed = 2, memory.index(), lambda *_: [1.0, 0.0]
    for project in ("alpha", "beta"):
        document = api_app.state.documents.get(project, "policy")
        segments = [
            load_segment(api_app.state.document_files, project, "policy", i) for i in range(3)
        ]
        analysis = load_analysis(api_app.state.document_files, project, "policy", 1)
        marker = search.index(document, analysis, segments)
        api_app.state.documents.put(
            document.model_copy(update={"search_indexed": True, "search_index": marker})
        )
    return memory


def test_semantic_search_is_a_path_mcp_may_call_and_keeps_to_the_project(api_app):
    memory = semantic_index(api_app)
    found = run(api_app, lambda api: semantic_search(api, "alpha", "refund window", None, 5, ""))
    assert found["matches"] and {m["document_id"] for m in found["matches"]} == {"policy"}
    assert all(
        m["evidence"]["quote"] != "beta source. Refunds are allowed within seven days."
        for m in found["matches"]
    )
    assert all(m["source_revision"] and m["uri"] for m in found["matches"])
    assert all(q["$and"][0] == {"project_id": "alpha"} for q in memory.queries)


@pytest.mark.parametrize("user", ["bob", "limited"])
def test_semantic_search_stays_with_the_api_project_and_whole_data_permissions(api_app, user):
    memory = semantic_index(api_app)
    with pytest.raises(ApiError) as refused:
        run(api_app, lambda api: semantic_search(api, "alpha", "refund", None, 5, ""), user)
    assert refused.value.status == (404 if user == "bob" else 403)
    assert memory.queries == []


def test_reanalysis_reads_published_body_in_search_and_followup_evidence(api_app):
    from core.documents.model import DocumentPublication

    doc = api_app.state.documents.get("alpha", "policy")
    files = api_app.state.document_files
    text = {1: "Annual license costs 10 USD.", 2: "Annual license costs 900 USD."}
    for version, content in text.items():
        save_segment(
            files, "alpha", doc.id, Segment(index=0, kind="section", text=content), version
        )
        files.put_json(
            outline_key("alpha", doc.id, version),
            Outline(
                document_id=doc.id, items=[OutlineItem(index=0, kind="section", title="Price")]
            ).model_dump_json(),
        )
        save_analysis(
            files,
            DocumentAnalysis(
                project_id="alpha",
                document_id=doc.id,
                version=version,
                content_version=version,
                created_at=datetime.now(UTC),
                model="test",
                prompt_version="test",
            ),
        )
    api_app.state.documents.put(
        doc.model_copy(
            update={
                "status": "processing",
                "content_version": 2,
                "processing_version": 2,
                "previous_publication": DocumentPublication(
                    analysis_version=1,
                    content_version=1,
                    segments=1,
                    sha256=doc.sha256,
                    file_version=doc.file_version,
                ),
            }
        )
    )
    found = run(api_app, lambda api: search(api, "alpha", "Annual license", doc.id, 10, ""))
    [hit] = found["matches"]
    assert hit["analysis_version"] == 1
    assert hit["quote"] == text[1]
    for stamp in ("", hit["source_revision"]):
        result = run(
            api_app, lambda api, stamp=stamp: evidence(api, "alpha", doc.id, 0, 0, 1000, stamp)
        )
        assert result["text"] == text[1]
        assert result["document"]["analysis_version"] == 1
        assert result["uri"] == hit["uri"]


def test_answer_list_withholds_rejected_extraction_but_preserves_original_evidence(api_app):
    doc = api_app.state.documents.get("alpha", "policy")
    doc = doc.model_copy(
        update={"summary": "REJECTED_SUMMARY", "concepts": {"REJECTED_CONCEPT": 1}}
    )
    api_app.state.documents.put(doc)
    api_app.state.source_knowledge.block(doc, "old-case", "source.legacy_rejection_scope_unknown")
    result = run(api_app, lambda api: listed(api, "alpha", "", 0, 20))
    described = next(d for d in result["documents"] if d["id"] == doc.id)
    assert described["summary"] == ""
    assert described["concepts"] == {}
    assert described["claims_withheld"]
    assert run(api_app, lambda api: listed(api, "alpha", "REJECTED", 0, 20))["total"] == 0
    result = run(api_app, lambda api: evidence(api, "alpha", doc.id, 0, 0, 1000, ""))
    assert result["text"]
    assert result["document"]["claims_withheld"]


class SemanticMetadataApi:
    def __init__(self, document_ids, *, changed=None, refused=None):
        self.matches = [
            {"document_id": id, "analysis_version": 1, "evidence": {"segment": i}}
            for i, id in enumerate(document_ids)
        ]
        self.changed = changed or {}
        self.refused = refused
        self.reads = []
        self.active = 0
        self.peak = 0

    async def get(self, path, params=None):
        if path.endswith("/search/meaning"):
            return {"matches": self.matches, "next_cursor": "next-page"}
        assert params == {"purpose": "answer"}
        assert path.startswith("/projects/alpha/documents/")
        id = path.rsplit("/", 1)[1]
        self.reads.append(id)
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            # Yield deterministically: overlapping reads need no timing assumption.
            await asyncio.sleep(0)
            if self.refused and id == "doc-2":
                raise self.refused
            return {
                "project_id": "alpha",
                "id": id,
                "analysis_version": 1,
                "status": "analyzed",
                "file_version": "original",
                "sha256": "a" * 64,
                **self.changed.get(id, {}),
            }
        finally:
            self.active -= 1

    async def post(self, path, body):
        raise AssertionError("A source search must not write")


def test_semantic_metadata_reads_overlap_are_bounded_and_preserve_hit_order():
    ids = [f"doc-{i}" for i in range(18)] + ["doc-2", "doc-0"]
    api = SemanticMetadataApi(ids)
    found = asyncio.run(semantic_search(api, "alpha", "refund window", None, 20, ""))
    assert 1 < api.peak <= 6
    assert api.reads == list(dict.fromkeys(ids))
    assert api.active == 0
    assert [hit["document_id"] for hit in found["matches"]] == ids
    assert [hit["evidence"]["segment"] for hit in found["matches"]] == list(range(len(ids)))
    assert all(hit["source_revision"] and hit["uri"] for hit in found["matches"])
    assert found["matches"][2]["source_revision"] == found["matches"][-2]["source_revision"]
    assert found["next_cursor"] == "next-page"


@pytest.mark.parametrize("changed", [{"analysis_version": 2}, {"status": "processing"}])
def test_semantic_parallel_metadata_still_rejects_changed_publications(changed):
    api = SemanticMetadataApi(["doc-0", "doc-1", "doc-2"], changed={"doc-2": changed})
    with pytest.raises(ToolError, match="changed during search"):
        asyncio.run(semantic_search(api, "alpha", "refund window", None, 20, ""))
    assert api.active == 0


def test_semantic_parallel_metadata_preserves_access_refusal_and_finishes_reads():
    refused = ApiError(403, "Document access was revoked")
    api = SemanticMetadataApi([f"doc-{i}" for i in range(12)], refused=refused)
    with pytest.raises(ApiError) as raised:
        asyncio.run(semantic_search(api, "alpha", "refund window", None, 20, ""))
    assert raised.value is refused
    assert raised.value.status == 403
    assert api.active == 0
    assert all("uri" not in hit for hit in api.matches)
