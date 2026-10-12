import base64
import json
from datetime import UTC, datetime

import pytest

from application.documents.document_search import DocumentSearch
from application.documents.document_store import (
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
    save_segment,
)
from core.documents.model import Document, DocumentAnalysis, Segment


def service():
    def embedding(text, _purpose):
        return [0.0, 1.0] if "revenue" in text.casefold() else [1.0, 0.0]

    return DocumentSearch(
        InMemoryDocumentRepository(), InMemoryDocumentFiles(), embedding, "test", 2
    )


def indexed(search, project, id, text):
    document = Document(
        project_id=project,
        id=id,
        name=id + ".txt",
        media_type="text/plain",
        uploaded_by="author",
        uploaded_at=datetime.now(UTC),
        status="analyzed",
        analysis_version=1,
        content_version=1,
        segments=1,
    )
    segment = Segment(index=0, kind="section", title=id, text=text)
    save_segment(search.files, project, id, segment, 1)
    analysis = DocumentAnalysis(
        project_id=project,
        document_id=id,
        version=1,
        created_at=datetime.now(UTC),
        model="test",
        prompt_version="test",
        summary=id,
        content_version=1,
    )
    search.index(document, analysis, [segment])
    search.documents.put(document.model_copy(update={"search_indexed": True}))
    return document


def test_semantic_matches_need_no_literal_word_overlap_and_return_real_source_offsets():
    search = service()
    source = "Devices may have a license assigned before their first enrollment."
    indexed(search, "project", "devices", source)
    indexed(search, "project", "revenue", "Monthly revenue is recorded on the invoice date.")
    result = search.search("project", "아직 등록하지 않은 기기", limit=1)
    [hit] = result["matches"]
    assert hit["document_id"] == "devices" and hit["analysis_version"] == 1
    evidence = hit["evidence"]
    assert source[evidence["start"] : evidence["end"]] == evidence["quote"]
    assert evidence["origin"] == "native"
    assert not result["incomplete"]


def test_other_projects_and_changed_source_text_are_not_returned():
    search = service()
    indexed(search, "other", "private", "Private policy.")
    indexed(search, "project", "owned", "Published policy.")
    with pytest.raises(LookupError):
        search.search("project", "policy", document_id="private")
    save_segment(
        search.files,
        "project",
        "owned",
        Segment(
            index=0,
            kind="section",
            text="Different content",
        ),
        1,
    )
    result = search.search("project", "policy")
    assert not result["matches"]
    assert result["unavailable_documents"] == ["owned"]


def test_search_continuation_is_bound_to_the_document_versions(monkeypatch):
    import application.documents.document_search as module

    monkeypatch.setattr(module, "SHARD_SIZE", 1)
    monkeypatch.setattr(module, "SEARCH_SHARDS", 1)
    search = service()
    indexed(search, "project", "long", "record " * 500)
    first = search.search("project", "record", limit=1)
    assert first["incomplete"] and first["next_cursor"]
    second = search.search("project", "record", limit=1, cursor=first["next_cursor"])
    assert second["matches"][0]["evidence"]["start"] > first["matches"][0]["evidence"]["start"]
    document = search.documents.get("project", "long")
    search.documents.put(document.model_copy(update={"analysis_version": 2}))
    with pytest.raises(ValueError, match="sources changed"):
        search.search("project", "record", cursor=first["next_cursor"])


def test_unindexed_documents_do_not_trigger_a_model_call():
    search = service()
    document = indexed(search, "project", "document", "Source.")
    search.documents.put(document.model_copy(update={"search_indexed": False}))
    search.embed = lambda *_: pytest.fail("No index exists, so there is no embedding work")
    result = search.search("project", "source")
    assert result["unavailable_documents"] == ["document"] and not result["matches"]


def test_index_limit_stops_before_embedding_or_publishing_a_manifest(monkeypatch):
    import application.documents.document_search as module

    monkeypatch.setattr(module, "MAX_CHUNKS", 1)
    search = service()
    search.embed = lambda *_: pytest.fail("Oversized input must not reach the model")
    with pytest.raises(ValueError, match="index bound"):
        indexed(search, "project", "long", "record " * 500)
    assert (
        search.files.stat("projects/project/documents/long/content/v0001/search/manifest.json")
        is None
    )


def test_invalid_cursor_shape_and_inconsistent_manifest_are_rejected():
    search = service()
    indexed(search, "project", "document", "Source.")
    with pytest.raises(ValueError, match="cursor is invalid"):
        search.search("project", "source", cursor=base64.urlsafe_b64encode(b"[]").decode())
    key = "projects/project/documents/document/content/v0001/search/manifest.json"
    manifest = json.loads(search.files.get_json(key))
    manifest["shards"] = 10_000
    search.files.put_json(key, json.dumps(manifest))
    with pytest.raises(ValueError, match="index manifest"):
        search.search("project", "source")
