"""What the documents say about an answer: the Evidence of application.questions.evidence.

Read from the files the documents' graphs are written from (KeptSheets), which hold the
same statements and links; asked of the graph reader Lambda where they cannot be. There
the graphs to read are chosen first (core.documents.evidence.evidence_requests): those
whose documents name the answer's instances, and each original chunk for its words
unless complete versioned membership proves the entire chunk cannot match. The reads
run together, each with its own timeout: one that fails or outlasts the read's deadline
leaves the others' evidence, and the read says it is partial."""

import logging
import math
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor, wait
from typing import Any, NamedTuple

from adapters.execution import lambdas
from application.documents.document_store import DocumentRepository, JsonFiles, load_analysis
from application.documents.entity_links import load_links
from application.documents.statement_bearings import load_bearings
from application.documents.statement_repeats import load_repeats
from application.documents.statement_uncounted import load_uncounted
from application.documents.statement_units import load_units
from application.questions.evidence import Evidence
from core.documents.evidence import (
    CANDIDATES,
    Asked,
    DocumentEvidence,
    EvidenceRead,
    EvidenceRequest,
    asked_about,
    evidence_requests,
    holding,
    read_evidence,
)
from core.documents.given_rules import (
    RULE_KINDS,
    About,
    Declined,
    come_to,
    documents_defining,
    found_sheets,
    given_rules,
    placed_elsewhere,
    tied_to,
)
from core.documents.kept_evidence import Sheet, Wanted, kept_rows, sheet_of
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
# The documents one read opens the files of at most: past it the graph is asked, which
# finds a statement by what it names however many documents there are.
KEPT_DOCUMENTS = 64


class KeptSheets:
    """What each published document says, read from its kept analysis, its links, what its
    rules bear on and what they say of rows written twice or in no figure and of the unit data is
    kept in, and held SECONDS: a question reads its documents for its rules and again for its
    evidence, and the next question of the conversation too. A sheet is one analysis version's
    under one membership receipt; links judged again under the same receipt are read past the
    window."""

    SECONDS = 60.0
    MOST = 256

    def __init__(self, files: JsonFiles, clock: Callable[[], float] = time.monotonic) -> None:
        self._files, self._clock = files, clock
        self._held: OrderedDict[tuple[str, str, int, str], tuple[float, Sheet]] = OrderedDict()
        self._lock = threading.Lock()

    def sheet(self, document: Document) -> Sheet:
        version = document.analysis_version or 0
        receipt = document.evidence_index.digest if document.evidence_index is not None else ""
        key = (document.project_id, document.id, version, receipt)
        now = self._clock()
        with self._lock:
            held = self._held.get(key)
        if held is not None and now - held[0] < self.SECONDS:
            return held[1]
        at = (self._files, document.project_id, document.id, version)
        found = sheet_of(
            document.name,
            load_analysis(*at),
            load_links(*at),
            load_bearings(*at),
            load_repeats(*at),
            load_uncounted(*at),
            load_units(*at),
        )
        with self._lock:
            self._held[key] = (now, found)
            self._held.move_to_end(key)
            while len(self._held) > self.MOST:
                self._held.popitem(last=False)
        return found


def graph_evidence(
    function_name: str,
    documents: DocumentRepository,
    claims: Callable[[str, list[Document]], list[Document]] | None = None,
    *,
    sheets: KeptSheets | None = None,
    call: Callable[..., Any] = lambdas.call,
    deadline: float = DEADLINE,
) -> Evidence:
    read_asked = asked_reader(
        function_name, documents, claims, sheets=sheets, call=call, deadline=deadline
    )

    def read(project_id: str, snapshot: KnowledgeSnapshot, spec: QuerySpec) -> EvidenceRead:
        return read_asked(project_id, snapshot, asked_about(snapshot, spec))

    return read


class Part(NamedTuple):
    """A document that may say something of what is asked, and what of it it may hold."""

    document: Document
    entities: Sequence[str]
    words: Sequence[str]
    items: Sequence[str]


def parts_of(project_id: str, documents: list[Document], asked: Asked) -> list[Part]:
    """The documents evidence_requests asks the graph of, each asked alone for what its
    membership receipt does not rule out."""
    analysed = sorted((d for d in documents if d.analysis_version is not None), key=lambda d: d.id)
    counted = [(sum(d.concepts.get(c, 0) for c in asked.concepts), d) for d in analysed]
    naming = sorted((pair for pair in counted if pair[0] > 0), key=lambda p: -p[0])
    named = {d.id for _, d in naming[:CANDIDATES]}
    found = []
    for document in analysed:
        may = holding(project_id, document)
        entities = asked.entities if document.id in named else []
        part = Part(
            document,
            entities if may(entities, [], []) else [],
            asked.words if may([], asked.words, []) else [],
            asked.items if may([], [], asked.items) else [],
        )
        if part.entities or part.words or part.items:
            found.append(part)
    return found


def asked_reader(
    function_name: str,
    documents: DocumentRepository,
    claims: Callable[[str, list[Document]], list[Document]] | None = None,
    *,
    sheets: KeptSheets | None = None,
    call: Callable[..., Any] = lambdas.call,
    deadline: float = DEADLINE,
) -> Callable[[str, KnowledgeSnapshot, Asked], EvidenceRead]:
    """What the documents say of what is asked (instances, words, knowledge items)."""

    def kept(
        project_id: str, snapshot: KnowledgeSnapshot, available: list[Document], asked: Asked
    ) -> EvidenceRead | None:
        """Read from the documents' files; None where the graph is to be asked instead:
        too many documents, or one whose files could not be read in half the time there is."""
        if sheets is None:
            return None
        parts = parts_of(project_id, available, asked)
        if not parts:
            return EvidenceRead()
        if len(parts) > KEPT_DOCUMENTS:
            return None
        with span("evidence.kept", documents=len(parts)) as observed:
            pool = ThreadPoolExecutor(max_workers=min(WORKERS, len(parts)))
            try:
                opened = [pool.submit(in_context(sheets.sheet), p.document) for p in parts]
                done, late = wait(opened, timeout=deadline / 2)
            finally:
                pool.shutdown(wait=False, cancel_futures=True)
            errors = [error for f in done if (error := f.exception()) is not None]
            if late or errors:
                observed["unread"] = len(late) + len(errors)
                log.warning(
                    "kept document evidence for %s unread, the graph asked: %s",
                    project_id,
                    type(errors[0]).__name__ if errors else "late",
                )
                return None
            rows = kept_rows(
                snapshot,
                [
                    Wanted(f.result(), p.entities, p.words, p.items)
                    for f, p in zip(opened, parts, strict=True)
                ],
            )
            observed["bindings"] = len(rows)
            return EvidenceRead(found=read_evidence(rows, asked.words))

    def read(project_id: str, snapshot: KnowledgeSnapshot, asked: Asked) -> EvidenceRead:
        if not (asked.entities or asked.words or asked.items):
            return EvidenceRead()
        available = documents.list(project_id)
        if claims:
            available = claims(project_id, available)
        begun = time.monotonic()
        if (held := kept(project_id, snapshot, available, asked)) is not None:
            return held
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
            done, _ = wait(futures, timeout=max(0.0, deadline - (time.monotonic() - begun)))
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
# about its tables, at most RULES by their links; read within RULES_DEADLINE (the question
# waits for it).
RULES = 8
RULES_DEADLINE = 3
# A project of no more documents than this has each opened for a question: past it, those
# alone that say something of its tables or its words.
EVERY_DOCUMENT = 16


def graph_rules(
    function_name: str,
    documents: DocumentRepository,
    claims: Callable[[str, list[Document]], list[Document]] | None = None,
    *,
    sheets: KeptSheets | None = None,
    declined: Callable[[str], Declined] = lambda _project: (),
    call: Callable[..., Any] = lambdas.call,
    deadline: float = RULES_DEADLINE,
) -> Callable[[str, KnowledgeSnapshot, list[str], Sequence[str]], list[dict[str, str]]]:
    """What the documents state about `tables` (the question's, best first): the statements
    about a document entity linked to one of them or a column of one (core.documents.links),
    rules and definitions alone, those that define what the question's words come nearest
    to (core.documents.meant_statements), and what their documents say beside those or whole
    (core.documents.given_rules), read of their files, but what an owner `declined`
    (application.knowledge.declined_definitions). Nothing when the read fails or is late: the
    question is written without them, as before."""
    from core.knowledge.rdf import concept_class, item_iri, table_class
    from core.query.intent import ancestors

    read_asked = asked_reader(
        function_name, documents, claims, sheets=sheets, call=call, deadline=deadline
    )

    def rules(
        project_id: str, snapshot: KnowledgeSnapshot, tables: list[str], asked: Sequence[str] = ()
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
        try:
            out = declined(project_id)
        except Exception as error:
            log.warning("declined definitions of %s unread: %s", project_id, type(error).__name__)
            return []
        until = time.monotonic() + deadline
        with span("graph.rules", tables=len(items)) as observed:
            try:
                read = read_asked(project_id, snapshot, Asked([], [], [], items)).found
            except Exception as error:
                log.warning("graph rules for %s could not be read: %s", project_id, error)
                read = []
            found = [e for e in read if e.kind in RULE_KINDS][:RULES]
            try:
                said = around(project_id, snapshot, tables, items, asked, found, until, out)
            except Exception as error:
                log.warning("documents of %s unread: %s", project_id, type(error).__name__)
                about = [About(s) for s in found_sheets(found)]
                said = given_rules(snapshot, tables, about, declined=out)
            observed["rules"] = len(said)
            observed["characters"] = sum(len(s["says"]) for s in said)
            observed["documents"] = len({s["document"] for s in said})
        return said

    def around(
        project_id: str,
        snapshot: KnowledgeSnapshot,
        tables: list[str],
        items: tuple[str, ...],
        asked: Sequence[str],
        found: list[DocumentEvidence],
        until: float,
        out: Declined,
    ) -> list[dict[str, str]]:
        """What the documents of the statements `found`, and those of the question's own
        words and tables, say (given_rules): of one that was not opened, what was found."""
        available = [d for d in documents.list(project_id) if d.analysis_version is not None]
        if claims:
            available = claims(project_id, available)
        # One the question names is given it whole already, as what its name means.
        named = {d.document_id for d in snapshot._document_definitions if d.rules}
        available = [d for d in available if d.id not in named]
        by_id = {d.id: d for d in available}
        apart = {s.document_id: s for s in found_sheets(found) if s.document_id not in named}
        order = list(dict.fromkeys([*apart, *documents_defining(snapshot, tables)]))
        many = len(available) > EVERY_DOCUMENT
        if many:  # those that may be linked to the tables, by their receipts, opened to see
            linked = [
                p.document.id for p in parts_of(project_id, available, Asked([], [], [], items))
            ]
            ids = dict.fromkeys(i for i in [*order, *linked] if i in by_id)
            available = [by_id[i] for i in ids][:KEPT_DOCUMENTS]
        opened = open_sheets(available, until)
        # The few statements found are of a document or two: each that is tied to the tables is
        # about them, not the first of the listing alone (2026-12-26: a note of 47 statements
        # defining what twelve questions named was read as another matter's, and given to none).
        order += [i for i, s in opened.items() if i not in order and tied_to(snapshot, s, tables)]
        if many:
            opened = {i: s for i, s in opened.items() if i in order}
        starts = come_to(snapshot, asked, opened, apart)
        # One nothing ties to these tables, or to any, that says what the question's words
        # come near to is about it too: after those that are tied to them.
        order += [i for i in starts if i not in order and not placed_elsewhere(snapshot, opened[i])]
        placed = []
        for i in order:
            if i in opened:
                placed.append(About(opened[i], tuple(starts.get(i, {}).items())))
            elif i in apart:
                placed.append(About(apart[i]))
        others = [opened[d.id] for d in available if d.id in opened and d.id not in order]
        unplaced = [s for s in others if not placed_elsewhere(snapshot, s)]
        return given_rules(snapshot, tables, placed, unplaced, out)

    def open_sheets(wanted: Sequence[Document], until: float) -> dict[str, Sheet]:
        """Each document's sheet, of those read in time."""
        if sheets is None or not wanted:
            return {}
        pool = ThreadPoolExecutor(max_workers=min(WORKERS, len(wanted)))
        try:
            reads = {d.id: pool.submit(in_context(sheets.sheet), d) for d in wanted}
            wait(reads.values(), timeout=max(0.0, until - time.monotonic()))
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        return {
            i: read.result()
            for i, read in reads.items()
            if read.done() and not read.cancelled() and read.exception() is None
        }

    return rules
