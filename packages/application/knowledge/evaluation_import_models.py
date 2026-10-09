"""Private evaluation-registration conversations and reviewable source-linked drafts."""

from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlglot import parse_one

from application.knowledge.evaluation_models import EvaluationCheck, ReferenceInput, check_day
from application.knowledge.evaluation_validation import validate_reference
from core.sqltree import DIALECT

MAX_FILE_BYTES = 4 * 1024**2
MAX_FILES = 5
MAX_DRAFTS = 200
FORMATS = {"xlsx", "csv", "tsv", "pdf", "docx", "txt", "md"}


class DraftReference(ReferenceInput):
    title: str = Field(default="", max_length=160)
    question: str = Field(default="", max_length=4000)
    checks: list[EvaluationCheck] = Field(default=[], max_length=12)

    @model_validator(mode="after")
    def bounded(self) -> Self:
        # An incomplete draft is allowed to exist; a published reference still uses
        # ReferenceInput and validate_reference, including their required expectations.
        check_day(self.as_of)
        if len(self.model_dump_json().encode()) > 64_000:
            raise ValueError("한 기준 질문이 너무 큽니다. 나누어 주세요.")
        return self

    def reference(self) -> ReferenceInput:
        return validate_reference(
            ReferenceInput.model_validate(
                {
                    **self.model_dump(),
                    "title": self.title.strip() or self.question.strip()[:160],
                }
            )
        )


def same_sql(a: str, b: str) -> bool:
    try:
        return (
            parse_one(a, read=DIALECT).sql(comments=False).casefold()
            == parse_one(b, read=DIALECT).sql(comments=False).casefold()
        )
    except Exception:
        return " ".join(a.casefold().split()) == " ".join(b.casefold().split())


class ImportDraft(BaseModel):
    id: str
    revision: int = 1
    reference: DraftReference
    source_file: str = ""
    source_location: str = ""
    source_quote: str = ""
    questions: list[str] = Field(default=[], max_length=8)
    reviewed: bool = False
    sql_confirmed: bool = False
    registered_case_id: str = ""

    def problems(self) -> list[str]:
        issues = list(self.questions)
        if self.reference.observed_outcome == "not_applicable" and not self.reviewed:
            issues.append("과거 N/A 항목을 이번 평가에 포함할지 확인해 주세요.")
        if self.reference.observed_outcome == "incorrect" and not any(
            c.required and c.kind not in {"status", "latency", "scan_bytes", "not_contains"}
            for c in self.reference.checks
        ):
            issues.append("과거 오답을 구분할 수 있도록 기대 내용이나 결과 기준을 추가하세요.")
        try:
            self.reference.reference()
        except ValueError:
            issues.append("질문과 기대 결과, 기준 SQL의 형식을 확인해 주세요.")
        for check in self.reference.checks:
            if (
                check.kind == "sql_result"
                and self.reference.observed_sql
                and same_sql(check.value, self.reference.observed_sql)
            ):
                if self.reference.observed_outcome == "incorrect":
                    issues.append("오답으로 기록된 실행 SQL입니다. 올바른 비교 SQL이 필요합니다.")
                elif not self.sql_confirmed:
                    issues.append("기존 실행 SQL을 정답 기준으로 사용할지 사람이 확인해야 합니다.")
        return list(dict.fromkeys(issues))


class ImportFile(BaseModel):
    id: str
    name: str
    format: str
    media_type: str
    size: int = Field(ge=1, le=MAX_FILE_BYTES)
    key: str
    version: str | None = None
    ready: bool = False
    digest: str = ""


class ImportMessage(BaseModel):
    role: Literal["user", "assistant"]
    text: str = Field(max_length=16000)
    at: datetime


class ImportSession(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    project_id: str
    user: str
    revision: int = 1
    status: Literal["idle", "thinking", "registering", "failed"] = "idle"
    task_id: str = ""
    lease_until: datetime | None = None
    created_at: datetime
    updated_at: datetime
    files: list[ImportFile] = Field(default=[], max_length=MAX_FILES)
    drafts: list[ImportDraft] = Field(default=[], max_length=MAX_DRAFTS)
    messages: list[ImportMessage] = Field(default=[], max_length=40)
    error: str = ""
    warnings: list[str] = []


class SourceRow(BaseModel):
    location: str
    text: str
    clipped: bool = False
    observed_outcome: Literal["unknown", "correct", "incorrect", "not_applicable"] = "unknown"
    observed_sql: str = ""


class ImportSource(BaseModel):
    file_id: str
    name: str
    rows: list[SourceRow]
    clipped: bool = False
    vision: bool = False
    pages: int = 0
