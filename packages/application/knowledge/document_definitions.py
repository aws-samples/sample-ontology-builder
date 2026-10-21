"""A published document's definitions as knowledge candidates, and the decision a
definition the data defines otherwise needs (core/knowledge/document_definitions.py).

Each distinct definition a document states (a statement of kind definition or metric,
with its word) is registered once as a term candidate of the registry, with its
citations: the source knowledge any reader can find and adopt, never a review task of
its own (REGISTRATION_CLASS source). Only a definition of a word the knowledge defines
otherwise (a metric whose conditions or column the document does not state, a person's
term of another meaning) is a decision: its case is classified so, and its
DECISION_CONTEXT carries the need (the decision box's card) with both definitions and
the document's citations. One case per word: a second document's definition of it is
another alternative of the same card, not a second card.

Questions read the definitions still undecided (pending): a whole-data reader is asked
which definition a word means until the card is decided (query/definition_choice.py).
Additive records only: a release before this reads the case as it read any registry
case, and the context's need as any analysis decision's.
"""

import logging
from collections.abc import Callable
from typing import Any

from application.knowledge.expansion_models import Candidate, ReviewCase
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import ExpansionConflict, ExpansionRepository
from core.documents.model import Document, DocumentAnalysis
from core.knowledge.document_definitions import (
    DocumentDefinition,
    canonical,
    conflicts,
    defined_in_text,
    still_held,
    terms_named,
)
from core.knowledge.edit import TermAdd
from core.knowledge.model import KnowledgeSnapshot, TermKnowledge
from core.knowledge.proposal_identity import fingerprint, prose, source_family, word
from core.knowledge.registration import DecisionNeed, classify
from core.query.metric_choice import metric_conditions

log = logging.getLogger(__name__)

EXTRACTOR = "document-definitions-v1"
CONTEXT = "DECISION_CONTEXT#"
CLASS = "REGISTRATION_CLASS#"
# The distinct definitions one document's analysis registers at most: each is one
# registry transaction. The rest stay in the document's source knowledge (logged).
MOST_DEFINITIONS = 100
# Cases a question reads its pending definitions from at most.
_MOST_CASES = 200
_UNDECIDED = {"open", "prepared", "deferred"}


def definitions_of(document: Document, analysis: DocumentAnalysis) -> list[DocumentDefinition]:
    """The document's distinct definitions (word and meaning), each with every place it
    is said, in the order the analysis first states them."""
    found: dict[tuple[str, str], DocumentDefinition] = {}
    entities = {e.id: e for e in analysis.entities}
    for s in analysis.statements:
        if s.kind not in {"definition", "metric"} or not s.term.strip() or not s.text.strip():
            continue
        written = " ".join(s.term.split())  # one word however it is spaced
        key = (word(written), prose(s.text))
        held = found.get(key)
        if held is None:
            held = found[key] = DocumentDefinition(
                word=written,
                meaning=s.text.strip(),
                kind=s.kind,  # type: ignore[arg-type]
                document_id=document.id,
                document_name=document.name,
            )
        for concept in (entities[e].concept for e in s.entities if e in entities):
            if concept not in held.concepts:
                held.concepts.append(concept)
        cited = f"document:{document.id}#analysis-{analysis.version}/segment-{s.evidence.segment}"
        if cited not in held.citations:
            held.citations.append(cited)
        if s.evidence.quote not in held.quotes and len(held.quotes) < 3:
            held.quotes.append(s.evidence.quote[:300])
    return list(found.values())


def with_text_definitions(
    snapshot: KnowledgeSnapshot, found: list[DocumentDefinition]
) -> list[DocumentDefinition]:
    """`found`, and after each the metrics' names its text itself defines beside its own
    word (core defined_in_text: "…주문 금액은 총액이며, 실적 보고의 구매 금액은 소계로
    집계한다" defines 구매 금액 too), each with the words defining it, cited where the
    statement is."""
    canon = canonical(snapshot)
    known = {(canon(d.word), prose(d.meaning)) for d in found}
    out = []
    for d in found:
        out.append(d)
        for written, clause in defined_in_text(snapshot, d.meaning):
            key = (canon(written), prose(clause))
            if canon(written) == canon(d.word) or key in known:
                continue
            known.add(key)
            out.append(d.model_copy(update={"word": " ".join(written.split()), "meaning": clause}))
    return out


def _need(
    snapshot: KnowledgeSnapshot, held: list[DocumentDefinition], metrics: list[str]
) -> DecisionNeed:
    """The card: which definition the word is, the document's and the data's, cited."""
    by_id = {m.id: m for m in snapshot.metrics}
    shown = [by_id[i] for i in metrics if i in by_id]
    written = held[0].word
    documents = [f"문서 '{d.document_name or d.document_id}': {d.meaning}" for d in held]
    data = [
        f"데이터 지표 '{m.label}': {metric_conditions(snapshot, m) or '조건 없음'}" for m in shown
    ]
    terms = sorted({t for d in held for t in d.terms})
    known = [
        f"프로젝트 용어 '{t.term}': {t.meaning}" for t in snapshot.terms if t.term in set(terms)
    ]
    return DecisionNeed(
        question=f"'{written}'을(를) 어떤 정의로 볼까요?",
        reason=(
            "문서의 정의와 프로젝트에서 사용 중인 정의가 다릅니다. 결정 전까지 이 말을 쓰는 "
            "질문은 어느 정의로 볼지 되묻습니다. " + " / ".join([*documents, *data, *known])
        )[:1800],
        alternatives=[*documents, *data, *known][:12],
        affected=[f"definition:metric:{i}" for i in metrics]
        + [f"definition:term:{t}" for t in terms],
        members=list(
            dict.fromkeys([*(m.table for m in shown), *(f"document:{d.document_id}" for d in held)])
        ),
        impact="unknown",
    )


def _context(
    snapshot: KnowledgeSnapshot, case_id: str, held: list[DocumentDefinition]
) -> dict[str, Any]:
    metrics = list(dict.fromkeys(i for d in held for i in d.metrics))
    need = _need(snapshot, held, metrics)
    registration = classify(grounded=True, need=need)
    return {
        **registration.model_dump(mode="json"),
        "decision_key": fingerprint(
            [
                snapshot.project_id,
                "document-definition",
                case_id,
                need.model_dump(mode="json"),
                sorted((d.candidate_id, d.document_id) for d in held),
            ]
        ),
        # What a question reads while it is undecided (pending), beside the need.
        "definition": {
            "word": held[0].word,
            "alternatives": [d.model_dump(mode="json") for d in held],
        },
    }


def _held(row_data: dict[str, Any] | None) -> list[DocumentDefinition]:
    found = ((row_data or {}).get("definition") or {}).get("alternatives", [])
    return [DocumentDefinition.model_validate(d) for d in found]


def _classify(records: ExpansionRepository, project: str, case_id: str, disposition: str) -> None:
    """The case's class: a decision stays one; source is written only to a case without."""
    key = CLASS + case_id
    for _ in range(4):
        row = records.get(project, key)
        if row is not None and (disposition == "source" or row.data["disposition"] == disposition):
            return
        body = {
            "disposition": disposition,
            "reason": "use.requires_choice"
            if disposition == "decision"
            else "source.available_without_canonical_adoption",
            "policy": EXTRACTOR,
        }
        try:
            records.transact(project, {key: row.revision if row else None}, {key: body})
            return
        except ExpansionConflict:
            continue


def _hold(
    records: ExpansionRepository,
    snapshot: KnowledgeSnapshot,
    definition: DocumentDefinition,
) -> None:
    """The case's card, with this definition among its alternatives (one per candidate
    and document), written when it changes: an unchanged re-analysis moves only its
    citations to the analysis now published, its decision (decision_key) the same."""
    key = CONTEXT + definition.case_id
    for _ in range(6):
        row = records.get(snapshot.project_id, key)
        held = [
            d
            for d in _held(row.data if row else None)
            if (d.candidate_id, d.document_id) != (definition.candidate_id, definition.document_id)
        ]
        held.append(definition)
        context = _context(snapshot, definition.case_id, held)
        if row is not None and row.data == context:
            return
        try:
            records.transact(
                snapshot.project_id, {key: row.revision if row else None}, {key: context}
            )
            return
        except ExpansionConflict:
            continue
    raise ExpansionConflict("The definition's decision is being written; retry")


def register(
    registry: ExpansionRegistry,
    document: Document,
    analysis: DocumentAnalysis,
    current: KnowledgeSnapshot | None,
) -> list[str]:
    """Each distinct definition of the document as a term candidate with its citations;
    a decision card where it conflicts with `current` (the active knowledge, as stored:
    its metric ids are those questions read). The candidates' ids."""
    found = definitions_of(document, analysis)
    if current is not None:
        found = with_text_definitions(current, found)
    if len(found) > MOST_DEFINITIONS:
        log.warning(
            "document.definitions_capped",
            extra={"document": document.id, "definitions": len(found)},
        )
        found = found[:MOST_DEFINITIONS]
    ids = []
    carded: set[str] = set()
    for definition in found:
        metrics, terms = conflicts(
            current, definition.word, definition.meaning, definition.concepts
        )
        change = TermAdd(
            term=TermKnowledge(
                term=definition.word,
                meaning=definition.meaning,
                source=f"document:{document.id}",
                added_by=document.uploaded_by,
                added_at=analysis.created_at,
            )
        )
        candidate: Candidate = registry.observe(
            document.project_id,
            change,
            source_kind="document",
            source_id=document.id,
            content_version=document.file_version
            or document.sha256
            or f"analysis:{analysis.version}",
            locator="definition:" + fingerprint([word(definition.word), prose(definition.meaning)]),
            extractor=EXTRACTOR,
            run_id=f"document:{document.id}:analysis:{analysis.version}",
            knowledge_version=analysis.knowledge_version or 0,
            references=definition.citations,
            original={"statement": definition.model_dump(mode="json")},
            original_family=source_family(document.sha256),
        )
        ids.append(candidate.id)
        if current is None or not (metrics or terms):
            _classify(registry.records, document.project_id, candidate.case_id, "source")
            continue
        _classify(registry.records, document.project_id, candidate.case_id, "decision")
        carded.add(candidate.id)
        _hold(
            registry.records,
            current,
            definition.model_copy(
                update={
                    "case_id": candidate.case_id,
                    "candidate_id": candidate.id,
                    "metrics": metrics,
                    "terms": terms,
                }
            ),
        )
    _prune(registry.records, document, carded, current)
    return ids


def _prune(
    records: ExpansionRepository,
    document: Document,
    carded: set[str],
    current: KnowledgeSnapshot | None,
) -> None:
    """This document's alternatives its analysis now does not hold against the data (the
    statement gone, or no longer in conflict) taken off their cards; a card left with
    none is no decision any more: its case is source knowledge again."""
    after = ""
    while True:
        rows, following = records.page(document.project_id, CONTEXT, 100, after)
        for row in rows:
            held = _held(row.data)
            kept = [d for d in held if d.document_id != document.id or d.candidate_id in carded]
            if not held or len(kept) == len(held):
                continue
            case_id = row.key.removeprefix(CONTEXT)
            klass = records.get(document.project_id, CLASS + case_id)
            try:
                if kept and current is not None:
                    records.transact(
                        document.project_id,
                        {row.key: row.revision},
                        {row.key: _context(current, case_id, kept)},
                    )
                elif kept:
                    continue  # no knowledge to say the card again with: left as it is
                else:
                    records.transact(
                        document.project_id,
                        {row.key: row.revision, CLASS + case_id: klass.revision if klass else None},
                        {
                            CLASS + case_id: {
                                "disposition": "source",
                                "reason": "source.available_without_canonical_adoption",
                                "policy": EXTRACTOR,
                            }
                        },
                        {row.key},
                    )
            except ExpansionConflict:
                log.warning("document.definition_card_unpruned", extra={"case": case_id})
        if following is None:
            return
        after = following


def pending(
    records: ExpansionRepository,
    project: str,
    *,
    usable: Callable[[str, str], bool] = lambda _project, _document: True,
) -> list[DocumentDefinition]:
    """The documents' definitions whose card is not decided yet: its case open, prepared
    or deferred, its candidate open (not adopted, rejected or kept apart), its document
    still `usable` (not deleted or blocked)."""
    found: list[DocumentDefinition] = []
    after, read = "", 0
    while read < _MOST_CASES:
        rows, following = records.page(project, CONTEXT, 100, after)
        read += len(rows)
        for row in rows:
            held = _held(row.data)
            if not held:
                continue
            case = records.get(project, "CASE#" + row.key.removeprefix(CONTEXT))
            if case is None or ReviewCase.model_validate(case.data).state not in _UNDECIDED:
                continue
            for d in held:
                candidate = records.get(project, "CANDIDATE#" + d.candidate_id)
                if candidate is None or candidate.data.get("status") != "open":
                    continue
                if usable(project, d.document_id):
                    found.append(d)
        if following is None:
            break
        after = following
    return found


def usable_documents(documents: Any, records: ExpansionRepository) -> Callable[[str, str], bool]:
    """Whether a document is still there, analyzed, and its derived knowledge not blocked
    (source_knowledge.usable_claim_documents: a rejected extraction is not offered)."""
    from application.documents.source_knowledge import usable_claim_documents

    def usable(project: str, document_id: str) -> bool:
        document = documents.get(project, document_id)
        if document is None or document.status != "analyzed":
            return False
        return bool(usable_claim_documents(records, project, [document]))

    return usable


def card_view(snapshot: KnowledgeSnapshot | None, context: dict[str, Any]) -> dict[str, Any] | None:
    """What a card shows of its definitions beside its need: each document's, cited, and
    each metric's of the data as the active knowledge defines it now; None for a card of
    another kind."""
    held = still_held(snapshot, _held(context))
    if not held:
        return None
    metrics = {m.id: m for m in snapshot.metrics} if snapshot else {}
    ids = list(dict.fromkeys(i for d in held for i in d.metrics))
    return {
        "word": held[0].word,
        "documents": [
            d.model_dump(include={"document_id", "document_name", "meaning", "citations", "quotes"})
            for d in held
        ],
        "data": [
            {
                "metric": i,
                "label": metrics[i].label,
                "conditions": metric_conditions(snapshot, metrics[i]) if snapshot else "",
            }
            for i in ids
            if i in metrics
        ],
    }


def decided_by_term(snapshot: KnowledgeSnapshot | None, context: dict[str, Any]) -> bool:
    """Whether a card was settled through the knowledge edits: a term of its word, kept
    for everyone (a conversation's pick applied, or a person's edit), now defines it. A
    card that held a term against the document from the start is not settled by it."""
    held = _held(context)
    if snapshot is None or not held or any(d.terms for d in held):
        return False
    return bool(terms_named(snapshot, held[0].word))
