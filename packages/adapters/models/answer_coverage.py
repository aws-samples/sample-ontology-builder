"""A bounded coverage check for procedures, mixed requests and unfinished calculations."""

import json
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from application.questions import cost_metrics
from application.questions.agent_words import RESULT
from application.questions.answer_grounding import references
from core.bedrock import tokens_of, usd
from core.query.context import converse_within
from core.untrusted import BLOCK


class Requirement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    asked: str = Field(
        min_length=1,
        max_length=300,
        description=(
            "The words of the person's question this request comes from, copied exactly. "
            "Never words from the answer"
        ),
    )
    requested: str = Field(min_length=1, max_length=300)
    kind: Literal["quantity", "scope", "explanation", "procedure", "list"]
    status: Literal["complete", "missing", "uncertain"]
    references: list[str] = Field(default=[], max_length=12)
    reason: str = Field(default="", max_length=500)


class Coverage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requirements: list[Requirement] = Field(min_length=1, max_length=12)


def _plain(text: str) -> str:
    """Text compared as words alone: case, spacing and punctuation set aside."""
    return "".join(ch for ch in text.casefold() if ch.isalnum())


def from_question(question: str, item: Requirement) -> bool:
    """Whether a requirement is the person's: its quoted words are in their question.
    A caveat, assumption or suggestion of the answer is never a request of theirs."""
    asked = _plain(item.asked)
    return bool(asked) and asked in _plain(question)


def person_words(turn: Any) -> str:
    """What the person said in this turn: the question, and their answer to an ask-back
    when the turn continues from one (agent_loop inserts it as `user_clarification`)."""
    said = [str(turn.question)]
    first = turn.messages[0] if turn.messages else {}
    for block in first.get("content", []) if first.get("role") == "user" else []:
        matched = RESULT.match(str(block.get("text", "")))
        if not matched:
            continue
        try:
            value = json.loads(matched.group(1))
        except ValueError:
            continue
        if isinstance(value, dict) and isinstance(value.get("user_clarification"), dict):
            said.extend(str(v) for v in value["user_clarification"].values())
    return "\n".join(said)


def planned_work(result: Any) -> dict[str, list[str]]:
    """The figures a data result says were planned together and not answered, and those
    an answer says it could not compute (the MCP view's planned_figures and
    figures_not_computed), its split parts' too: the work a later answer still owes."""
    found: dict[str, list[str]] = {}
    if not isinstance(result, dict):
        return found
    for item in [result, *(result.get("part_results") or [])]:
        if not isinstance(item, dict):
            continue
        for key in ("planned_figures", "figures_not_computed", "services_not_read"):
            values = [str(v) for v in item.get(key) or [] if v]
            if values:
                found.setdefault(key, []).extend(values)
    return found


# A procedure is asked in procedure words: "절차", "하는 방법", "어떻게 … 하나요",
# "단계별로", an ordinal step, prerequisites. A word for steps alone names levels as
# often ("금액별 승인 단계": the approval tiers; "approval steps by amount"), and
# "방법별" / "方法別" is a breakdown by a column, so neither is one.
PROCEDURE = re.compile(
    r"절차|방법(?!\s*별)|어떻게\s*(?:\S+\s*)?(?:하|해|합)|"
    r"단계\s*별|\d+\s*단계|(?:첫|두|세|네|다음|이전|마지막)\s*(?:번째\s*)?단계|"
    r"단계를\s*(?:밟|거)|"
    r"사전\s*조건|준비\s*(?:해야|할|사항|요건|조건|물)|필수\s*(?:조건|요건)|선행\s*조건|"
    r"prerequisite|precondition|prepar(?:e|ation)|requirements?\s+(?:before|for)|"
    r"procedure|step[\s-]+by[\s-]+step|steps?\s+to\s+\w+|steps?\s+for\s+\w+ing\b|"
    r"(?:what|which)\s+steps\b|(?:first|next|last|final)\s+step\b|step\s+\d|"
    r"how\s+(?:do|does|can|should|to)\b|"
    r"手順|方法(?!別)|どうやって|(?:する|れる)には|前提条件|事前に|準備"
)


def needed(turn: Any) -> bool:
    question = turn.question.casefold()
    procedure = PROCEDURE.search(question)
    explanation = re.search(r"의미|설명|뜻|explain|meaning|definition|意味|説明", question)
    calculations = [
        call
        for call in turn.calls
        if call.question_id or call.name in {"ask", "reply", "get_question"}
    ]
    mixed = bool(explanation and calculations)
    unfinished = any(call.status == "failed" for call in calculations)
    split_missing = False
    assumed = False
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
                if isinstance(value, dict) and value.get("services_not_read"):
                    # One service of several counted for a person who named none.
                    assumed = True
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
    # A calculation that planned figures it did not answer, or answered some and named
    # the others not computed: whether a later answer computed them all is checked.
    owed = any(planned_work(getattr(call, "result", None)) for call in calculations)
    return bool(
        procedure
        or mixed
        or split_missing
        or owed
        or assumed
        or (len(calculations) > 1 and unfinished)
    )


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
                **planned_work(getattr(call, "result", None)),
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
                    "Take requirements from the person's question alone, and quote in asked the "
                    "exact words of the question each comes from. The answer's own caveats, "
                    "stated assumptions, limits, open points and suggested follow-ups are never "
                    "requirements: do not add one to confirm an interpretation the answer made. "
                    "A part answered from evidence for what the person named, under a reading "
                    "the answer states openly, is complete: its own caveat does not lower it. "
                    "Whether that reading is right is correctness, which is checked elsewhere. "
                    "A calculation listed with planned_figures planned those figures together: "
                    "each is a quantity requirement of its own, complete only when a result "
                    "computes that figure; figures_not_computed were not computed. "
                    "A calculation listed with services_not_read counted one service for a "
                    "person who named none: the scope requirement is complete only when the "
                    "answer gives the figure of each listed service too, or asks which "
                    "service is meant. "
                    "A forecast the person asked for is complete when the answer gives a "
                    "simple baseline estimate from a figure a calculation returned for a "
                    "completed period, with the period, the method and the assumption said: "
                    "the estimate is the answer's own arithmetic on that figure, not a "
                    "calculation the engine had to compute. "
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
    # Only the person's requests are covered (from_question); none left: no judgement.
    said = person_words(turn)
    result.requirements = [item for item in result.requirements if from_question(said, item)]
    if not result.requirements:
        return {"tokens": tokens, "usd": usd(tokens, model_id)}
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
