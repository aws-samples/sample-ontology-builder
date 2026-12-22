"""A section may cite what the turn's data results brought with them: a document one of them
quotes, which the host reads then, so its access and revision are checked as for a document
the model read; and a part of a split question, whose own result came with it."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from mcp_contract.agent import QUOTED_READS, ModelTools
from mcp_contract.client import McpCallError

from application.questions.agent_context import compacted
from application.questions.agent_models import AgentTurn, ToolCall
from application.questions.agent_words import untrusted
from application.questions.answer_grounding import GroundedAnswer
from application.questions.question_store import AnsweredScope

EVIDENCE: dict[str, Any] = {
    "document_id": {"type": "string"},
    "segment_index": {"type": "integer"},
}


class Client:
    """The shared document tool: it returns the passage, or refuses this reader."""

    def __init__(self, refused: int = 0) -> None:
        self.refused, self.calls = refused, []

    async def call(self, name: str, **args: Any) -> dict[str, Any]:
        self.calls.append((name, args))
        if self.refused:
            raise McpCallError(self.refused, "문서를 찾을 수 없습니다.")
        return {
            "document": {
                "id": args["document_id"],
                "name": "guide.md",
                "analysis_version": 4,
                "source_revision": "r1",
            },
            "location": {"index": args["segment_index"]},
            "text": "A kind is one of A or B.",
        }


def composed(result: dict[str, Any], cites: list[str], *, asked=("figure",), refused: int = 0):
    """What composing an answer gives, after the turn's data question returned `result`."""
    now = datetime.now(UTC)
    turn = AgentTurn(
        id="turn",
        project_id="project",
        user="reader",
        request_id="quoted-documents-01",
        conversation_id="conversation",
        question="How many of each kind?",
        model_id="test",
        created_at=now,
        deadline=now + timedelta(minutes=1),
        scope=AnsweredScope(),
        question_ids=list(asked),
        calls=[ToolCall(id="ask", name="ask", arguments={}, question_id="figure")],
    )
    turn.calls[0].status = "completed"
    said = {"toolResult": {"toolUseId": "ask", "content": [{"text": untrusted(result)}]}}
    body = {
        "sections": [
            {"text": "A is 3 and B is 2.", "references": ["figure"]},
            *({"text": "The guide names the kinds.", "references": [c]} for c in cites),
        ]
    }
    turn.messages = [
        {"role": "user", "content": [said]},
        {"role": "assistant", "content": [{"toolUse": {"toolUseId": "c", "name": "x"}}]},
    ]
    client = Client(refused)

    async def nothing(_: AgentTurn) -> None:
        return None

    tools = ModelTools(client, lambda _: None, nothing, nothing)  # type: ignore[arg-type]
    schemas = {
        "compose_answer": GroundedAnswer.model_json_schema(),
        "get_document_evidence": {"type": "object", "properties": EVIDENCE},
    }
    tools._specs = {n: {"toolSpec": {"inputSchema": {"json": s}}} for n, s in schemas.items()}
    call = ToolCall(id="c", name="compose_answer", arguments=body)
    return asyncio.run(tools.execute(turn, call)), turn, client


def answered(*documents: str, question: str = "figure") -> dict[str, Any]:
    quoted = [{"document_id": d, "segment": i + 5, "text": "…"} for i, d in enumerate(documents)]
    return {"question_id": question, "status": "answered", "evidence": quoted}


def test_a_document_the_result_quotes_is_read_as_its_section_cites_it():
    result, turn, client = composed(answered("guide"), ["guide"])
    assert result["status"] == "grounded_answer"
    # Source-based, never under the calculation's label.
    assert [s["kinds"] for s in result["sections"]] == [["calculation"], ["source"]]
    assert client.calls == [("get_document_evidence", {"document_id": "guide", "segment_index": 5})]
    # Pinned as a document the model read is: checked again before the answer is shown.
    assert turn.source_revisions["guide"]["source_revision"] == "r1"
    assert [p.document_id for p in turn.document_evidence] == ["guide"]


def test_a_part_of_a_split_question_quotes_its_own_documents():
    split = {
        "question_id": "figure",
        "status": "split",
        "part_results": [answered("guide", question="part")],
    }
    result, _, client = composed(split, ["guide"], asked=("figure", "part"))
    assert result["status"] == "grounded_answer" and len(client.calls) == 1


@pytest.mark.parametrize(
    ("result", "cites"),
    [
        (answered("guide"), ["another"]),  # no result quotes it
        (answered("guide"), ["guide", "another"]),  # one of them none quotes
        (answered("guide", question="someone-else"), ["guide"]),  # not this turn's result
        (answered(*"abcde"), list("abcde")[: QUOTED_READS + 1]),  # more than it reads itself
    ],
)
def test_what_no_result_of_the_turn_quotes_is_still_to_be_read_first(result, cites):
    said, turn, client = composed(result, cites)
    assert said["tool_error"] and "Read the evidence" in said["message"]
    assert client.calls == [] and turn.source_revisions == {}


@pytest.mark.parametrize("status", [403, 404])
def test_a_document_this_reader_may_not_open_is_not_cited(status):
    said, turn, client = composed(answered("guide"), ["guide"], refused=status)
    assert said["tool_error"] and "Read the evidence" in said["message"]
    assert len(client.calls) == 1 and turn.source_revisions == {}


def split(*parts: dict[str, Any], listed: tuple[str, ...] = ()) -> dict[str, Any]:
    return {
        "question_id": "figure",
        "status": "split",
        "parts": [*(p["question_id"] for p in parts), *listed],
        "part_results": list(parts),
    }


def test_the_parts_a_split_question_came_with_are_cited_at_once():
    first, second = answered(question="one"), answered(question="two")
    result, _, client = composed(
        split(first, second), ["one", "two"], asked=("figure", "one", "two")
    )
    assert result["status"] == "grounded_answer" and client.calls == []
    assert [s["kinds"] for s in result["sections"]] == [["calculation"]] * 3
    assert [s["references"][0]["id"] for s in result["sections"]] == ["figure", "one", "two"]


def test_they_still_are_once_their_rows_were_compacted():
    kept = compacted(split(answered(question="one")))
    assert kept["part_results"] and "rows" not in kept["part_results"][0]
    result, *_ = composed(kept, ["one"], asked=("figure", "one"))
    assert result["status"] == "grounded_answer"


@pytest.mark.parametrize(
    "parted",
    [
        split(listed=("one",)),  # named, its result not here
        split({"question_id": "one", "status": "running"}),
        # No figure came of it: what the question asked alone could not be cited for either.
        split({"question_id": "one", "status": "failed", "error": "timed out"}),
        split({"question_id": "one", "status": "cancelled"}),
        split(answered(question="someone-else")),
    ],
)
def test_a_part_whose_result_did_not_come_is_still_to_be_read_first(parted):
    cited = parted["parts"][0]
    said, _, client = composed(parted, [cited], asked=("figure", "one"))
    assert said["tool_error"] and "Read the evidence" in said["message"]
    assert client.calls == []


def test_an_answer_that_cites_only_its_results_reads_nothing():
    result, _, client = composed(answered("guide"), [])
    assert result["status"] == "grounded_answer" and client.calls == []
