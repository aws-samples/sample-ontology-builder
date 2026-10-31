"""A first tool-only response speaks before research, without another model call."""

import asyncio
import copy

import pytest
from mcp_contract.agent import model_schemas

from application.questions.agent_loop import ModelReply
from application.questions.agent_models import ToolCall
from application.questions.agent_steps import narrate_agent
from application.refusals import Refused
from packages.apps.answerer.tests.test_agent import Model, create, enabled, run
from packages.apps.answerer.tests.test_agent_tool_checks import setup
from packages.apps.answerer.tests.test_answerer import COUNTED

__all__ = ["enabled"]

SOURCE = {
    "name": "ask",
    "description": "Ask a data question.",
    "inputSchema": {
        "type": "object",
        "properties": {"question": {"type": "string", "minLength": 1}},
        "required": ["question"],
        "additionalProperties": False,
    },
}
NOTE = "결제 기록에서 지난달 승인 건수를 확인하겠습니다."


def prepared(commentary=NOTE, *, required=True):
    tools, turn, call, client, checks = setup("ask")
    tools._specs = model_schemas([SOURCE])
    call.commentary_required = required
    if commentary is not None:
        call.arguments["commentary"] = commentary
    saved = []

    async def checkpoint(current):
        saved.append(current.model_copy(deep=True))

    tools.checkpoint = checkpoint
    return tools, turn, call, client, checks, saved


def raw_call(arguments, id="call-1"):
    return ModelReply([{"toolUse": {"toolUseId": id, "name": "ask", "input": arguments}}])


def test_internal_schema_adds_note_without_changing_the_remote_tool_contract():
    original = copy.deepcopy(SOURCE)
    schema = model_schemas([SOURCE])["ask"]["toolSpec"]["inputSchema"]["json"]
    assert original == SOURCE and "commentary" not in SOURCE["inputSchema"]["properties"]
    assert next(iter(schema["properties"])) == "commentary"
    assert "commentary" in schema["required"]
    assert schema["properties"]["commentary"]["maxLength"] == 400
    final = model_schemas([])
    assert all(
        "commentary" not in tool["toolSpec"]["inputSchema"]["json"].get("properties", {})
        for tool in final.values()
    )


@pytest.mark.parametrize(
    "note",
    [
        NOTE,
        "I will check last month's approved purchase records.",
        "先月の承認済み購入記録を確認します。",
    ],
)
def test_validated_model_note_is_checked_and_persisted_before_dispatch(note):
    async def scenario():
        tools, turn, call, client, checks, saved = prepared(note)
        dispatch = client.call

        async def observed(name, **args):
            if name == "ask":
                assert checks and saved
                assert saved[0].narration[0].source == "agent"
                assert saved[0].narration[0].text == note
                assert "commentary" not in args
            return await dispatch(name, **args)

        client.call = observed
        result = await tools.execute(turn, call)
        assert result["status"] == "answered"
        assert [line.text for line in turn.narration if line.source == "agent"] == [note]
        assert call.arguments["commentary"] == note  # Private provider continuity is kept.
        assert all("commentary" not in args for _, args in client.calls)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "note",
    [
        None,
        "",
        "   ",
        "x" * 401,
        "one\ntwo",
        "hello\x00",
        "COUNT(secret_column)",
        "Read table_private_records now.",
    ],
)
def test_missing_or_unsafe_required_note_never_starts_research(note):
    async def scenario():
        tools, turn, call, client, _checks, saved = prepared(note)
        result = await tools.execute(turn, call)
        assert result["tool_error"] and result["code"] == "agent.commentary_required"
        assert client.calls == [] and saved == [] and turn.narration == []
        assert call.question_id == ""
        assert "This tool call has not been started" in result["message"]

    asyncio.run(scenario())


def test_invalid_tool_arguments_do_not_publish_the_note():
    async def scenario():
        tools, turn, call, client, _checks, saved = prepared()
        call.arguments["project_id"] = "another-project"
        result = await tools.execute(turn, call)
        assert result["tool_error"] and client.calls == [] and saved == []
        assert turn.narration == []

    asyncio.run(scenario())


def test_authority_failure_before_publication_leaves_no_note_or_dispatch():
    async def scenario():
        tools, turn, call, client, _checks, saved = prepared()

        async def revoked(_turn):
            raise Refused(403, "Scope changed")

        tools.check = revoked
        with pytest.raises(Refused):
            await tools.execute(turn, call)
        assert turn.narration == [] and saved == [] and client.calls == []

    asyncio.run(scenario())


def test_authority_is_rechecked_after_note_checkpoint_before_the_post():
    async def scenario():
        tools, turn, call, client, _checks, saved = prepared()
        count = 0

        async def changed(_turn):
            nonlocal count
            count += 1
            if count > 1:
                raise Refused(403, "Scope changed after publication")

        tools.check = changed
        with pytest.raises(Refused):
            await tools.execute(turn, call)
        assert saved and turn.narration and client.calls == []

    asyncio.run(scenario())


def test_existing_spoken_preface_is_reused_without_a_second_note():
    async def scenario():
        tools, turn, call, client, _checks, _saved = prepared(None)
        assert narrate_agent(turn, [{"text": NOTE}, {"toolUse": {"name": "ask"}}])
        result = await tools.execute(turn, call)
        assert result["status"] == "answered" and client.calls
        assert [line.text for line in turn.narration if line.source == "agent"] == [NOTE]

    asyncio.run(scenario())


def test_legacy_saved_calls_resume_without_inventing_a_note():
    async def scenario():
        tools, turn, call, client, _checks, _saved = prepared(None, required=False)
        old = call.model_dump(exclude={"commentary_required"})
        restored = ToolCall.model_validate(old)
        assert restored.commentary_required is False
        result = await tools.execute(turn, restored)
        assert result["status"] == "answered" and client.calls
        assert not any(line.source == "agent" for line in turn.narration)

    asyncio.run(scenario())


def test_first_tool_only_response_publishes_note_without_an_extra_model_call(
    app, client, as_user, connected, model, source_queries, enabled
):
    model.spec = COUNTED
    source_queries.sql.clear()
    routing = Model(
        raw_call({"question": "결제 건수", "commentary": NOTE}),
        ModelReply([{"text": "조회를 마쳤습니다."}]),
    )
    receipt = create(client, as_user, connected)
    events = run(app, routing, connected, receipt["turn"]["id"])
    stored = enabled.get(connected, receipt["turn"]["id"], "alice")
    assert stored.status == "completed" and len(routing.requests) == 2
    assert len(source_queries.sql) == 1 and stored.calls[0].commentary_required
    assert stored.calls[0].commentary == NOTE
    assert stored.calls[0].arguments == {"question": "결제 건수"}
    # An old runner sees only the original shared arguments; the provider transcript
    # still has the original note for continuity, rather than rewritten tool input.
    from jsonschema import Draft202012Validator

    assert not list(
        Draft202012Validator(SOURCE["inputSchema"]).iter_errors(stored.calls[0].arguments)
    )
    assert stored.messages[1]["content"][0]["toolUse"]["input"]["commentary"] == NOTE
    notes = [e for e in events if e["type"] == "narration" and e["source"] == "agent"]
    assert [e["text"] for e in notes] == [NOTE]
    assert events.index(notes[0]) < next(
        i for i, e in enumerate(events) if e["type"] == "result_ready"
    )
    again = run(app, routing, connected, stored.id)
    assert len(routing.requests) == 2 and len(source_queries.sql) == 1
    assert [e["text"] for e in again if e["type"] == "narration" and e["source"] == "agent"] == [
        NOTE
    ]


def test_missing_first_note_is_repaired_before_the_only_data_query(
    app, client, as_user, connected, model, source_queries, enabled
):
    model.spec = COUNTED
    source_queries.sql.clear()
    routing = Model(
        raw_call({"question": "결제 건수"}, "missing"),
        raw_call({"question": "결제 건수", "commentary": NOTE}, "repaired"),
        ModelReply([{"text": "조회를 마쳤습니다."}]),
    )
    receipt = create(client, as_user, connected)
    run(app, routing, connected, receipt["turn"]["id"])
    stored = enabled.get(connected, receipt["turn"]["id"], "alice")
    assert stored.status == "completed" and len(routing.requests) == 3
    assert len(source_queries.sql) == 1
    assert stored.calls[0].status == "failed" and stored.calls[1].status == "completed"
    assert stored.calls[0].question_id == "" and len(stored.question_ids) == 1
    assert stored.display().parts == [stored.calls[1].question_id]
    assert "agent.commentary_required" in str(routing.requests[1]["messages"])


@pytest.mark.parametrize(
    "question,note",
    [
        (
            "지난달 구매 승인 건수를 조회해 주세요.",
            "지난달(2026년 10월) 구매 승인 건수를 조회합니다.",
        ),
        ("Count last month's orders.", "I will check October's orders."),
        ("Count yesterday's shipments.", "I will check the shipments from Monday."),
        ("先月の購入申請を集計してください。", "2026年10月の購入申請を確認します。"),
        ("결제 기록을 확인해 주세요.", "결제 기록 120건을 확인하겠습니다."),
        ("Count last month's orders.", "I will check May orders."),
    ],
)
def test_fallback_cannot_invent_numeric_or_calendar_literals(question, note):
    from application.questions.agent_commentary import grounded

    assert not grounded(note, question)


@pytest.mark.parametrize(
    "question,note",
    [
        ("지난달 구매 승인 건수를 조회해 주세요.", "지난달 구매 승인 건수를 확인하겠습니다."),
        ("Count yesterday's shipments.", "I will check yesterday's shipments."),
        ("先月の購入申請を集計してください。", "先月の購入申請を確認します。"),
        (
            "user-0764의 기록 중 금액 1,000 이상을 확인해 주세요.",
            "user-0764의 금액 1000 이상 기록을 확인합니다.",
        ),
        ("2026년 9월 기록을 확인해 주세요.", "2026년9월 기록을 확인하겠습니다."),
        ("Count May 2026 orders.", "I will check May 2026 orders."),
        ("Count the past 7 days of requests.", "I will check the past 7 days of requests."),
        ("Check the guide.", "I may need to check the supplied guide."),
    ],
)
def test_fallback_preserves_explicit_user_periods_identifiers_and_counts(question, note):
    from application.questions.agent_commentary import grounded

    assert grounded(note, question)


def test_wrong_calendar_expansion_is_rejected_before_note_or_data_dispatch():
    async def scenario():
        tools, turn, call, client, _checks, saved = prepared(
            "지난달(2026년 10월) 승인 건수를 확인하겠습니다."
        )
        turn.question = "지난달 승인 건수를 조회해 주세요."
        result = await tools.execute(turn, call)
        assert result["code"] == "agent.commentary_required"
        assert not saved and not client.calls and not turn.narration
        assert call.question_id == ""

    asyncio.run(scenario())


def test_after_one_rejection_research_goes_on_without_the_note():
    """04ad3d533 review 3: a model that writes an ungrounded note again is not sent back
    again (each send-back costs a model call, until the limit failed the turn)."""

    async def scenario():
        invented = "지난달(2026년 10월) 승인 건수를 확인하겠습니다."
        tools, turn, call, client, _checks, _saved = prepared(invented)
        turn.question = "지난달 승인 건수를 조회해 주세요."
        first = await tools.execute(turn, call)
        assert first["code"] == "agent.commentary_required" and turn.commentary_rejected
        again = ToolCall(
            id="call-2",
            name="ask",
            arguments={"question": "승인 건수", "commentary": invented},
            commentary_required=True,
            question_id="answer",
        )
        result = await tools.execute(turn, again)
        assert not result.get("tool_error")
        assert client.calls[0][0] == "ask" and turn.narration == []

    asyncio.run(scenario())


def test_a_repaired_note_after_the_rejection_is_still_spoken():
    async def scenario():
        tools, turn, call, client, _checks, _saved = prepared(None)
        assert (await tools.execute(turn, call))["code"] == "agent.commentary_required"
        repaired = ToolCall(
            id="call-2",
            name="ask",
            arguments={"question": "승인 건수", "commentary": NOTE},
            commentary_required=True,
            question_id="answer",
        )
        result = await tools.execute(turn, repaired)
        assert not result.get("tool_error") and client.calls[0][0] == "ask"
        assert [line.text for line in turn.narration] == [NOTE]

    asyncio.run(scenario())


def test_an_ungrounded_note_written_twice_costs_one_model_call_not_the_turn(
    app, client, as_user, connected, model, source_queries, enabled
):
    model.spec = COUNTED
    source_queries.sql.clear()
    invented = {"question": "결제 건수", "commentary": "결제 기록 120건을 확인하겠습니다."}
    routing = Model(
        raw_call(invented, "first"),
        raw_call(invented, "second"),
        ModelReply([{"text": "조회를 마쳤습니다."}]),
    )
    receipt = create(client, as_user, connected)
    run(app, routing, connected, receipt["turn"]["id"])
    stored = enabled.get(connected, receipt["turn"]["id"], "alice")
    assert stored.status == "completed" and len(routing.requests) == 3
    assert len(source_queries.sql) == 1
    assert [c.status for c in stored.calls] == ["failed", "completed"]
    assert str(routing.requests[2]["messages"]).count("agent.commentary_required") == 1
    assert not [line for line in stored.narration if line.source == "agent" and "120" in line.text]
