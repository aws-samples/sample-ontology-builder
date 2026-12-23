"""A document's calculations read when it is published (application/documents/
calculation_readings.py): some at once, each kept as it is read, none of them the publish's
to fail or to outlast."""

import sys
import threading
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from application.artifacts import InMemoryArtifactStore
from application.documents import calculation_readings as module
from application.documents.calculation_readings import CalculationReader
from application.documents.document_pipeline import DocumentPipeline
from application.documents.document_store import InMemoryDocumentFiles, InMemoryDocumentRepository
from application.knowledge.expansion_intake import ExpansionIntake
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import InMemoryExpansionRepository
from application.knowledge.identifier_store import InMemoryIdentifierRepository
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version
from core.documents.model import Document, DocumentAnalysis, DocumentStatement, Evidence
from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_query_semantics import column, snapshot, table

NOW = datetime(2026, 12, 24, tzinfo=UTC)
KNOWN = snapshot([table("dw.moves", [column("distance", "double", "measure")])])
WORDS = ["Reach", "Pace", "Load", "Wait", "Drift", "Yield"]


def definition(word: str) -> DocumentDefinition:
    return DocumentDefinition(
        document_id="guide",
        document_name="Guide.pdf",
        word=word,
        meaning=f"{word} is worked out as this page says.",
        kind="metric",
        citations=[],
        quotes=[],
    )


@pytest.fixture
def reader() -> CalculationReader:
    documents = InMemoryDocumentRepository()
    documents.put_new(
        Document(
            id="guide",
            project_id="p",
            name="Guide.pdf",
            media_type="application/pdf",
            uploaded_by="alice",
            uploaded_at=NOW,
            status="analyzed",
            analysis_version=1,
            sha256="a" * 64,
        )
    )
    return CalculationReader(InMemoryDocumentFiles(), documents, "synthetic", object)


def run(reader: CalculationReader) -> dict[str, list[str] | None]:
    """What each definition was read as, in the order they were given."""
    given = [definition(w) for w in WORDS]
    found = reader(KNOWN, given, InMemoryExpansionRepository())
    assert [d.word for d in found] == WORDS
    return {d.word: d.calculation.detail if d.calculation else None for d in found}


def test_calculations_are_read_some_at_once_and_each_kept_with_its_own(reader, monkeypatch):
    # Each waits for as many as are read at once: one after another, none would go on.
    together = threading.Barrier(2)
    asked = []

    def read(_client, _model, _snapshot, d, _others, _shown):
        asked.append(d.word)
        together.wait(timeout=20)
        return ReadCalculation(why="missing", detail=[d.word])

    monkeypatch.setattr(module.dc, "read", read)
    assert run(reader) == {w: [w] for w in WORDS}
    assert sorted(asked) == sorted(WORDS)
    # Kept: the next registration asks nothing.
    assert run(reader) == {w: [w] for w in WORDS} and len(asked) == len(WORDS)


def test_a_reading_that_fails_leaves_its_definition_s_words_and_is_read_again(reader, monkeypatch):
    failing = {"Load"}

    def read(_client, _model, _snapshot, d, _others, _shown):
        if d.word in failing:
            raise TimeoutError("throttled")
        return ReadCalculation(why="missing", detail=[d.word])

    monkeypatch.setattr(module.dc, "read", read)
    assert run(reader) == {w: None if w == "Load" else [w] for w in WORDS}
    failing.clear()
    assert run(reader)["Load"] == ["Load"]


def test_none_is_begun_past_the_time_a_publish_has_and_the_next_registration_goes_on(
    reader, monkeypatch
):
    now = [0.0]
    asked = []

    def read(_client, _model, _snapshot, d, _others, _shown):
        asked.append(d.word)
        now[0] += module.READ_FOR_S / 2
        return ReadCalculation(why="missing", detail=[d.word])

    monkeypatch.setattr(module, "READ_AT_ONCE", 1)
    monkeypatch.setattr(module.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(module.dc, "read", read)
    assert run(reader) == {w: [w] if w in WORDS[:2] else None for w in WORDS}
    assert run(reader) == {w: [w] if w in WORDS[:4] else None for w in WORDS}
    assert asked == WORDS[:4]


def test_the_calculations_are_read_within_the_time_the_invocation_has_left(reader, monkeypatch):
    """What the registration needs after them is kept: with no more than that and a reading's
    own time left none is begun, and the definitions are registered with their words."""
    asked = []

    def read(_client, _model, _snapshot, d, _others, _shown):
        asked.append(d.word)
        return ReadCalculation(why="missing", detail=[d.word])

    monkeypatch.setattr(module.dc, "read", read)
    reader.remaining_s = lambda: module.REGISTER_RESERVE_S + module.READING_S
    assert run(reader) == dict.fromkeys(WORDS) and asked == []
    reader.remaining_s = lambda: 900.0
    assert run(reader) == {w: [w] for w in WORDS}


def test_a_reading_not_back_in_time_is_let_go_and_those_read_are_kept(reader, monkeypatch):
    begun, released = threading.Event(), threading.Event()
    answered = []

    def read(_client, _model, _snapshot, d, _others, _shown):
        if d.word == WORDS[-1]:
            begun.set()
            released.wait(30)
        else:
            assert begun.wait(30)
        answered.append(d.word)
        return ReadCalculation(why="missing", detail=[d.word])

    monkeypatch.setattr(module, "READ_AT_ONCE", len(WORDS))
    monkeypatch.setattr(module.dc, "read", read)
    reader.remaining_s = lambda: (
        module.REGISTER_RESERVE_S + 0.01 if len(answered) == len(WORDS) - 1 else 900.0
    )
    try:
        assert run(reader) == {w: [w] if w != WORDS[-1] else None for w in WORDS}
        assert not released.is_set()
    finally:
        released.set()


def test_a_publish_with_no_time_left_registers_its_definitions_by_their_words(reader, caplog):
    """No model is asked, neither for what a definition selects nor for how it is worked out:
    begun and cut off by the invocation's end, none of the document's would be registered."""
    artifacts, versions = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    publish_version(artifacts, versions, KNOWN, origin="t", applied="automatic", replaces=None)
    registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
    intake = ExpansionIntake(registry, "observe", InMemoryIdentifierRepository(), versions)
    asked = []

    def converse(**_: Any) -> Any:
        asked.append(1)
        raise TimeoutError("throttled")

    pipeline = DocumentPipeline(
        reader.documents,
        reader.files,
        artifacts,
        versions,
        "synthetic",
        query_factory=lambda *_: pytest.fail("This test must not query a source"),
        model_client=lambda: SimpleNamespace(converse=converse),
        expansion=intake,
    )
    said = "The reach of a move is its distance, less the way back."
    at = Evidence(segment=0, start=0, end=len(said), quote=said)
    analysis = DocumentAnalysis(
        project_id="p",
        document_id="guide",
        version=1,
        created_at=NOW,
        model="synthetic",
        prompt_version="1",
        knowledge_version=1,
        statements=[DocumentStatement(id="s", kind="metric", term="Reach", text=said, evidence=at)],
    )
    document = reader.documents.get("p", "guide")
    assert document is not None
    pipeline._after_publish(document, analysis, lambda: module.REGISTER_RESERVE_S)
    assert asked == [] and "document.definition_out_of_time document=guide" in caplog.text
    [case] = registry.records.page("p", "CASE#")[0]
    [candidate] = registry.records.page("p", "CANDIDATE#")[0]
    assert candidate.data["case_id"] == case.key.removeprefix("CASE#")
    # With the time for it, each is asked of.
    pipeline._after_publish(document, analysis.model_copy(update={"version": 2}), lambda: 900.0)
    assert len(asked) >= 2
