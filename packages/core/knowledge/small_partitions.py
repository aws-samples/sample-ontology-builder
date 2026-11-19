"""Small whole-population measurements require an approved source contract, not fewer samples."""

from datetime import UTC, datetime
from typing import Any

from core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from core.query.execution_trace import fingerprint

MAX_ROWS = 1000


def schema(snapshot: KnowledgeSnapshot, family: list[TableKnowledge]) -> str:
    """What the whole-set proof was measured on: each member's physical table, shape, key
    and rows, and its source's approved revision. Not the members' ids: the registry
    renames a table's id with its schema and rows unchanged (identifier_references), and
    the proof stays the proof of those rows."""
    from core.knowledge.partitions import shape

    members = sorted(
        (
            (t.database, t.name, t.source_id, shape(t), t.key_columns, t.key_verified, t.rows)
            for t in family
        ),
        key=lambda member: (member[0], member[1]),
    )
    return fingerprint(
        [
            {"members": members},
            {t.source_id: snapshot.source_context.get(t.source_id) for t in family},
        ]
    )


def _id_schema(
    snapshot: KnowledgeSnapshot, family: list[TableKnowledge], ids: dict[str, str]
) -> str:
    """The proof's hash as stored before it left the ids out (schema): with each member's
    id, here the id it was measured under (`ids`, by its current id)."""
    from core.knowledge.partitions import shape

    return fingerprint(
        [
            [
                (ids[t.id], t.source_id, shape(t), t.key_columns, t.key_verified, t.rows)
                for t in sorted(family, key=lambda table: ids[table.id])
            ],
            {t.source_id: snapshot.source_context.get(t.source_id) for t in family},
        ]
    )


def current(snapshot: KnowledgeSnapshot, family: list[TableKnowledge], stored: object) -> bool:
    """The stored proof's hash is the family's as it is now. A proof stored in the id
    form is read once more: under the ids it can have been measured under (the members'
    own, their physical tables', or the ids the snapshot renamed to theirs), with every
    other part of the shape the same, so a schema or row change still fails."""
    if stored == schema(snapshot, family):
        return True
    renamed = {new: old for old, new in snapshot.table_aliases.items()}
    candidates = [
        {t.id: t.id for t in family},
        {t.id: f"{t.database}.{t.name}" for t in family},
        {t.id: renamed.get(t.id, t.id) for t in family},
    ]
    return any(stored == _id_schema(snapshot, family, ids) for ids in candidates)


def contract(snapshot: KnowledgeSnapshot, family: list[TableKnowledge]) -> dict[str, Any] | None:
    if not family or any(
        t.temporal_partition_keys
        or t.latest_partition
        or t.row_identities
        or any(column.partition_key for column in t.columns)
        or t.rows is None
        or not 0 <= t.rows <= MAX_ROWS
        for t in family
    ):
        return None
    if not any((t.rows or 0) < 30 for t in family):
        return None
    identities = (snapshot._source_context or {}).get("tables", {})
    if any(t.id not in identities or t.source_id not in snapshot.source_context for t in family):
        return None
    scopes = {
        (
            identities[t.id].get("service"),
            identities[t.id].get("collection"),
            identities[t.id].get("role"),
        )
        for t in family
    }
    regions = {identities[t.id].get("region") for t in family}
    if len(scopes) != 1 or any(not value for value in next(iter(scopes))):
        return None
    if len(regions) != len(family) or any(not region for region in regions):
        return None
    service, collection, role = next(iter(scopes))
    if role != "records":
        return None
    return {
        "scope": "whole",
        "schema": schema(snapshot, family),
        "service": service,
        "collection": collection,
        "source_revisions": {t.source_id: snapshot.source_context[t.source_id] for t in family},
        "expected_rows": {t.id: t.rows for t in family},
    }


def query(family: list[TableKnowledge], key: str) -> str:
    from core.knowledge.partitions import _id, _text

    def identity(table: TableKnowledge) -> str:
        value = f"CAST({_id(key)} AS VARCHAR)"
        marker = next(c.no_value_marker for c in table.columns if c.name == key)
        return f"NULLIF({value}, {_text(marker)})" if marker is not None else value

    rows = " UNION ALL ".join(
        f"SELECT {i} AS member, {identity(t)} AS entity FROM {_id(t.database)}.{_id(t.name)}"
        for i, t in enumerate(family)
    )
    per_key = ", ".join(f"count_if(member = {i}) AS n_{i}" for i in range(len(family)))
    totals = ", ".join(
        f"count_if(entity IS NOT NULL AND n_{i} > 0) AS held_{i}, "
        f"coalesce(sum(n_{i}), 0) AS rows_{i}, "
        f"coalesce(sum(IF(entity IS NULL, n_{i}, 0)), 0) AS nulls_{i}"
        for i in range(len(family))
    )
    return (
        f"WITH k AS ({rows}), entities AS (SELECT entity, count(DISTINCT member) AS members, "
        f"{per_key} FROM k GROUP BY entity) SELECT "
        f"count_if(entity IS NOT NULL) AS entities, "
        f"count_if(entity IS NOT NULL AND members > 1) AS shared, {totals} FROM entities"
    )


def complete(proof: dict[str, Any], rows: dict[str, int], nulls: dict[str, int]) -> dict[str, Any]:
    return {**proof, "rows": rows, "nulls": nulls, "measured_at": datetime.now(UTC).isoformat()}
