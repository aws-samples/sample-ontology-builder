"""A document read by code (a web page of tier C or D) is said, at its publish, to be about
what a small model writes in the project's language: its summary. One that cannot be said
keeps its own first lines, and says why."""

from datetime import UTC, datetime

import pytest

from application.artifacts import InMemoryArtifactStore
from application.documents.document_pipeline import DocumentPipeline
from application.documents.document_queue import QueueTurns, job_of, queued
from application.documents.document_store import (
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
    load_analysis,
    original_key,
)
from application.documents.knowledge_input import capture_basis
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository
from core.documents.about import PROMPT_VERSION, TOOL
from core.documents.model import Document, DocumentSource

SAID = "가온 계정 비밀번호를 재설정하는 방법을 설명합니다. 설정에서 차례로 누릅니다."
PAGE = b"# Reset your password\n\n1. Open **Settings**.\n2. Tap **Reset password**.\n"


class Client:
    def __init__(self, answer=None):
        self.answer = answer
        self.asked = []

    def converse(self, **request):
        self.asked.append(request)
        if self.answer is None:
            raise TimeoutError("model unavailable")
        return {
            "output": {"message": {"content": [{"toolUse": {"name": TOOL, "input": self.answer}}]}},
            "usage": {"inputTokens": 10, "outputTokens": 5},
        }


def published(client, reading="C", about_model="haiku-id"):
    files, documents = InMemoryDocumentFiles(), InMemoryDocumentRepository()
    pipeline = DocumentPipeline(
        documents,
        files,
        InMemoryArtifactStore(),
        InMemoryKnowledgeRepository(),
        "sonnet-id",
        query_factory=lambda *_: pytest.fail("This test must not query a source"),
        model_client=lambda: client,
        about_model=about_model,
    )
    document = Document(
        id="doc",
        project_id="p",
        name="reset.md",
        media_type="text/markdown",
        uploaded_by="editor",
        uploaded_at=datetime.now(UTC),
        source=DocumentSource(
            collection_id="c", import_id="i", path="reset.md", title="Reset", reading=reading
        ),
    )
    documents.put(document)
    files.write(original_key(document), PAGE, "text/markdown")
    started = queued(document, 1, knowledge_basis=capture_basis(pipeline.knowledge, "p"))
    documents.start(started, document.status)
    turn = QueueTurns(documents, lambda _: None).claim(job_of(started))
    event = {
        "project_id": "p",
        "document_id": "doc",
        "request": {"started_at": turn["input"]["started_at"]},
    }
    prepared = pipeline.prepare(event)
    batches = pipeline.batches({**event, **prepared})["batches"]
    results = [pipeline.extract({**event, "version": prepared["version"], **b}) for b in batches]
    pipeline.publish({**event, "version": prepared["version"], "batches": results})
    return load_analysis(files, "p", "doc", prepared["version"])


def test_a_page_read_by_code_is_about_what_the_model_says_in_the_project_language():
    client = Client(
        {
            "summary": SAID,
            # A name the page does not write is not one it is about.
            "names": ["Reset password", "Settings", "Example account"],
        }
    )
    analysis = published(client)
    assert analysis.summary == f"{SAID}\nReset password · Settings"
    # Said by whom: what a backfill reads to leave it as it is.
    assert (analysis.overview.model, analysis.overview.prompt_version) == (
        "haiku-id",
        PROMPT_VERSION,
    )
    # One call, by the about model, reading the page's own words.
    [request] = client.asked
    assert request["modelId"] == "haiku-id" and "Reset password" in str(request["messages"])
    assert "Korean" in request["system"][0]["text"]


def test_one_that_cannot_be_said_keeps_its_first_lines_and_says_why():
    analysis = published(Client(None))
    assert analysis.summary.startswith("Reset")
    assert any("무엇에 관한지" in issue for issue in analysis.quality.issues)


def test_without_an_about_model_a_page_read_by_code_calls_no_model():
    client = Client(None)
    analysis = published(client, about_model="")
    assert client.asked == [] and analysis.summary.startswith("Reset")


def test_a_page_naming_more_than_the_most_names_is_cut_not_refused():
    from core.documents.about import MOST_NAMES, about
    from core.documents.model import Segment

    words = [f"Name{n}" for n in range(MOST_NAMES + 5)]
    page = Segment(index=0, kind="section", text=" ".join(words))
    said = about("t", [page], Client({"summary": "요약.", "names": words}).converse, "m", "ko")
    assert said == "요약.\n" + " · ".join(words[:MOST_NAMES])
