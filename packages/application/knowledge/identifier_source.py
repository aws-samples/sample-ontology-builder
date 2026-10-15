"""Re-analysis uses registered identities without changing its physical SQL inputs."""

import json

from application.knowledge.identifier_manifest import first_snapshot
from application.knowledge.identifier_store import IdentifierConflict, IdentifierRepository
from application.knowledge.reference_reviewing import with_reviews
from core.knowledge.identifier_references import remap_references
from core.knowledge.model import (
    CodeDomain,
    CodeSet,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    SharedAxis,
)


def member_key(value) -> str:
    if isinstance(value, MetricKnowledge):
        parts = [value.table, value.name]
    elif isinstance(value, JoinKnowledge):
        parts = [
            value.child_table,
            value.parent_table,
            sorted(value.pairs),
            sorted(value.parent_conditions),
        ]
    elif isinstance(value, CodeDomain):
        parts = [value.table, value.code_column, value.label_column, sorted(value.conditions)]
    elif isinstance(value, CodeSet):
        parts = [value.table, value.name, value.code_column, sorted(value.key), value.valid]
    elif isinstance(value, SharedAxis):
        parts = sorted([(value.table, value.column), (value.other_table, value.other_column)])
    else:
        raise ValueError("Unknown registered member kind")
    return json.dumps(parts, ensure_ascii=False, separators=(",", ":"))


def member_groups(snapshot: KnowledgeSnapshot):
    return (
        ("metric", snapshot.metrics),
        ("join", snapshot.joins),
        ("code_domain", snapshot.code_domains),
        ("code_set", snapshot.code_sets),
        (
            "shared_axis",
            [*snapshot.shared_axes, *snapshot.shared_domains, *snapshot.unconfirmed_pairs],
        ),
    )


def seed_members(snapshot: KnowledgeSnapshot, registry: IdentifierRepository) -> None:
    sources = {table.id: table.source_id for table in snapshot.tables}
    for kind, values in member_groups(snapshot):
        for value in values:
            table = value.child_table if isinstance(value, JoinKnowledge) else value.table
            if table not in sources:
                raise IdentifierConflict("A registered member has no physical table")
            registry.member(
                snapshot.project_id,
                sources[table],
                kind,
                member_key(value),
                existing_id=value.id,
                seed=True,
            )


def registered_source(
    active: KnowledgeSnapshot | None,
    fresh: KnowledgeSnapshot,
    source: str,
    name: str,
    registry: IdentifierRepository | None,
    held: frozenset[str],
) -> tuple[KnowledgeSnapshot, frozenset[str]]:
    """`fresh`, one source's analysis, with the registry's ids for its tables and members.

    A project with no active knowledge is scoped from its first version: its ids are
    issued here the same way, over an empty scoped basis (first_snapshot), with nothing
    published to keep. Only knowledge already legacy stays legacy, until it is migrated.
    """
    if active is not None and active.identifier_format == "legacy":
        return fresh, held
    if registry is None:
        raise IdentifierConflict("Scoped knowledge requires the identifier registry writer")
    active = active or first_snapshot(fresh.project_id)
    seed_members(active, registry)
    mapping = {
        f"{table.database}.{table.name}": table.id
        for table in active.tables
        if table.source_id == source
    }
    for table in fresh.tables:
        if table.source_id != source:
            raise IdentifierConflict("The analysed table belongs to another source")
        registered = registry.table(fresh.project_id, source, table.database, table.name)
        mapping[table.id] = registered.id
    moved = remap_references(fresh, mapping)
    published = {
        (kind, member_key(value)): value.id
        for kind, values in member_groups(active)
        for value in values
    }
    members = {}
    for kind, values in member_groups(moved):
        for value in values:
            found = registry.member(fresh.project_id, source, kind, member_key(value))
            members.setdefault(kind, {})[value.id] = published.get(
                (kind, member_key(value)), found.id
            )
    moved = remap_references(moved, {}, members)
    tables = {table.id for table in moved.tables}
    moved = moved.model_copy(
        update={
            "identifier_format": "scoped-v1",
            "schema_version": 3,
            "identifier_manifest": active.identifier_manifest,
            "table_aliases": {
                old: new for old, new in active.table_aliases.items() if new in tables
            },
            "identity_scopes": {
                key: scope
                for key, scope in active.identity_scopes.items()
                if json.loads(key)[1] in tables
            },
            "reference_reviews": [r for r in active.reference_reviews if r.table in tables],
            "tables": [table.model_copy(update={"source_name": name}) for table in moved.tables],
        }
    )
    moved._row_rules = None
    moved._source_context = None
    moved._linked = None
    moved = with_reviews(
        moved, [record.review for record in registry.reference_reviews(fresh.project_id)]
    )
    return moved, frozenset(mapping.get(table, table) for table in held)
