"""Inspect registration and rejection scope without changing review history."""

from typing import Any

from application.knowledge.expansion_basis import metric_decision_needed
from application.knowledge.expansion_models import Candidate, ReviewCase
from application.knowledge.expansion_registry import ExpansionRegistry
from core.knowledge.edit import MetricAdd, computation


def candidate_view(registry, project, candidate: Candidate, snapshot) -> Candidate:
    if (
        snapshot is None
        or candidate.kind != "metric.add"
        or candidate.status != "open"
        or candidate.decision_id
    ):
        return candidate
    change = MetricAdd.model_validate_json(registry.artifacts.get_json(candidate.payload_key))
    if metric_decision_needed(change, snapshot):
        return candidate
    current = next(m for m in snapshot.metrics if (m.table, m.name) == (change.table, change.name))
    from core.knowledge.model import MetricComputation

    proposed = MetricComputation.model_validate(
        change.definition.model_dump(include=set(MetricComputation.model_fields))
    )
    return candidate.model_copy(
        update={"status": "adopted" if proposed == computation(current) else "rejected"}
    )


def case_view(registry, project, case: ReviewCase, snapshot) -> ReviewCase:
    """Project the snapshot's accept/reject history in every registry read."""
    if (
        snapshot is None
        or case.kind != "metric.add"
        or case.state not in {"open", "deferred"}
        or case.current_decision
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
