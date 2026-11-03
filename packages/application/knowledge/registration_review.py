"""Inspect registration and rejection scope without changing review history."""

from typing import Any

from application.knowledge.expansion_basis import metric_decision_needed
from application.knowledge.expansion_models import Candidate, ReviewCase
from application.knowledge.expansion_registry import ExpansionRegistry
from core.knowledge.computation import definition_key
from core.knowledge.edit import MetricAdd
from core.knowledge.model import MetricComputation
from core.knowledge.proposal_identity import fingerprint


def reopen_basis(change, snapshot) -> str:
    current = next(
        (m for m in snapshot.metrics if (m.table, m.name) == (change.table, change.name)), None
    )
    return fingerprint(
        [
            snapshot.project_id,
            snapshot.version,
            current.model_dump(mode="json") if current else None,
            change.model_dump(mode="json"),
        ]
    )


def candidate_view(registry, project, candidate: Candidate, snapshot) -> Candidate:
    if (
        snapshot is None
        or candidate.kind != "metric.add"
        or candidate.status not in {"open", "adopted"}
    ):
        return candidate
    change = MetricAdd.model_validate_json(registry.artifacts.get_json(candidate.payload_key))
    decision_id = candidate.decision_id
    seen = set()
    while decision_id and decision_id not in seen:
        seen.add(decision_id)
        receipt = registry.records.get(project, "REOPEN_BASIS#" + decision_id)
        if receipt and receipt.data.get(candidate.id) == reopen_basis(change, snapshot):
            return candidate
        # Compatibility with deferrals written before workflow and meaning pointers
        # were separated. Never cross a rejection/adoption or renew an expired basis.
        decision = registry.records.get(project, "DECISION#" + decision_id)
        if decision is None or decision.data["action"] != "defer":
            break
        decision_id = decision.data.get("replaces", "")
    current = next(
        (m for m in snapshot.metrics if (m.table, m.name) == (change.table, change.name)), None
    )
    if current is None:
        return candidate
    if all(
        getattr(change.definition, field) == getattr(current, field)
        for field in MetricComputation.model_fields
    ):
        return candidate.model_copy(update={"status": "adopted"})
    if metric_decision_needed(change, snapshot, current):
        return candidate
    proposed = current.model_copy(
        update={
            field: getattr(change.definition, field) for field in MetricComputation.model_fields
        }
    )
    metrics = {m.id: m for m in snapshot.metrics}
    tables = {t.id: t for t in snapshot.tables}
    adopted = definition_key(
        proposed, table=current.table, metrics=metrics, tables=tables
    ) == definition_key(current, table=current.table, metrics=metrics, tables=tables)
    return candidate.model_copy(update={"status": "adopted" if adopted else "rejected"})


def case_view(registry, project, case: ReviewCase, snapshot) -> ReviewCase:
    """Project the snapshot's accept/reject history in every registry read."""
    if (
        snapshot is None
        or case.kind != "metric.add"
        or case.state not in {"open", "deferred", "prepared"}
    ):
        return case
    if case.current_decision:
        decision = registry.records.get(project, "DECISION#" + case.current_decision)
        if (
            decision is None
            or (
                decision.data["action"] not in {"defer", "reopen"}
                and not (
                    decision.data["action"] == "adopt" and decision.data["state"] == "prepared"
                )
            )
            or (
                decision.data["action"] in {"reopen", "defer"}
                and registry.records.get(project, "SOURCE_REVIEW#" + case.id)
            )
        ):
            return case
    cursor = ""
    while True:
        candidates, following = registry.candidates(project, case.id, cursor)
        if any(candidate_view(registry, project, c, snapshot).status == "open" for c in candidates):
            return case
        if following is None:
            return case.model_copy(update={"state": "resolved"})
        cursor = following


def classification(registry: ExpansionRegistry, project: str, case: ReviewCase) -> str:
    """A saved/manual decision remains reviewable even after an earlier classification."""
    row = registry.records.get(project, "REGISTRATION_CLASS#" + case.id)
    if row is None or case.current_decision:
        return "decision"
    return str(row.data["disposition"])


def inspect_case(registry: ExpansionRegistry, project: str, case: ReviewCase) -> dict[str, Any]:
    policy = registry.records.get(project, "REGISTRATION_CLASS#" + case.id)
    if policy and policy.data.get("reason") == "decision.explicit_request":
        return {
            "disposition": "decision",
            "reason": "decision.explicit_request",
            "blocked_sources": [],
        }
    candidates = []
    after = ""
    while True:
        page, following = registry.candidates(project, case.id, after=after, limit=100)
        candidates.extend(page)
        if following is None:
            break
        after = following
    sources = set()
    kinds = set()
    rejected = False
    for candidate in candidates:
        after = ""
        while True:
            supports, more = registry.supports(
                project, candidate.id, after=after, limit=100, at=candidate.support_revision
            )
            kinds.update(support.source_kind for support in supports)
            sources.update(
                support.source_id for support in supports if support.source_kind == "document"
            )
            if more is None:
                break
            after = more
        scope = (
            registry.records.get(project, "REJECTION_SCOPE#" + candidate.decision_id)
            if candidate.decision_id
            else None
        )
        rejected |= candidate.status == "rejected" and not (
            scope and scope.data.get("scope") == "project"
        )
    if rejected:
        return {
            "disposition": "decision",
            "reason": "decision.legacy_rejection_scope_unknown",
            "blocked_sources": sorted(sources),
        }
    if case.current_decision or case.state != "open":
        return {"disposition": "decision", "reason": "decision.preserved", "blocked_sources": []}
    if candidates and kinds == {"document"}:
        return {
            "disposition": "source",
            "reason": "source.available_without_canonical_adoption",
            "blocked_sources": [],
        }
    return {
        "disposition": "decision",
        "reason": "impact.requires_inspection",
        "blocked_sources": [],
    }
