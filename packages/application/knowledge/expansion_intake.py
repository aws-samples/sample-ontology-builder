"""The same observation registry for documents, source analysis, conversations and assets."""

import logging
import math
from collections import OrderedDict
from collections.abc import Callable, Collection
from concurrent.futures import ThreadPoolExecutor
from functools import wraps
from threading import RLock
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ValidationError

from application.knowledge.expansion_basis import (
    matches_current,
    metric_decision_needed,
    review_basis,
)
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.held_edits import hold_edit
from application.knowledge.identifier_store import IdentifierRepository
from application.knowledge.knowledge_store import KnowledgeRepository, load_snapshot
from application.knowledge.metric_readings import MetricReadings, locators
from core.documents.model import Document, DocumentAnalysis
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.edit import ConceptAdd, MetricAdd, RelationTypeAdd, TermAdd
from core.knowledge.held_edits import HeldEdit, held_edits, may_hold
from core.knowledge.identifier_references import remap_references
from core.knowledge.proposal_identity import fingerprint, source_family
from core.knowledge.registration import DecisionNeed, Said, classify

if TYPE_CHECKING:
    from application.documents.collection_store import VisibleDocuments

log = logging.getLogger(__name__)

# An analysis's receipts written at once (each a few remote calls: S3 and DynamoDB).
RECEIPT_WRITERS = 16
# What of the invocation a receipt is not begun within: the run's record is still written
# after them (analysis.py).
RECEIPT_RESERVE_S = 60.0
# Decisions are written past that, to this much of the invocation: those left are written
# when the publish resumes (application/analysis: a round of its own), never lost.
DECISION_RESERVE_S = 20.0
# Input versions kept: each a whole snapshot (hundreds of MB on a large source); the worker
# reads the active one and the one it publishes (more came to 2047 of 2048 MB).
INPUTS_KEPT = 2


def _read[T: BaseModel](model: type[T], fields: dict[str, Any], project: str) -> T | None:
    """An analysis's concept or metric as its change's schema reads it (ConceptAdd,
    MetricAdd); one it refuses is left out, the rest of the source registered, where
    listing the source's changes ended on it: a name the analysis wrote that its slug
    (assemble._slug) leaves no identifier of (empty for a name in Korean alone, begun with
    a digit, one letter) fails the pattern those names keep. Said by the change's kind and
    its fields' schema paths alone, never what was written in them."""
    try:
        return model.model_validate(fields)
    except ValidationError as error:
        paths = {".".join(str(p) for p in e["loc"] if isinstance(p, str)) for e in error.errors()}
        log.warning(
            "expansion.change_unread kind=%s fields=%s",
            model.model_fields["kind"].default,
            ",".join(sorted(p or "change" for p in paths)),
            extra={"project": project, "error_type": type(error).__name__},
        )
        return None


def observe_document(intake, document, analysis, comparer=None):
    """The document's definitions registered (ExpansionIntake.document). A failure is said,
    raised under the review mode alone; OutOfTime always, for its caller to begin again, and
    Superseded, for it to leave them."""
    from application.knowledge.document_definitions import OutOfTime, Superseded

    try:
        return intake.document(document, analysis, comparer=comparer)
    except OutOfTime, Superseded:
        raise
    except Exception as error:
        if getattr(intake, "mode", "observe") == "review":
            raise
        log.warning(
            "expansion.observe_pending",
            extra={
                "project": document.project_id,
                "document": document.id,
                "error_type": type(error).__name__,
            },
        )
        return []


def observing(method):
    @wraps(method)
    def run(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        except Exception as error:
            if self.mode == "review":
                raise
            log.warning(
                "expansion.observe_pending",
                extra={
                    "entry": method.__name__,
                    "error_type": type(error).__name__,
                    "project": getattr(
                        args[0], "project_id", args[0] if isinstance(args[0], str) else ""
                    ),
                    "document": getattr(args[0], "id", ""),
                },
            )
            return []

    return run


class ExpansionIntake:
    @staticmethod
    def reviewable(changes) -> bool:
        return bool(changes) and all(
            isinstance(change, TermAdd | ConceptAdd | MetricAdd | RelationTypeAdd)
            for change in changes
        )

    def __init__(
        self,
        registry: ExpansionRegistry,
        mode: str = "observe",
        identifiers: IdentifierRepository | None = None,
        knowledge: KnowledgeRepository | None = None,
        texts: Any = None,
    ) -> None:
        self.registry, self.mode, self.identifiers = registry, mode, identifiers
        self.knowledge = knowledge
        # Prepares the words of the decisions an analysis registers in the project's
        # other languages (candidate_texts.CandidateTexts); None: none prepared.
        self.texts = texts
        self._inputs = OrderedDict()
        self._input_lock = RLock()

    def _input_scope(self, project, version):
        with self._input_lock:
            key = (project, version)
            if key not in self._inputs:
                self._inputs[key] = self._load_input(project, version)
                while len(self._inputs) > INPUTS_KEPT:
                    self._inputs.popitem(last=False)
            self._inputs.move_to_end(key)
            return self._inputs[key]

    def _load_input(self, project, version):
        assert self.knowledge is not None and self.identifiers is not None
        stored = self.knowledge.get(project, version)
        if stored is None:
            raise ValueError("The observation's input knowledge version is unavailable")
        snapshot = load_snapshot(self.registry.artifacts, stored)
        if snapshot.identifier_format != "legacy":
            return snapshot, {}
        mapping = {
            table.id: self.identifiers.table(
                project,
                table.source_id,
                table.database,
                table.name,
            ).id
            for table in snapshot.tables
        }
        return snapshot, mapping

    def _canonical(self, project, version, change):
        if not version or self.knowledge is None or self.identifiers is None:
            return change
        from core.knowledge.identifier_references import current_change, remap_references

        snapshot, mapping = self._input_scope(project, version)
        return remap_references(current_change(snapshot, change), mapping)

    def _current_snapshot(self, project):
        if self.knowledge is None or self.identifiers is None:
            return None
        active = self.knowledge.active(project)
        if active is None:
            return None
        snapshot, mapping = self._input_scope(project, active.version)
        return remap_references(snapshot, mapping)

    def _registered(self, candidate, change, current):
        if current is not None and not candidate.decision_id and matches_current(change, current):
            return self.registry.known(
                candidate.project_id,
                candidate.id,
                current.version,
                review_basis(change, current),
                self.knowledge.source_revision(candidate.project_id) if self.knowledge else 0,
            )
        return candidate

    def document(
        self,
        document: Document,
        analysis: DocumentAnalysis,
        comparer: Any = None,
        *,
        again: bool = False,
    ) -> list[str]:
        """One immutable publication observation, not one review case per noun; and
        the document's definitions as candidates (document_definitions.register): a
        decision only where one conflicts with the knowledge's. `again`: its definitions
        registered again on the active knowledge, published since (register's `again`).

        The source-graph publisher validates and indexes individual evidence. The
        registry retains the publication receipt without duplicating every claim in
        a second approval queue or making O(claims) remote transactions.
        """
        evidence = [
            *(e for entity in analysis.entities for e in entity.mentions),
            *(relation.evidence for relation in analysis.relations),
            *(statement.evidence for statement in analysis.statements),
            *(e for proposal in analysis.class_proposals for e in proposal.evidence),
            *(e for proposal in analysis.relation_proposals for e in proposal.evidence),
        ]
        references = sorted(
            {
                f"document:{document.id}#analysis-{analysis.version}/segment-{entry.segment}"
                for entry in evidence
            }
        )
        fields = {"entities", "relations", "statements", "class_proposals", "relation_proposals"}
        self.registry.observe_raw(
            document.project_id,
            source_kind="document",
            source_id=document.id,
            content_version=document.file_version
            or document.sha256
            or f"analysis:{analysis.version}",
            extractor=f"{analysis.model}:{analysis.prompt_version}:source-knowledge-v1",
            run_id=f"document:{document.id}:analysis:{analysis.version}",
            knowledge_version=analysis.knowledge_version or 0,
            original_family=source_family(document.sha256),
            scope={"document_id": document.id},
            locator="published-source-knowledge",
            kind="source_knowledge",
            target=document.id,
            references=references,
            payload={
                "classification": classify(grounded=bool(references)).model_dump(),
                "analysis_version": analysis.version,
                "content_version": analysis.content_version,
                "counts": {field: len(getattr(analysis, field)) for field in sorted(fields)},
                # What the analysis says, not its words in other languages (prepared
                # with it or since: core.documents.texts): those are no new observation.
                "analysis_digest": fingerprint(
                    analysis.model_dump(
                        mode="json",
                        include=fields,
                        exclude={field: {"__all__": {"i18n"}} for field in fields},
                    )
                ),
            },
            created_at=analysis.created_at,
        )
        # Its definitions: source candidates, and a decision where the data's differ.
        from application.knowledge.document_definitions import register

        return register(
            self.registry,
            document,
            analysis,
            self._stored_snapshot(document),
            comparer,
            again=again,
        )

    def calculate(self, document: Document, calculations: Any) -> int:
        """The document's calculations read on the active knowledge onto its definitions as
        they are registered (document_definitions.with_calculations)."""
        from application.knowledge.document_definitions import with_calculations

        current = self._stored_snapshot(document)
        if current is None:
            return 0
        return with_calculations(self.registry.records, document, current, calculations)

    def counted_with(
        self,
        document: Document,
        place: Callable[[list[DocumentDefinition]], object],
        rules: Collection[str],
        documents: VisibleDocuments,
    ) -> list[str]:
        """The other documents whose figures this one may change, of those the project's people
        are shown (document_definitions.counted_with)."""
        from application.knowledge.document_definitions import counted_with, usable_documents

        current = self._stored_snapshot(document)
        if current is None:
            return []
        records = self.registry.records
        usable = usable_documents(documents, records)
        return counted_with(records, document, current, place, rules, usable)

    def definitions(self, project_id: str, documents: VisibleDocuments) -> list[DocumentDefinition]:
        """The definitions registered of the documents the project's people are shown, whatever
        was decided of each, with what was read of its calculation (document_definitions.
        listed)."""
        from application.knowledge.document_definitions import listed, usable_documents

        records = self.registry.records
        every = listed(records, project_id)
        among = dict.fromkeys(d.document_id for d in every).keys()
        there = usable_documents(documents, records)(project_id, among)
        return [d for d in every if d.document_id in there]

    def _stored_snapshot(self, document: Document):
        """The active knowledge as stored (its metric ids those questions read); None
        without one, or without the knowledge repository to read it from."""
        active = self.knowledge.active(document.project_id) if self.knowledge else None
        return load_snapshot(self.registry.artifacts, active) if active else None

    @observing
    def analysis(self, snapshot, run_id, source_id, remaining_s=lambda: math.inf):
        """The decisions registered (register_analysis), what was left aside."""
        return self.register_analysis(snapshot, run_id, source_id, remaining_s)[0]

    def register_analysis(
        self, snapshot, run_id, source_id, remaining_s=lambda: math.inf
    ) -> tuple[list[str], int]:
        """The analysis's concepts and metrics: a decision for each metric whose
        computation differs from the one in use, a receipt for every other one. The ids
        of the decisions registered, and how many decisions and receipts were left for
        want of time (0: all written). Writing them again (a resumed publish) writes none
        twice: each is keyed by the run and its locator (ExpansionRegistry.observe_raw).

        Indexed and written in parallel, decisions first: written one by one, one
        source's 6,000 metrics' receipts (25,000 remote calls) ran the worker
        out of its 15 minutes after the version was published. Receipts are information,
        not decisions: those not written before `remaining_s` (what is left of the
        invocation) falls under RECEIPT_RESERVE_S are left, said in the log."""
        expected_version = None
        held: list[HeldEdit] = []
        if self.knowledge is not None:
            stored = self.knowledge.get(snapshot.project_id, snapshot.version)
            active = self.knowledge.active(snapshot.project_id)
            if (
                stored is None
                or stored.status != "published"
                or active is None
                or active.version != snapshot.version
            ):
                return [], 0
            expected_version = snapshot.version
            # Register what was published, including its confirmed proposals. A caller's
            # in-memory candidate is not evidence of what the active version contains.
            snapshot = load_snapshot(self.registry.artifacts, stored)
            # People's edits the source changed under, read against the version the
            # analysis was made over (core.knowledge.held_edits), as stored. That version
            # is read only where an edit may be held, and let go before the active one is.
            if may_hold(snapshot, source_id):
                base = (
                    self.knowledge.get(snapshot.project_id, stored.base_version)
                    if stored.base_version
                    else None
                )
                before = load_snapshot(self.registry.artifacts, base) if base else None
                held = held_edits(snapshot, before, source_id)
                del before
        current = self._current_snapshot(snapshot.project_id)
        mapping = None
        if snapshot.identifier_format == "legacy" and self.identifiers is not None:
            from core.knowledge.identifier_references import remap_references

            mapping = {
                table.id: self.identifiers.table(
                    snapshot.project_id,
                    table.source_id,
                    table.database,
                    table.name,
                ).id
                for table in snapshot.tables
            }
            snapshot = remap_references(snapshot, mapping)
        sources = {t.id: t.source_id for t in snapshot.tables}
        sources |= {alias: sources.get(t, "") for alias, t in snapshot.table_aliases.items()}
        changes: list[tuple[str, Any, dict[str, str], DecisionNeed | None]] = []
        for concept in snapshot.concepts:
            if concept.source.startswith(("document:", "collection:", "asset:")) or not any(
                sources.get(binding.table) == source_id for binding in concept.bindings
            ):
                continue
            added = _read(
                ConceptAdd,
                {
                    "name": concept.name,
                    "label": concept.label,
                    "description": concept.description,
                    "synonyms": concept.synonyms,
                    "source": f"analysis:{run_id}",
                },
                snapshot.project_id,
            )
            if added is not None:
                changes.append((f"concept:{concept.name}", added, {}, None))
        # What this run read of each metric (metric_readings): kept beside the version,
        # which a run reading every metric as published does not replace.
        kept = MetricReadings(self.registry.records).of_source(snapshot.project_id, source_id)
        read = kept.read_by(run_id, snapshot.version)
        newest = {locator: readings[0] for locator, readings in kept.rows.items() if readings}
        located = locators(snapshot, source_id)
        for metric in snapshot.metrics:
            if metric.proposed is not None and metric.proposed_by != run_id:
                continue
            locator = located.get(metric.id)
            if expected_version is not None and locator not in read:
                # A carried legacy/partial table has no proof of a successful read.
                # Do not fabricate a receipt that could close its existing reviews.
                continue
            if expected_version is None and locator in newest and newest[locator].run_id != run_id:
                continue
            metric = metric.proposed or metric
            if sources.get(metric.table) != source_id:
                continue
            added = _read(
                MetricAdd,
                {
                    "table": metric.table,
                    "name": metric.name,
                    "definition": metric.model_dump(
                        include={
                            "label",
                            "description",
                            "synonyms",
                            "aggregation",
                            "target_column",
                            "filters",
                            "time_column",
                            "divide_by",
                        }
                    ),
                },
                snapshot.project_id,
            )
            if added is not None:
                changes.append((f"metric:{metric.id}", added, {"table": metric.table}, None))
        changes += self._default_filter_gaps(snapshot, source_id)
        registered = []
        worded: list[tuple[str, dict[str, Any]]] = []
        in_use = {(m.table, m.name): m for m in current.metrics} if current is not None else {}
        receipts = []
        left = 0
        for locator, change, scope, asked in changes:
            if remaining_s() < DECISION_RESERVE_S:
                left += 1
                continue
            existing = (
                in_use.get((change.table, change.name)) if isinstance(change, MetricAdd) else None
            )
            need = asked or (
                DecisionNeed(
                    question=f"{existing.label or existing.name}: 계산 기준을 바꿀까요?",
                    reason="사용 중인 지표의 계산 정의가 새 분석 결과와 다릅니다.",
                    said=Said(
                        code="metric_change",
                        params={"metric": existing.id, "name": existing.label or existing.name},
                    ),
                    alternatives=["현재 계산 기준 유지", "새 정의의 영향을 확인한 뒤 적용"],
                    affected=[f"metric:{existing.id}"],
                    members=[existing.table],
                    impact="unknown",
                )
                if existing is not None and metric_decision_needed(change, current, existing)
                else None
            )
            registration = classify(
                grounded=True,
                observed=True,
                executable=isinstance(change, MetricAdd),
                need=need,
            )
            if registration.disposition != "decision":
                receipts.append((locator, change, scope, registration))
                continue
            candidate = self.registry.observe(
                snapshot.project_id,
                change,
                source_kind="analysis",
                source_id=source_id,
                content_version=str(snapshot.version),
                locator=locator,
                extractor="structured-analysis",
                run_id=run_id,
                knowledge_version=snapshot.version,
                scope=scope,
                original=change.model_dump(mode="json"),
                review_basis=review_basis(change, current) if current is not None else None,
                expected_knowledge_version=expected_version,
            )
            key = "DECISION_CONTEXT#" + candidate.case_id
            previous = self.registry.records.get(snapshot.project_id, key)
            context = {
                **registration.model_dump(mode="json"),
                "decision_key": fingerprint(
                    [
                        snapshot.project_id,
                        locator,
                        scope,
                        need.model_dump(mode="json"),
                        review_basis(change, current),
                    ]
                ),
            }
            if previous is None or previous.data != context:
                self.registry.records.transact(
                    snapshot.project_id,
                    {key: previous.revision if previous else None},
                    {key: context},
                    knowledge_version=expected_version,
                )
            registered.append(self._registered(candidate, change, current).id)
            if isinstance(change, MetricAdd | ConceptAdd):
                worded.append((candidate.id, change.model_dump(mode="json")))
        for item in held:
            if remaining_s() < DECISION_RESERVE_S:
                left += 1
                continue
            held_id = hold_edit(
                self.registry,
                snapshot.project_id,
                item,
                run_id=run_id,
                source_id=source_id,
                knowledge_version=snapshot.version,
                expected_version=expected_version,
                mapping=mapping,
            )
            if held_id:
                registered.append(held_id)
        self._prepare_texts(snapshot.project_id, worded, current, remaining_s)
        if left:
            log.warning(
                "expansion.decisions_left",
                extra={"project": snapshot.project_id, "run": run_id, "left": left},
            )
        left += self._receipts(snapshot, run_id, source_id, receipts, remaining_s, expected_version)
        return registered, left

    def _prepare_texts(self, project, worded, current, remaining_s) -> None:
        """The words of the decisions registered, in the project's other languages, kept
        beside them (candidate_texts): a failure leaves them preparing, the decisions as
        they are."""
        if self.texts is None or not worded or remaining_s() < RECEIPT_RESERVE_S:
            return
        try:
            self.texts.prepare(self.registry.records, project, worded, current)
        except Exception as error:
            log.warning(
                "expansion.texts_unprepared",
                extra={"project": project, "error_type": type(error).__name__},
            )

    @staticmethod
    def _default_filter_gaps(
        snapshot, source_id
    ) -> list[tuple[str, Any, dict[str, str], DecisionNeed | None]]:
        """For each default filter (a person's opt-in scope) that does not reach this
        source's tables holding its kind of column (default_filter.uncovered): those
        columns added to it, as one decision for a person. Never applied
        unasked: a default filter is the person's."""
        from core.knowledge.edit import TermUpdate
        from core.query.default_filter import uncovered

        sources = {t.id: t.source_id for t in snapshot.tables}
        shown = {t.id: t.label or t.name for t in snapshot.tables}
        found = []
        for term in snapshot.terms:
            missing = [r for r in uncovered(snapshot, term) if sources.get(r.table) == source_id]
            if not missing:
                continue
            tables = sorted({r.table for r in missing if r.table})
            columns = ", ".join(f"{shown[r.table]}.{r.column}" for r in missing if r.table)
            need = DecisionNeed(
                question=(
                    f"기본 필터 '{term.term}'을(를) 아직 걸지 않은 표 {len(tables)}개에도 걸까요?"
                ),
                reason=(
                    f"'{term.term}'이(가) 정해 둔 컬럼과 같은 개념의 컬럼이 이 표들에도 있지만 "
                    "기본 필터에 들어 있지 않아, 그 표를 읽는 답은 필터 없이 셉니다: " + columns
                )[:1000],
                said=Said(
                    code="default_filter_spread",
                    params={"term": term.term, "count": len(tables), "columns": columns[:800]},
                ),
                alternatives=["이 표들에도 기본 필터 적용", "지금처럼 정해 둔 표에만 적용"],
                affected=[f"term:{term.term}"],
                members=tables,
                impact="unknown",
            )
            change = TermUpdate(term=term.term, refers=[*term.refers, *missing])
            found.append((f"default_filter:{term.term}", change, {}, need))
        return found

    def _receipts(
        self, snapshot, run_id, source_id, receipts, remaining_s, expected_version=None
    ) -> int:
        """Each receipt written, RECEIPT_WRITERS at once, while the invocation has time."""

        def write(item) -> bool:
            locator, change, scope, registration = item
            if remaining_s() < RECEIPT_RESERVE_S:
                return False
            self.registry.observe_raw(
                snapshot.project_id,
                source_kind="analysis",
                source_id=source_id,
                content_version=str(snapshot.version),
                locator=locator,
                extractor="structured-analysis:registration-v1",
                run_id=run_id,
                knowledge_version=snapshot.version,
                scope=scope,
                kind="structure" if isinstance(change, ConceptAdd) else "metric",
                target=change.name,
                references=[],
                payload={
                    "classification": registration.model_dump(),
                    "change": change.model_dump(mode="json"),
                },
                expected_knowledge_version=expected_version,
            )
            return True

        with ThreadPoolExecutor(max_workers=RECEIPT_WRITERS) as pool:
            written = sum(pool.map(write, receipts))
        if written < len(receipts):
            log.warning(
                "expansion.receipts_left",
                extra={
                    "project": snapshot.project_id,
                    "run": run_id,
                    "written": written,
                    "left": len(receipts) - written,
                },
            )
        return len(receipts) - written

    @observing
    def conversation(
        self, project, chat_id, proposal, version, user, event_id, *, legacy=False, read_with=None
    ):
        if legacy or not self.reviewable(proposal):
            self.registry.observe_raw(
                project,
                source_kind="conversation",
                source_id=chat_id,
                content_version=str(version),
                locator="proposal",
                extractor="knowledge-chat",
                run_id=f"chat:{chat_id}:{event_id}",
                knowledge_version=version,
                kind="edit",
                target="proposal",
                payload={
                    "by": user,
                    "changes": [change.model_dump(mode="json") for change in proposal],
                },
                references=[],
            )
            return []
        current = self._current_snapshot(project)
        canonical = [self._canonical(project, version, change) for change in proposal]
        registered = []
        for index, change in enumerate(canonical):
            candidate = self.registry.observe(
                project,
                change,
                source_kind="conversation",
                source_id=chat_id,
                content_version=str(version),
                locator=f"change:{index}",
                extractor="knowledge-chat",
                run_id=f"chat:{chat_id}:{event_id}",
                knowledge_version=version,
                original={
                    "by": user,
                    "change": proposal[index].model_dump(mode="json"),
                    # What of the documents it was written with (ChangeSet.read_with).
                    **({"read_with": sorted(read_with)} if read_with is not None else {}),
                },
                review_basis=review_basis(change, current) if current is not None else None,
            )
            registered.append(self._registered(candidate, change, current).id)
        return registered
