"""Versioned, source-preserving graph contracts.

An observation's provenance is conjunctive: every dependency must be readable.
Independent descriptions belong to separate observations, even when they describe
the same node. Filtering observations therefore precedes labels, grouping and rank.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from core.knowledge.proposal_identity import fingerprint

FORMAT = "project-graph-1"
CLASSIFICATION = "structure-4"
# -4: documents' namesakes joined by what both say (namesakes.joins): entity nodes carry
# their other names and proposed kinds, connections their attributes.
LINKING = "explicit-links-4"
RANKING = "independent-structure-1"
NodeKind = Literal[
    "concept",
    "entity",
    "table",
    "column",
    "declared_table",
    "declared_column",
    "code_set",
    "code_value",
    "api_service",
    "api_operation",
    "statement",
    "document",
    "metric",
    "attribute",
]
RelationKind = Literal[
    "explains",
    "evidence_for",
    "about",
    "instance_of",
    "attribute",
    "contains",
    "stored_in",
    "uses",
    "computes",
    "source_assertion",
    "relation_type",
    "measured_join",
    "concept_correspondence",
    "entity_identity",
    "structure_correspondence",
]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class GraphScope(Contract):
    """Unknown scope fields stay unknown; literal values never undergo name folding."""

    namespace: str = ""
    service: str = ""
    product: str = ""
    version: str = ""
    period: str = ""
    issuer: str = ""
    code_set: str = ""
    column: str = ""


class Provenance(Contract):
    kind: Literal["source", "project", "database"]
    document_id: str = ""
    source_unit: str = ""
    analysis_version: int | None = None
    content_version: int | None = None
    content_hash: str = ""
    knowledge_version: int | None = None
    tables: tuple[str, ...] = ()
    columns: tuple[str, ...] = ()
    segment: int | None = None
    start: int | None = None
    end: int | None = None
    quote: str = ""
    family: str = ""
    family_verified: bool = False

    @model_validator(mode="after")
    def bounded(self):
        if self.kind == "source" and (
            not self.document_id or not self.source_unit or self.analysis_version is None
        ):
            raise ValueError("Source provenance must pin its document, unit and publication")
        if self.kind != "source" and self.knowledge_version is None:
            raise ValueError("Project/database provenance must pin its knowledge version")
        if self.kind == "database" and not self.tables:
            raise ValueError("Database facts must declare their access dependencies")
        if self.quote and (
            self.segment is None
            or self.start is None
            or self.end is None
            or self.start < 0
            or self.end <= self.start
        ):
            raise ValueError("Quotes need an exact source location")
        return self


class NodeObservation(Contract):
    id: str
    kind: NodeKind
    label: str
    description: str = ""
    scope: GraphScope = GraphScope()
    provenance: tuple[Provenance, ...] = Field(min_length=1)
    origin_id: str = ""
    group: str = ""
    source_type: Literal["document", "web", "database"] = "document"
    classification_version: str = CLASSIFICATION
    classification_basis: str = ""
    properties: dict[str, str | int | float | bool | None] = Field(default_factory=dict)
    # Stored project knowledge can be inspected; this flag is not an execution grant.
    applied: bool = False
    reviewed: bool = False


class LinkObservation(Contract):
    id: str
    subject: str
    object: str
    kind: RelationKind
    label: str = ""
    scope: GraphScope = GraphScope()
    provenance: tuple[Provenance, ...] = Field(min_length=1)
    # Alternatives are independent support groups, AND within each, OR between them.
    supports: tuple[tuple[Provenance, ...], ...] = ()
    judgment: Literal["confirmed", "candidate", "distinct"] = "confirmed"
    active: bool = True
    requires_whole_data: bool = False
    basis: str
    evidence_fingerprint: str
    decision_id: str = ""
    decision_revision: int = 0
    linking_version: str = LINKING
    # References physical original IDs; representation never rewrites either endpoint.
    origin_id: str = ""


class GraphFragment(Contract):
    format: Literal["project-graph-1"] = FORMAT
    project_id: str
    unit: str
    input_fingerprint: str
    nodes: tuple[NodeObservation, ...]
    links: tuple[LinkObservation, ...]
    issues: tuple[str, ...] = ()
    model_calls: int = 0

    @model_validator(mode="after")
    def unique_observations(self):
        if len({n.id for n in self.nodes}) != len(self.nodes):
            raise ValueError("A fragment must not overwrite an original node")
        if len({e.id for e in self.links}) != len(self.links):
            raise ValueError("A fragment must not overwrite an original relation")
        return self


class GraphBasis(Contract):
    project_id: str
    knowledge_version: int | None
    manifest: str
    linking_revision: str
    format: Literal["project-graph-1"] = FORMAT
    classification_version: str = CLASSIFICATION
    ranking_policy_version: str = RANKING

    @property
    def revision(self) -> str:
        return fingerprint(self.model_dump(mode="json"))


def graph_id(project: str, kind: str, identity: object) -> str:
    """Typed, project-scoped IDs, without normalizing code literals or original IDs."""
    return f"project:{project}:{kind}:{fingerprint(identity)[:32]}"


def link(
    project: str,
    subject: str,
    object: str,
    kind: RelationKind,
    provenance: tuple[Provenance, ...],
    *,
    basis: str,
    scope: GraphScope | None = None,
    label: str = "",
    origin_id: str = "",
    judgment: Literal["confirmed", "candidate", "distinct"] = "confirmed",
) -> LinkObservation:
    scope = scope or GraphScope()
    proof = fingerprint([p.model_dump(mode="json") for p in provenance])
    return LinkObservation(
        id=graph_id(
            project,
            "link",
            [
                subject,
                object,
                kind,
                scope.model_dump(),
                basis,
                origin_id if kind in {"source_assertion", "relation_type", "measured_join"} else "",
            ],
        ),
        subject=subject,
        object=object,
        kind=kind,
        label=label,
        scope=scope,
        provenance=provenance,
        basis=basis,
        evidence_fingerprint=proof,
        origin_id=origin_id,
        judgment=judgment,
    )
