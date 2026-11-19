"""Opt-in authoring schema for the current-membership capability.

The ordinary writer keeps its existing schema and catalog. Enable this writer only
after every persisted-data reader and the rollback target support membership v1.
"""

from copy import deepcopy
from typing import Any

from core.knowledge.model import KnowledgeSnapshot
from core.prompts import text
from core.query.spec import Membership, QuerySpec


def rules() -> str:
    return text("query/membership/rules")


def schema() -> dict[str, Any]:
    """Expose the existing reader field only on the top-level v1 dimension."""
    schema = QuerySpec.model_json_schema()
    member = Membership.model_json_schema()
    schema["$defs"].update(member.pop("$defs", {}))
    schema["$defs"]["Membership"] = member
    dimension = deepcopy(schema["$defs"]["Dimension"])
    dimension["properties"]["membership"] = {
        "anyOf": [{"$ref": "#/$defs/Membership"}, {"type": "null"}],
        "default": None,
        "description": "Explicit current-membership classification through a bridge table.",
    }
    schema["$defs"]["MembershipDimension"] = dimension
    schema["properties"]["dimensions"]["items"] = {"$ref": "#/$defs/MembershipDimension"}
    return schema


def annotate(catalog: dict[str, Any], snapshot: KnowledgeSnapshot) -> dict[str, Any]:
    """Add key facts for visible columns; these are hints, never binding approval."""
    tables = {table.id: table for table in snapshot.tables}
    shown = []
    for item in catalog["tables"]:
        table = tables[item["id"]]
        visible = {column["name"] for column in item["columns"]}
        key = table.key_columns
        identity = (
            {"columns": key, "verified": table.key_verified}
            if key and set(key) <= visible
            else None
        )
        shown.append(
            {
                **item,
                "membership_key": identity,
                "partitioned": bool(
                    table.temporal_partition_keys
                    or table.latest_partition
                    or table.earliest_partition
                    or any(column.partition_key for column in table.columns)
                ),
            }
        )
    return {**catalog, "tables": shown}
