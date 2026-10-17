"""Inspect registration and rejection scope without changing review history."""

from typing import Any

from application.knowledge.expansion_models import ReviewCase
from application.knowledge.expansion_registry import ExpansionRegistry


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
