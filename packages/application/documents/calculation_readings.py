"""Optional document-time calculations. Only a complete reading enters the definition."""

import logging
import math
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import cache
from typing import Any

from application.artifacts import ArtifactNotFound
from application.documents.document_store import DocumentRepository, JsonFiles, document_prefix
from application.documents.in_time import in_time
from application.documents.source_knowledge import Blocked, blocked_keys
from application.knowledge.document_definitions import pending
from application.knowledge.expansion_store import ExpansionRepository
from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.proposal_identity import fingerprint
from core.prompts import text
from core.query import document_calculation as dc
from core.query.document_held import minted

log = logging.getLogger(__name__)

# The calculations of one document read at once, each its own two model calls: one after
# another, a document of 85 took longer than the fifteen minutes its publish has.
READ_AT_ONCE = 4
# How long a document's are read for, less where the invocation has less left. One not begun
# by then keeps its words and is read at the document's next registration, those read kept: a
# throttled model never costs the publish.
READ_FOR_S = 420.0
# What is kept of the invocation for the registration, which writes the definitions once they
# are read, and what follows it: a reading not back by then is let go.
REGISTER_RESERVE_S = 120.0
# What a reading mostly takes: with less than this before it would be let go, none is begun.
READING_S = 60.0


@dataclass
class CalculationReader:
    files: JsonFiles
    documents: DocumentRepository
    model: str
    client: Callable[[], Any]
    # The seconds left of the invocation.
    remaining_s: Callable[[], float] = lambda: math.inf

    def __call__(
        self,
        snapshot: KnowledgeSnapshot,
        definitions: list[DocumentDefinition],
        records: ExpansionRepository,
    ) -> list[DocumentDefinition]:
        """Keep original order and candidate identity. No question-time model calls."""
        targets = [
            d for d in definitions if d.word and (d.formula or d.kind == "metric") and not d.members
        ]
        if not targets or not snapshot.tables:
            return definitions
        project = snapshot.project_id
        document = targets[0].document_id
        blocked = Blocked(blocked_keys(records, project))

        @cache
        def usable(project_id: str, document_id: str) -> bool:
            doc = self.documents.get(project_id, document_id)
            return doc is not None and doc.status == "analyzed" and not blocked.blocked(doc)

        if not usable(project, document):
            return definitions

        others = [
            d
            for d in pending(records, project, usable=usable)
            if d.document_id != document and not d.metrics and not d.terms
        ]
        # An earlier version of this document cannot support its replacement.
        for term in snapshot.terms:
            if not term.document_definition:
                continue
            try:
                d = DocumentDefinition.model_validate(term.document_definition)
            except ValueError:
                continue
            if (
                d.document_id != document
                and term.source == f"document:{d.document_id}"
                and d.word == term.term
                and d.meaning == term.meaning
                and usable(project, d.document_id)
            ):
                others.append(d)
        others.extend(definitions)
        prefix = document_prefix(project, document)
        shown = None
        basis = ""
        readings: dict[int, ReadCalculation] = {}
        to_read: list[tuple[DocumentDefinition, list[DocumentDefinition], str]] = []
        hits = by_code = failed = 0
        for d in targets:
            try:
                related = [o for o in others if o is not d]
                if minted(snapshot, d, related).held is not None:
                    by_code += 1
                    continue
                # A document's calculation id is based on the word, not its
                # paragraph. Do not attach two different readings under one id.
                if any(o.word == d.word and dc.says(o) != dc.says(d) for o in definitions):
                    readings[id(d)] = ReadCalculation(why="ambiguous_definition")
                    continue
                if shown is None:
                    shown = dc.catalog_text(snapshot)
                    basis = fingerprint(
                        [1, self.model, shown, text("knowledge/calculation/system"), dc.tool_spec()]
                    )
                named = dc.named_in(snapshot, d, related)
                # A reading can only pin one meaning per word. A conflict will
                # never bind at query time, so do not pay for either interpretation.
                if len({(o.word, dc.says(o)) for o in named}) > len({o.word for o in named}):
                    readings[id(d)] = ReadCalculation(why="ambiguous_dependency")
                    continue
                digest = fingerprint(
                    [
                        basis,
                        [
                            (o.document_id, o.word, o.meaning, o.formula, dc.own_words(o))
                            for o in [d, *named]
                        ],
                    ]
                )
                key = f"{prefix}/calculations/{digest}.json"
                try:
                    result = ReadCalculation.model_validate_json(self.files.get_json(key))
                except ArtifactNotFound, ValueError:
                    result = None
                if result is not None and result.held is not None:
                    kept = d.model_copy(update={"calculation": result})
                    if dc.as_read(snapshot, kept, related) is None:
                        result = None
                if result is None:
                    to_read.append((d, related, key))
                else:
                    hits += 1
                    readings[id(d)] = result
            except Exception as error:
                failed += 1
                log.warning("document.calculation_failed error=%s", type(error).__name__)

        def spare() -> float:
            return self.remaining_s() - REGISTER_RESERVE_S

        until = time.monotonic() + min(READ_FOR_S, spare() - READING_S)

        def read(
            one: tuple[DocumentDefinition, list[DocumentDefinition], str],
        ) -> ReadCalculation | None:
            d, related, key = one
            if shown is None or time.monotonic() >= until:
                return None
            result = dc.read(self.client(), self.model, snapshot, d, related, shown)
            if result.why != "unwritten":
                self.files.put_json(key, result.model_dump_json())
            return result

        left = 0
        pool = ThreadPoolExecutor(READ_AT_ONCE)
        try:
            calls = [pool.submit(read, one) for one in to_read]
            for (d, _, _), call in zip(to_read, in_time(calls, spare), strict=True):
                try:
                    result = call.result() if call else None
                except Exception as error:
                    # The document is already published. Preserve its words and retry
                    # transient failures on registration instead of caching an outage.
                    failed += 1
                    log.warning("document.calculation_failed error=%s", type(error).__name__)
                    continue
                if result is None:
                    left += 1
                else:
                    readings[id(d)] = result
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        log.info(
            "document.calculations targets=%d code=%d held=%d reused=%d failed=%d left=%d",
            len(targets),
            by_code,
            sum(r.held is not None for r in readings.values()),
            hits,
            failed,
            left,
        )
        return [
            d.model_copy(update={"calculation": readings[id(d)]}) if id(d) in readings else d
            for d in definitions
        ]
