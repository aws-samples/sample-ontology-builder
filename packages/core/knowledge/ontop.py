"""Database metadata for Ontop, so it can translate SPARQL without reading the database.

Athena reports no keys, and Ontop without keys writes needlessly large SQL. We know
more than the catalog: which columns key a table and which joins always find their
parent, both measured. Only those are declared, because Ontop relies on them: a wrong
unique key or foreign key would make it drop a join that matters. What Ontop reads is
each table's rows view, declared as a relation of its own (core.knowledge.
ontop_rows); its SQL is made runnable by putting the views back.
"""

from datetime import UTC
from typing import Any

from core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from core.knowledge.ontop_rows import (
    day_columns,
    key_columns,
    mapped_joins,
    mapped_tables,
    newest_relation_name,
    newest_tables,
    read_as,
    relation_name,
    relation_schema,
    via_day,
    via_joins,
    via_relation_name,
    who_columns,
)
from core.knowledge.sql import row_rules

_TYPES = {"string": "VARCHAR", "int": "INTEGER", "integer": "INTEGER"}


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _datatype(athena_type: str) -> str:
    kind = athena_type.lower()
    return _TYPES.get(kind, kind.upper())


def _relation(snapshot: KnowledgeSnapshot, table: TableKnowledge) -> list[str]:
    return [_quoted(relation_schema(snapshot)), _quoted(relation_name(table))]


def db_metadata(snapshot: KnowledgeSnapshot) -> dict[str, Any]:
    """The mapping's relations (each table's rows view, knowledge/ontop_rows.py) as Ontop
    reads them, with what is known of their keys."""
    tables = {t.id: t for t in mapped_tables(snapshot)}
    keys: dict[str, set[tuple[str, ...]]] = {}
    foreign: dict[str, list[dict[str, Any]]] = {}
    for join in mapped_joins(snapshot):
        parent = tables.get(join.parent_table)
        child = tables.get(join.child_table)
        if parent is None or child is None:
            continue
        # A key within one code group or one day is not a key of the table, and one is
        # declared only as measured on the whole parent: a wrong key changes answers.
        # Measured on the table, it holds on the rows its view keeps.
        if join.parent_conditions or parent.temporal_partition_keys or not join.parent_unique:
            continue
        key = tuple(p for _, p in join.pairs)
        keys.setdefault(parent.id, set()).add(key)
        # A foreign key only where every child row found its parent, and the parent's
        # view leaves out none of the rows (it has no rule): a child row whose parent
        # the view left out would be counted as joined.
        rules = row_rules(snapshot, parent)
        # Nor where the child reads who its rows are (who_columns): the join meets on
        # that, and its coverage was counted on the raw values.
        apart = any(read_as(child, c) != c for c, _ in join.pairs)
        if (
            (join.coverage or 0) >= 1.0
            and not rules.own
            and not rules.inherited
            and not apart
            # The rows relation includes historical partitions too. Complete coverage
            # of a filtered partition says nothing about those other child rows.
            and not (
                join.verification
                and (join.verification.child_sampled or join.verification.child_scope.strip())
            )
        ):
            foreign.setdefault(child.id, []).append(
                {
                    "name": join.id,
                    "from": {
                        "relation": _relation(snapshot, child),
                        "columns": [_quoted(c) for c, _ in join.pairs],
                    },
                    "to": {
                        "relation": _relation(snapshot, parent),
                        "columns": [_quoted(p) for p in key],
                    },
                }
            )

    def relation(table: TableKnowledge, name: list[str], own: bool) -> dict[str, Any]:
        return {
            "name": name,
            "columns": [
                *(
                    {"name": _quoted(c.name), "datatype": _datatype(c.type), "isNullable": True}
                    for c in table.columns
                ),
                # The key's parts as the IRI reads them: text, never NULL.
                *(
                    {"name": _quoted(n), "datatype": "VARCHAR", "isNullable": False}
                    for n, _ in key_columns(table)
                ),
                # The dates a join aligned by date meets, as text.
                *(
                    {"name": _quoted(n), "datatype": "VARCHAR", "isNullable": True}
                    for n, _ in day_columns(snapshot, table)
                ),
                # Who each row is, where an identifier is empty by group, as text.
                *(
                    {"name": _quoted(n), "datatype": "VARCHAR", "isNullable": True}
                    for n, _ in who_columns(table)
                ),
            ],
            "uniqueConstraints": [
                # The counted row key lets Ontop read one row once instead of joining it
                # to itself for each property.
                {
                    "name": f"{'.'.join(name)}:row",
                    "determinants": [_quoted(n) for n, _ in key_columns(table)],
                    "isPrimaryKey": True,
                },
                *(
                    {
                        "name": f"{table.id}:" + "+".join(key),
                        "determinants": [_quoted(c) for c in key],
                        "isPrimaryKey": False,
                    }
                    for key in (sorted(keys.get(table.id, ())) if own else [])
                ),
            ],
            "otherFunctionalDependencies": [],
            "foreignKeys": foreign.get(table.id, []) if own else [],
        }

    relations = [relation(t, _relation(snapshot, t), True) for t in tables.values()]
    # A dated table read on its newest partition: what a join into it not aligned by
    # date meets (knowledge/ontop_rows.py NEWEST).
    relations += [
        relation(t, [_quoted(relation_schema(snapshot)), _quoted(newest_relation_name(t))], False)
        for t in newest_tables(snapshot)
    ]
    # A parent the mapping cannot hold, as each join reads it: the join's key, measured
    # unique there (in its code group, on its day), is the key of the relation.
    for join in via_joins(snapshot):
        parent = snapshot.table(join.parent_table)
        day = via_day(join)
        key = [p for _, p in join.pairs] + ([day] if day else [])
        relations.append(
            {
                "name": [_quoted(relation_schema(snapshot)), _quoted(via_relation_name(join))],
                "columns": [
                    *(
                        {"name": _quoted(c.name), "datatype": _datatype(c.type), "isNullable": True}
                        for c in parent.columns
                    ),
                    *(
                        [{"name": _quoted(day), "datatype": "VARCHAR", "isNullable": True}]
                        if day
                        else []
                    ),
                ],
                "uniqueConstraints": [
                    {
                        "name": f"{join.id}:via",
                        "determinants": [_quoted(c) for c in key],
                        "isPrimaryKey": False,
                    }
                ],
                "otherFunctionalDependencies": [],
                "foreignKeys": [],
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
