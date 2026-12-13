"""The worker's `documents_before_tables` action: one round of registering again the
project's documents analysed before any table's knowledge was published, told what is left
of the invocation, the next round started after the last document when time ran out, up to
ROUNDS; and a table analysis's publish starting it only when a document holds a definition
kept unread (application/documents/documents_before_tables.py)."""

from types import SimpleNamespace

from application.documents.documents_before_tables import ROUNDS, DocumentsRound
from knoria_worker import analysis_worker


def test_native_field_backfill_worker_resumes_only_the_same_project_and_document(monkeypatch):
    from application.documents import field_dictionaries

    calls = []

    def backfill(store, project, remaining, *, after, document_id):
        calls.append((store, project, after, document_id))
        return {"indexed": 2, "skipped": 1, "more": True, "after": "doc-b"}

    monkeypatch.setattr(analysis_worker, "project_open", lambda project: project == "p")
    monkeypatch.setattr(analysis_worker, "_source_knowledge", lambda: "store")
    monkeypatch.setattr(field_dictionaries, "backfill", backfill)
    monkeypatch.setattr(
        analysis_worker, "_start_field_dictionaries", lambda *args: calls.append(args)
    )
    result = analysis_worker._handle(
        {"action": "document_field_dictionaries", "project_id": "p", "after": "doc-a"}, None
    )
    assert result["more"] and calls == [("store", "p", "doc-a", ""), ("p", "doc-b", "")]


class Job:
    def __init__(self, more: bool) -> None:
        self.more = more
        self.runs: list[tuple[str, str]] = []

    def __call__(self, records, register_again):
        return self

    def run(self, project_id, remaining_s, *, after=""):
        self.runs.append((project_id, after))
        return DocumentsRound(registered=1, failed=0, more=self.more, last="doc-b")


def worker(monkeypatch, job: Job, started: list) -> None:
    monkeypatch.setattr(analysis_worker, "DocumentsBeforeTables", job)
    monkeypatch.setattr(
        analysis_worker,
        "_expansion",
        lambda: SimpleNamespace(registry=SimpleNamespace(records=None)),
    )
    monkeypatch.setattr(analysis_worker, "_documents", lambda: SimpleNamespace(register_again=None))
    monkeypatch.setattr(
        analysis_worker,
        "_start_documents_before_tables",
        lambda p, r=0, after="": started.append((p, r, after)),
    )
    monkeypatch.setattr(analysis_worker, "project_open", lambda project_id: True)


def test_a_round_that_ran_out_of_time_starts_the_next_after_its_last_document(monkeypatch):
    started: list = []
    job = Job(more=True)
    worker(monkeypatch, job, started)
    done = analysis_worker._handle(
        {"action": "documents_before_tables", "project_id": "p", "round": 2, "after": "doc-a"},
        None,
    )
    assert done == {"registered": 1, "failed": 0, "more": True, "last": "doc-b"}
    assert job.runs == [("p", "doc-a")]
    assert started == [("p", 3, "doc-b")]
    analysis_worker._handle(
        {"action": "documents_before_tables", "project_id": "p", "round": ROUNDS - 1}, None
    )
    assert started == [("p", 3, "doc-b")]
    assert "documents_before_tables" in analysis_worker._TIMED


def test_a_finished_round_starts_nothing(monkeypatch):
    started: list = []
    worker(monkeypatch, Job(more=False), started)
    analysis_worker._handle({"action": "documents_before_tables", "project_id": "p"}, None)
    assert started == []


def test_a_publish_starts_the_job_only_when_a_document_holds_a_definition_unread(monkeypatch):
    started: list = []
    worker(monkeypatch, Job(more=False), started)
    unread = {"p": ["doc-a"], "q": []}
    monkeypatch.setattr(analysis_worker, "unread_documents", lambda _records, p: unread[p])
    analysis_worker._documents_after_publish("p")
    analysis_worker._documents_after_publish("q")
    assert started == [("p", 0, "")]
