"""A prepared review publishes once; registry state is finalized or recovered afterwards."""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import TypeAdapter

from application.knowledge.change_store import ChangeRepository, ChangeSet
from application.knowledge.expansion_basis import canonical_snapshot, review_basis
from application.knowledge.expansion_decisions import ExpansionDecisions
from application.knowledge.expansion_models import Candidate, DecisionRecord, ReviewCase
from application.knowledge.expansion_registry import body
from application.knowledge.expansion_store import ExpansionConflict
from application.knowledge.knowledge_store import (
    KnowledgeRepository,
    KnowledgeVersion,
    load_snapshot,
)
from core.knowledge.edit import Change
from core.knowledge.model import STORED


class GuardedKnowledge:
    """Attach the registry generation to the existing knowledge activation transaction."""

    def __init__(self, source: KnowledgeRepository, guards: dict[str, int]):
        self.source, self.guards = source, guards

    def __getattr__(self, name: str) -> Any:
        return getattr(self.source, name)

    def activate(self, version: KnowledgeVersion, replaces: int | None) -> None:
        self.source.activate(
            version.model_copy(update={"registry_guards": self.guards}),
            replaces,
        )


def published_version(knowledge: KnowledgeRepository, project: str, ids: set[str]) -> int | None:
    existing = [
        version.version
        for version in knowledge.list(project)
        if ids
        and ids
        <= {
            part.removeprefix("change:")
            for part in version.origin.split(",")
            if part.startswith("change:")
        }
        and version.status == "published"
    ]
    return min(existing) if existing else None


def publish_decision(
    decisions: ExpansionDecisions,
    project: str,
    decision_id: str,
    knowledge: KnowledgeRepository,
    changes: ChangeRepository,
    publish: Callable[[list[ChangeSet], KnowledgeRepository], list[ChangeSet]],
) -> DecisionRecord:
    registry = decisions.registry
    decision = decisions.decision(project, decision_id)
    if decision.action != "adopt":
        raise ValueError("This decision does not publish a definition")
    if decision.state == "applied":
        return decision
    claim_key = "APPLY#" + decision_id
    held = registry.records.get(project, claim_key)
    now = datetime.now(UTC)
    if held and datetime.fromisoformat(held.data["expires"]) > now:
        raise ExpansionConflict("Another request is applying this decision")
    token = uuid.uuid4().hex
    registry.records.transact(
        project,
        {claim_key: held.revision if held else None},
        {claim_key: {"token": token, "expires": (now + timedelta(minutes=5)).isoformat()}},
    )
    claim = registry.records.get(project, claim_key)
    assert claim is not None
    try:
        decision = decisions.decision(project, decision_id)
        prepared = decisions.changes(project, decision_id)
        ids = {change.id for change in prepared}
        # Publication may have succeeded before the invocation lost its journal write.
        recovered = published_version(knowledge, project, ids)
        if recovered is not None:
            applied_version = recovered
            applied = [
                change.model_copy(
                    update={
                        "status": "applied",
                        "applied_version": applied_version,
                        "decided_by": decision.by,
                        "decided_at": now,
                    }
                )
                for change in prepared
            ]
        else:
            case_ids = {
                decision.case_id,
                *(registry.candidate(project, choice.id).case_id for choice in decision.selected),
            }
            guards = {}
            for case_id in case_ids:
                # Existing readers also write the case row. Guarding its physical
                # revision remains safe while old/new workers overlap at deployment.
                key = "CASE#" + case_id
                epoch = registry.records.get(project, key)
                guards[key] = epoch.revision if epoch else 0
            active = knowledge.active(project)
            if active is not None:
                decisions.check_basis(project, decision, load_snapshot(registry.artifacts, active))
            case = registry.review(project, decision.case_id)
            if case.revision != decision.case_revision or case.current_decision != decision.id:
                raise ExpansionConflict("New evidence or an alternative changed this review")
            for choice in decision.selected:
                candidate = registry.candidate(project, choice.id)
                if (
                    candidate.semantic_revision != choice.semantic_revision
                    or candidate.status == "rejected"
                ):
                    raise ExpansionConflict("A selected definition or prerequisite changed")
                if (
                    choice.case_revision is not None
                    and registry.review(project, candidate.case_id).revision != choice.case_revision
                ):
                    raise ExpansionConflict("Prerequisite alternatives changed after review")
            applied = publish(prepared, GuardedKnowledge(knowledge, guards))
            if not applied or any(change.status != "applied" for change in applied):
                raise ExpansionConflict("Knowledge publication was not confirmed")
            applied_version = applied[0].applied_version
        for change in applied:
            # Only applied history is exposed to legacy readers, never an unguarded
            # registry draft which they could apply without its decision preconditions.
            changes.put(change)
        row = registry.records.get(project, "DECISION#" + decision_id)
        case_row = registry.records.get(project, "CASE#" + decision.case_id)
        assert row is not None and case_row is not None
        case = ReviewCase.model_validate(case_row.data)
        finished = decision.model_copy(
            update={
                "state": "applied",
                "knowledge_version": applied_version,
                "revision": decision.revision + 1,
                "error": "",
            }
        )
        expected = {
            row.key: row.revision,
            case_row.key: case_row.revision,
            claim_key: claim.revision,
        }
        puts = {row.key: body(finished)}
        if case.current_decision == decision.id:
            puts[case_row.key] = body(
                case.model_copy(
                    update={
                        "state": "resolved" if case.revision == decision.case_revision else "open",
                        "updated_at": now,
                    }
                )
            )
        written_version = knowledge.get(project, applied_version)
        assert written_version is not None
        snapshot = canonical_snapshot(
            load_snapshot(registry.artifacts, written_version),
            decisions.identifiers,
        )
        for chosen in decision.selected:
            key = "CANDIDATE#" + chosen.id
            candidate_row = registry.records.get(project, key)
            assert candidate_row is not None
            candidate = Candidate.model_validate(candidate_row.data)
            owner_key = "CASE#" + candidate.case_id
            owner = registry.records.get(project, owner_key)
            assert owner is not None
            owner_case = ReviewCase.model_validate(owner.data)
            # Finish this publication's historical journal without undoing a
            # later reopen/reject/adopt decision, including on prerequisites.
            if owner_case.revision != (chosen.case_revision or decision.case_revision):
                continue
            if candidate.case_id == decision.case_id and owner_case.current_decision != decision.id:
                continue
            if candidate.decision_id and candidate.decision_id != decision.id:
                latest = decisions.decision(project, candidate.decision_id)
                if latest.created_at > decision.created_at:
                    continue
            if owner_case.current_decision and owner_case.current_decision != decision.id:
                latest = decisions.decision(project, owner_case.current_decision)
                if latest.created_at > decision.created_at:
                    continue
            expected[owner_key] = owner.revision
            expected[key] = candidate_row.revision
            puts[key] = body(
                candidate.model_copy(
                    update={
                        "status": "adopted"
                        if candidate.semantic_revision == chosen.semantic_revision
                        else "open",
                        "decision_id": decision.id,
                        "review_basis": review_basis(
                            TypeAdapter(Change).validate_json(
                                registry.artifacts.get_json(candidate.payload_key),
                                context=STORED,
                            ),
                            snapshot,
                        ),
                        "updated_at": now,
                    }
                )
            )
        registry.records.transact(project, expected, puts, {claim_key})
        return finished
    finally:
        current = registry.records.get(project, claim_key)
        if current and current.data.get("token") == token:
            registry.records.transact(project, {claim_key: current.revision}, {}, {claim_key})
