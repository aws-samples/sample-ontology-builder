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
    Asked,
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
    read_asked = asked_reader(function_name, documents, claims, call=call, deadline=deadline)

    def read(project_id: str, snapshot: KnowledgeSnapshot, spec: QuerySpec) -> EvidenceRead:
        return read_asked(project_id, asked_about(snapshot, spec))

    return read


def asked_reader(
    function_name: str,
    documents: DocumentRepository,
    claims: Callable[[str, list[Document]], list[Document]] | None = None,
    *,
    call: Callable[..., Any] = lambdas.call,
    deadline: float = DEADLINE,
) -> Callable[[str, Asked], EvidenceRead]:
    """What the documents' graphs say of what is asked (instances, words, knowledge items)."""

    def read(project_id: str, asked: Asked) -> EvidenceRead:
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


# What a question is read with of the documents: their rules, definitions and computations
# about its tables, at most RULES; read within RULES_DEADLINE (the question waits for it).
RULES = 8
RULES_DEADLINE = 3
RULE_KINDS = frozenset({"rule", "definition", "metric"})


def graph_rules(
    function_name: str,
    documents: DocumentRepository,
    claims: Callable[[str, list[Document]], list[Document]] | None = None,
    *,
    call: Callable[..., Any] = lambdas.call,
    deadline: float = RULES_DEADLINE,
) -> Callable[[str, KnowledgeSnapshot, list[str]], list[dict[str, str]]]:
    """What the documents state about `tables` (the question's, best first), read off the
    graph: the statements about a document entity linked to one of them or a column of
    one (core.documents.links), rules and definitions alone. Nothing when the read fails
    or is late: the question is written without them, as before."""
    from core.knowledge.rdf import concept_class, item_iri, table_class
    from core.query.intent import ancestors

    read_asked = asked_reader(function_name, documents, claims, call=call, deadline=deadline)

    def rules(
        project_id: str, snapshot: KnowledgeSnapshot, tables: list[str]
    ) -> list[dict[str, str]]:
        known = {t.id for t in snapshot.tables}
        tables = [t for t in tables if t in known]
        # The concepts these tables hold, and the broader ones they are a kind of (the
        # hierarchy's inference): a document's rule of 라이선스 is one of each license's.
        held = [
            c.name
            for c in snapshot.concepts
            if any(i.rsplit(".", 1)[0] in tables for i in c.identifiers if "." in i)
        ]
        kinds = list(dict.fromkeys([*held, *(a for c in held for a in ancestors(snapshot, c))]))
        # The terms that refer to them, the first table's first: what most documents link
        # their names to (a product, a license kind named as the knowledge words it).
        terms = [
            t.term
            for table in tables
            for t in snapshot.terms
            if any(r.table == table for r in t.refers)
        ]
        items = tuple(
            [str(table_class(snapshot, t)) for t in tables[:8]]
            + [str(concept_class(snapshot, c)) for c in kinds[:8]]
            + [
                str(iri)
                for t in list(dict.fromkeys(terms))[:8]
                if (iri := item_iri(snapshot, "term", t)) is not None
            ]
        )
        if not items:
            return []
        with span("graph.rules", tables=len(items)) as observed:
            try:
                found = read_asked(project_id, Asked([], [], [], items)).found
            except Exception as error:
                log.warning("graph rules for %s could not be read: %s", project_id, error)
                return []
            said = [
                {"document": e.document, "kind": e.kind, "about": e.about, "says": e.text}
                for e in found
                if e.kind in RULE_KINDS
            ][:RULES]
            observed["rules"] = len(said)
        return said

    return rules
