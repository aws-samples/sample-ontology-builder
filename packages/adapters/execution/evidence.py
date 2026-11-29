"""What the documents say about an answer, asked of the graph reader Lambda: the Evidence
of application.questions.evidence.

The graphs to read are chosen first (core.documents.evidence.evidence_requests): those
whose documents name the answer's instances, and each original chunk for its words
unless complete versioned membership proves the entire chunk cannot match. The reads
run together, each with its own timeout: one that fails or outlasts the read's deadline
leaves the others' evidence, and the read says it is partial."""

import logging
import math
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait
from typing import Any

from adapters.execution import lambdas
from application.documents.document_store import DocumentRepository
from application.questions.evidence import Evidence
from core.documents.evidence import (
    EvidenceRead,
    EvidenceRequest,
    asked_about,
    evidence_requests,
    read_evidence,
)
from core.documents.model import Document
from core.knowledge.model import KnowledgeSnapshot
from core.query.execution_trace import in_context, span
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
        if not (asked.entities or asked.words or asked.items):
            return EvidenceRead()
        available = documents.list(project_id)
        if claims:
            available = claims(project_id, available)
        with span(
            "evidence.plan",
            documents=len(available),
            indexed_documents=sum(d.evidence_index is not None for d in available),
        ) as observed:
            requests = evidence_requests(project_id, available, asked)
            observed["requests"] = len(requests)
            observed["graphs"] = sum(len(request.graphs) for request in requests)
        if not requests:
            return EvidenceRead()

        def invoke(request: EvidenceRequest) -> dict[str, Any]:
            with span("evidence.invoke", graphs=len(request.graphs)) as observed:
                started = time.monotonic()
                result: dict[str, Any] = call(
                    function_name,
                    {"project_id": project_id, **request._asdict()},
                    read_timeout=READ_TIMEOUT,
                )
                observed["invoke_ms"] = round((time.monotonic() - started) * 1000, 3)
                timing = result.get("timings")
                if not isinstance(timing, dict):
                    timing = {}
                for key in (
                    "sign_ms",
                    "connect_ms",
                    "response_wait_ms",
                    "body_read_ms",
                    "request_ms",
                    "module_import_ms",
                    "handler_ms",
                ):
                    value = timing.get(key)
                    if isinstance(value, (int, float)) and not isinstance(value, bool):
                        try:
                            if math.isfinite(value) and value >= 0:
                                observed[key] = value
                        except OverflowError:
                            pass
                if isinstance(timing.get("cold_start"), bool):
                    observed["cold_start"] = timing["cold_start"]
                if isinstance(timing.get("lambda_request_id"), str):
                    observed["lambda_request_id"] = timing["lambda_request_id"][:128]
                if "handler_ms" in observed:
                    # Scheduling, transport and platform initialization together.
                    observed["outside_handler_ms"] = max(
                        0, observed["invoke_ms"] - observed["handler_ms"]
                    )
                return result

        pool = ThreadPoolExecutor(max_workers=min(WORKERS, len(requests)))
        try:
            futures = [
                pool.submit(
                    in_context(invoke),
                    r,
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
