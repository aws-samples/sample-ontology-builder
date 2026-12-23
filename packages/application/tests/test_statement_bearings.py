"""What a document's rules bear on is read once, as the document is published, and kept beside
its analysis: read again only where a rule was left, and never in the publication's way."""

import json
import logging
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from application.artifacts import InMemoryArtifactStore
from application.documents import statement_bearings as module
from application.documents.document_pipeline import DocumentPipeline
from application.documents.document_store import (
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
    outline_key,
    save_analysis,
)
from application.documents.statement_bearings import (
    bearings_key,
    load_bearings,
    read_bearings,
    sections_of,
)
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository
from core.documents.bearings import TOOL
from core.documents.model import (
    Document,
    DocumentAnalysis,
    DocumentSource,
    DocumentStatement,
    Evidence,
    Outline,
    OutlineItem,
)

NOW = datetime(2026, 12, 24, tzinfo=UTC)


def said(n: int, kind: str, text: str, term: str = "", segment: int = 0) -> DocumentStatement:
    at = Evidence(segment=segment, start=0, end=len(text), quote=text)
    return DocumentStatement(id=f"s{n}", kind=kind, term=term, text=text, evidence=at)


def analysis(*statements: DocumentStatement) -> DocumentAnalysis:
    return DocumentAnalysis(
        project_id="p",
        document_id="d",
        version=3,
        content_version=2,
        created_at=NOW,
        model="reader",
        prompt_version="1",
        statements=list(statements),
    )


BOOK = analysis(
    said(0, "metric", "Timely returns over completed loans.", "On-time rate"),
    said(1, "rule", "A second scan moves nothing.", segment=1),
    said(2, "rule", "Days are counted in UTC.", segment=1),
)


class Client:
    """A model answering every rule asked, but those of `silent`."""

    def __init__(self, silent: set[int] | None = None, fails: bool = False) -> None:
        self.silent, self.fails, self.asked = silent or set(), fails, []

    def converse(self, **request: Any) -> dict[str, Any]:
        if self.fails:
            raise TimeoutError("model unavailable")
        shown = json.loads(request["messages"][0]["content"][0]["text"])
        self.asked.append((request["modelId"], shown))
        rules = [
            {"n": r["n"], "on": [1], "role": "once"}
            for r in shown["rules"]
            if r["n"] not in self.silent
        ]
        use = {"toolUse": {"name": TOOL, "input": {"rules": rules}}}
        return {"output": {"message": {"content": [use]}}, "usage": {"inputTokens": 1}}


def test_what_the_rules_bear_on_is_read_once_and_kept_beside_the_analysis():
    files, client = InMemoryDocumentFiles(), Client()
    assert load_bearings(files, "p", "d", 3) is None
    found = read_bearings(files, BOOK, lambda: client, "m")
    assert found is not None and [(b.statement, b.on) for b in found.bearings] == [
        ("s1", ["s0"]),
        ("s2", ["s0"]),
    ]
    assert (found.project_id, found.document_id, found.analysis_version, found.model) == (
        "p",
        "d",
        3,
        "m",
    )
    assert bearings_key("p", "d", 3).endswith("/analysis/v0003.bearings.json")
    assert load_bearings(files, "p", "d", 3) == found
    # A publication run again, or its definitions registered again, asks nothing.
    assert read_bearings(files, BOOK, lambda: pytest.fail("asked again"), "m") == found
    assert len(client.asked) == 1


def test_the_reader_is_shown_the_heading_each_statement_stands_under():
    files, client = InMemoryDocumentFiles(), Client()
    assert sections_of(files, BOOK) == {}
    outline = Outline(
        document_id="d",
        items=[
            OutlineItem(index=0, kind="section", title="2. Returns"),
            OutlineItem(index=1, kind="section", title="1. General"),
        ],
    )
    # The outline of the content it was read on, not of a later one.
    files.put_json(outline_key("p", "d", 2), outline.model_dump_json())
    read_bearings(files, BOOK, lambda: client, "m")
    [(model, shown)] = client.asked
    assert model == "m" and shown["sections"] == ["2. Returns", "1. General"]
    assert [r["in"] for r in shown["rules"]] == ["1. General", "1. General"]


def test_a_rule_left_is_read_with_the_next_registration():
    files = InMemoryDocumentFiles()
    found = read_bearings(files, BOOK, lambda: Client({3}), "m")
    assert found is not None and found.unread == ["s2"] and len(found.bearings) == 1
    again = read_bearings(files, BOOK, Client, "m")
    assert again is not None and not again.unread and len(again.bearings) == 2


def test_what_another_release_asked_otherwise_is_read_again(monkeypatch):
    files = InMemoryDocumentFiles()
    read_bearings(files, BOOK, Client, "m")
    monkeypatch.setattr(module, "PROMPT_VERSION", "documents-bearings-next")
    client = Client()
    read_bearings(files, BOOK, lambda: client, "m")
    assert len(client.asked) == 1


def test_a_read_no_call_answered_keeps_what_was_there(caplog):
    files = InMemoryDocumentFiles()
    with caplog.at_level(logging.INFO):
        assert read_bearings(files, BOOK, lambda: Client(fails=True), "m") is None
    assert load_bearings(files, "p", "d", 3) is None
    assert '"failed": ["TimeoutError"]' in caplog.text and '"unread": 2' in caplog.text
    part = read_bearings(files, BOOK, lambda: Client({3}), "m")
    assert read_bearings(files, BOOK, lambda: Client(fails=True), "m") == part
    assert load_bearings(files, "p", "d", 3) == part


def test_a_document_with_nothing_to_ask_opens_no_model():
    files = InMemoryDocumentFiles()
    plain = analysis(said(0, "rule", "Days are counted in UTC."))
    assert read_bearings(files, plain, lambda: pytest.fail("a model was opened"), "m") is None


def test_what_this_release_cannot_read_is_as_never_read_and_a_failed_read_is_said(caplog):
    files = InMemoryDocumentFiles()
    files.put_json(bearings_key("p", "d", 3), '{"bearings": 1}')
    assert load_bearings(files, "p", "d", 3) is None
    assert "document.bearings_unreadable document=d v3" in caplog.text
    found = read_bearings(files, BOOK, Client, "m")
    assert found is not None and load_bearings(files, "p", "d", 3) == found
    broken = SimpleNamespace(get_json=lambda _key: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        load_bearings(broken, "p", "d", 3)  # type: ignore[arg-type]
    with pytest.raises(ZeroDivisionError):
        sections_of(broken, BOOK)  # type: ignore[arg-type]


def pipeline_of(client: Any, reading: str = "", **held: Any) -> tuple[DocumentPipeline, Document]:
    pipeline = DocumentPipeline(
        InMemoryDocumentRepository(),
        InMemoryDocumentFiles(),
        InMemoryArtifactStore(),
        InMemoryKnowledgeRepository(),
        "reader",
        query_factory=lambda *_: pytest.fail("This test must not query a source"),
        model_client=lambda: client,
        **held,
    )
    source = DocumentSource(
        collection_id="c", import_id="i", path="b.md", title="Book", reading=reading
    )
    document = Document(
        id="d",
        project_id="p",
        name="b.md",
        media_type="text/markdown",
        uploaded_by="editor",
        uploaded_at=NOW,
        status="analyzed",
        analysis_version=3,
        source=source if reading else None,
    )
    pipeline.documents.put_new(document)
    save_analysis(pipeline.files, BOOK)
    return pipeline, document


def test_a_published_document_has_its_rules_read_before_its_definitions_are_registered():
    client, seen = Client(), []
    pipeline, document = pipeline_of(client)

    class Registry:
        def document(self, document, analysis, **_: Any) -> None:
            seen.append(load_bearings(pipeline.files, "p", "d", 3))

    pipeline.expansion = Registry()  # type: ignore[assignment]
    pipeline._after_publish(document, BOOK)
    assert seen and seen[0] is not None and len(seen[0].bearings) == 2
    # Registered again: read already, nothing asked.
    assert pipeline.register_again("p", "d") and len(client.asked) == 1


def test_a_document_published_before_this_is_read_as_its_definitions_are_registered_again():
    client = Client()
    pipeline, _ = pipeline_of(client)
    pipeline.expansion = SimpleNamespace(document=lambda *_a, **_k: None)  # type: ignore[assignment]
    assert pipeline.register_again("p", "d")
    assert len(client.asked) == 1 and load_bearings(pipeline.files, "p", "d", 3) is not None


@pytest.mark.parametrize(
    ("reading", "held"), [("C", {}), ("D", {}), ("", {"document_bearings": False})]
)
def test_a_page_read_by_code_and_a_deployment_without_it_ask_nothing(reading, held):
    client = Client()
    pipeline, document = pipeline_of(client, reading, **held)
    pipeline._after_publish(document, BOOK)
    assert client.asked == [] and load_bearings(pipeline.files, "p", "d", 3) is None


def test_a_read_that_fails_leaves_the_document_published(caplog):
    pipeline, document = pipeline_of(Client(fails=True))
    pipeline._after_publish(document, BOOK)
    assert load_bearings(pipeline.files, "p", "d", 3) is None
    pipeline.files.put_json = lambda *_: 1 / 0  # type: ignore[method-assign,assignment,return-value]
    pipeline.model_client = Client
    pipeline._read_bearings(document, BOOK)
    assert "what the rules of d bear on was not read" in caplog.text
