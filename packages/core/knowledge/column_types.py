"""The knowledge's column types as the warehouse holds them now: a source's tables imported
again with other types (a CSV's doubles read as the decimals the file writes) keep all
they were known by, their names, roles, joins, metrics and codes, and say the new types.

Only `type` changes: what reads a column's type (the SQL's exact numbers, a join's
comparison, a literal's shape) reads it from the knowledge, so the knowledge's must be
the warehouse's. A column the catalog does not hold is left as it is.
"""

from core.knowledge.model import KnowledgeSnapshot
from core.sources.catalog import Catalog


def type_changes(
    snapshot: KnowledgeSnapshot, source_id: str, catalog: Catalog
) -> dict[tuple[str, str], tuple[str, str]]:
    """Each column of `source_id`'s tables whose type the catalog says otherwise, by
    table id and column name: its type known, and the catalog's."""
    held = {
        (t.database, t.name): {c.name: c.type for c in [*t.columns, *t.partition_keys]}
        for t in catalog.tables
    }
    changes: dict[tuple[str, str], tuple[str, str]] = {}
    for table in snapshot.tables:
        types = held.get((table.database, table.name))
        if table.source_id != source_id or types is None:
            continue
        for column in table.columns:
            now = types.get(column.name)
            if now is not None and now != column.type:
                changes[(table.id, column.name)] = (column.type, now)
    return changes


def with_catalog_types(
    snapshot: KnowledgeSnapshot, source_id: str, catalog: Catalog
) -> KnowledgeSnapshot:
    """`snapshot` with `source_id`'s columns of the types `catalog` holds, all else as it
    was. The version and its time are the caller's to set."""
    changes = type_changes(snapshot, source_id, catalog)
    if not changes:
        return snapshot
    return snapshot.model_copy(
        update={
            "tables": [
                table.model_copy(
                    update={
                        "columns": [
                            column.model_copy(update={"type": changes[(table.id, column.name)][1]})
                            if (table.id, column.name) in changes
                            else column
                            for column in table.columns
                        ]
                    }
                )
                if any(t == table.id for t, _ in changes)
                else table
                for table in snapshot.tables
            ]
        }
    )
