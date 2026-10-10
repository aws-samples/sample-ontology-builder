import asyncio

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from adapters.execution.mcp.api import ApiError, KnoriaApi
from adapters.execution.mcp.documents import evidence, knowledge, listed, revision, search
from application.documents.document_store import save_segment
from core.documents.model import Segment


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
def test_document_access_stays_with_the_api_project_and_whole_data_permissions(api_app, user):
    with pytest.raises(ApiError) as refused:
        run(api_app, lambda api: search(api, "alpha", "refund", None, 10, ""), user)
    assert refused.value.status == (404 if user == "bob" else 403)
    assert "alpha-policy" not in str(refused.value)


def test_full_text_search_continues_after_its_scan_budget_without_duplicates(api_app, monkeypatch):
    from adapters.execution.mcp import documents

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
    from adapters.execution.mcp import documents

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
    from adapters.execution.mcp import documents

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
