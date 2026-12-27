"""Every undecided definition of a project's documents reaches its questions, however many
documents it holds, and they are read a page of rows at a time
(application/knowledge/document_definitions.pending)."""

from collections import Counter
from collections.abc import Collection
from datetime import UTC, datetime

import pytest

from application.artifacts import InMemoryArtifactStore
from application.knowledge.document_definitions import CONTEXT, PENDING, pending, register
from application.knowledge.expansion_models import ReviewCase
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import InMemoryExpansionRepository
from core.documents.model import Document, DocumentAnalysis, DocumentStatement, Evidence
from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation

PROJECT = "p"
NOW = datetime(2026, 12, 24, tzinfo=UTC)
EACH = 60


class Counted(InMemoryExpansionRepository):
    """The registry's rows, each read of them counted."""

    def __init__(self) -> None:
        super().__init__()
        self.read: Counter[str] = Counter()

    def get(self, project, key):
        self.read["get"] += 1
        return super().get(project, key)

    def page(self, project, prefix, limit=50, after=""):
        self.read["page"] += 1
        return super().page(project, prefix, limit, after)


def definition(document: str, n: int) -> DocumentDefinition:
    return DocumentDefinition(
        word=f"{document} figure {n}",
        meaning=f"The rows of kind {n} counted for {document}",
        document_id=document,
        candidate_id=f"{document}-{n}",
    )


def put(records: InMemoryExpansionRepository, rows: dict[str, dict]) -> None:
    keys = list(rows)
    for start in range(0, len(keys), 20):
        some = keys[start : start + 20]
        records.transact(PROJECT, dict.fromkeys(some), {key: rows[key] for key in some})


@pytest.fixture
def registry():
    """Seven documents of sixty definitions, one of each rejected."""
    records = Counted()
    rows: dict[str, dict] = {}
    for d in range(7):
        for n in range(EACH):
            held = definition(f"doc-{d}", n)
            rows[f"CANDIDATE#{held.candidate_id}"] = {"status": "rejected" if n == 7 else "open"}
            rows[f"{PENDING}{held.document_id}#{held.candidate_id}"] = {
                "definition": held.model_dump(mode="json")
            }
    put(records, rows)
    records.read.clear()
    return records


def test_the_document_uploaded_last_is_read_however_many_came_before(registry):
    found = Counter(d.document_id for d in pending(registry, PROJECT))
    assert found == {f"doc-{d}": EACH - 1 for d in range(7)}


def test_a_page_of_rows_is_read_at_a_time_and_the_documents_looked_up_together_once(registry):
    asked: list[list[str]] = []

    def usable(_project: str, documents: Collection[str]) -> set[str]:
        asked.append(list(documents))
        return {*documents} - {"doc-3"}

    found = {d.document_id for d in pending(registry, PROJECT, usable=usable)}
    assert found == {"doc-0", "doc-1", "doc-2", "doc-4", "doc-5", "doc-6"}
    assert asked == [[f"doc-{d}" for d in range(7)]]
    # 420 candidates and 420 definitions, a hundred at a time, and the cards' (none).
    assert registry.read["get"] == 0
    assert registry.read["page"] <= 11


def test_every_card_is_read():
    records = Counted()
    rows: dict[str, dict] = {}
    for n in range(250):
        held = definition("doc", n)
        rows[f"CANDIDATE#{held.candidate_id}"] = {"status": "open"}
        rows[f"CASE#case-{n}"] = ReviewCase(
            id=f"case-{n}",
            project_id=PROJECT,
            target_key=f"term/{n}",
            kind="term",
            target=held.word,
            scope={},
            question="",
            state="prepared" if n else "resolved",
            created_at=NOW,
            updated_at=NOW,
        ).model_dump(mode="json")
        rows[f"{CONTEXT}case-{n}"] = {
            "definition": {
                "word": held.word,
                "alternatives": [held.model_dump(mode="json")],
            }
        }
    put(records, rows)
    found = [d.word for d in pending(records, PROJECT)]
    assert len(found) == 249  # the one of the case resolved is not read


def test_the_same_documents_registered_twice_are_listed_alike():
    """Each candidate's id is drawn anew, and the list was in their order: which sentence of a
    word a question was given turned on it (2026-12-24)."""
    says = {
        "Rates.pdf": [
            ("Late stay", "A late stay leaves after noon.", 12),
            ("Late stay", "A late stay is charged half a night.", 2),
            ("Night", "A night is from three to noon.", 1),
        ],
        "Handbook.pdf": [
            ("Late stay", "A late stay is one the desk was told of.", 4),
            ("Walk-in", "A walk-in has no booking.", 10),
            ("Booking", "A booking is made by a guest or for one.", 9),
            ("No-show", "A no-show never came.", 9),
        ],
    }

    def listed() -> list[tuple[str, str, str]]:
        registry = ExpansionRegistry(InMemoryExpansionRepository(), InMemoryArtifactStore())
        for name, stated in says.items():
            document = Document(
                id=name.lower(), project_id=PROJECT, name=name, media_type="application/pdf",
                uploaded_by="alice", uploaded_at=NOW, status="analyzed", analysis_version=1,
            )  # fmt: skip
            analysis = DocumentAnalysis(
                project_id=PROJECT, document_id=document.id, version=1, created_at=NOW,
                model="synthetic", prompt_version="1",
                statements=[
                    DocumentStatement(
                        id=f"s{n}", kind="definition", term=word, text=text,
                        evidence=Evidence(segment=segment, quote=text, start=0, end=len(text)),
                    )
                    for n, (word, text, segment) in enumerate(stated)
                ],
            )  # fmt: skip
            register(registry, document, analysis, None)
        found = pending(registry.records, PROJECT)
        return [(d.document_name, d.word, d.meaning) for d in found]

    first = listed()
    assert first == listed()
    # As they are said: a document's by its passages, the tenth after the ninth.
    assert [(name, word) for name, word, _ in first] == [
        ("Handbook.pdf", "Late stay"),
        ("Handbook.pdf", "Booking"),
        ("Handbook.pdf", "No-show"),
        ("Handbook.pdf", "Walk-in"),
        ("Rates.pdf", "Night"),
        ("Rates.pdf", "Late stay"),
        ("Rates.pdf", "Late stay"),
    ]
    assert first[-1][2] == "A late stay leaves after noon."


def test_what_was_read_and_not_held_is_told_of_a_sentence_said_whole_alone():
    """A definition of its words alone is that whatever was read of them. Of one its sentence
    says whole, a reading of its document's rules that held nothing tells that it is less than
    what the document says."""
    records = InMemoryExpansionRepository()
    unheld = ReadCalculation(why="readings_apart")
    whole, words = definition("handbook", 1), definition("handbook", 2)
    whole.structure = {"mapped": True, "table": "library.loan", "aggregation": "count"}
    for d in (whole, words):
        body = {"definition": d.model_dump(mode="json")}
        body["calculation_diagnostic"] = unheld.model_dump(mode="json")
        put(records, {f"{PENDING}handbook#{d.candidate_id}": body})
        put(records, {f"CANDIDATE#{d.candidate_id}": {"status": "open"}})
    assert [d.calculation for d in pending(records, PROJECT)] == [unheld, None]
