"""Failure recovery touches current metadata only, never an earlier analysis or source."""

from datetime import UTC, datetime, timedelta

import pytest

from application.documents.content_snapshot import (
    legacy_content_version,
    snapshot_key,
    snapshot_legacy_content,
)
from application.documents.document_pipeline import DocumentPipeline, _failed_key, _part_key
from application.documents.document_store import (
    DocumentBusy,
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
    analysis_key,
    load_segment,
    original_key,
    outline_key,
    save_segment,
)
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository
from core.documents.extract import Validated
from core.documents.model import (
    Document,
    DocumentAnalysis,
    DocumentKnowledgeBasis,
    DocumentQuality,
    Segment,
)


@pytest.fixture(params=[False, True], ids=["versioned", "legacy"])
def attempt(request):
    now = datetime(2026, 10, 12, tzinfo=UTC)
    published = Document(
        id="document",
        project_id="project",
        name="policy.md",
        media_type="text/markdown",
        uploaded_by="author",
        uploaded_at=now,
        started_at=now,
        status="analyzed",
        stage="done",
        analysis_version=1,
        content_version=None if request.param else 1,
        processing_version=1,
        processing_started_at=now,
        segments=1,
        summary="Published summary",
        quality=DocumentQuality(segments=1, described=1),
    )
    files = InMemoryDocumentFiles()
    history = DocumentAnalysis(
        project_id="project",
        document_id="document",
        version=1,
        created_at=now,
        model="test",
        prompt_version="old",
        summary=published.summary,
        content_version=published.content_version,
    )
    files.put_json(
        analysis_key("project", "document", 1),
        history.model_dump_json(exclude={"content_version", "overview", "quality"})
        if request.param
        else history.model_dump_json(),
    )
    save_segment(
        files,
        "project",
        "document",
        Segment(
            index=0,
            kind="section",
            text="The previously published evidence.",
        ),
        published.content_version,
    )
    files.put_json(
        outline_key("project", "document", published.content_version),
        '{"document_id":"document","analysis_version":1,"items":[{"index":0,"kind":"section"}]}',
    )
    before = {key: tuple(versions) for key, versions in files.items.items()}
    documents = InMemoryDocumentRepository()
    documents.put(published)
    running = published.model_copy(
        update={
            "status": "processing",
            "stage": "resolve",
            "step": "summarize",
            "started_at": now + timedelta(minutes=1),
            "processing_started_at": now + timedelta(minutes=1),
            "processing_version": 2,
            "content_version": 2,
            "segments": 7,
            "quality": None,
            "previous_publication": published.publication(),
            "knowledge_basis": DocumentKnowledgeBasis(),
        }
    )
    documents.start(running, seen="analyzed")
    pipeline = DocumentPipeline(
        documents=documents,
        files=files,
        artifacts=None,
        knowledge=InMemoryKnowledgeRepository(),
        changes=None,
        model_id="unused",
        query_factory=lambda *_: pytest.fail("Failure recovery must not query data"),
        model_client=lambda: pytest.fail("Failure recovery must not invoke models"),
        graph_loader=lambda *_: pytest.fail("Failure recovery must not replace a graph"),
    )
    event = {
        "project_id": "project",
        "document_id": "document",
        "version": 2,
        "request": {"started_at": running.started_at.isoformat()},
    }
    return pipeline, published, running, event, before


def unchanged_files(files, before):
    for key, versions in before.items():
        assert tuple(files.items[key]) == versions


def test_preparing_new_content_does_not_rewrite_the_existing_analysis_or_its_evidence(attempt):
    pipeline, published, running, event, before = attempt
    pipeline.files.write(
        original_key(running),
        b"# First\nNew content.\n\n# Second\nAnother section.",
        "text/markdown",
    )
    prepared = pipeline.prepare(event)
    assert prepared["version"] == 2 and prepared["segments"] == 2
    unchanged_files(pipeline.files, before)
    current = pipeline.documents.get("project", "document")
    assert current.content_version == 2 and current.segments == 2
    assert current.previous_publication.segments == published.segments == 1
    pipeline.fail({**event, "error": {"Cause": "new attempt failed"}})
    current = pipeline.documents.get("project", "document")
    assert current.content_version == published.content_version
    assert current.segments == published.segments
    unchanged_files(pipeline.files, before)


def test_failure_preserves_the_original_error_and_never_reads_or_rewrites_history(
    attempt, monkeypatch
):
    pipeline, published, running, event, before = attempt
    monkeypatch.setattr(
        pipeline.files,
        "get_json",
        lambda _: pytest.fail("Failure handling must not re-read historical artifacts"),
    )
    result = pipeline.fail({**event, "error": {"Cause": "The current model request failed"}})
    assert result == {"failed": "document"}
    current = pipeline.documents.get("project", "document")
    assert current.status == "failed"
    assert current.error == "The current model request failed"
    assert current.analysis_version == published.analysis_version
    assert current.content_version == published.content_version
    assert current.segments == published.segments == 1
    assert current.summary == published.summary
    assert current.quality == published.quality
    assert current.quality is not published.quality
    assert current.previous_publication.quality is not published.quality
    assert current.processing_version == 2
    assert running.segments == 7 and running.status == "processing"
    unchanged_files(pipeline.files, before)


def test_a_partial_reanalysis_restores_the_prior_segment_count_without_mutating_artifacts(attempt):
    pipeline, published, running, event, before = attempt
    part = _part_key(running, 2, 1)
    pipeline.files.put_json(
        part,
        Validated(
            summary="",
            entities=[],
            relations=[],
            statements=[],
            class_proposals=[],
            relation_proposals=[],
            rejected=[],
        ).model_dump_json(),
    )
    pipeline.files.put_json(_failed_key(part), '{"error":"a current batch failed"}')
    result = pipeline.publish({**event, "batches": [{"number": 1}]})
    assert result["kept"] and result["version"] == 1
    current = pipeline.documents.get("project", "document")
    assert current.status == "analyzed" and current.segments == 1
    assert current.content_version == published.content_version
    assert current.failed_batches == {1: "a current batch failed"}
    unchanged_files(pipeline.files, before)
    serialized = current.model_dump_json()
    assert pipeline.fail({**event, "error": {"Cause": "late error"}}) == {"stale": "document"}
    assert pipeline.documents.get("project", "document").model_dump_json() == serialized


def test_a_late_failure_or_publish_cannot_touch_the_next_attempt(attempt, monkeypatch):
    pipeline, _published, running, event, before = attempt
    next_attempt = running.model_copy(
        update={
            "started_at": running.started_at + timedelta(minutes=1),
            "processing_started_at": running.started_at + timedelta(minutes=1),
            "processing_version": 3,
            "content_version": 3,
        }
    )
    pipeline.documents.start(next_attempt, seen="processing")
    serialized = pipeline.documents.get("project", "document").model_dump_json()
    monkeypatch.setattr(
        pipeline.files,
        "get_json",
        lambda _: pytest.fail("A stale attempt must not read artifacts"),
    )
    assert pipeline.fail({**event, "error": {"Cause": "late failure"}}) == {"stale": "document"}
    with pytest.raises(DocumentBusy):
        pipeline.publish({**event, "batches": []})
    assert pipeline.documents.get("project", "document").model_dump_json() == serialized
    unchanged_files(pipeline.files, before)


@pytest.mark.parametrize("attempt", [True], indirect=True)
def test_a_legacy_snapshot_is_additive_and_never_reserializes_the_old_analysis(attempt):
    pipeline, _published, running, _event, before = attempt
    files = pipeline.files
    snapshot_legacy_content(files, running)
    unchanged_files(files, before)
    assert legacy_content_version(files, "project", "document", 1) == 1
    assert (
        load_segment(files, "project", "document", 0, 1).text
        == "The previously published evidence."
    )
    # The mutable compatibility view can advance without changing historical evidence.
    save_segment(files, "project", "document", Segment(index=0, kind="section", text="New view"))
    frozen = {key: tuple(values) for key, values in files.items.items()}
    snapshot_legacy_content(files, running)
    unchanged_files(files, frozen)
    assert (
        load_segment(files, "project", "document", 0, 1).text
        == "The previously published evidence."
    )
    assert (
        tuple(files.items[analysis_key("project", "document", 1)])
        == before[analysis_key("project", "document", 1)]
    )


@pytest.mark.parametrize("attempt", [True], indirect=True)
def test_a_conflicting_historical_source_is_not_overwritten_by_snapshotting(attempt):
    pipeline, _published, running, _event, before = attempt
    files = pipeline.files
    save_segment(
        files, "project", "document", Segment(index=0, kind="section", text="Already pinned"), 1
    )
    frozen = {key: tuple(values) for key, values in files.items.items()}
    with pytest.raises(ValueError, match="historical source differs"):
        snapshot_legacy_content(files, running)
    unchanged_files(files, frozen)
    unchanged_files(files, before)
    assert files.stat(snapshot_key("project", "document", 1)) is None
    assert load_segment(files, "project", "document", 0, 1).text == "Already pinned"
