"""Bind an apply to the latest evaluation of exactly those proposed changes."""

from fastapi import Request
from pydantic import BaseModel, ConfigDict, Field

from knoria_api.errors import coded


class EvaluationReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid")
    evaluation_id: str | None = Field(default=None, max_length=240)
    evaluation_revision: int | None = Field(default=None, ge=1)
    acknowledge_unverified: bool = False


class ApplyReading(EvaluationReceipt):
    base_version: int = Field(ge=1)
    impact_token: str = Field(min_length=1, max_length=128)


def checked_evaluation(
    request: Request, project_id: str, token: str, receipt: EvaluationReceipt
) -> None:
    run = request.app.state.evaluations.latest_review(project_id, token)
    if run is None:
        if receipt.evaluation_id is not None:
            raise coded(409, "evaluation.stale", "확인한 평가가 이 변경과 맞지 않습니다.")
        return
    if receipt.evaluation_id != run.id or receipt.evaluation_revision != run.revision:
        raise coded(409, "evaluation.stale", "이 변경의 평가 결과가 바뀌었습니다. 다시 확인하세요.")
    if run.status in {"queued", "running"}:
        raise coded(409, "evaluation.running", "진행 중인 평가가 끝난 뒤 결과를 확인하세요.")
    if any(r.change in {"regressed", "changed"} for r in run.results):
        raise coded(
            409,
            "evaluation.review_required",
            "답이 달라지거나 회귀한 사례가 있습니다. 평가에서 의도한 변경인지 검토하세요.",
        )
    unchecked = run.status != "completed" or any(
        (r.after or r.before).verdict != "passed" and r.change != "intended" for r in run.results
    )
    if unchecked and not receipt.acknowledge_unverified:
        raise coded(409, "evaluation.unverified", "통과하지 못한 평가 범위를 확인한 뒤 반영하세요.")
