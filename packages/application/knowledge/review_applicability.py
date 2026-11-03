"""Current references of a candidate, without accepting or rewriting its meaning."""

from pydantic import TypeAdapter

from application.knowledge.expansion_store import ExpansionConflict
from core.knowledge.edit import Change, MetricAdd
from core.knowledge.identifier_references import current_change
from core.knowledge.model import STORED, KnowledgeSnapshot


class CandidateNotApplicable(ExpansionConflict):
    def __init__(self, issues: list[dict[str, str]]):
        self.issues = issues
        super().__init__(
            "선택한 후보를 현재 지식에 적용할 수 없습니다. 참조하는 지표와 테이블을 확인해 주세요."
        )


def candidate_issues(
    registry, candidate, snapshot: KnowledgeSnapshot, payload: dict | None = None
) -> list[dict[str, str]]:
    """A missing metric *being added* is valid; only its required references must exist."""
    change = current_change(
        snapshot,
        TypeAdapter(Change).validate_python(payload, context=STORED)
        if payload is not None
        else TypeAdapter(Change).validate_json(
            registry.artifacts.get_json(candidate.payload_key), context=STORED
        ),
    )
    if not isinstance(change, MetricAdd):
        return []
    issues = []
    if not any(table.id == change.table for table in snapshot.tables):
        issues.append({"code": "missing_table", "reference": change.table})
    denominator = change.definition.divide_by
    if denominator is None:
        return issues
    found = next((metric for metric in snapshot.metrics if metric.id == denominator), None)
    if found is None:
        issues.append({"code": "missing_denominator", "reference": denominator})
        return issues
    if (found.table, found.name) == (change.table, change.name):
        issues.append({"code": "denominator_self", "reference": denominator})
    if found.table != change.table:
        issues.append({"code": "denominator_table", "reference": denominator})
    if found.divide_by is not None:
        issues.append({"code": "denominator_ratio", "reference": denominator})
    return issues


def require_applicable(registry, candidate, snapshot: KnowledgeSnapshot) -> None:
    issues = candidate_issues(registry, candidate, snapshot)
    if issues:
        raise CandidateNotApplicable(issues)
