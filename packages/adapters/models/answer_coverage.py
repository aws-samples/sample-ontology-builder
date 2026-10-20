"""A bounded coverage check for procedures, mixed requests and unfinished calculations."""

import json
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from application.questions import cost_metrics
from application.questions.answer_grounding import references
from core.bedrock import tokens_of, usd
from core.query.context import converse_within
from core.untrusted import BLOCK

RUNS_AS = {"review_coverage": ("api", "answerer", "worker")}


class Requirement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requested: str = Field(min_length=1, max_length=300)
    kind: Literal["quantity", "scope", "explanation", "procedure", "list"]
    status: Literal["complete", "missing", "uncertain"]
    references: list[str] = Field(default=[], max_length=12)
    reason: str = Field(default="", max_length=500)


class Coverage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requirements: list[Requirement] = Field(min_length=1, max_length=12)


def needed(turn: Any) -> bool:
    question = turn.question.casefold()
    procedure = re.search(
        r"절차|방법|단계|사전\s*조건|준비(?:\s*해야|\s*사항|\s*요건|\s*조건)?|"
        r"필수\s*(?:조건|요건)|선행\s*조건|prerequisite|precondition|"
        r"prepar(?:e|ation)|requirements?\s+(?:before|for)|"
        r"procedure|steps|how (?:do|does|can|to)|手順|方法|前提条件|事前|準備",
        question,
    )
    explanation = re.search(r"의미|설명|뜻|explain|meaning|definition|意味|説明", question)
    calculations = [
        call
        for call in turn.calls
        if call.question_id or call.name in {"ask", "reply", "get_question"}
    ]
    mixed = bool(explanation and calculations)
    unfinished = any(call.status == "failed" for call in calculations)
    split_missing = False
    by_id = {call.id: call for call in turn.calls}
    for message in turn.messages:
        for block in message.get("content", []):
            result = block.get("toolResult", {})
            call = by_id.get(result.get("toolUseId"))
            if call is None or call.name not in {"ask", "reply", "get_question"}:
                continue
            for content in result.get("content", []):
                text = str(content.get("text", ""))
                try:
                    value = json.loads(
                        text.removeprefix("<untrusted_tool_result>").removesuffix(
                            "</untrusted_tool_result>"
                        )
                    )
                except ValueError:
                    continue
                if isinstance(value, dict) and value.get("status") == "split":
                    parts = value.get("part_results", [])
                    split_missing |= not parts or any(
                        part.get("status") != "answered" for part in parts
                    )
                if isinstance(value, dict) and value.get("status") in {
                    "failed",
                    "cancelled",
                    "not_answerable",
                }:
                    unfinished = True
    return bool(procedure or mixed or split_missing or (len(calculations) > 1 and unfinished))


def review_coverage(
    client: Any, model_id: str, turn: Any, *, metered: bool = True
) -> dict[str, Any]:
    known = references(turn)
    evidence = []
    left = 16000
    for message in reversed(turn.messages):
        for block in message.get("content", []):
            result = block.get("toolResult")
            if not result:
                continue
            text = "\n".join(str(c.get("text", "")) for c in result.get("content", []))
            size = min(4000, left)
            if size <= 0:
                break
            evidence.append({"result": text[:size], "partial": len(text) > size})
            left -= min(len(text), size)
    payload = {
        "question": turn.question,
        "answer": turn.text,
        "reference_day": str(getattr(turn, "reference_day", "")),
        "knowledge_version": turn.knowledge_version,
        "references": list(known.values()),
        "evidence": list(reversed(evidence)),
        "calculations": [
            {
                "id": call.question_id,
                "question": call.arguments.get("question"),
                "status": call.status,
            }
            for call in turn.calls
            if call.question_id
        ],
    }
    response = converse_within(
        client,
        "answer.coverage",
        modelId=model_id,
        system=[
            BLOCK,
            {
                "text": (
                    "Check whether the answer fulfills every part of the ORIGINAL question, not "
                    "whether it contains related words. Separate quantities, requested scopes, "
                    "explanations and procedures, including conditional prerequisites. "
                    "A successful "
                    "last calculation does not complete earlier missing requirements. A corrected "
                    "successful calculation may supersede an earlier failure for the "
                    "SAME requirement. Related procedures are not interchangeable: check "
                    "the exact entity, action and precondition requested. "
                    "Do not invent requirements or facts or use an unavailable gold answer. "
                    "Use only host reference IDs. Source descriptions do not approve "
                    "calculation rules. If evidence is partial or cannot establish "
                    "completion, mark uncertain, not complete. "
                    "Report concise requirements in the user's language."
                )
            },
        ],
        messages=[{"role": "user", "content": [{"text": json.dumps(payload, ensure_ascii=False)}]}],
        toolConfig={
            "tools": [
                {
                    "toolSpec": {
                        "name": "record_answer_coverage",
                        "description": "Record requirement coverage",
                        "inputSchema": {"json": Coverage.model_json_schema()},
                    }
                }
            ],
            "toolChoice": {"tool": {"name": "record_answer_coverage"}},
        },
        inferenceConfig={"maxTokens": 1500},
    )
    tokens = tokens_of(response.get("usage", {}))
    if metered:
        cost_metrics.spent(tokens, model_id, "answer_coverage")
    tool: dict[str, Any] = next(
        (b["toolUse"] for b in response["output"]["message"]["content"] if "toolUse" in b), {}
    )
    result = Coverage.model_validate(tool.get("input"))
    if any(id not in known for item in result.requirements for id in item.references):
        raise ValueError("Coverage cites an unknown reference")
    for item in result.requirements:
        if item.status == "complete" and not item.references:
            item.status = "uncertain"
            item.reason = "Completion has no observed evidence reference."
    states = {item.status for item in result.requirements}
    return {
        "state": "partial"
        if "missing" in states
        else "unverified"
        if "uncertain" in states
        else "complete",
        "requirements": [item.model_dump(mode="json") for item in result.requirements],
        "tokens": tokens,
        "usd": usd(tokens, model_id),
    }
