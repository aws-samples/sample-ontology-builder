"""Reviewable identifier migration plans; no active pointer is changed by preparation."""

import json
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field

from application.knowledge.identifier_store import IdentifierRepository, TableIdentity
from core.knowledge.concepts import derive_concepts, entity_template
from core.knowledge.identifier_references import remap_references
from core.knowledge.identifiers import binding_key
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.proposal_identity import fingerprint
from core.knowledge.rdf import table_class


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

    @property
    def id(self) -> str:
        return fingerprint(self.model_dump(mode="json"))

    @property
    def key(self) -> str:
        return f"projects/{self.project_id}/identifier-migrations/{self.id}/manifest.json"

    @property
    def table_map(self) -> dict[str, str]:
        return {move.old_id: move.identity.id for move in self.tables}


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
    available = {
        binding_key(concept.name, binding.table, binding.columns): (
            concept.name,
            len(binding.columns),
        )
        for concept in scoped.concepts
        for binding in concept.bindings
        if binding.aligned
    }
    chosen: dict[str, str] = {}
    approved = []
    for approval in approvals or []:
        bindings = []
        for key in approval.bindings:
            concept, table, columns = json.loads(key)
            key = binding_key(concept, mapping.get(table, table), columns)
            if key not in available:
                raise ValueError("An approved scope names a binding not in this manifest")
            if key in chosen and chosen[key] != approval.scope:
                raise ValueError("One binding cannot belong to conflicting identity scopes")
            chosen[key] = approval.scope
            bindings.append(key)
        if len({available[key] for key in bindings}) != 1:
            raise ValueError("Approved bindings must have the same concept and ordered key arity")
        approved.append(approval.model_copy(update={"bindings": sorted(set(bindings))}))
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
    return IdentifierManifest(
        project_id=snapshot.project_id,
        base_version=snapshot.version,
        base_digest=snapshot_digest(snapshot),
        source_revision=source_revision,
        tables=moves,
        scopes=approved,
        notices=notices,
    )


def migrated(snapshot: KnowledgeSnapshot, manifest: IdentifierManifest) -> KnowledgeSnapshot:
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
    return derive_concepts(updated)


def summary(
    before: KnowledgeSnapshot, after: KnowledgeSnapshot, manifest: IdentifierManifest
) -> dict:
    return {
        "manifest": manifest.id,
        "project_id": manifest.project_id,
        "base_version": manifest.base_version,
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
