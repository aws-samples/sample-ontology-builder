"""Database metadata for Ontop, so it can translate SPARQL without reading the database.

Athena reports no keys, and Ontop without keys writes needlessly large SQL. We know
more than the catalog: which columns key a reference table and which joins always
find their parent, both measured. Only those are declared, because Ontop relies on
them: a wrong unique key or foreign key would make it drop a join that matters.
"""

from datetime import UTC
from typing import Any

from knoria_core.knowledge.model import KnowledgeSnapshot

_TYPES = {"string": "VARCHAR", "int": "INTEGER", "integer": "INTEGER"}


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _datatype(athena_type: str) -> str:
    kind = athena_type.lower()
    return _TYPES.get(kind, kind.upper())


def db_metadata(snapshot: KnowledgeSnapshot) -> dict[str, Any]:
    tables = {t.id: t for t in snapshot.tables}
    keys: dict[str, set[tuple[str, ...]]] = {}
    foreign: dict[str, list[dict[str, Any]]] = {}
    for join in snapshot.joins:
        parent = tables[join.parent_table]
        # A key within one code group or one day is not a key of the table, and one is
        # declared only as measured on the whole parent: a wrong key changes answers.
        if join.parent_conditions or parent.temporal_partition_keys or not join.parent_unique:
            continue
        key = tuple(p for _, p in join.pairs)
        keys.setdefault(parent.id, set()).add(key)
        # A foreign key only where every child row found its parent.
        if (join.coverage or 0) >= 1.0:
            child = tables[join.child_table]
            foreign.setdefault(child.id, []).append(
                {
                    "name": join.id,
                    "from": {
                        "relation": [_quoted(child.database), _quoted(child.name)],
                        "columns": [_quoted(c) for c, _ in join.pairs],
                    },
                    "to": {
                        "relation": [_quoted(parent.database), _quoted(parent.name)],
                        "columns": [_quoted(p) for p in key],
                    },
                }
            )
    relations = [
        {
            "name": [_quoted(table.database), _quoted(table.name)],
            "columns": [
                {"name": _quoted(c.name), "datatype": _datatype(c.type), "isNullable": True}
                for c in table.columns
            ],
            "uniqueConstraints": [
                {
                    "name": f"{table.id}:" + "+".join(key),
                    "determinants": [_quoted(c) for c in key],
                    "isPrimaryKey": False,
                }
                for key in sorted(keys.get(table.id, ()))
            ],
            "otherFunctionalDependencies": [],
            "foreignKeys": foreign.get(table.id, []),
        }
        for table in snapshot.tables
    ]
    for relation, table in zip(relations, snapshot.tables, strict=True):
        # A counted row key lets Ontop read one row once instead of joining it to itself.
        if table.key_verified and tuple(table.key_columns) not in keys.get(table.id, set()):
            relation["uniqueConstraints"].append(
                {
                    "name": f"{table.id}:row",
                    "determinants": [_quoted(c) for c in table.key_columns],
                    "isPrimaryKey": True,
                }
            )
    return {
        "relations": relations,
        "metadata": {
            "dbmsProductName": "Athena",
            "dbmsVersion": "3",
            "driverName": "Simba Athena JDBC Driver",
            "driverVersion": "2.2.2",
            "quotationString": '"',
            "extractionTime": f"{snapshot.created_at.astimezone(UTC):%Y-%m-%dT%H:%M:%S}",
            "idFactoryType": "TRINO",
        },
    }
