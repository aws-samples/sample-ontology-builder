"""What the documents say about an answer, asked of the graph reader Lambda: the Evidence
of application.questions.evidence.

The graphs to read are chosen first (core.documents.evidence.evidence_requests): those
whose documents name the answer's instances, and every graph for its words, a chunk at a
time. The reads run together, each with its own timeout: one that fails or outlasts the
read's deadline leaves the others' evidence, and the read says it is partial."""

import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait
from typing import Any

from adapters.execution import lambdas
from application.documents.document_store import DocumentRepository
from application.questions.evidence import Evidence
from core.documents.evidence import (
    EvidenceRead,
    asked_about,
    evidence_requests,
    read_evidence,
)
from core.documents.model import Document
from core.knowledge.model import KnowledgeSnapshot
from core.query.spec import QuerySpec

log = logging.getLogger(__name__)

# Each read's timeout (the reader Lambda's own is 30 s), and the whole read's: what is not
# back by then is left out.
READ_TIMEOUT = 25
DEADLINE = 30
# Reads in flight at once.
WORKERS = 8


def graph_evidence(
    function_name: str,
    documents: DocumentRepository,
    claims: Callable[[str, list[Document]], list[Document]] | None = None,
    *,
    call: Callable[..., Any] = lambdas.call,
    deadline: float = DEADLINE,
) -> Evidence:
    def read(project_id: str, snapshot: KnowledgeSnapshot, spec: QuerySpec) -> EvidenceRead:
        asked = asked_about(snapshot, spec)
        if not (asked.entities or asked.words):
            return EvidenceRead()
        available = documents.list(project_id)
        if claims:
            available = claims(project_id, available)
        requests = evidence_requests(project_id, available, asked)
        if not requests:
            return EvidenceRead()
        pool = ThreadPoolExecutor(max_workers=min(WORKERS, len(requests)))
        try:
            futures = [
                pool.submit(
                    call,
                    function_name,
                    {"project_id": project_id, **r._asdict()},
                    read_timeout=READ_TIMEOUT,
                )
                for r in requests
            ]
            done, _ = wait(futures, timeout=deadline)
        finally:
            # Reads past the deadline are not waited for (they only read).
            pool.shutdown(wait=False, cancel_futures=True)
        bindings: list[dict[str, Any]] = []
        partial = False
        for request, future in zip(requests, futures, strict=True):
            if future not in done:
                log.warning(
                    "document evidence of %d graphs for %s outlasted %ss",
                    len(request.graphs),
                    project_id,
                    deadline,
                )
                partial = True
            elif error := future.exception():
                log.warning(
                    "document evidence of %d graphs for %s could not be read: %s",
                    len(request.graphs),
                    project_id,
                    error,
                )
                partial = True
            else:
                bindings += future.result()["bindings"]
        return EvidenceRead(found=read_evidence(bindings, asked.words), partial=partial)

    return read
