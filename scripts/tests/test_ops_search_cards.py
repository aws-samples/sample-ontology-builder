"""search-cards indexes again each searched document whose current version has no card (it
was indexed before cards were), and leaves one that has."""

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import application.documents.document_search as module
from application.documents.document_search import DocumentSearch
from application.documents.document_store import (
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
    save_analysis,
    save_segment,
)
from application.search.search_index import DOCUMENTS, InMemorySearchIndex
from core.documents.model import Document, DocumentAnalysis, Segment

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
try:
    from ops.stack import card_search
finally:
    sys.path.pop(0)


def indexed(search, id, *, card=True):
    document = Document(
        project_id="project",
        id=id,
        name=f"{id}.txt",
        media_type="text/plain",
        uploaded_by="author",
        uploaded_at=datetime.now(UTC),
        status="analyzed",
        analysis_version=1,
        content_version=1,
        processing_version=1,
        segments=1,
    )
    segment = Segment(index=0, kind="section", text=f"{id} policy")
    save_segment(search.files, "project", id, segment, 1)
    analysis = DocumentAnalysis(
        project_id="project",
        document_id=id,
        version=1,
        created_at=datetime.now(UTC),
        model="test",
        prompt_version="test",
        summary=f"{id} summary",
        content_version=1,
    )
    save_analysis(search.files, analysis)
    marker = search.index(document, analysis, [segment])
    if not card:
        # As a release before cards left it: its chunk alone, in the index and its shard.
        search.index_records.delete(DOCUMENTS, [f"project#{id}#1#1"])
        prefix = f"projects/project/documents/{id}/content/v0001/search"
        shard = json.loads(search.files.get_json(f"{prefix}/00000.json"))[:1]
        search.files.put_json(f"{prefix}/00000.json", json.dumps(shard))
        manifest = json.loads(search.files.get_json(f"{prefix}/manifest.json"))
        search.files.put_json(f"{prefix}/manifest.json", json.dumps({**manifest, "chunks": 1}))
    search.documents.put(
        document.model_copy(update={"search_indexed": True, "search_index": marker})
    )


def test_a_version_indexed_before_cards_is_indexed_again_with_its_card():
    memory = InMemorySearchIndex(2)
    search = DocumentSearch(
        InMemoryDocumentRepository(),
        InMemoryDocumentFiles(),
        lambda *_: [1.0, 0.0],
        "test",
        memory.index(),
        2,
    )
    indexed(search, "old", card=False)
    indexed(search, "new")
    records = memory.items[DOCUMENTS]
    assert "project#old#1#1" not in records
    assert card_search(search.documents, search, ["project"], apply=False) == {
        "documents": 1,
        "carded": 1,
        "failed": 0,
    }
    assert "project#old#1#1" not in records
    assert card_search(search.documents, search, ["project"], apply=True)["documents"] == 1
    assert records["project#old#1#1"].fields["segment"] == module.CARD
    assert search.cards_current(search.documents.get("project", "old"))
    # Again is free.
    assert card_search(search.documents, search, ["project"], apply=True) == {
        "documents": 0,
        "carded": 2,
        "failed": 0,
    }
