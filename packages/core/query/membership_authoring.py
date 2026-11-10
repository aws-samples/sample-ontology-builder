"""Opt-in authoring schema for the current-membership capability.

The ordinary writer keeps its existing schema and catalog. Enable this writer only
after every persisted-data reader and the rollback target support membership v1.
"""

from copy import deepcopy
from typing import Any

from core.knowledge.model import KnowledgeSnapshot
from core.query.spec import Membership, QuerySpec

RULES = """MEMBERSHIP CLASSIFICATION v1:
- To group distinct fact keys through F -> ... -> E <- B -> C, use the explicit
  dimension.membership operation, not a backwards via.
- Only one COUNT DISTINCT of the fact table's entire verified single-column key,
  grouped by C's verified canonical key, is supported. Use the supplied key metadata.
  All participating tables must be unpartitioned and on the same source.
- entity is E's canonical key and the ordered F-to-E join IDs. bridge.table is B;
  bridge.entity_join and bridge.category_join are the exact B-to-E and B-to-C IDs.
  Never guess IDs or choose a role by coverage. Ask back when the role is ambiguous.
- Always set version=1, null_policy="keep", and the intended time_basis explicitly.
  time_basis="current" means memberships when this query executes, including when
  the fact rows are from an earlier period. Unclassified facts are kept separately.
- The fact-event period and the membership time basis are independent. For a stated
  fact-event period, set time_sense="period". When writing period, include any date
  column named in the question in period.column, even when it is the only date column.
  An earlier fact period does not change an explicitly requested current membership.
- A fact can belong to multiple categories. Group counts must not be summed into an
  overall distinct count. SUM, AVG, ratios, additional axes, offset, windows and
  derived measures are not supported by this operation.
- For an unsupported membership operation, set answerable=false and
  unsupported="membership.unsupported". Do not omit the declaration and substitute
  an ordinary join or a different aggregate.
- If the question explicitly requests an unregistered or unverified membership
  relationship and forbids substituting another supplied membership relationship,
  set answerable=false and unsupported="membership.unsupported", without a term
  clarification or substitute relationship. This takes precedence over the general
  unknown-term clarification rule. Keep asking when choosing among existing verified
  relationships is ambiguous, and for ordinary unknown words outside this refusal case.
- Event-time or historical membership is not supported. Never substitute current
  membership. If you can express the requested membership, set time_basis="event_time"
  so it is explicitly refused. Otherwise set answerable=false and
  unsupported="membership.event_time". Explain that membership history is missing.
"""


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
