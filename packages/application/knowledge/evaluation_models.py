"""Project reference questions and immutable evaluation inputs.

These are business expectations, separate from examples supplied to the answering model.
The selected case revisions, knowledge version and draft are captured when a run starts.
"""

from collections.abc import Mapping
from datetime import date, datetime
from typing import Annotated, Any, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationInfo,
    field_validator,
    model_validator,
)

from application.knowledge.ablation import Ablation
from application.questions.pins import Pins
from core.knowledge.edit import Change
from core.query.column_schema import ColumnSchema, read_schema
from core.query.question_limit import QUESTION_CHARACTERS

DEFAULT_SCAN_BUDGET = 10 * 1024**3
MAX_SCAN_BUDGET = 100 * 1024**3
CASE_LIMIT = 1000
PAGE_SIZE = 20
Name = Annotated[str, StringConstraints(min_length=1, max_length=240)]
# A choice a question leaves open, in free words ("region", "period"): asking it back is
# a correct outcome of its case (ReferenceInput.accepts_clarification).
OpenChoice = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
# Where a case is stored, its accepted ask-backs are kept beside it, never inside it: a
# release before them refuses a case field it does not know (extra="forbid"),
# and so reads the case without them, graded as it was (adapters/persistence).
ACCEPTS_CLARIFICATION = "accepts_clarification"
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
# Status and performance describe an answer; they do not establish its correctness.
POSITIVE_CHECK_KINDS: frozenset[CheckKind] = frozenset(
    {"contains", "number", "row_count", "sql_result", "rubric", "semantic"}
)
Verdict = Literal["passed", "failed", "unverified"]
RunStatus = Literal["queued", "running", "completed", "failed", "interrupted", "cancelled"]
ChangeOutcome = Literal["improved", "regressed", "changed", "unchanged", "unverified", "intended"]


def check_day(day: date | None) -> None:
    if day is not None and not date(1970, 1, 1) <= day <= date(2100, 12, 31):
        raise ValueError("기준일은 1970년부터 2100년 사이로 지정하세요.")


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
    # None follows the reference SQL's ORDER BY + LIMIT; False explicitly ignores order.
    ordered: bool | None = None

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
    # Asked as a person's question is, so within the same limit: a confirmed answer's
    # question is kept as its case whole (verified_reference), never cut.
    question: str = Field(min_length=1, max_length=QUESTION_CHARACTERS)
    suite: str = Field(default="default", min_length=1, max_length=120)
    checks: list[EvaluationCheck] = Field(min_length=1, max_length=12)
    knowledge_refs: list[Name] = Field(default=[], max_length=40)
    tables: list[Name] = Field(default=[], max_length=40)
    as_of: date | None = None
    # Replies to successive clarifications; used only in this run's private knowledge.
    replies: list[str] = Field(default=[], max_length=4)
    origin_question: str = Field(default="", max_length=240)
    reference_source: Literal["business", "existing_answer", "model_proposal"] = "business"
    purpose: Literal["regression", "generalization"] = "regression"
    category: str = Field(default="", max_length=120)
    subcategory: str = Field(default="", max_length=120)
    difficulty: Literal["unspecified", "easy", "medium", "hard"] = "unspecified"
    # Observations from a past run or imported sheet are never a gold SQL assertion.
    observed_outcome: Literal["unknown", "correct", "incorrect", "not_applicable"] = "unknown"
    observed_sql: str = Field(default="", max_length=16000)
    origin_document: str = Field(default="", max_length=240)
    source_location: str = Field(default="", max_length=500)
    notes: str = Field(default="", max_length=2000)
    archived: bool = False
    # The open choices a correct response may ask the person to make instead of answering
    # (a region, a service, a vague period); empty: an ask-back is graded by `checks`.
    accepts_clarification: list[OpenChoice] = Field(
        default=[], max_length=8, exclude_if=lambda v: not v
    )

    @model_validator(mode="after")
    def bounded(self) -> Self:
        if not self.title.strip() or not self.question.strip():
            raise ValueError("제목과 질문을 입력하세요.")
        if not any(c.required for c in self.checks):
            raise ValueError("필수 검사 하나 이상을 선택하세요.")
        if any(len(r) > 2000 for r in self.replies):
            raise ValueError("되묻기의 답변은 2,000자 이내로 입력하세요.")
        check_day(self.as_of)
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


def set_apart(case: dict[str, Any]) -> list[str]:
    """A stored case's accepted ask-backs, taken out of it (ACCEPTS_CLARIFICATION)."""
    return list(case.pop(ACCEPTS_CLARIFICATION, None) or [])


def put_back(case: dict[str, Any], accepts: list[str] | None) -> dict[str, Any]:
    """A stored case with the accepted ask-backs kept beside it put back in."""
    if accepts:
        case[ACCEPTS_CLARIFICATION] = list(accepts)
    return case


class EvaluationAnswer(BaseModel):
    coverage: dict[str, Any] = Field(default_factory=dict, exclude_if=lambda value: not value)
    diagnostic_ref: str = Field(default="", exclude_if=lambda v: not v)
    status: str
    engine: str = ""
    message: str = ""
    sql: str = ""
    columns: list[str] = []
    column_schema: ColumnSchema | None = Field(default=None, exclude_if=lambda v: v is None)
    # A preview; checks compare full results before this limit is applied.
    rows: list[list[str | None]] = []
    # None means the result was cut: it is never presented as an exact total.
    total_rows: int | None = None
    row_lower_bound: int = 0
    truncated: bool = False
    elapsed_ms: int = 0
    # From the question to the person's first useful result: the answer itself on the
    # engine path; on the agent path its first data result shown early, else its answer
    # (agent_steps). None: no result, or kept before it was measured.
    first_result_ms: int | None = Field(default=None, exclude_if=lambda v: v is None)
    billed_bytes: int = 0
    reference_bytes: int = 0
    checks: list[CheckResult] = []
    verdict: Verdict = "unverified"
    # A passed case: by its answer's checks, or by an ask-back about an open choice the
    # case accepts (`clarification`, its grade). "" when not passed.
    passed_by: Literal["", "answer", "clarification"] = Field(
        default="", exclude_if=lambda v: not v
    )
    clarification: CheckResult | None = Field(default=None, exclude_if=lambda v: v is None)
    turns: int = 1
    error: str = ""
    # The original normalized digest remains for readers rolled back to an older release.
    result_digest: str = ""
    # Exact values and their column types, with the algorithm version in its prefix.
    # Empty: written before this digest; the display preview cannot reconstruct it.
    exact_result_digest: str = Field(default="", exclude_if=lambda v: not v)
    evidence_mode: Literal["base", "unavailable", "none"] = "none"
    # Who answered: the data engine asked directly, or the first-screen agent asked as a
    # person is (its tools: documents, the project graph, ask), with what it composed.
    answer_path: Literal["engine", "agent"] = "engine"
    # The documents the agent's answer read evidence from (their IDs in this project).
    documents: list[str] = []

    @field_validator("column_schema", mode="before")
    @classmethod
    def _read_column_schema(cls, value: object, info: ValidationInfo) -> ColumnSchema | None:
        return read_schema(info.data.get("columns", []), value)

    @model_validator(mode="after")
    def _answered_schema(self) -> Self:
        if self.status != "answered":
            self.column_schema = None
        return self

    def model_copy(self, *, update: Mapping[str, Any] | None = None, deep: bool = False) -> Self:
        changed = dict(update or {})
        if "column_schema" not in changed and any(k in changed for k in ("columns", "sql")):
            changed["column_schema"] = None
        copied = super().model_copy(update=changed, deep=deep)
        copied.column_schema = (
            read_schema(copied.columns, copied.column_schema)
            if copied.status == "answered"
            else None
        )
        return copied


class ReferenceResult(BaseModel):
    case_id: str
    revision: int
    title: str
    before: EvaluationAnswer
    after: EvaluationAnswer | None = None
    change: ChangeOutcome = "unverified"
    observed_change: ChangeOutcome = "unverified"
    intended_reason: str = ""
    reviewed_by: str = ""
    reviewed_at: datetime | None = None


class ReferenceRows(BaseModel):
    columns: list[str]
    rows: list[list[str | None]]
    types: list[str] = []
    truncated: bool = False


class CaseProgress(BaseModel):
    """Private checkpoints; reference rows and pins never go to the answering model."""

    preparation: dict[str, Any] = Field(default_factory=dict, exclude_if=lambda value: not value)
    pins: Pins | None = None
    references: dict[str, ReferenceRows] = {}
    reference_errors: dict[str, str] = {}
    before: EvaluationAnswer | None = None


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
    # The prompt set its cases ran (core/prompts): the deployed one, or a candidate's.
    prompt_set: str = ""
    data_mode: Literal["live"] = "live"
    results: list[ReferenceResult] = []
    error: str = ""
    fingerprint: str = ""
    runtime: dict[str, str | int | bool] = {}
    max_scan_bytes: int = Field(default=DEFAULT_SCAN_BUDGET, ge=1, le=MAX_SCAN_BUDGET)
    scanned_bytes: int = 0
    # A query's reservation survives a killed worker. Its unknown charge is not reclaimed.
    reserved_bytes: int = 0
    unknown_bytes: int = 0
    max_model_micros: int | None = Field(default=None, ge=1, exclude_if=lambda v: v is None)
    # The parts of the ontology's use its answers leave out (application/knowledge/
    # ablation.py), held in its fingerprint. Additive: a run without it left out none.
    ablate: list[Ablation] = Field(default_factory=list, exclude_if=lambda v: not v)
    model_spent_micros: int = 0
    model_reserved_micros: int = 0
    model_unknown_micros: int = 0
    cancel_requested: bool = False
    lease_until: datetime | None = None
    lease_token: str = Field(default="", exclude=True)
    revision: int = 1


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
    changed: int = 0
    intended: int = 0
    needs_acknowledgement: int = 0
    billed_bytes: int
    max_scan_bytes: int = DEFAULT_SCAN_BUDGET
    unknown_bytes: int = 0
    cancel_requested: bool = False
    latency_p50_ms: int | None = None
    latency_p95_ms: int | None = None
    first_result_p50_ms: int | None = None
    first_result_p95_ms: int | None = None
    before_latency_p50_ms: int | None = None
    revision: int = 1
    error: str = ""


def summary(run: EvaluationRun) -> EvaluationSummary:
    from math import ceil

    answers = [r.after or r.before for r in run.results]

    def percentile(values: list[EvaluationAnswer], fraction: float) -> int | None:
        times = sorted(a.elapsed_ms for a in values if a.status not in {"failed", "cancelled"})
        return times[max(0, ceil(len(times) * fraction) - 1)] if times else None

    def first(values: list[EvaluationAnswer], fraction: float) -> int | None:
        times = sorted(
            a.first_result_ms
            for a in values
            if a.first_result_ms is not None and a.status not in {"failed", "cancelled"}
        )
        return times[max(0, ceil(len(times) * fraction) - 1)] if times else None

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
        changed=sum(r.change == "changed" for r in run.results),
        intended=sum(r.change == "intended" for r in run.results),
        needs_acknowledgement=sum(
            (r.after or r.before).verdict != "passed" and r.change != "intended"
            for r in run.results
        )
        + len(run.cases)
        - len(run.results),
        billed_bytes=run.scanned_bytes
        or sum(
            a.billed_bytes + a.reference_bytes
            for r in run.results
            for a in [r.before, *([r.after] if r.after else [])]
        ),
        max_scan_bytes=run.max_scan_bytes,
        unknown_bytes=run.unknown_bytes + run.reserved_bytes,
        cancel_requested=run.cancel_requested,
        latency_p50_ms=percentile(answers, 0.5),
        latency_p95_ms=percentile(answers, 0.95),
        first_result_p50_ms=first(answers, 0.5),
        first_result_p95_ms=first(answers, 0.95),
        before_latency_p50_ms=percentile([r.before for r in run.results], 0.5),
        revision=run.revision,
        error=run.error,
    )
