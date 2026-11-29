"""A document translation round writes the words of each document not ready in every
language, stops starting one when its time is short (the next round goes on), and keeps
what it did; a failed document is counted and left for the next."""

from datetime import UTC, datetime

from application.artifacts import InMemoryArtifactStore
from application.documents.document_store import InMemoryDocumentRepository
from application.documents.document_translation import (
    DocumentTranslation,
    counts,
    last_record,
)
from core.documents.model import Document

LANGUAGES = ("ko", "en", "ja")


def document(id, texts):
    return Document(
        id=id,
        project_id="p",
        name=f"{id}.md",
        media_type="text/markdown",
        uploaded_by="u",
        uploaded_at=datetime.now(UTC),
        status="analyzed",
        analysis_version=1,
        texts=texts,
    )


def world(prepare):
    documents = InMemoryDocumentRepository()
    for d in (
        document("ready", {"en": "ready", "ja": "ready"}),
        document("half", {"en": "ready", "ja": "preparing"}),
        document("unsaid", {}),
    ):
        documents.put(d)
    artifacts = InMemoryArtifactStore()
    return (
        documents,
        artifacts,
        DocumentTranslation(documents, artifacts, lambda _: LANGUAGES, prepare),
    )


def test_counts_read_the_records_a_document_not_said_ready_is_missing():
    documents, _, _ = world(lambda *_: {})
    assert counts(documents.list("p"), LANGUAGES) == {
        "en": {"done": 2, "missing": 1},
        "ja": {"done": 1, "missing": 2},
    }


def test_a_round_writes_the_unready_and_stops_when_its_time_is_short():
    asked = []

    def prepare(project, id):
        asked.append(id)
        current = documents.get(project, id)
        documents.put(current.model_copy(update={"texts": {"en": "ready", "ja": "ready"}}))
        return {"failed": 0}

    documents, artifacts, translation = world(prepare)
    left = iter([1000.0, 0.0])
    record = translation.run("p", 0, lambda: next(left))
    assert len(asked) == 1 and record.more and record.prepared == 1
    record = translation.run("p", 1)
    assert sorted(asked) == ["half", "unsaid"] and not record.more
    assert record.missing == {"en": 0, "ja": 0}
    assert last_record(artifacts, "p") == record


def test_a_document_that_fails_is_counted_and_left_for_the_next_round():
    def prepare(project, id):
        if id == "half":
            raise TimeoutError("model")
        return {"failed": 1}

    _, _, translation = world(prepare)
    record = translation.run("p")
    assert (record.prepared, record.failed) == (0, 2) and record.error == "TimeoutError"
    assert record.missing == {"en": 1, "ja": 2}
