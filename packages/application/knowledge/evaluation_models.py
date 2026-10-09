"""Project reference questions and immutable evaluation inputs.

These are business expectations, separate from examples supplied to the answering model.
The selected case revisions, knowledge version and draft are captured when a run starts.
"""

from datetime import date, datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from core.knowledge.edit import Change

CheckKind = Literal[
    "status",
    "contains",
    "not_contains",
    "number",
    "row_count",
    "sql_result",
    "latency",
    "scan_bytes",
    "rubric",
    "semantic",
]
Verdict = Literal["passed", "failed", "unverified"]
RunStatus = Literal["queued", "running", "completed", "failed"]
ChangeOutcome = Literal["improved", "regressed", "unchanged", "unverified"]


class EvaluationCheck(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    kind: CheckKind
    value: str = Field(default="", max_length=16000)
    # The column of a scalar numerical result, or a reference label.
    column: str = Field(default="", max_length=200)
    minimum: float | None = None
    maximum: float | None = None
    tolerance: float = Field(default=0, ge=0, allow_inf_nan=False)
    threshold: float = Field(default=0.8, ge=0, le=1)
    required: bool = True
    ordered: bool = False

    @model_validator(mode="after")
    def valid(self) -> Self:
        if (
            self.kind in {"status", "contains", "not_contains", "sql_result", "rubric", "semantic"}
            and not self.value.strip()
        ):
            raise ValueError("검사할 기준을 입력하세요.")
        if self.kind == "status" and self.value not in {
            "answered",
            "needs_clarification",
            "not_answerable",
            "split",
            "cancelled",
        }:
            raise ValueError("지원하지 않는 답변 상태입니다.")
        if (
            self.kind in {"number", "row_count", "latency", "scan_bytes"}
            and self.minimum is None
            and self.maximum is None
        ):
            raise ValueError("최솟값 또는 최댓값을 입력하세요.")
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("최솟값은 최댓값보다 클 수 없습니다.")
        return self


class ReferenceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=160)
    question: str = Field(min_length=1, max_length=4000)
    suite: str = Field(default="기준 질문", min_length=1, max_length=120)
    checks: list[EvaluationCheck] = Field(min_length=1, max_length=12)
    knowledge_refs: list[str] = Field(default=[], max_length=40)
    tables: list[str] = Field(default=[], max_length=40)
    as_of: date | None = None
    # Replies to successive clarifications; used only in this run's private knowledge.
    replies: list[str] = Field(default=[], max_length=4)
    origin_question: str = ""
    reference_source: Literal["business", "existing_answer", "model_proposal"] = "business"
    purpose: Literal["regression", "generalization"] = "regression"
    notes: str = Field(default="", max_length=2000)
    archived: bool = False

    @model_validator(mode="after")
    def bounded(self) -> Self:
        if not self.title.strip() or not self.question.strip():
            raise ValueError("제목과 질문을 입력하세요.")
        if not any(c.required for c in self.checks):
            raise ValueError("필수 검사 하나 이상을 선택하세요.")
        if any(len(r) > 2000 for r in self.replies):
            raise ValueError("되묻기의 답변은 2,000자 이내로 입력하세요.")
        if len(self.model_dump_json().encode()) > 240_000:
            raise ValueError("기준 질문의 설정이 너무 큽니다. 여러 사례로 나누어 주세요.")
        return self


class ReferenceCase(ReferenceInput):
    id: str
    project_id: str
    revision: int = 1
    created_by: str
    updated_by: str = ""
    updated_at: datetime


class CheckResult(BaseModel):
    kind: CheckKind
    required: bool
    verdict: Verdict
    reason: str = ""
    score: float | None = None


class EvaluationAnswer(BaseModel):
    status: str
    engine: str = ""
    message: str = ""
    sql: str = ""
    columns: list[str] = []
    # A preview; checks compare full results before this limit is applied.
    rows: list[list[str | None]] = []
    total_rows: int = 0
    elapsed_ms: int = 0
    billed_bytes: int = 0
    reference_bytes: int = 0
    checks: list[CheckResult] = []
    verdict: Verdict = "unverified"
    turns: int = 1
    error: str = ""


class ReferenceResult(BaseModel):
    case_id: str
    revision: int
    title: str
    before: EvaluationAnswer
    after: EvaluationAnswer | None = None
    change: ChangeOutcome = "unverified"


class EvaluationRun(BaseModel):
    id: str
    project_id: str
    status: RunStatus = "queued"
    requested_by: str
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    base_version: int
    model_id: str
    candidate_model_id: str
    judge_model_id: str = ""
    compare: bool = False
    changes: list[Change] = []
    applies: list[str] = []
    impact_token: str = ""
    # Full case revisions, not mutable IDs looked up by the worker later.
    cases: list[ReferenceCase]
    today: date
    commit: str = ""
    data_mode: Literal["live"] = "live"
    results: list[ReferenceResult] = []
    error: str = ""


class EvaluationSummary(BaseModel):
    id: str
    status: RunStatus
    created_at: datetime
    base_version: int
    model_id: str
    candidate_model_id: str
    compare: bool
    cases: int
    completed: int
    passed: int
    failed: int
    unverified: int
    improved: int
    regressed: int
    billed_bytes: int
    error: str = ""


def summary(run: EvaluationRun) -> EvaluationSummary:
    answers = [r.after or r.before for r in run.results]
    return EvaluationSummary(
        id=run.id,
        status=run.status,
        created_at=run.created_at,
        base_version=run.base_version,
        model_id=run.model_id,
        candidate_model_id=run.candidate_model_id,
        compare=run.compare,
        cases=len(run.cases),
        completed=len(run.results),
        passed=sum(a.verdict == "passed" for a in answers),
        failed=sum(a.verdict == "failed" for a in answers),
        unverified=sum(a.verdict == "unverified" for a in answers)
        + len(run.cases)
        - len(run.results),
        improved=sum(r.change == "improved" for r in run.results),
        regressed=sum(r.change == "regressed" for r in run.results),
        billed_bytes=sum(
            a.billed_bytes + a.reference_bytes
            for r in run.results
            for a in [r.before, *([r.after] if r.after else [])]
        ),
        error=run.error,
    )
