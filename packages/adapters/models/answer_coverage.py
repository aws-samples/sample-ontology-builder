"""A bounded coverage check for procedures, mixed requests and unfinished calculations."""

import json
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from application.questions import cost_metrics
from application.questions.agent_words import RESULT
from application.questions.answer_grounding import quoted_by_results, references
from core import prompts
from core.bedrock import tokens_of, usd
from core.query.context import converse_within
from core.untrusted import BLOCK

REVIEW_TOKENS = 3_000


# A request the answer does not complete. (Said here, not in a docstring: the schema is sent.)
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
    status: Literal["missing", "uncertain"]
    references: list[str] = Field(default=[], max_length=12)
    reason: str = Field(default="", max_length=500)


# Every request by a few of its words, then those alone the answer leaves open. One an answer
# completes is said in five tokens, not in a hundred: a question of ten requests was cut off at
# 1,500 each time it was reviewed, 13 s after its answer (2026-12-31).
class Coverage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    asked: list[Annotated[str, Field(min_length=1, max_length=400)]] = Field(
        min_length=1,
        max_length=40,
        description=(
            "Every separate request of the person's question, in its order, each by a few of "
            "its own words, copied exactly"
        ),
    )
    open: list[Requirement] = Field(
        default=[],
        max_length=12,
        description="Those of them the answer does not complete. Nothing of one it completes",
    )


def _plain(text: str) -> str:
    """Text compared as words alone: case, spacing and punctuation set aside."""
    return "".join(ch for ch in text.casefold() if ch.isalnum())


def from_question(question: str, asked: str) -> bool:
    """Whether a requirement is the person's: its quoted words are in their question.
    A caveat, assumption or suggestion of the answer is never a request of theirs."""
    words = _plain(asked)
    return bool(words) and words in _plain(question)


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


# The final-answer tools whose input says whether the person asks for a procedure
# (agent_models.BeginAnswerInput, answer_grounding.GroundedAnswer: procedure_asked).
FINAL_CALLS = frozenset({"begin_answer", "compose_answer"})


def procedure_asked(turn: Any) -> bool:
    """Whether the agent, finishing its answer, said the person asks for a procedure (its
    steps, their order, its prerequisites): read by the model that read the question, in
    any language, never by its words here. An answer from documents that ended without a
    final-answer tool said nothing of it: not known, so checked as one."""
    finals = [call for call in turn.calls if call.name in FINAL_CALLS]
    if not finals:
        return bool(getattr(turn, "source_revisions", None))
    return any((getattr(call, "arguments", None) or {}).get("procedure_asked") for call in finals)


def read_beside(turn: Any, *, unwritten: bool = False) -> bool:
    """Whether the turn read something beside its calculations: the project's knowledge, or
    a document it looked up (or the turn it continues did), or one its answer cites. Not a
    document pinned alone: one an earlier turn of the conversation read, which this answer
    says nothing of, or one a calculation's own result quotes, which is the calculation's
    evidence (the host reads it as a section cites it, _read_quoted). A count naming the
    document its values are described in was checked as two requests: a model call more,
    2 s of 18 (2026-12-23). Of an answer still `unwritten`, any document pinned is one it
    may cite."""
    from application.questions.agent_loop import tool_phase

    if getattr(turn, "graph_references", None):
        return True
    pinned = set(getattr(turn, "source_revisions", None) or {})
    if not pinned:
        return False
    if (
        unwritten
        or getattr(turn, "continuation_of", "")
        or any(tool_phase(call.name) == "documents" for call in turn.calls)
    ):
        return True
    cited = {
        reference.get("id")
        for section in getattr(turn, "answer_sections", None) or []
        for reference in section.get("references") or []
    } & pinned
    return bool(cited) and not cited <= set(quoted_by_results(turn))


def needed(turn: Any, *, unwritten: bool = False) -> bool:
    """Whether the answer's coverage of the person's requests is checked: a procedure
    asked (procedure_asked); what was read (a document, the project's knowledge) answered
    beside calculations (read_beside); or a calculation that planned, split, assumed or
    failed what it was asked. Decided by what the turn did and its model said, never by the
    question's words. Asked of an answer still `unwritten`, whether it may come to be: its
    sections are shown as they are written only where none of what it may say leads to a
    check, whose repair would rewrite what was shown."""
    read = read_beside(turn, unwritten=unwritten)
    calculations = [
        call
        for call in turn.calls
        if call.question_id or call.name in {"ask", "reply", "get_question"}
    ]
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
    mixed = read and bool(calculations)
    return bool(
        procedure_asked(turn)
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
    # The answer is no evidence of itself: what its final call returned is the answer again,
    # and a part cut from it since would be read there.
    finals = {call.id for call in turn.calls if call.name in FINAL_CALLS}
    for message in reversed(turn.messages):
        for block in message.get("content", []):
            result = block.get("toolResult")
            if not result or result.get("toolUseId") in finals:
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
            {"text": prompts.text("question/answer-coverage/system")},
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
        inferenceConfig={"maxTokens": REVIEW_TOKENS},
    )
    tokens = tokens_of(response.get("usage", {}))
    if metered:
        cost_metrics.spent(tokens, model_id, "answer_coverage")
    tool: dict[str, Any] = next(
        (b["toolUse"] for b in response["output"]["message"]["content"] if "toolUse" in b), {}
    )
    result = Coverage.model_validate(tool.get("input"))
    if any(id not in known for item in result.open for id in item.references):
        raise ValueError("Coverage cites an unknown reference")
    # Only the person's requests are covered (from_question); none left: no judgement.
    said = person_words(turn)
    left_open = [item for item in result.open if from_question(said, item.asked)]
    asked = [words for words in result.asked if from_question(said, words)]
    if not asked and not left_open:
        return {"tokens": tokens, "usd": usd(tokens, model_id)}
    states = {item.status for item in left_open}
    named = {_plain(item.asked) for item in left_open}
    return {
        "state": "partial"
        if "missing" in states
        else "unverified"
        if "uncertain" in states
        else "complete",
        "requirements": [
            *(item.model_dump(mode="json") for item in left_open),
            *(
                {"asked": words, "requested": words, "status": "complete"}
                for words in asked
                if _plain(words) not in named
            ),
        ],
        "tokens": tokens,
        "usd": usd(tokens, model_id),
    }
