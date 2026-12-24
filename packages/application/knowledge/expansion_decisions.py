"""Freeze a person's choice and source set before preparing a knowledge publication."""

import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from pydantic import TypeAdapter

from application.documents.proposal_review import units
from application.knowledge.change_evidence import store as save_evidence
from application.knowledge.change_store import ChangeSet, new_change_set
from application.knowledge.expansion_basis import canonical_snapshot, review_basis
from application.knowledge.expansion_models import (
    Candidate,
    DecisionRecord,
    ReviewCase,
    ReviewedCandidate,
)
from application.knowledge.expansion_registry import ExpansionRegistry, body
from application.knowledge.expansion_store import ExpansionConflict
from application.knowledge.held_edits import HELD, adopted_change
from application.knowledge.registration_review import candidate_view, reopen_basis
from application.knowledge.review_applicability import CandidateNotApplicable, require_applicable
from core.knowledge.edit import (
    Change,
    ConceptAdd,
    MetricAdd,
    MetricUpdate,
    RelationTypeAdd,
    TermAdd,
    TermUpdate,
)
from core.knowledge.identifier_references import current_change
from core.knowledge.model import STORED, KnowledgeSnapshot
from core.knowledge.proposal_identity import fingerprint
from core.knowledge.wording import as_read


@dataclass
class ExpansionDecisions:
    registry: ExpansionRegistry
    identifiers: Any = None

    def decision(self, project: str, id: str) -> DecisionRecord:
        row = self.registry.records.get(project, "DECISION#" + id)
        if row is None:
            raise LookupError("Decision not found")
        found = DecisionRecord.model_validate(row.data)
        if found.project_id != project:
            raise ExpansionConflict("Decision belongs to another project")
        return found

    def _references(
        self, project: str, candidate: Candidate, revision: int
    ) -> tuple[list[str], list[str]]:
        """Where the documents say the definition, and what of them an assistant that wrote it
        in a conversation had read (ChangeSet.read_with)."""
        if revision < 1 or revision > candidate.support_revision:
            raise ExpansionConflict("The selected support revision does not exist")
        references = []
        read_with: list[str] = []
        document_derived = False
        after = ""
        while True:
            rows, following = self.registry.supports(project, candidate.id, after, 100, revision)
            for support in rows:
                document_derived |= support.source_kind == "document"
                if support.polarity == "supports":
                    found = json.loads(self.registry.artifacts.get_json(support.references_key))
                    if support.source_kind == "document" and not found:
                        raise ValueError("A document observation must retain its source references")
                    references.extend(found)
                    if support.source_kind == "conversation":
                        read_with += self._written_with(project, support.observation_id)
            if following is None:
                break
            after = following
        if document_derived and not any(ref.startswith("document:") for ref in references):
            raise ValueError("A document-derived candidate needs positive document evidence")
        return list(dict.fromkeys(references)), read_with

    def _written_with(self, project: str, observation: str) -> list[str]:
        row = self.registry.records.get(project, "OBSERVATION#" + observation)
        assert row is not None  # put with its support
        original = self.registry.artifacts.get_json(row.data["observation"]["original_key"])
        # Not said by a release before it was kept: a document nobody can name.
        found: list[str] = json.loads(original).get("read_with", ["document:"])
        return found

    def prepare(
        self,
        project: str,
        case_id: str,
        revision: int,
        selected: list[ReviewedCandidate],
        action: str,
        reason: str,
        by: str,
        operation_id: str,
        snapshot: KnowledgeSnapshot,
        source_revision: int,
        *,
        support_only: bool = False,
        rejection_scope: str | None = None,
    ) -> DecisionRecord:
        if not reason.strip() or not operation_id.strip():
            raise ValueError("A decision requires a reason and a retry identity")
        if action == "retain":
            raise ValueError(
                "Use the evidence review to confirm the current definition and source revision"
            )
        if action not in {"adopt", "reject", "separate", "defer", "reopen"}:
            raise ValueError("Unknown review action")
        if len(selected) > 10 or len({item.id for item in selected}) != len(selected):
            raise ValueError("Select at most ten distinct dependent definitions")
        if action in {"adopt", "reject", "separate"} and not selected:
            raise ValueError("Select a definition")
        request_digest = fingerprint(
            [
                case_id,
                revision,
                [body(item) for item in selected],
                action,
                reason.strip(),
                by,
                support_only,
                *([rejection_scope] if rejection_scope else []),
            ]
        )
        operation_key = "OPERATION#" + fingerprint([by, operation_id])
        previous = self.registry.records.get(project, operation_key)
        if previous:
            if previous.data["request_digest"] != request_digest:
                raise ExpansionConflict("This retry identity already has another decision")
            decision = self.decision(project, previous.data["id"])
            if decision.action == "adopt" and decision.state != "applied":
                self.check_basis(project, decision, snapshot)
            return decision
        if self.registry.before_review is not None:
            self.registry.before_review(project, case_id)
        case_key = "CASE#" + case_id
        case_row = self.registry.records.get(project, case_key)
        if case_row is None:
            raise LookupError("Review case not found")
        case = ReviewCase.model_validate(case_row.data)
        from application.knowledge.review_lifecycle import superseded_case

        if superseded_case(self.registry, case) and action != "reopen":
            raise CandidateNotApplicable([{"code": "superseded", "reference": case.id}])
        if case.revision != revision or (case.state == "prepared" and action != "reopen"):
            raise ExpansionConflict("The case changed after it was reviewed")
        candidates = []
        frozen_choices = []
        definitions = {}
        canonical = canonical_snapshot(snapshot, self.identifiers)
        bases = {}
        reverse = {}
        if snapshot.identifier_format == "legacy" and self.identifiers is not None:
            reverse = {
                self.identifiers.table(
                    project,
                    table.source_id,
                    table.database,
                    table.name,
                ).id: table.id
                for table in snapshot.tables
            }
        expected = {case_key: case_row.revision, operation_key: None}
        for choice in selected:
            key = "CANDIDATE#" + choice.id
            row = self.registry.records.get(project, key)
            if row is None:
                raise ExpansionConflict("Selected candidate no longer exists")
            candidate = Candidate.model_validate(row.data)
            if candidate.case_id != case_id and self.registry.before_review is not None:
                self.registry.before_review(project, candidate.case_id)
            if action == "adopt" and not 1 <= choice.support_revision <= candidate.support_revision:
                raise ValueError("Select a real support revision before publication")
            if candidate.semantic_revision != choice.semantic_revision:
                raise ExpansionConflict("The selected definition changed")
            if action == "adopt":
                require_applicable(self.registry, candidate, canonical)
            if action == "adopt" and candidate_view(
                self.registry, project, candidate, canonical
            ).status in {"rejected", "separate"}:
                raise ExpansionConflict("Reopen the exclusion before adopting this definition")
            definition = TypeAdapter(Change).validate_json(
                self.registry.artifacts.get_json(candidate.payload_key),
                context=STORED,
            )
            if (
                action == "adopt"
                and not isinstance(definition, TermAdd | ConceptAdd | RelationTypeAdd | MetricAdd)
                # A person's own edit the source changed under, restated (held_edits): a
                # partial edit adopted as the change it is.
                and case.scope.get("edit") != HELD
            ):
                raise ValueError("부분 편집은 기존 변경 검토에서 함께 반영하세요.")
            bases[candidate.id] = review_basis(definition, canonical)
            definitions[candidate.id] = current_change(snapshot, definition)
            if reverse:
                from core.knowledge.identifier_references import remap_references

                definitions[candidate.id] = remap_references(definitions[candidate.id], reverse)
            if action == "adopt" and case.scope.get("edit") == HELD:
                # A held edit's change made again from the knowledge it is adopted on (as
                # stored), never the copy made when it was found: refused where its item
                # changed since (held_edits.adopted_change).
                again = adopted_change(
                    self.registry, project, candidate.case_id, candidate.id, snapshot
                )
                if again is not None:
                    definitions[candidate.id] = again
            if candidate.case_id != case_id:
                other_key = "CASE#" + candidate.case_id
                other = self.registry.records.get(project, other_key)
                if other is None or action != "adopt":
                    raise ExpansionConflict("Selected dependency is not available")
                other_case = ReviewCase.model_validate(other.data)
                if choice.case_revision is None or choice.case_revision != other_case.revision:
                    raise ExpansionConflict("Review the current prerequisite alternatives")
                expected[other_key] = other.revision
                frozen_choices.append(choice)
            else:
                frozen_choices.append(choice.model_copy(update={"case_revision": revision}))
            if choice.support_revision > candidate.support_revision:
                raise ExpansionConflict("The selected source revision is not available")
            expected[key] = row.revision
            candidates.append((candidate, choice))
        if action == "adopt":
            primary = [candidate for candidate, _ in candidates if candidate.case_id == case_id]
            if len(primary) != 1:
                raise ValueError("Adopt one alternative and its required definitions")
            root = definitions[primary[0].id]
            needed = (
                {root.relation.domain, root.relation.range}
                - {concept.name for concept in snapshot.concepts}
                if isinstance(root, RelationTypeAdd)
                else set()
            )
            supplied = set()
            for candidate, _ in candidates:
                if candidate.case_id == case_id:
                    continue
                definition = definitions[candidate.id]
                if not isinstance(definition, ConceptAdd) or definition.name not in needed:
                    raise ValueError(
                        "A selected definition is not a prerequisite of this alternative"
                    )
                if candidate.status in {"rejected", "separate"}:
                    raise ExpansionConflict("Reopen the excluded prerequisite before using it")
                if definition.name in supplied:
                    raise ValueError("Choose one definition for each prerequisite concept")
                supplied.add(definition.name)
            if supplied != needed:
                raise ValueError("Select all missing concept definitions with the relation")
        now = datetime.now(UTC)
        decision_id = "decision-" + uuid.uuid4().hex
        changesets: list[ChangeSet] = []
        if action == "adopt":
            chosen = []
            read: dict[str, list[str]] = {}
            for candidate, choice in candidates:
                change = definitions[candidate.id]
                if support_only and isinstance(change, TermAdd):
                    approved = next(
                        (
                            term
                            for term in snapshot.terms
                            if term.term.casefold() == change.term.term.casefold()
                        ),
                        None,
                    )
                    if approved is None:
                        raise ValueError("Support-only publication requires an approved term")
                    change = TermAdd(term=approved)
                elif isinstance(change, TermAdd) and change.term.source.startswith("document:"):
                    # A document's definition adopted keeps what its candidate was read as
                    # (its structure, code labels and route rules), not only its words.
                    from application.knowledge.document_definitions import adopted_term, held_of

                    held = held_of(self.registry.records, project, candidate)
                    if held is not None:
                        change = TermAdd(term=adopted_term(snapshot, held, change.term))
                if isinstance(change, TermAdd) and change.term.source.startswith("asset:"):
                    local = next(
                        (
                            term
                            for term in snapshot.terms
                            if term.term.casefold() == change.term.term.casefold()
                        ),
                        None,
                    )
                    if local is not None and (
                        local.refers or local.default_scope or local.default_filter
                    ):
                        if local.meaning.strip() != change.term.meaning.strip():
                            raise ValueError(
                                "정의가 달라지는 에셋 용어는 "
                                "기존 지식 편집에서 적용 범위를 먼저 정하세요."
                            )
                        change = TermUpdate(
                            term=local.term,
                            meaning=change.term.meaning,
                            synonyms=change.term.synonyms,
                        )
                if isinstance(change, MetricAdd):
                    existing = next(
                        (
                            item
                            for item in snapshot.metrics
                            if (item.table, item.name) == (change.table, change.name)
                        ),
                        None,
                    )
                    if existing is not None:
                        definition = change.definition
                        change = MetricUpdate(
                            metric=existing.id,
                            **definition.model_dump(),
                            clear_target=definition.target_column is None,
                            clear_time=definition.time_column is None,
                            clear_divide_by=definition.divide_by is None,
                        )
                refs, read[candidate.canonical_key] = self._references(
                    project, candidate, choice.support_revision
                )
                chosen.append((change, refs, candidate.canonical_key))
            for index, unit in enumerate(units(chosen)):
                refs = [reference for _, references, _ in unit for reference in references]
                origin = next(
                    (ref.split("#", 1)[0] for ref in refs if ref.startswith("document:")), ""
                )
                made = new_change_set(
                    project,
                    [change for change, _, _ in unit],
                    title=case.question[:120],
                    author=by,
                    base_version=snapshot.version,
                    origin=f"{origin}#review:{decision_id}" if origin else f"review:{decision_id}",
                    evidence_by_change={i: references for i, (_, references, _) in enumerate(unit)},
                ).model_copy(
                    update={
                        "id": f"review-change-{decision_id}-{index}",
                        "read_with": as_read(s for _, _, key in unit for s in read[key]),
                    }
                )
                changesets.append(save_evidence(self.registry.artifacts, made))
        prepared_key = self.registry.artifact(project, [body(change) for change in changesets])
        decision = DecisionRecord(
            id=decision_id,
            project_id=project,
            case_id=case_id,
            case_revision=revision,
            action=action,
            reason=reason.strip(),
            by=by,
            selected=frozen_choices,
            scope=case.scope,
            base_version=snapshot.version,
            source_revision=source_revision,
            premise_digest=request_digest,
            operation_id=operation_id,
            created_at=now,
            changesets=[change.id for change in changesets],
            prepared_key=prepared_key,
            state="prepared" if action == "adopt" else "applied",
            replaces=case.current_decision,
        )
        decision_key = "DECISION#" + decision_id
        history_key = f"CASE_DECISION#{case_id}#{now.isoformat()}#{decision_id}"
        expected[decision_key] = None
        premise_key = "PREMISES#" + decision_id
        expected[premise_key] = None
        expected[history_key] = None
        puts = {
            decision_key: body(decision),
            premise_key: {"candidates": bases},
            history_key: {"id": decision_id},
            operation_key: {"id": decision_id, "request_digest": request_digest},
        }
        if action == "reopen":
            reopen_key = "REOPEN_BASIS#" + decision_id
            expected[reopen_key] = None
            puts[reopen_key] = {
                candidate.id: reopen_basis(
                    MetricAdd.model_validate_json(
                        self.registry.artifacts.get_json(candidate.payload_key)
                    ),
                    canonical,
                )
                for candidate, _ in candidates
                if candidate.kind == "metric.add"
            }
        if action == "adopt":
            updated_case = case.model_copy(
                update={
                    "state": "prepared",
                    "current_decision": decision_id,
                    "updated_at": now,
                }
            )
        else:
            state = {"defer": "deferred", "reopen": "open"}.get(action, "resolved")
            if action in {"reject", "separate"}:
                decided = {candidate.id for candidate, _ in candidates}
                cursor = ""
                while True:
                    others, following = self.registry.candidates(project, case_id, cursor, 100)
                    if any(other.id not in decided and other.status == "open" for other in others):
                        state = "open"
                        break
                    if following is None:
                        break
                    cursor = following
            updated_case = case.model_copy(
                update={
                    "state": state,
                    "current_decision": decision_id,
                    "revision": case.revision + 1,
                    "updated_at": now,
                }
            )
            for candidate, _ in candidates:
                if action == "defer":
                    # Workflow history belongs to the case/decision journal. Keep the
                    # candidate's last meaning decision (including its reopen receipt).
                    continue
                status = {"reject": "rejected", "separate": "separate", "reopen": "open"}.get(
                    action, candidate.status
                )
                puts["CANDIDATE#" + candidate.id] = body(
                    candidate.model_copy(
                        update={
                            "status": status,
                            "decision_id": decision_id,
                            "review_basis": bases[candidate.id],
                            "updated_at": now,
                        }
                    )
                )
        puts[case_key] = body(updated_case)
        if action == "reject" and rejection_scope == "project":
            scope_key = "REJECTION_SCOPE#" + decision_id
            expected[scope_key] = None
            puts[scope_key] = {
                "scope": "project",
                "candidates": [candidate.id for candidate, _ in candidates],
            }
        epoch_key = "SEMANTIC#" + case.id
        epoch = self.registry.records.get(project, epoch_key)
        expected[epoch_key] = epoch.revision if epoch else None
        puts[epoch_key] = {"changed_at": now.isoformat()}
        self.registry.records.transact(project, expected, puts)
        return decision

    def check_basis(
        self, project: str, decision: DecisionRecord, snapshot: KnowledgeSnapshot
    ) -> None:
        if self.registry.before_review is not None:
            self.registry.before_review(project, decision.case_id)
        canonical = canonical_snapshot(snapshot, self.identifiers)
        from application.knowledge.review_lifecycle import superseded_case

        if superseded_case(self.registry, self.registry.review(project, decision.case_id)):
            raise CandidateNotApplicable([{"code": "superseded", "reference": decision.case_id}])
        if decision.action == "adopt":
            for choice in decision.selected:
                candidate = self.registry.candidate(project, choice.id)
                require_applicable(self.registry, candidate, canonical)
                if candidate_view(self.registry, project, candidate, canonical).status in {
                    "rejected",
                    "separate",
                }:
                    raise ExpansionConflict("Reopen the exclusion before adopting this definition")
        stored = self.registry.records.get(project, "PREMISES#" + decision.id)
        if stored is None:
            if snapshot.version != decision.base_version:
                raise ExpansionConflict("The prepared knowledge version changed; prepare again")
            return
        for choice in decision.selected:
            candidate = self.registry.candidate(project, choice.id)
            change = TypeAdapter(Change).validate_json(
                self.registry.artifacts.get_json(candidate.payload_key),
                context=STORED,
            )
            if stored.data["candidates"].get(choice.id) != review_basis(change, canonical):
                raise ExpansionConflict("The prepared definition's premises changed; prepare again")

    def changes(self, project: str, decision_id: str) -> list[ChangeSet]:
        decision = self.decision(project, decision_id)
        return [
            ChangeSet.model_validate(value)
            for value in json.loads(self.registry.artifacts.get_json(decision.prepared_key))
        ]
