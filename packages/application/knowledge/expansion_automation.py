"""Bounded automation of exact, already-approved meanings; semantic suggestions never publish."""

from application.knowledge.evidence import declares
from application.knowledge.expansion_basis import selected_matches
from application.knowledge.expansion_models import AutomationPolicy, Candidate
from core.knowledge.edit import ConceptAdd, RelationTypeAdd, TermAdd


def reviewed_evaluation(project: str, evaluation: dict) -> bool:
    from application.knowledge.expansion_suggestions import MATCHER_VERSION

    return bool(
        evaluation.get("project_id") == project
        and evaluation.get("reviewed_by")
        and evaluation.get("matcher") == MATCHER_VERSION
        and evaluation.get("labelled", 0) >= 2
        and evaluation.get("positive_labels", 0) >= 1
        and evaluation.get("labelled", 0) > evaluation.get("positive_labels", 0)
        and evaluation.get("predicted_same", 0) >= 1
        and evaluation.get("false_same", 1) == 0
        and evaluation.get("precision", 0) >= 0.99
        and evaluation.get("same_recall", 0) >= 0.9
    )


def eligible_support_attachment(
    policy: AutomationPolicy, candidate: Candidate, change, snapshot, evaluation: dict
) -> tuple[bool, str]:
    if not policy.enabled:
        return False, "자동화가 꺼져 있습니다."
    if candidate.project_id != policy.project_id or snapshot.project_id != policy.project_id:
        return False, "프로젝트가 다릅니다."
    if candidate.kind not in policy.kinds or candidate.scope not in policy.scopes:
        return False, "승인한 자동화 범위 밖입니다."
    if candidate.status in {"rejected", "separate"} or candidate.contradictions:
        return False, "제외 결정 또는 반례가 있습니다."
    if not reviewed_evaluation(policy.project_id, evaluation):
        return False, "검토한 평가 기준을 충족하지 못했습니다."
    if not isinstance(change, TermAdd | ConceptAdd | RelationTypeAdd):
        return False, "자동화는 기존 정의의 근거 연결만 지원합니다."
    if not declares(change, snapshot) or not selected_matches(change, snapshot):
        return False, "현재 확정된 정의와 다릅니다."
    if isinstance(change, TermAdd):
        approved = next(
            term for term in snapshot.terms if term.term.casefold() == change.term.term.casefold()
        )
        if not set(change.term.synonyms) <= set(approved.synonyms):
            return False, "새 동의어는 직접 검토해야 합니다."
    return True, "확정된 동일 정의에 유효한 근거를 연결합니다."
