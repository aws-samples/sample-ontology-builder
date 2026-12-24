"""Move typed references, never strings in definitions, SQL, codes or original evidence."""

import json
from typing import Any

from pydantic import BaseModel, TypeAdapter

from core.knowledge.edit import (
    Change,
    CodeSetAttach,
    CodeSetDetach,
    FamilyPartitioned,
    FormSet,
)
from core.knowledge.identifiers import binding_key
from core.knowledge.model import (
    STORED,
    CodeDomain,
    CodeSet,
    ConceptRelation,
    FamilyPartition,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    SameRows,
    SharedAxis,
    TableKnowledge,
)
from core.sources.value_semantics import ValueDecision

TABLE_FIELDS = {"table", "child_table", "parent_table", "other_table", "root_table"}
MEMBER_FIELDS = {
    "metric": "metric",
    "divide_by": "metric",
    "smaller": "metric",
    "decided": "metric",
    "join": "join",
    "code_domain": "code_domain",
    "code_set": "code_set",
}
MEMBER_TYPES = {
    MetricKnowledge: "metric",
    JoinKnowledge: "join",
    CodeDomain: "code_domain",
    CodeSet: "code_set",
    SharedAxis: "shared_axis",
}


def current_change(snapshot: KnowledgeSnapshot, change: Change) -> Change:
    if not snapshot.table_aliases:
        return change
    return remap_references(change, snapshot.table_aliases)


def remap_references(
    model: BaseModel,
    tables: dict[str, str],
    members: dict[str, dict[str, str]] | None = None,
) -> Any:
    members = members or {}
    if not tables and not members:
        # Nothing to rename: the model as it is, not a copy of every node of it (a whole
        # snapshot's copy took 650 MB and 8 s of a publish's last minutes).
        return model

    def column(value: str) -> str:
        parts = value.split(".")
        for index in range(len(parts) - 1, 0, -1):
            table = ".".join(parts[:index])
            if table in tables:
                return f"{tables[table]}.{'.'.join(parts[index:])}"
        return value

    def walk(value: Any) -> Any:
        if isinstance(value, list):
            return [walk(item) for item in value]
        if isinstance(value, tuple):
            return tuple(walk(item) for item in value)
        if not isinstance(value, BaseModel):
            return value
        updates: dict[str, Any] = {}
        kind = next(
            (name for model_type, name in MEMBER_TYPES.items() if isinstance(value, model_type)),
            "",
        )
        for field in type(value).model_fields:
            item = getattr(value, field)
            if field in TABLE_FIELDS and isinstance(item, str):
                updates[field] = tables.get(item, item)
            elif (
                field == "tables"
                and isinstance(item, list)
                and all(isinstance(i, str) for i in item)
            ):
                updates[field] = [tables.get(i, i) for i in item]
            elif field == "id" and isinstance(value, TableKnowledge):
                updates[field] = tables.get(item, item)
            elif field == "id" and kind:
                updates[field] = members.get(kind, {}).get(item, item)
            elif field == "id" and isinstance(value, FormSet) and value.target == "table":
                updates[field] = tables.get(item, item)
            elif field == "id" and isinstance(value, FormSet) and value.target == "column":
                updates[field] = column(item)
            elif field in MEMBER_FIELDS and isinstance(item, str):
                updates[field] = members.get(MEMBER_FIELDS[field], {}).get(item, item)
            elif field == "paths" and isinstance(value, SameRows):
                joins = members.get("join", {})
                updates[field] = [[joins.get(i, i) for i in path] for path in item]
            elif field == "metrics" and isinstance(item, tuple):
                updates[field] = tuple(members.get("metric", {}).get(i, i) for i in item)
            elif field == "identifiers" or (
                field == "members" and isinstance(value, ValueDecision)
            ):
                updates[field] = [column(i) for i in item]
            elif field == "members" and isinstance(value, FamilyPartition | FamilyPartitioned):
                # A family's members are tables: a family read under its tables' old ids is
                # no family of the snapshot (partitions.family_of), and is never read.
                updates[field] = [tables.get(i, i) for i in item]
            elif field in {"held", "ranges"} and isinstance(value, FamilyPartition):
                updates[field] = {tables.get(k, k): v for k, v in item.items()}
            elif field == "whole" and isinstance(value, FamilyPartition):
                updates[field] = {
                    k: {tables.get(t, t): n for t, n in v.items()} if isinstance(v, dict) else v
                    for k, v in item.items()
                }
            elif field == "column" and isinstance(value, CodeSetAttach | CodeSetDetach):
                updates[field] = column(item)
            elif field == "columns" and isinstance(value, CodeSet):
                updates[field] = [column(ref) for ref in item]
            elif field == "edits" and isinstance(value, KnowledgeSnapshot):
                updates[field] = [
                    walk(TypeAdapter(Change).validate_python(edit, context=STORED)).model_dump(
                        mode="json",
                        exclude_unset=True,
                    )
                    for edit in item
                ]
            elif field == "identity_scopes" and isinstance(value, KnowledgeSnapshot):
                scopes = {}
                for key, scope in item.items():
                    concept, table, columns = json.loads(key)
                    scopes[binding_key(concept, tables.get(table, table), columns)] = scope
                updates[field] = scopes
            elif field == "table_aliases" and isinstance(value, KnowledgeSnapshot):
                updates[field] = {old: tables.get(new, new) for old, new in item.items()}
            else:
                updates[field] = walk(item)
        updated = value.model_copy(update=updates, deep=True)
        if isinstance(updated, ConceptRelation):
            updated = updated.model_copy(
                update={
                    "id": (
                        f"{updated.subject}>{updated.object}:{updated.table}.{'+'.join(updated.columns)}"
                    )
                }
            )
        return updated

    return walk(model)
