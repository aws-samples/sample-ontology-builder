"""Model wire fixtures captured before column roles were added."""

import asyncio
import copy
import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from mcp.client import Client
from mcp_contract import views
from mcp_contract.model_data import model_data
from mcp_contract.server import build_server

from application.questions import agent_context
from application.questions.agent_context import model_messages
from application.questions.agent_loop import AgentLoop, ModelReply
from application.questions.agent_models import AgentLimits, AgentTurn, ToolCall
from application.questions.agent_words import RESULT, tool_results, untrusted
from application.questions.question_store import AnsweredScope
from core.query.firewall import EVERYTHING

FIXTURE = Path(__file__).with_name("fixtures") / "model-column-wire-bd212e22c.json"
SCHEMA = {
    "version": 1,
    "columns": [{"role": "dimension"}, {"role": "dimension_label", "of": 0}, {"role": "measure"}],
}
CELL = {
    "column_schema": {"version": "customer-data", "columns": ["keep"]},
    "answer": {"column_schema": "also customer data"},
}


def data_answer(with_schema=True):
    result = {
        "status": "answered",
        "question_id": "q",
        "columns": ["key", "name", "number"],
        "rows": [[CELL, json.dumps(CELL, ensure_ascii=False), "7"]],
        "message": "",
        "rows_available": 1,
    }
    if with_schema:
        result["column_schema"] = copy.deepcopy(SCHEMA)
    return result


def transcript(with_schema=True):
    result = data_answer(with_schema)
    # Even an exact wrapper in ordinary user/assistant prose is not a tool result.
    prose = untrusted(data_answer())
    return [
        {"role": "user", "content": [{"text": prose}]},
        {"role": "assistant", "content": [{"text": prose}]},
        {
            "role": "user",
            "content": [
                {"text": json.dumps(CELL)},
                {
                    "toolResult": {
                        "toolUseId": "tool-1",
                        "content": [{"text": untrusted(result)}],
                    }
                },
            ],
        },
    ]


def wire_cases(context, view_module, with_schema=True):
    """The baseline capture supplies its two original modules and no added metadata."""
    answer = data_answer(with_schema)
    long_answer = {
        **answer,
        "columns": [f"column{i}" + "x" * 190 for i in range(30)],
        "rows": [],
    }
    if with_schema:
        long_answer["column_schema"] = {
            "version": 1,
            "columns": [{"role": "unknown"}] * 30,
        }
    q = {"id": "q", "status": "answered", "conversation_id": "c", "answer": answer}
    budget = copy.deepcopy(q)
    budget["answer"].update(columns=["name"] * 8, rows=[["x" * 1994] * 8] * 3)
    if with_schema:
        budget["answer"]["column_schema"] = {
            "version": 1,
            "columns": [{"role": "unknown"}] * 8,
        }
    wide = copy.deepcopy(q)
    wide["answer"].update(columns=[f"c{i}" for i in range(42)], rows=[list(range(42))])
    if with_schema:
        wide["answer"]["column_schema"] = {
            "version": 1,
            "columns": [{"role": "unknown"}] * 42,
        }
    return {
        "agent_result": context.model_result(answer, 10_000),
        "agent_result_cut": context.model_result(long_answer, 4_000),
        "agent_small_rows": context.small_rows(answer),
        "agent_compacted": context.compacted(answer, keep_rows=True),
        "agent_compacted_parts": context.compacted(
            {"status": "answered", "part_results": [answer]}, keep_rows=True
        ),
        "mcp_small": view_module.answer_view("p", q),
        "mcp_budget": view_module.answer_view("p", budget),
        "mcp_budget_offset": view_module.answer_view("p", budget, offset=2),
        "mcp_wide": view_module.answer_view("p", wide),
    }


def wire_digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode()).hexdigest()


def test_tool_results_match_the_pre_role_wire_fixtures():
    expected = json.loads(FIXTURE.read_text())
    assert expected["base_commit"].startswith("bd212e22c")
    current = wire_cases(agent_context, views)
    assert {name: wire_digest(value) for name, value in current.items()} == expected["cases"]


def test_mcp_tool_serialization_matches_the_pre_role_wire_fixture():
    original = {
        "id": "q",
        "status": "answered",
        "conversation_id": "c",
        "answer": data_answer(),
    }
    before = copy.deepcopy(original)

    async def get(path, params=None):
        return original

    async def scenario():
        async with Client(build_server(SimpleNamespace(get=get)), cache=None) as sdk:
            response = await sdk.call_tool("get_question", {"project_id": "p", "question_id": "q"})
            assert not response.is_error
            expected = json.loads(FIXTURE.read_text())["cases"]["mcp_small"]
            assert wire_digest(response.structured_content) == expected
            # MCP publishes both structured content and a JSON text representation.
            (content,) = response.content
            assert wire_digest(json.loads(content.text)) == expected
        assert original == before

    asyncio.run(scenario())


def test_model_projection_changes_only_known_answer_envelopes():
    answer = data_answer()
    question = {
        "id": "q",
        "answer": answer,
        "ontop": copy.deepcopy(answer),
        "calculation_preview": {"id": "preview", "answer": copy.deepcopy(answer)},
    }
    original = {
        "questions": [question],
        "part_results": [copy.deepcopy(answer)],
        "document": {"column_schema": "ordinary document field"},
    }
    before = copy.deepcopy(original)
    projected = model_data(original)
    q = projected["questions"][0]
    for result in (
        q["answer"],
        q["ontop"],
        q["calculation_preview"]["answer"],
        projected["part_results"][0],
    ):
        assert "column_schema" not in result
        assert result["rows"] == before["questions"][0]["answer"]["rows"]
        assert result["rows"] is answer["rows"] or result["rows"][0][0] == CELL
    assert projected["document"] is original["document"]
    assert original == before


def test_saved_protocol_is_projected_without_changing_cells_prose_or_storage():
    original = transcript()
    before = copy.deepcopy(original)
    shown = model_messages(original)
    assert shown == transcript(False)
    assert shown[0] is original[0] and shown[1] is original[1]
    assert next(tool_results(shown))["rows"][0][0] == CELL
    assert original == before
    assert model_messages(shown) is shown


def test_structured_tool_json_and_old_compacted_results_are_projected():
    value = {**data_answer(), "compacted_by_host": "already compacted"}
    original = [{"role": "user", "content": [{"toolResult": {"content": [{"json": value}]}}]}]
    before = copy.deepcopy(original)
    shown = model_messages(original)
    assert "column_schema" not in shown[0]["content"][0]["toolResult"]["content"][0]["json"]
    assert shown[0]["content"][0]["toolResult"]["content"][0]["json"]["rows"] == value["rows"]
    assert original == before
    assert "column_schema" not in agent_context.compacted(value, keep_rows=True)


class CapturingModel:
    def __init__(self):
        self.calls = []

    async def complete(self, model_id, messages, tools, output_tokens, *, forced=None):
        self.calls.append(("complete", copy.deepcopy(messages)))
        return ModelReply(content=[{"text": "done"}])


class CapturingStream(CapturingModel):
    async def stream(self, model_id, messages, tools, output_tokens, on_text):
        self.calls.append(("stream", copy.deepcopy(messages)))
        return ModelReply(content=[{"text": "done"}])


class CapturingComposition(CapturingModel):
    async def stream_compose(
        self, model_id, messages, tools, output_tokens, on_section, *, low_latency=False
    ):
        self.calls.append(("stream_compose", copy.deepcopy(messages)))
        return ModelReply(content=[{"text": "done"}])


def resumed_loop(model, messages):
    async def nothing(*_):
        pass

    loop = AgentLoop(SimpleNamespace(), model, SimpleNamespace())
    loop.checkpoint = nothing
    now = datetime.now(UTC)
    turn = AgentTurn(
        id="t",
        project_id="p",
        user="owner",
        request_id="request-00000001",
        conversation_id="c",
        question="question",
        model_id="fake",
        created_at=now,
        deadline=now + timedelta(minutes=5),
        scope=AnsweredScope.of(EVERYTHING),
        status="running",
        limits=AgentLimits(context_bytes=100_000),
        messages=messages,
    )
    return loop, turn


async def human_reply_messages(*, with_schema, cached):
    source = data_answer(with_schema)
    before = copy.deepcopy(source)
    model = CapturingModel()
    loop, turn = resumed_loop(model, [{"role": "user", "content": [{"text": "my choice"}]}])
    turn.reply_to = "original"
    turn.calls = [
        ToolCall(
            id="user-reply",
            name="reply",
            arguments={},
            result=source if cached else None,
        )
    ]
    executed = []

    async def schemas():
        return []

    async def execute(*_):
        executed.append(True)
        return source

    async def nothing(*_):
        pass

    loop.check = nothing
    loop._narrate = nothing
    loop.service = SimpleNamespace(
        questions=SimpleNamespace(get=lambda *_: SimpleNamespace(parent_id="", answer=None)),
        settle=lambda value: value,
    )
    loop.tools = SimpleNamespace(schemas=schemas, execute=execute)
    await loop._run(turn)
    assert turn.status == "completed", turn.error
    assert bool(executed) is not cached
    assert source == before
    [(_, messages)] = model.calls
    return messages


@pytest.mark.parametrize("cached", [False, True])
def test_host_inserted_human_reply_projects_new_and_restored_results(cached):
    messages = asyncio.run(human_reply_messages(with_schema=True, cached=cached))
    expected = json.loads(FIXTURE.read_text())
    assert wire_digest(messages) == expected["human_reply_messages"]
    host = json.loads(RESULT.fullmatch(messages[0]["content"][0]["text"]).group(1))
    answer = host["user_clarification_result"]
    assert "column_schema" not in answer
    assert answer["rows"][0][0] == CELL
    assert answer["rows"][0][1] == json.dumps(CELL, ensure_ascii=False)
    assert messages[0]["content"][1] == {"text": "my choice"}


async def cached_batch_messages(*, with_schema):
    source = data_answer(with_schema)
    before = copy.deepcopy(source)
    model = CapturingModel()
    uses = [
        {"toolUse": {"toolUseId": key, "name": "list_documents", "input": {}}}
        for key in ("cached", "next")
    ]
    loop, turn = resumed_loop(
        model,
        [
            {"role": "user", "content": [{"text": "question"}]},
            {"role": "assistant", "content": uses},
        ],
    )
    turn.limits = turn.limits.model_copy(update={"context_bytes": 8_000, "result_bytes": 8_000})
    turn.calls = [
        ToolCall(id="cached", name="list_documents", arguments={}, result=source),
        ToolCall(id="next", name="list_documents", arguments={}),
    ]

    async def nothing(*_):
        pass

    async def execute(*_):
        return {"status": "completed", "documents": [{"name": "document", "text": "x" * 12_000}]}

    loop.check = nothing
    loop.tools = SimpleNamespace(execute=execute)
    rooms = []
    room = loop._room

    def record_room(*args):
        available = room(*args)
        rooms.append(available)
        return available

    loop._room = record_room
    assert await loop._tools(turn)
    assert source == before
    return {"messages": turn.messages, "next_result_room": rooms}


def test_cached_batch_cannot_reduce_the_next_results_room():
    shown = asyncio.run(cached_batch_messages(with_schema=True))
    expected = json.loads(FIXTURE.read_text())
    assert wire_digest(shown) == expected["cached_batch"]
    assert shown == asyncio.run(cached_batch_messages(with_schema=False))


async def compacted_messages(*, with_schema):
    messages = transcript(with_schema)
    for index in range(8):
        answer = data_answer(with_schema)
        answer["message"] = "Explanation " * 500
        answer["rows"] = [["a" * 200, "b" * 200, str(i)] for i in range(30)]
        answer["rows_available"] = 30
        if with_schema:
            answer["column_schema"] = {"version": 1, "columns": [{"role": "unknown"}] * 300}
        messages.append(
            {
                "role": "user",
                "content": [
                    {
                        "toolResult": {
                            "toolUseId": str(index),
                            "content": [{"text": untrusted(answer)}],
                        }
                    }
                ],
            }
        )
    model = CapturingModel()
    loop, turn = resumed_loop(model, messages)
    turn.limits = turn.limits.model_copy(update={"context_bytes": 60_000})
    assert await loop._within_context(turn, [])
    await loop.response(turn, [])
    [(_, shown)] = model.calls
    return shown


def test_compaction_savings_count_only_the_projected_model_bytes():
    shown = asyncio.run(compacted_messages(with_schema=True))
    expected = json.loads(FIXTURE.read_text())
    assert wire_digest(shown) == expected["compacted_messages"]
    assert shown == asyncio.run(compacted_messages(with_schema=False))


@pytest.mark.parametrize(
    ("model_class", "forced", "method"),
    [
        (CapturingModel, None, "complete"),
        (CapturingModel, "compose_answer", "complete"),
        (CapturingStream, None, "stream"),
        (CapturingComposition, "compose_answer", "stream_compose"),
    ],
)
def test_resumed_model_after_context_check_matches_the_pre_role_wire(model_class, forced, method):
    async def scenario():
        model = model_class()
        loop, turn = resumed_loop(model, transcript())
        before = copy.deepcopy(turn.messages)
        _, baseline = resumed_loop(CapturingModel(), transcript(False))
        assert loop._context_bytes(turn, []) == loop._context_bytes(baseline, [])
        assert loop._room(turn, []) == loop._room(baseline, [])
        assert await loop._within_context(turn, [])
        await loop.response(turn, [], forced=forced)
        [(called, messages)] = model.calls
        assert called == method
        expected = json.loads(FIXTURE.read_text())
        assert wire_digest(messages) == expected["model_messages"]
        assert messages == transcript(False)
        assert turn.messages == before

    asyncio.run(scenario())


def test_a_note_is_shown_by_its_words_and_an_address_once():
    """What a note's own words say is not sent again as its values; a note without words, a
    cell that looks like one, and the stored answer keep theirs."""
    said = {"code": "compare.kept", "params": {"measure": "gap", "op": "<"}, "text": "gap < 1"}
    unsaid = {"code": "period.no_data", "params": {"day": "2026-10-28"}, "text": ""}
    cell = {"notes": [said], "uri": "same", "detail_resource": "same"}
    answer = {
        "status": "answered",
        "columns": ["raw"],
        "rows": [[cell]],
        "notes": [said, unsaid],
        "data_coverage": [unsaid],
        "uri": "knoria://q",
        "detail_resource": "knoria://q",
    }
    stored = copy.deepcopy({"status": "split", "part_results": [answer]})
    shown = model_data(stored)["part_results"][0]
    assert shown["notes"] == [{"code": "compare.kept", "text": "gap < 1"}, unsaid]
    assert shown["data_coverage"] == [unsaid] and shown["rows"] == [[cell]]
    assert shown["uri"] == "knoria://q" and "detail_resource" not in shown
    assert stored == {"status": "split", "part_results": [answer]}
    # Another address than the first is one more thing to read.
    assert model_data({**answer, "detail_resource": "knoria://q/rows"})["detail_resource"]
