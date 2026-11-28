"""search-backfill loads what the release before indexed (S3 Vectors) into the search
index, from the vectors its shards keep (nothing embedded again), and marks a record only
while the version loaded is still its current one."""

import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from application.documents.document_search import INDEXED, DocumentSearch
from application.documents.document_store import (
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
    save_segment,
)
from application.search.search_index import DOCUMENTS, InMemorySearchIndex
from core.documents.model import Document, DocumentAnalysis, Segment

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
try:
    from ops.stack import backfill_search
finally:
    sys.path.pop(0)


def shard_only(search, project, id, status="analyzed"):
    """A document as the release before left it: shards and manifest, indexed elsewhere."""
    document = Document(
        project_id=project,
        id=id,
        name=f"{id}.txt",
        media_type="text/plain",
        uploaded_by="author",
        uploaded_at=datetime.now(UTC),
        status=status,
        analysis_version=1,
        content_version=1,
        processing_version=1,
    )
    segment = Segment(index=0, kind="section", text=f"{id} policy")
    save_segment(search.files, project, id, segment, 1)
    analysis = DocumentAnalysis(
        project_id=project,
        document_id=id,
        version=1,
        created_at=datetime.now(UTC),
        model="test",
        prompt_version="test",
        content_version=1,
    )
    search.index(document, analysis, [segment])
    # Its chunk and its card.
    search.index_records.delete(DOCUMENTS, [f"{project}#{id}#1#0", f"{project}#{id}#1#1"])
    search.documents.put(
        document.model_copy(update={"search_indexed": True, "search_index": "s3vectors-1"})
    )


@pytest.fixture
def world():
    memory = InMemorySearchIndex(2)
    search = DocumentSearch(
        InMemoryDocumentRepository(),
        InMemoryDocumentFiles(),
        lambda *_: [1.0, 0.0],
        "test",
        memory.index(),
        2,
        ready_wait_s=0,
    )
    shard_only(search, "project", "one")
    shard_only(search, "project", "two")
    shard_only(search, "project", "failed", status="failed")
    search.embed = lambda *_: pytest.fail("The shards hold the vectors")
    return search, memory


def test_a_dry_run_counts_and_writes_nothing(world):
    search, memory = world
    records = {d.id: d for d in search.documents.list("project")}
    totals = backfill_search(search.documents, search, ["project"], apply=False)
    assert totals == {"documents": 2, "chunks": 0, "changed": 0, "failed": 0}
    assert not memory.items[DOCUMENTS]
    assert {d.id: d for d in search.documents.list("project")} == records


def test_apply_loads_and_marks_and_again_is_free(world):
    search, memory = world
    totals = backfill_search(search.documents, search, ["project"], apply=True)
    assert totals == {"documents": 2, "chunks": 4, "changed": 0, "failed": 0}
    assert set(memory.items[DOCUMENTS]) == {
        f"project#{d}#1#{n}" for d in ("one", "two") for n in (0, 1)
    }
    marked = {d.id: d.search_index for d in search.documents.list("project")}
    assert marked == {"one": INDEXED, "two": INDEXED, "failed": "s3vectors-1"}
    assert backfill_search(search.documents, search, ["project"], apply=True)["documents"] == 0
    search.embed = lambda *_: [1.0, 0.0]
    found = search.search("project", "policy")
    assert {m["document_id"] for m in found["matches"]} == {"one", "two"}
    assert found["unavailable_documents"] == ["failed"]


def test_a_document_analysed_again_meanwhile_is_left_to_its_new_analysis(world):
    search, _ = world
    real = search.documents.get

    class Moved:
        def __getattr__(self, name):
            return getattr(search.documents, name)

        def get(self, project, id):
            found = real(project, id)
            return found.model_copy(update={"analysis_version": 2}) if id == "one" else found

    totals = backfill_search(Moved(), search, ["project"], apply=True)
    assert totals["changed"] == 1 and totals["documents"] == 1
    assert search.documents.get("project", "one").search_index == "s3vectors-1"
