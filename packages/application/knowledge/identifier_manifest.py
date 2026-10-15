"""Reviewable identifier migration plans; no active pointer is changed by preparation."""

import json
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field

from application.knowledge.identifier_store import IdentifierRepository, TableIdentity
from application.knowledge.reference_reviewing import with_reviews
from core.knowledge.concepts import derive_concepts, entity_template
from core.knowledge.identifier_references import remap_references
from core.knowledge.identifiers import FIRST_VERSION_SCOPED, binding_key
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.proposal_identity import fingerprint
from core.knowledge.rdf import table_class
from core.knowledge.reference_reviews import ReferenceReview

REFERENCE_SCOPE_POLICY: Literal["verified-parent-v1"] = "verified-parent-v1"


class TableMove(BaseModel):
    old_id: str
    identity: TableIdentity
    source_name: str = ""


class ScopeApproval(BaseModel):
    scope: str = Field(min_length=1, max_length=200)
    bindings: list[str] = Field(min_length=1)
    by: str = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=1, max_length=4000)


class MigrationNotice(BaseModel):
    kind: str
    target: str
    reason: str
    severity: Literal["information", "review", "block"] = "review"


class ReferenceScopeProof(BaseModel):
    concept: str
    reference_binding: str
    target_binding: str
    join_id: str
    scope: str


class IdentifierManifest(BaseModel):
    format: Literal[1] = 1
    project_id: str
    base_version: int
    base_digest: str
    source_revision: int
    tables: list[TableMove]
    scopes: list[ScopeApproval] = []
    notices: list[MigrationNotice] = []
    inventory_digest: str = ""
    inventory_counts: dict[str, int] = {}
    # Omitted historical fields preserve the content address of existing manifests.
    reference_scope_policy: Literal["verified-parent-v1"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    reference_scopes: list[ReferenceScopeProof] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )
    reference_reviews: list[ReferenceReview] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )

    @property
    def id(self) -> str:
        return fingerprint(self.model_dump(mode="json"))

    @property
    def key(self) -> str:
        return f"projects/{self.project_id}/identifier-migrations/{self.id}/manifest.json"

    @property
    def table_map(self) -> dict[str, str]:
        return {move.old_id: move.identity.id for move in self.tables}

    def require_current_reference_policy(self) -> None:
        if self.reference_scope_policy != REFERENCE_SCOPE_POLICY:
            raise ValueError(
                "The migration predates the verified reference scope policy; "
                "prepare a new candidate"
            )


def reference_scope_proofs(snapshot: KnowledgeSnapshot) -> list[ReferenceScopeProof]:
    """Record inherited scopes, tied to an exact ordered reference and parent identity."""
    joins = {join.id: join for join in snapshot.joins}
    result = []
    for concept in snapshot.concepts:
        identities = {
            binding.table: binding
            for binding in concept.bindings
            if binding.identity and binding.aligned
        }
        for reference in concept.bindings:
            key = binding_key(concept.name, reference.table, reference.columns)
            if (
                reference.identity
                or not reference.aligned
                or not reference.join
                or key in snapshot.identity_scopes
            ):
                continue
            join = joins.get(reference.join)
            if join is None or join.child_table != reference.table or join.parent_conditions:
                continue
            target = identities.get(join.parent_table)
            if (
                target is None
                or not target.identity_scope
                or target.identity_scope != reference.identity_scope
            ):
                continue
            child_of = {parent: child for child, parent in join.pairs}
            if (
                len(join.pairs) != len(target.columns)
                or len({child for child, _ in join.pairs}) != len(join.pairs)
                or set(child_of) != set(target.columns)
                or reference.columns != [child_of[parent] for parent in target.columns]
            ):
                raise ValueError("An inherited reference scope has no matching ordered parent key")
            result.append(
                ReferenceScopeProof(
                    concept=concept.name,
                    reference_binding=key,
                    target_binding=binding_key(concept.name, target.table, target.columns),
                    join_id=join.id,
                    scope=target.identity_scope,
                )
            )
    return sorted(result, key=lambda proof: (proof.concept, proof.reference_binding, proof.join_id))


def snapshot_digest(snapshot: KnowledgeSnapshot) -> str:
    return fingerprint(snapshot.model_dump(mode="json"))


def empty_snapshot(project: str) -> KnowledgeSnapshot:
    return KnowledgeSnapshot(
        project_id=project,
        version=0,
        created_at=datetime(1970, 1, 1, tzinfo=UTC),
        analysis_runs=[],
        tables=[],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )


def first_snapshot(project: str) -> KnowledgeSnapshot:
    """What a project with no knowledge builds its first version on: scoped from the
    start, its ids issued by the registry, with nothing to migrate (FIRST_VERSION_SCOPED).
    The migration's own basis stays `empty_snapshot`: a plan reads legacy knowledge."""
    return empty_snapshot(project).model_copy(
        update={
            "identifier_format": "scoped-v1",
            "schema_version": 3,
            "identifier_manifest": FIRST_VERSION_SCOPED,
        }
    )


def plan(
    snapshot: KnowledgeSnapshot,
    registry: IdentifierRepository,
    source_revision: int,
    approvals: list[ScopeApproval] | None = None,
    source_names: dict[str, str] | None = None,
) -> IdentifierManifest:
    if snapshot.identifier_format != "legacy":
        raise ValueError("This project already uses scoped identifiers")
    moves = [
        TableMove(
            old_id=table.id,
            source_name=(source_names or {}).get(table.source_id, table.source_name),
            identity=registry.table(
                snapshot.project_id,
                table.source_id,
                table.database,
                table.name,
            ),
        )
        for table in sorted(snapshot.tables, key=lambda table: (table.source_id, table.id))
    ]
    if len({move.old_id for move in moves}) != len(moves):
        raise ValueError("The existing knowledge has ambiguous table IDs")
    if len({move.identity.id for move in moves}) != len(moves):
        raise ValueError("Two existing tables resolve to one registry identity")
    mapping = {move.old_id: move.identity.id for move in moves}
    scoped = derive_concepts(
        remap_references(snapshot, mapping).model_copy(update={"identifier_format": "scoped-v1"})
    )
    scoped = with_reviews(
        scoped, [record.review for record in registry.reference_reviews(snapshot.project_id)]
    )
    concepts = {concept.name for concept in scoped.concepts}
    tables = set(mapping.values())
    chosen: dict[str, str] = dict(scoped.identity_scopes)
    approved = []
    for approval in approvals or []:
        bindings = []
        shapes = set()
        for key in approval.bindings:
            parts = json.loads(key)
            if not isinstance(parts, list) or len(parts) != 3:
                raise ValueError("An approved scope requires a concept, table and ordered columns")
            concept, table, columns = parts
            if (
                not isinstance(concept, str)
                or concept not in concepts
                or not isinstance(table, str)
                or mapping.get(table, table) not in tables
                or not isinstance(columns, list)
                or not columns
                or any(not isinstance(column, str) or not column for column in columns)
                or len(set(columns)) != len(columns)
            ):
                raise ValueError("An approved scope names an unknown or malformed binding")
            key = binding_key(concept, mapping.get(table, table), columns)
            if key in chosen and chosen[key] != approval.scope:
                raise ValueError("One binding cannot belong to conflicting identity scopes")
            chosen[key] = approval.scope
            bindings.append(key)
            shapes.add((concept, len(columns)))
        if len(shapes) != 1:
            raise ValueError("Approved bindings must have the same concept and ordered key arity")
        approved.append(approval.model_copy(update={"bindings": sorted(set(bindings))}))
    scoped = derive_concepts(scoped.model_copy(update={"identity_scopes": chosen}))
    available = {
        binding_key(concept.name, binding.table, binding.columns): binding
        for concept in scoped.concepts
        for binding in concept.bindings
    }
    if any(key not in available for key in chosen):
        raise ValueError("An approved scope names a binding not in this manifest")
    if any(not available[key].aligned for key in chosen):
        raise ValueError("An approved scope must select one verified target with an ordered key")
    notices = [
        MigrationNotice(
            kind="entity_namespace",
            target=concept.name,
            reason=(
                f"{entity_template(snapshot.project_id, concept.name, [])}: "
                "previous document graph nodes remain in their original namespace; "
                "they are not silently reassigned to a new source"
            ),
        )
        for concept in snapshot.concepts
        if concept.bindings
    ]
    acknowledged = {
        binding_key(case.concept, case.table, binding.columns)
        for case in scoped._reference_cases
        for binding in [
            b
            for c in scoped.concepts
            if c.name == case.concept
            for b in c.bindings
            if b.table == case.table and set(b.columns) == set(case.columns)
        ]
        if any(
            review.outcome == "unlinked" and case.accepts(review)
            for review in scoped.reference_reviews
        )
    }
    notices.extend(
        MigrationNotice(
            kind=(
                "reviewed_reference_scope"
                if binding_key(concept.name, binding.table, binding.columns) in acknowledged
                else "unresolved_reference_scope"
            ),
            target=binding_key(concept.name, binding.table, binding.columns),
            reason=(
                "Reviewed: leave this reference outside entity mappings."
                if binding_key(concept.name, binding.table, binding.columns) in acknowledged
                else "The reference does not select one verified target identity and ordered key. "
                "It remains outside entity mappings until its target scope is reviewed."
            ),
            severity=(
                "information"
                if binding_key(concept.name, binding.table, binding.columns) in acknowledged
                else "review"
            ),
        )
        for concept in scoped.concepts
        for binding in concept.bindings
        if not binding.identity and not binding.aligned
    )
    return IdentifierManifest(
        project_id=snapshot.project_id,
        base_version=snapshot.version,
        base_digest=snapshot_digest(snapshot),
        source_revision=source_revision,
        tables=moves,
        scopes=approved,
        notices=notices,
        reference_scope_policy=REFERENCE_SCOPE_POLICY,
        reference_scopes=reference_scope_proofs(scoped),
        reference_reviews=scoped.reference_reviews,
    )


def migrated(snapshot: KnowledgeSnapshot, manifest: IdentifierManifest) -> KnowledgeSnapshot:
    manifest.require_current_reference_policy()
    if (snapshot.project_id, snapshot.version, snapshot_digest(snapshot)) != (
        manifest.project_id,
        manifest.base_version,
        manifest.base_digest,
    ):
        raise ValueError("The manifest is not for this immutable knowledge version")
    tables = {table.id: table for table in snapshot.tables}
    if set(tables) != set(manifest.table_map):
        raise ValueError("The manifest must cover every table exactly once")
    for move in manifest.tables:
        table = tables[move.old_id]
        if (
            move.identity.project_id,
            move.identity.source_id,
            move.identity.database,
            move.identity.name,
        ) != (
            snapshot.project_id,
            table.source_id,
            table.database,
            table.name,
        ):
            raise ValueError("Registry identity does not belong to this table's physical source")
    updated = remap_references(snapshot, manifest.table_map)
    scopes = {
        binding: approval.scope for approval in manifest.scopes for binding in approval.bindings
    }
    updated = updated.model_copy(
        update={
            "identifier_format": "scoped-v1",
            "identifier_manifest": manifest.key,
            "schema_version": 3,
            "identity_scopes": scopes,
            "table_aliases": {
                **updated.table_aliases,
                **manifest.table_map,
            },
        }
    )
    source_names = {move.identity.id: move.source_name for move in manifest.tables}
    updated = updated.model_copy(
        update={
            "tables": [
                table.model_copy(update={"source_name": source_names[table.id]})
                for table in updated.tables
            ]
        }
    )
    updated._row_rules = None
    updated._source_context = None
    updated._linked = None
    updated = with_reviews(updated, manifest.reference_reviews)
    if reference_scope_proofs(updated) != manifest.reference_scopes:
        raise ValueError("The derived reference scopes differ from the reviewed manifest")
    return updated


def summary(
    before: KnowledgeSnapshot, after: KnowledgeSnapshot, manifest: IdentifierManifest
) -> dict:
    return {
        "manifest": manifest.id,
        "project_id": manifest.project_id,
        "base_version": manifest.base_version,
        "reference_scope_policy": manifest.reference_scope_policy,
        "reference_scopes": [proof.model_dump() for proof in manifest.reference_scopes],
        "tables": [
            {
                "source_id": move.identity.source_id,
                "database": move.identity.database,
                "name": move.identity.name,
                "old_id": move.old_id,
                "new_id": move.identity.id,
                "old_iri": str(table_class(before, move.old_id)),
                "new_iri": str(table_class(after, move.identity.id)),
            }
            for move in manifest.tables
        ],
        "preserved": {
            "metrics": len(before.metrics),
            "joins": len(before.joins),
            "code_domains": len(before.code_domains),
            "terms": len(before.terms),
        },
        "notices": [notice.model_dump() for notice in manifest.notices],
    }
