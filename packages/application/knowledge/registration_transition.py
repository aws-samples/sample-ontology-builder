"""Reclassify registration work without rewriting cases, decisions or SQL knowledge."""

from typing import Any

from application.knowledge.expansion_models import ReviewCase
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import ExpansionConflict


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


def transition_cases(
    registry: ExpansionRegistry,
    project: str,
    *,
    after: str = "",
    limit: int = 30,
    execute: bool = False,
    source_store: Any = None,
) -> dict[str, Any]:
    cases, following = registry.cases(project, after, limit)
    report = []
    for case in cases:
        result = inspect_case(registry, project, case)
        report.append({"case_id": case.id, "state": case.state, **result})
        if not execute:
            continue
        if source_store:
            for document_id in result["blocked_sources"]:
                document = source_store.documents.get(project, document_id)
                if document is not None:
                    source_store.block(document, case.id, result["reason"])
        key = "REGISTRATION_CLASS#" + case.id
        old = registry.records.get(project, key)
        if old and old.data.get("reason") == "decision.explicit_request":
            continue
        data = {
            **result,
            "case_revision": case.revision,
            "current_decision": case.current_decision,
            "policy": "source-knowledge-v1",
        }
        if old is not None and old.data == data:
            continue
        # A decision made during the transition wins. Nothing claims a user's approval.
        original = registry.records.get(project, "CASE#" + case.id)
        if original is None or original.data["revision"] != case.revision:
            raise ExpansionConflict("A case changed during source-knowledge transition")
        registry.records.transact(
            project,
            {
                key: old.revision if old else None,
                original.key: original.revision,
            },
            {key: data},
        )
    return {"items": report, "next": following}
