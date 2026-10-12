"""Shapes of analysis: the ones the QuerySpec could not say, named in the model's own
words and gathered (one name for the names that mean one shape, so the ones met most
show), and the ones it should be able to say, asked of a project before its users do."""

import json
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from core.bedrock import READING_ANSWER_TOKENS
from core.query.tooluse import decoded
from core.untrusted import BLOCK

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "merge_shapes": ("api",),
    "write_probes": ("worker",),
}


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
        system=[{"text": SYSTEM}, BLOCK],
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
        inferenceConfig={"maxTokens": READING_ANSWER_TOKENS},
    )
    blocks = response["output"]["message"]["content"]
    tool = next((b["toolUse"] for b in blocks if "toolUse" in b), None)
    try:
        groups = ShapeGroups.model_validate(decoded(tool["input"]) if tool else {}).groups
    except ValidationError:
        groups = []
    named = {member: group.name for group in groups for member in group.members}
    return {s: named.get(s, s) for s in shapes}


# The shapes of analysis SQL says, each in general words: what a QuerySpec should be able
# to say. A probe asks, for each, a question of a project's own data that needs it.
SHAPES: list[tuple[str, str]] = [
    ("total", "a total or count broken down by one attribute"),
    ("trend", "a figure over time, by day, week or month, within a period"),
    ("period_over_period", "a figure against the period just before (this month against last)"),
    ("running_total", "a running total along time"),
    ("moving_average", "a moving average over the last few periods"),
    ("share", "each group's share of the total"),
    ("top_per_group", "the first few items within each group, by a figure"),
    ("rank_range", "the groups ranked from the n-th to the m-th"),
    ("distribution", "how many rows fall in each range of a number"),
    ("percentile", "a median or percentile of a number, by group"),
    ("has_rows_elsewhere", "subjects that have (or have not) rows in another table"),
    ("with_against_without", "a figure for subjects with rows elsewhere against those without"),
    ("per_subject_then_over", "a figure per subject first, then its average or median by group"),
    ("share_passing_line", "the share of subjects whose per-subject figure passes a line"),
    ("first_row_value", "subjects grouped by a value of their first (or last) row"),
    ("time_between", "the time from one date of each subject to another, aggregated"),
    ("cohort_window", "a figure within N days of each subject's own start, by start month"),
    ("around_an_event", "a figure in the N days before a date in another table against after"),
    ("during_periods", "rows falling within another table's start and end dates, by its columns"),
    (
        "ratio_across_tables",
        "a ratio of figures kept in two different tables, by a shared attribute",
    ),
    ("stored_against_counted", "groups where a stored count differs from the rows counted"),
    ("retention", "of the subjects active in one period, how many are active in the next"),
    ("funnel", "how many subjects reach each step of an ordered sequence of events"),
    ("gap_between_rows", "the time between each subject's consecutive rows, aggregated"),
    ("filled_calendar", "a daily figure with days that have no rows shown as zero"),
    ("distinct_running", "how many distinct subjects have appeared so far, along time"),
]

PROBE_SYSTEM = """You write test questions for a data question-answering system.
Answer only through the `record_probes` tool.

You get a catalog of a project's data (tables, columns, metrics) and a list of shapes of
analysis. For each shape, write one short business question in Korean that this data can
answer and that needs exactly that shape, in the words a business user would use (no
table or column names). When the data holds nothing that shape could ask, give no
question for it.
"""


class Probe(BaseModel):
    shape: str
    question: str = Field(default="", description="그 모양이 필요한 한국어 질문. 없으면 비움")


class Probes(BaseModel):
    probes: list[Probe]


def write_probes(catalog: dict[str, Any], client: Any, model_id: str) -> dict[str, str]:
    """shape -> a question of this data that needs it (shapes it cannot ask are left out).
    An answer out of shape (a misspelt key) is sent back once with why, as the answer paths
    send theirs; out of shape again, there are no probes."""
    schema = Probes.model_json_schema()
    schema.pop("title", None)
    payload = {"shapes": [{"shape": k, "means": d} for k, d in SHAPES], "catalog": catalog}
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": [{"text": json.dumps(payload, ensure_ascii=False)}]}
    ]
    found: list[Probe] = []
    for _ in range(2):
        response = client.converse(
            modelId=model_id,
            system=[{"text": PROBE_SYSTEM}, BLOCK],
            messages=messages,
            toolConfig={
                "tools": [
                    {
                        "toolSpec": {
                            "name": "record_probes",
                            "description": "Record the probes: probes at the top level.",
                            "inputSchema": {"json": schema},
                        }
                    }
                ],
                "toolChoice": {"tool": {"name": "record_probes"}},
            },
            inferenceConfig={"maxTokens": READING_ANSWER_TOKENS},
        )
        blocks = response["output"]["message"]["content"]
        tool = next((b["toolUse"] for b in blocks if "toolUse" in b), None)
        answer = decoded(tool["input"]) if tool else {}
        try:
            found = Probes.model_validate(answer).probes
        except ValidationError as error:
            messages = [
                *messages,
                {
                    "role": "assistant",
                    "content": [{"text": json.dumps(answer, ensure_ascii=False, default=str)}],
                },
                {
                    "role": "user",
                    "content": [
                        {
                            "text": f"이 답은 record_probes 도구의 형식에 맞지 않습니다: "
                            f"{str(error)[:2000]}\n고쳐서 다시 답하세요."
                        }
                    ],
                },
            ]
            continue
        break
    known = {k for k, _ in SHAPES}
    return {p.shape: p.question.strip() for p in found if p.shape in known and p.question.strip()}
