"""What the documents say about an answer: asked of the graph reader in the graph VPC."""

import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from contextvars import copy_context

from core.documents.evidence import EvidenceRead
from core.knowledge.model import KnowledgeSnapshot
from core.query.execution_trace import fingerprint, span
from core.query.notes import Note, note
from core.query.spec import QuerySpec

log = logging.getLogger(__name__)

# (project, knowledge, the answer's spec) -> what the project's documents say about it,
# and whether some of them could not be read.
Evidence = Callable[[str, KnowledgeSnapshot, QuerySpec], EvidenceRead]


def with_evidence(read: Evidence | None) -> Evidence | None:
    """`read`, but an answer never fails for want of its evidence: a graph that cannot be
    read leaves the answer without it, and says so (partial_note)."""
    if read is None:
        return None

    def kept(project_id: str, snapshot: KnowledgeSnapshot, spec: QuerySpec) -> EvidenceRead:
        try:
            return read(project_id, snapshot, spec)
        except Exception:
            log.exception("document evidence for %s could not be read", project_id)
            return EvidenceRead(partial=True)

    return kept


def partial_note(read: EvidenceRead) -> list[Note]:
    """The note an answer carries when what the documents say of it was not all read."""
    return [note("documents.evidence_partial")] if read.partial else []


# How long an answer waits for its evidence once it is otherwise done: the graph reads'
# own deadline (adapters.execution.evidence.DEADLINE, 30 s) and a margin.
EVIDENCE_WAIT_S = 35.0
PREVIEW_GRACE_S = 0.15


class EarlyEvidence:
    """The documents' evidence of an answer, begun as each spec's SQL starts to run
    (core.query.spec_running), not after the answer: the graph reads run beside its query
    and review (after the answer, they took 5-30 s after each answered question, in series).
    The answer's own spec is read from the read begun for it, else read then; a spec
    asked again (a correction) begins another read, the first left to end alone."""

    def __init__(self, read: Evidence, project_id: str, snapshot: KnowledgeSnapshot) -> None:
        self._read, self._project, self._snapshot = read, project_id, snapshot
        self._begun: dict[str, Future[EvidenceRead]] = {}
        self._lock = threading.Lock()
        self._pool: ThreadPoolExecutor | None = None

    def begin(self, spec: QuerySpec) -> None:
        key = fingerprint(spec.model_dump(mode="json"))
        with self._lock:
            if key in self._begun:
                return
            if self._pool is None:
                self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="evidence")
            self._begun[key] = self._pool.submit(copy_context().run, self._traced, spec)

    def _traced(self, spec: QuerySpec) -> EvidenceRead:
        with span("evidence"):
            return self._read(self._project, self._snapshot, spec)

    def read(self, spec: QuerySpec, *, on_wait: Callable[[], None] | None = None) -> EvidenceRead:
        """The evidence of the answer's `spec`: the read begun for it, waited for up to
        EVIDENCE_WAIT_S (past it, none and said partial), else read now."""
        key = fingerprint(spec.model_dump(mode="json"))
        with self._lock:
            begun = self._begun.get(key)
            pool, self._pool = self._pool, None
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)
        if begun is None or begun.cancelled():
            return self._traced(spec)
        deadline = time.monotonic() + EVIDENCE_WAIT_S
        try:
            if on_wait is not None:
                try:
                    return begun.result(timeout=min(PREVIEW_GRACE_S, EVIDENCE_WAIT_S))
                except FutureTimeout:
                    # A quick/readied result needs no preview copy or storage write.
                    if not begun.done():
                        try:
                            on_wait()
                        except Exception:
                            log.exception("document evidence wait notification failed")
            return begun.result(timeout=max(0.0, deadline - time.monotonic()))
        except FutureTimeout:
            log.warning("document evidence for %s outlasted %ss", self._project, EVIDENCE_WAIT_S)
            return EvidenceRead(partial=True)
        except Exception:
            log.exception("document evidence for %s could not be read", self._project)
            return EvidenceRead(partial=True)

    def close(self) -> None:
        """No answer reads it (the question was not answered): reads not begun are not."""
        with self._lock:
            pool, self._pool = self._pool, None
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)
