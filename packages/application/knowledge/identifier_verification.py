"""Frozen benchmark inputs and comparison proof for identifier promotion."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

from core.knowledge.proposal_identity import fingerprint
from core.query.spec import QuerySpec


class BenchmarkCase(BaseModel):
    id: str
    title: str
    sql: str = ""
    spec: QuerySpec | None = None
    tables: list[str] = Field(default_factory=list)
    expected_digest: str = ""
    expected_reason: str = ""
    as_of: date | None = None


class BenchmarkResult(BaseModel):
    case_id: str
    outcome: Literal["equal", "expected_change", "changed", "unstable", "incomplete", "error"]
    before: str = ""
    after: str = ""
    before_rows: int = 0
    after_rows: int = 0
    scanned_bytes: int = 0
    error: str = ""


class MigrationVerification(BaseModel):
    format: Literal[1] = 1
    project_id: str
    manifest_id: str
    base_version: int
    candidate_version: int
    source_revision: int
    inventory_digest: str
    cases_digest: str
    by: str
    completed_at: datetime
    expires_at: datetime
    results: list[BenchmarkResult]
    uncovered_tables: list[str]
    cases: list[BenchmarkCase]

    @property
    def passed(self) -> bool:
        return not self.uncovered_tables and all(
            result.outcome in {"equal", "expected_change"} for result in self.results
        )

    @property
    def key(self) -> str:
        digest = fingerprint(self.model_dump(mode="json"))
        return (
            f"projects/{self.project_id}/identifier-migrations/{self.manifest_id}/"
            f"verification-{digest}.json"
        )
