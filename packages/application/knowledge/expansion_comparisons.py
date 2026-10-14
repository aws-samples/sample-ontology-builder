"""A person's scoped pair judgment; never a transitive equivalence or a publication."""

from datetime import UTC, datetime

from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import ExpansionConflict
from core.knowledge.proposal_identity import fingerprint


def pair_key(left: str, right: str) -> str:
    return "COMPARISON#" + fingerprint(sorted([left, right]))


def compare_basis(registry: ExpansionRegistry, project: str, left: str, right: str) -> str:
    candidates = [registry.candidate(project, id) for id in sorted([left, right])]
    return fingerprint(
        [(item.id, item.canonical_key, item.semantic_revision, item.scope) for item in candidates]
    )


def record_comparison(
    registry: ExpansionRegistry,
    project: str,
    left: str,
    right: str,
    relation: str,
    basis: str,
    reason: str,
    by: str,
    revision: int = 0,
) -> dict:
    if left == right or not reason.strip():
        raise ValueError("Compare two different candidates and record the reason")
    if relation not in {"possible_same", "related", "different_scope", "conflict", "separate"}:
        raise ValueError("Unknown comparison")
    a, b = registry.candidate(project, left), registry.candidate(project, right)
    guards = {}
    for case_id in {a.case_id, b.case_id}:
        key = "CASE#" + case_id
        epoch = registry.records.get(project, key)
        guards[key] = epoch.revision if epoch else None
    if compare_basis(registry, project, left, right) != basis:
        raise ExpansionConflict("The definitions changed after comparison")
    a, b = registry.candidate(project, left), registry.candidate(project, right)
    if relation == "possible_same" and (a.scope != b.scope or a.kind != b.kind):
        raise ValueError("Different kinds or scopes cannot be confirmed as the same")
    value = {
        "left": left,
        "right": right,
        "relation": relation,
        "basis": basis,
        "reason": reason.strip(),
        "by": by,
        "created_at": datetime.now(UTC).isoformat(),
        "revision": revision + 1,
    }
    key = pair_key(left, right)
    history = f"{key}#HISTORY#{revision + 1:012d}"
    registry.records.transact(
        project,
        {key: revision or None, history: None, **guards},
        {key: value, history: value},
    )
    return value
