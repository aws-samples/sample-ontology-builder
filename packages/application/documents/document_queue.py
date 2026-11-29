"""Documents analyzed in FIFO lanes, one document at a time in each lane.

Every analysis, of a document uploaded alone or of a collection's, waits its turn in one
queue (SQS FIFO, one message group per lane: adapters.execution.document_queue).
Its turn begins when the preceding document in its lane has ended. The configured
lanes share the model call budget; the admission knowledge stays with each attempt
while it waits and while its pages are read.

A document waiting its turn is processing, with a ticket (Document.queue_ticket): the
queue serves tickets in order, and the screens say how many are before it from the
ticket being served. Its turn (QueueTurns.claim) checks the job is still the document's
current one, says the ticket is being served, and starts the attempt again from now: its
deadline is the analysis's, counted from its turn. Its end (QueueTurns.done) fails it if
its analysis ended without writing its end, and counts it for its collection's import,
whose last document starts the import's finish.

A turn that cannot begin is given back to the queue and taken again; one taken more than
MOST_TURNS times fails its document and is dropped, so one document never holds the
queue. A job of a project deleted since is never begun (the worker's project fence)."""

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from pydantic import BaseModel

from application.analysis.deadlines import CANCELLED, DEADLINE_PASSED, START_FAILED
from application.documents.collection_store import CollectionChanged
from application.documents.document_store import DocumentRepository
from application.documents.transcription import is_recording
from core.documents.bundle import digest
from core.documents.model import Document, DocumentKnowledgeBasis

log = logging.getLogger(__name__)

# A job taken this many times without its turn beginning fails its document.
MOST_TURNS = 3
# The model calls documents' analyses make at once, across the stage: every turn's page
# reads, in however many lanes the queue has (documents analyzed at once), share them.
# 30: one document's pages at once in one lane, as the reference IDP pipeline's map.
MODEL_CALLS_AT_ONCE = 30


def pages_at_once(lanes: int) -> int:
    """The pages a document always may read at once when `lanes` documents are analyzed
    at once (its floor): the lanes' floors together are never more model calls than
    MODEL_CALLS_AT_ONCE."""
    return max(1, MODEL_CALLS_AT_ONCE // max(1, lanes))


# How long a wave's width is held without being renewed: a turn whose Lambda stopped
# without releasing it gives it back by then (a wave is a few minutes at most).
WIDTH_LEASE_SECONDS = 900


def width_of(held: dict[str, tuple[int, float]], document: str, floor: int, now: float) -> int:
    """A document's width for its next wave: what the other documents running now leave
    of MODEL_CALLS_AT_ONCE, at least its floor. `held`: each document's width and until
    when it holds it."""
    others = sum(w for d, (w, until) in held.items() if d != document and until > now)
    return max(floor, MODEL_CALLS_AT_ONCE - others)


class ModelCalls(Protocol):
    """The stage's model calls at once, shared by the documents running: each wave of a
    document's pages reserves its width (`reserve`), its turn's end gives it back."""

    def reserve(self, document: str, floor: int) -> int: ...
    def release(self, document: str) -> None: ...


class InMemoryModelCalls:
    def __init__(self) -> None:
        import threading

        self.held: dict[str, tuple[int, float]] = {}
        self._lock = threading.Lock()

    def reserve(self, document: str, floor: int) -> int:
        import time

        with self._lock:
            now = time.time()
            width = width_of(self.held, document, floor, now)
            self.held[document] = (width, now + WIDTH_LEASE_SECONDS)
            return width

    def release(self, document: str) -> None:
        with self._lock:
            self.held.pop(document, None)


# What a document whose vectors a collection's publish deleted is marked
# (Collections.retire): never searched (only one marked document_search.INDEXED is), and
# put in the index again by a reindex job's turn when a later import includes it.
RETIRED = "retired"


class CollectionJob(BaseModel):
    """The collection import a queued document is analyzed for."""

    import_id: str
    token: str
    attempt: int


class QueueJob(BaseModel):
    project_id: str
    document_id: str
    # When the document was queued (its record's started_at then): a job of another
    # attempt of the same document is stale.
    started_at: str
    ticket: int = 0
    # A document analyzed before whose vectors were deleted (a collection excluded it,
    # and a later import includes it again): its turn indexes it again, no model reads.
    kind: Literal["analyze", "reindex"] = "analyze"
    collection: CollectionJob | None = None

    @property
    def dedupe(self) -> str:
        """One job a document attempt: sent twice, it is queued once."""
        return digest(f"{self.project_id}\n{self.document_id}\n{self.started_at}".encode())


class DocumentQueue(Protocol):
    def tickets(self, count: int) -> list[int]:
        """`count` places in the queue, in order: what the documents' records say."""

    def send(self, jobs: list[QueueJob]) -> None:
        """Queue the jobs, in order, and make sure the queue is being served."""

    def serving(self) -> int:
        """The ticket being served now (0 before any)."""


def queued(
    document: Document,
    ticket: int,
    now: datetime | None = None,
    *,
    knowledge_basis: DocumentKnowledgeBasis | None = None,
) -> Document:
    """`document` waiting its turn to be analyzed: processing, with its ticket. Its
    published analysis stays readable until the new one is published."""
    at = now or datetime.now(UTC)
    return document.model_copy(
        update={
            "status": "processing",
            "stage": "prepare",
            "step": None,
            "extracted": 0,
            "error": "",
            "started_at": at,
            "processing_started_at": at,
            "processing_version": max(document.processing_version, document.analysis_version or 0)
            + 1,
            "previous_publication": document.publication(),
            "queue_ticket": ticket,
            "knowledge_basis": knowledge_basis,
        }
    )


def job_of(document: Document, collection: CollectionJob | None = None) -> QueueJob:
    if document.started_at is None or document.queue_ticket is None:
        raise ValueError("A document is queued with its ticket")
    return QueueJob(
        project_id=document.project_id,
        document_id=document.id,
        started_at=document.started_at.isoformat(),
        ticket=document.queue_ticket,
        collection=collection,
    )


def execution_name(document: Document) -> str:
    """The analysis execution of this turn: a turn taken again starts no second one."""
    started = document.started_at.isoformat() if document.started_at else ""
    return f"{document.id}-{digest(started.encode())[:16]}"[:80]


class QueueTurns:
    """A queued document's turn, begun and ended (the queue's state machine, or the
    in-process queue of local runs)."""

    def __init__(
        self,
        documents: DocumentRepository,
        serve: Callable[[int], None],
        record: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        collection_current: Callable[[QueueJob], bool] | None = None,
        reindex: Callable[[Document], str] | None = None,
        # Why a collection's document is not to be read (its import's budget reached:
        # Collections.over_budget), or None.
        collection_budget: Callable[[QueueJob], str | None] | None = None,
        lanes: int = 1,
        calls: ModelCalls | None = None,
    ) -> None:
        self.documents, self.serve = documents, serve
        self.lanes, self.calls = lanes, calls
        # Counts a collection document's end for its import (Collections.record_document).
        self.record = record
        self.collection_current = collection_current
        self.collection_budget = collection_budget
        self.reindex = reindex

    def _failed(self, document: Document, error: str) -> None:
        failed = document.model_copy(
            update={"status": "failed", "error": error, "queue_ticket": None, "stage": None}
        )
        if not self.documents.put_if_current(failed):
            log.info("document queue: %s changed before it could be failed", document.id)

    def claim(self, job: QueueJob, turns: int = 1) -> dict[str, Any]:
        """Begin the job's turn: {"run": True, "execution_name", "input"} to analyze it,
        or {"run": False, ...} when there is nothing to run."""
        document = self.documents.get(job.project_id, job.document_id)
        if document is None or document.started_at is None:
            return {"run": False, "skipped": "document.gone"}
        if job.kind == "reindex":
            return self._reindex(job, document)
        if (
            document.status != "processing"
            or document.queue_ticket is None
            or document.started_at.isoformat() != job.started_at
        ):
            # Begun already (a turn taken again), or another attempt since.
            return {"run": False, "skipped": "stale"}
        if turns > MOST_TURNS:
            self._failed(document, START_FAILED)
            return {"run": False, "failed": START_FAILED}
        if job.collection and self.collection_current and not self.collection_current(job):
            self._failed(document, CANCELLED)
            return {"run": False, "failed": CANCELLED}
        stopped = self.collection_budget(job) if job.collection and self.collection_budget else None
        if stopped:
            # Its turn ends as a failure counted for its import, which finishes, publishing
            # the documents read before the budget was reached.
            self._failed(document, stopped)
            return {"run": False, "failed": stopped}
        self.serve(job.ticket)
        now = datetime.now(UTC)
        begun = document.model_copy(
            update={
                "queue_ticket": None,
                "started_at": now,
                "processing_started_at": now,
                "spend_import": job.collection.import_id if job.collection else "",
            }
        )
        if not self.documents.restarted(document, begun):
            return {"run": False, "skipped": "stale"}
        return {
            "run": True,
            "execution_name": execution_name(begun),
            "input": {
                "project_id": begun.project_id,
                "document_id": begun.id,
                "started_at": now.isoformat(),
                "pages_at_once": pages_at_once(self.lanes),
                # A recording is transcribed before it is prepared (DocumentTranscribe).
                "recording": is_recording(begun),
            },
        }

    def _reindex(self, job: QueueJob, document: Document) -> dict[str, Any]:
        if document.status != "analyzed" or document.search_index != RETIRED:
            return {"run": False, "skipped": "stale"}
        if self.reindex is None:
            raise RuntimeError("document queue: no reindexing assembled")
        self.serve(job.ticket)
        index = self.reindex(document)
        indexed = document.model_copy(update={"search_indexed": True, "search_index": index})
        if not self.documents.put_if_current(indexed):
            return {"run": False, "skipped": "stale"}
        return {"run": False, "reindexed": True}

    def done(self, job: QueueJob, claim: dict[str, Any]) -> dict[str, Any]:
        """End the job's turn: a document whose analysis ended without writing its end
        (it timed out, was stopped, or never started) is failed; a collection's is
        counted for its import. {"finish": {...}} when it was its import's last."""
        if claim.get("run") and self.calls is not None:
            try:
                self.calls.release(job.document_id)
            except Exception:
                log.exception("document queue: %s's width was not released", job.document_id)
        document = self.documents.get(job.project_id, job.document_id)
        if claim.get("run") and document is not None:
            begun = claim["input"]["started_at"]
            if (
                document.status == "processing"
                and document.started_at is not None
                and document.started_at.isoformat() == begun
            ):
                self._failed(document, DEADLINE_PASSED)
                document = self.documents.get(job.project_id, job.document_id)
        if (
            job.collection is None
            or self.record is None
            or (document is not None and document.status == "processing")
        ):
            # Not a collection's, or its analysis is another turn's still: that one counts it.
            return {"finish": None}
        event = {
            "project_id": job.project_id,
            "import_id": job.collection.import_id,
            "token": job.collection.token,
            "document_id": job.document_id,
            "attempt": job.collection.attempt,
        }
        try:
            recorded = self.record(event)
        except CollectionChanged, LookupError:
            return {"finish": None}  # its import ended or was replaced meanwhile
        if not recorded.get("finish"):
            return {"finish": None}
        return {
            "finish": {
                "name": f"{job.collection.import_id}-finish-{job.collection.attempt}",
                "input": {
                    "project_id": job.project_id,
                    "import_id": job.collection.import_id,
                    "token": job.collection.token,
                    "mode": "finish",
                },
            }
        }


class InlineDocumentQueue:
    """The queue in one process (local runs and tests): jobs taken in the order sent, one
    at a time, by the thread that finds the queue idle. `run` analyzes a document whose
    turn began (DocumentPipeline.run); `finish` ends an import whose last document ended
    (Collections.finish), as the queue's state machine starts it."""

    def __init__(self, documents: DocumentRepository, run: Callable[[Document], None]) -> None:
        import threading
        from collections import deque

        self.turns = QueueTurns(documents, self.serve)
        self.documents, self.run = documents, run
        self.finish: Callable[[dict[str, Any]], Any] | None = None
        self._jobs: deque[QueueJob] = deque()
        self._lock = threading.Lock()
        self._draining = threading.Lock()
        self._issued = 0
        self._serving = 0

    def tickets(self, count: int) -> list[int]:
        with self._lock:
            first = self._issued + 1
            self._issued += count
            return list(range(first, self._issued + 1))

    def serving(self) -> int:
        return self._serving

    def serve(self, ticket: int) -> None:
        with self._lock:
            self._serving = max(self._serving, ticket)

    def send(self, jobs: list[QueueJob]) -> None:
        with self._lock:
            self._jobs.extend(jobs)
        self._drain()

    def _drain(self) -> None:
        while self._jobs and self._draining.acquire(blocking=False):
            try:
                while True:
                    with self._lock:
                        if not self._jobs:
                            break
                        job = self._jobs.popleft()
                    self._turn(job)
            finally:
                self._draining.release()

    def _turn(self, job: QueueJob) -> None:
        try:
            claim = self.turns.claim(job)
            if claim.get("run"):
                document = self.documents.get(job.project_id, job.document_id)
                if document is not None:
                    try:
                        self.run(document)
                    except Exception:
                        log.exception("document queue: %s ended in error", job.document_id)
            done = self.turns.done(job, claim)
            if done["finish"] and self.finish is not None:
                self.finish(done["finish"]["input"])
        except Exception:
            log.exception("document queue: the turn of %s failed", job.document_id)
