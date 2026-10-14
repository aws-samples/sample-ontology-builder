"""Observations, stable candidates, review cases and decisions before ChangeSet publication."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ExpansionModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Observation(ExpansionModel):
    id: str
    project_id: str
    source_kind: Literal["document", "analysis", "conversation", "asset", "person"]
    source_id: str
    content_version: str
    locator: str
    extractor: str
    run_id: str
    knowledge_version: int
    original_family: str = ""
    scope: dict[str, str] = Field(default_factory=dict)
    kind: str
    target: str
    canonical_key: str
    payload_key: str
    payload_digest: str
    original_key: str
    references_key: str
    created_at: datetime
    polarity: Literal["supports", "contradicts", "uncertain"] = "supports"


class Candidate(ExpansionModel):
    id: str
    project_id: str
    case_id: str
    kind: str
    target: str
    scope: dict[str, str]
    canonical_key: str
    payload_key: str
    label: str
    semantic_revision: int = 1
    support_revision: int = 0
    supports: int = 0
    contradictions: int = 0
    status: Literal["open", "adopted", "rejected", "separate"] = "open"
    decision_id: str = ""
    review_basis: str = Field(default="", exclude_if=lambda value: not value)
    search_text: str = Field(default="", max_length=1600, exclude_if=lambda value: not value)
    created_at: datetime
    updated_at: datetime


class Support(ExpansionModel):
    project_id: str
    candidate_id: str
    observation_id: str
    revision: int
    source_kind: str
    source_id: str
    content_version: str
    original_family: str
    references_key: str
    polarity: Literal["supports", "contradicts", "uncertain"]


class ReviewCase(ExpansionModel):
    id: str
    project_id: str
    target_key: str
    kind: str
    target: str
    scope: dict[str, str]
    question: str
    revision: int = 1
    state: Literal["open", "prepared", "resolved", "deferred"] = "open"
    candidates: int = 0
    current_decision: str = ""
    created_at: datetime
    updated_at: datetime


class ReviewedCandidate(ExpansionModel):
    id: str
    semantic_revision: int
    support_revision: int
    case_revision: int | None = None


class DecisionRecord(ExpansionModel):
    id: str
    project_id: str
    case_id: str
    case_revision: int
    action: Literal["adopt", "reject", "separate", "defer", "retain", "reopen"]
    reason: str
    by: str
    selected: list[ReviewedCandidate]
    scope: dict[str, str]
    base_version: int
    source_revision: int
    premise_digest: str
    operation_id: str
    created_at: datetime
    state: Literal["prepared", "applied", "failed"] = "prepared"
    changesets: list[str] = Field(default_factory=list)
    knowledge_version: int | None = None
    prepared_key: str = ""
    error: str = ""
    replaces: str = ""
    revision: int = 1


class Suggestion(ExpansionModel):
    candidate_id: str
    other_candidate_id: str
    relation: Literal["possible_same", "related", "different_scope", "conflict"]
    score: float
    reasons: list[str]
    basis: str
    confirmed: bool = False


class AutomationPolicy(ExpansionModel):
    project_id: str
    enabled: bool = False
    kinds: list[str] = Field(default_factory=list)
    scopes: list[dict[str, str]] = Field(default_factory=list)
    max_cases: int = Field(default=10, ge=1, le=100)
    evaluation_key: str = ""
    updated_by: str
    updated_at: datetime
    revision: int = 1


class DomainAsset(ExpansionModel):
    format: Literal[1] = 1
    id: str = Field(min_length=1, max_length=128)
    version: int = Field(ge=1, le=999_999_999)
    title: str
    description: str
    definitions: list[dict[str, Any]] = Field(max_length=5000)
    parameters: list[str] = Field(default_factory=list, max_length=50)
    dependencies: list[dict[str, str]] = Field(default_factory=list, max_length=20)
    expectations: list[dict[str, Any]] = Field(default_factory=list, max_length=5000)
    digest: str
    created_at: datetime
