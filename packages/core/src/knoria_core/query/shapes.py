"""Shapes the QuerySpec could not say, named in the model's own words, gathered: one
name for the names that mean one shape, so the ones met most show."""

import json
from typing import Any

from pydantic import BaseModel, Field, ValidationError

SYSTEM = """You gather names of calculation shapes a query language could not express.
Answer only through the `record_groups` tool.

Names that mean the same calculation go in one group, under one short, general Korean
name for it (a few words, no table, column or business words). Every given name is in
exactly one group; a name unlike the others is a group of its own.
"""


class ShapeGroup(BaseModel):
    name: str = Field(description="이 모양의 짧고 일반적인 이름")
    members: list[str] = Field(description="이 그룹에 든 원래 이름들, 주어진 그대로")


class ShapeGroups(BaseModel):
    groups: list[ShapeGroup]


def merge_shapes(shapes: list[str], client: Any, model_id: str) -> dict[str, str]:
    """Each shape -> the name of its group. A shape the model leaves out keeps its own."""
    if len(shapes) < 2:
        return {s: s for s in shapes}
    schema = ShapeGroups.model_json_schema()
    schema.pop("title", None)
    response = client.converse(
        modelId=model_id,
        system=[{"text": SYSTEM}],
        messages=[{"role": "user", "content": [{"text": json.dumps(shapes, ensure_ascii=False)}]}],
        toolConfig={
            "tools": [
                {
                    "toolSpec": {
                        "name": "record_groups",
                        "description": "Record the groups: groups at the top level.",
                        "inputSchema": {"json": schema},
                    }
                }
            ],
            "toolChoice": {"tool": {"name": "record_groups"}},
        },
        inferenceConfig={"maxTokens": 2000},
    )
    blocks = response["output"]["message"]["content"]
    tool = next((b["toolUse"] for b in blocks if "toolUse" in b), None)
    try:
        groups = ShapeGroups.model_validate(tool["input"] if tool else {}).groups
    except ValidationError:
        groups = []
    named = {member: group.name for group in groups for member in group.members}
    return {s: named.get(s, s) for s in shapes}
