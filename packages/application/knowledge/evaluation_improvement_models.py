"""Private improvement records. Drafts are never ordinary pending ChangeSets."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from core.knowledge.edit import Change

Kind = Literal["knowledge", "setting", "reference", "product"]
State = Literal["draft", "deferred", "rejected", "verifying", "verified", "applying", "applied"]
Certainty = Literal["confirmed", "hypothesis", "insufficient_evidence"]


class Observation(BaseModel):
    code: str
    evidence_ref: str


class Diagnosis(BaseModel):
    case_id: str
    case_revision: int
    question: str
    observations: list[Observation] = []
    primary_cause: str = "other"
    certainty: Certainty = "insufficient_evidence"
    kind: Kind = "product"
    rationale: str
    missing_evidence: list[str] = []
    evidence_manifest: str = ""


class SplitManifest(BaseModel):
    schema_version: int = 1
    seed: str
    case_revisions: dict[str, int]
    generation: list[str]
    holdout: list[str]
    groups: dict[str, list[str]]
    policy: str = "source-content-and-question-components-v3"
    exposure_keys: dict[str, list[str]] = {}
    source_identities: dict[str, list[str]] = {}
    unresolved_sources: list[str] = []
    independent_groups: int = 0


class GeneratorCase(BaseModel):
    """Allowlist: no titles, expected answers, check reasons or derived diagnoses."""

    model_config = ConfigDict(extra="forbid")
    id: str
    question: str
    failed: bool
    observations: list[Observation]


class IndependentCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    source_document: str
    source_name: str = ""
    source_version: int
    source_digest: str
    changes: list[Change]
    title: str
    node_id: str = ""
    page: int = 0
    evidence_refs: list[str] = []
    # Its word names the reader's own organization, as the document's reading says
    # (core.documents.model.StatementShape.requester_relative): what it means depends on
    # who reads it. None: the reading said no shape (an analysis before 2026-12-03).
    requester_relative: bool | None = None


class Proposal(BaseModel):
    id: str
    project_id: str
    origin_run_id: str
    origin_run_revision: int
    revision: int = 1
    content_revision: int = 1
    base_version: int
    source_revision: int
    kind: Kind
    state: State = "draft"
    title: str
    rationale: str
    case_ids: list[str] = []
    changes: list[Change] = []
    applies: list[str] = []
    change_digest: str
    independent_sources: list[IndependentCandidate] = []
    generation_manifest: str
    human_edited: bool = False
    required_cases: dict[str, int] = {}
    verification_id: str = ""
    verification_revision: int | None = None
    quote_digest: str = ""
    applied_version: int | None = None
    changeset_id: str = ""
    reason: str = ""
    decided_by: str = ""
    updated_at: datetime


class ImprovementReport(BaseModel):
    run_id: str
    run_revision: int
    fingerprint: str
    split: SplitManifest
    diagnoses: list[Diagnosis]
    generation_cases: list[GeneratorCase]
    # Measured costs only; absence is unknown. No inference from project totals.
    costs: dict[str, Any] = {}
    model_diagnosis: dict[str, Any] | None = None


class VerificationQuote(BaseModel):
    proposal_id: str
    proposal_revision: int
    digest: str
    required_cases: dict[str, int]
    generation_cases: list[str]
    holdout_cases: list[str]
    control_cases: list[str]
    impact_token: str
    source_revision: int
    # Live data is not silently certified by Pins.
    data_basis: dict[str, str | None]
    blockers: list[str]
    warnings: list[str] = []
    holdout_unexposed: bool = False
    max_scan_bytes: int
    max_model_usd: float
