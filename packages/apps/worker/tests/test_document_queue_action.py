"""The worker's document queue actions, as the queue's state machine asks them: a queued document
begins its turn (`document_queue_claim`) and ends it (`document_queue_done`). Driven through the
worker's own entrypoint and factories: what a turn does is tested with the queue's own module
(application/documents/document_queue.py)."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from adapters.persistence.agent_store import DynamoTurnReader
from application.documents.document_store import InMemoryDocumentRepository
from application.settings import Settings
from core.documents.model import Document
from knoria_worker import analysis_worker

QUEUED = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)
JOB = {"project_id": "p", "document_id": "d", "started_at": QUEUED.isoformat(), "ticket": 7}


@pytest.fixture
def world(monkeypatch):
    """A document waiting for its turn, and the worker assembled over it."""
    documents, served, released = InMemoryDocumentRepository(), [], []
    documents.put(
        Document(
            id="d",
            project_id="p",
            name="rates.pdf",
            media_type="application/pdf",
            uploaded_by="u",
            uploaded_at=QUEUED,
            status="processing",
            queue_ticket=7,
            started_at=QUEUED,
        )
    )
    monkeypatch.setattr(analysis_worker, "project_open", lambda _project: True)
    monkeypatch.setattr(
        analysis_worker, "get_settings", lambda: Settings(auth_mode="dev", table_name="t")
    )
    monkeypatch.setattr(analysis_worker, "DynamoDocumentRepository", lambda _table: documents)
    calls = SimpleNamespace(release=released.append)
    monkeypatch.setattr(analysis_worker, "DynamoModelCalls", lambda _table: calls)
    monkeypatch.setattr(analysis_worker, "_queue", lambda: SimpleNamespace(serve=served.append))
    counted = SimpleNamespace(record_document=None, current_job=None, over_budget=None)
    monkeypatch.setattr(analysis_worker, "_collections", lambda: counted)
    monkeypatch.setattr(analysis_worker, "_document_search", lambda: SimpleNamespace(reindex=None))
    analysis_worker._turns.cache_clear()
    yield SimpleNamespace(documents=documents, served=served, released=released)
    analysis_worker._turns.cache_clear()


def test_a_queued_document_begins_its_turn_and_ends_it(world):
    asked = {"project_id": "p", "job": JOB}
    # As the state machine hands it: the queue's receive count is text.
    claim = analysis_worker.handler({"action": "document_queue_claim", **asked, "turns": "1"}, None)
    assert claim["run"] is True and claim["input"]["document_id"] == "d"
    begun = world.documents.get("p", "d")
    assert begun.status == "processing" and begun.queue_ticket is None and world.served == [7]

    done = analysis_worker.handler({"action": "document_queue_done", **asked, "claim": claim}, None)
    # Its analysis ended and wrote no end: the turn's end says so, and gives its width back.
    assert done == {"finish": None} and world.released == ["d"]
    assert world.documents.get("p", "d").status == "failed"


def test_a_chat_turn_is_read_from_the_chat_not_from_the_document_queue(world, monkeypatch):
    given = []
    monkeypatch.setattr(analysis_worker, "_questions", lambda: "the runner")
    monkeypatch.setattr(
        analysis_worker.ahead, "begin", lambda *a: given.append(a) or {"status": "unasked"}
    )
    event = {"action": "ahead", "project_id": "p", "turn_id": "t"}
    assert analysis_worker.handler(event, None) == {"status": "unasked"}
    [(runner, turns, asked)] = given
    assert runner == "the runner" and isinstance(turns, DynamoTurnReader)
    assert asked == {"project_id": "p", "turn_id": "t"}
