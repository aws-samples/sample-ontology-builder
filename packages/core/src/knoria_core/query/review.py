"""A second reading of an answer the QuerySpec gave: does what the SQL computes answer
the question? A spec can be filled so that it compiles and runs and yet computes another
thing (each purchase's amount where each player's total was asked); such an answer looks
answered and would never reach a later path. The reader names what differs, or lets it
be: when unsure, it answers. It never blocks an answer by failing itself.
"""

import json
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from knoria_core.query.spec import QuerySpec

SYSTEM = """You check whether a computed answer answers a business question.
Answer only through the `record_review` tool.

You get the question, how it was read (the measures and how each is computed, the
breakdown, the conditions, the period), the SQL that ran and the first rows it returned.

Say it does not answer only when you can name what the SQL computes that differs from
what the question asks: another grain (per row where per subject was asked, or the
reverse), a condition the question states that the SQL does not hold (or one it adds),
another period, another figure (a count or total where a ratio, share or rate was
asked, or the reverse; a count where a sum was asked), a breakdown missing or extra.
An answer whose notes say the reader must still compute the figure asked from it does
not answer. Rows the knowledge's own rules leave out (excluded rows) are not a
difference. Do not judge the data's values, naming, rounding, ordering or style; a
reasonable reading of an open question answers it. When unsure, it answers.
"""


class Review(BaseModel):
    answers: bool = Field(description="SQL이 질문이 묻는 것을 계산하면 true")
    problem: str = Field(
        default="", description="답하지 않을 때: SQL이 계산하는 것과 질문이 묻는 것의 차이 (한국어)"
    )


def _tool() -> dict[str, Any]:
    schema = Review.model_json_schema()
    schema.pop("title", None)
    return {
        "toolSpec": {
            "name": "record_review",
            "description": "Record the review: answers and problem at the top level.",
            "inputSchema": {"json": schema},
        }
    }


def review(
    question: str,
    spec: QuerySpec,
    sql: str,
    notes: list[str],
    columns: list[str],
    rows: list[list[str | None]],
    *,
    client: Any,
    model_id: str,
) -> tuple[Review, dict[str, int]]:
    read = spec.model_dump(
        mode="json",
        exclude_defaults=True,
        exclude={"answerable", "used_terms", "assumed_terms", "clarify", "unsupported"},
    )
    payload = {
        "question": question,
        "read_as": read,
        "notes": notes,
        "sql": sql,
        "columns": columns,
        "first_rows": rows[:5],
    }
    try:
        response = client.converse(
            modelId=model_id,
            system=[{"text": SYSTEM}],
            messages=[
                {"role": "user", "content": [{"text": json.dumps(payload, ensure_ascii=False)}]}
            ],
            toolConfig={"tools": [_tool()], "toolChoice": {"tool": {"name": "record_review"}}},
            inferenceConfig={"maxTokens": 600},
        )
    except Exception:  # a reader that fails lets the answer be
        return Review(answers=True), {}
    usage = response.get("usage", {})
    tokens = {
        "input": usage.get("inputTokens", 0),
        "cached": usage.get("cacheReadInputTokens", 0),
        "output": usage.get("outputTokens", 0),
    }
    blocks = response.get("output", {}).get("message", {}).get("content", [])
    tool = next((b["toolUse"] for b in blocks if "toolUse" in b), None)
    try:
        found = Review.model_validate(tool["input"] if tool else {})
    except ValidationError:
        return Review(answers=True), tokens
    if not found.answers and not found.problem.strip():
        # A doubt that names nothing is not one.
        return Review(answers=True), tokens
    return found, tokens
