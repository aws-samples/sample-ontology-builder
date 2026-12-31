"""Final answer room is independent of short tool selection and stays fail-closed."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from application.questions.agent_context import model_result
from application.questions.agent_loop import (
    FINAL_COMPOSE_TOKENS,
    FORCED_COMPOSE_TOKENS,
    SOURCE_RESPONSE_TOKENS,
    AgentLoop,
    ModelReply,
)
from application.questions.agent_models import AgentLimits, AgentTurn, PublishedSection, ToolCall
from application.questions.agent_words import untrusted
from application.questions.answer_grounding import rendered, resolve
from application.questions.question_store import AnsweredScope
from application.settings import QUESTION_MODELS
from core.bedrock import MAX_OUTPUT_TOKENS
from knoria_answerer.agent_stream import AgentServices, stream
from knoria_answerer.stream import Services
from packages.apps.answerer.tests.test_agent import create, run, tool
from packages.apps.answerer.tests.test_document_streaming import SectionModel, snapshots
from packages.apps.answerer.tests.test_source_answer_continuity import document, project


class CompletingRecorder:
    def __init__(self):
        self.calls = []

    async def complete(self, model_id, messages, tools, output_tokens, *, forced=None):
        self.calls.append(("complete", forced, output_tokens))
        return ModelReply(content=[])


class StreamingRecorder(CompletingRecorder):
    async def stream(self, model_id, messages, tools, output_tokens, on_text):
        self.calls.append(("stream", None, output_tokens))
        return ModelReply(content=[])

    async def stream_compose(
        self, model_id, messages, tools, output_tokens, on_section, *, low_latency=False
    ):
        self.calls.append(("stream_compose", "compose_answer", output_tokens))
        return ModelReply(content=[])


@pytest.mark.parametrize("streamed", [False, True])
@pytest.mark.parametrize(
    ("model_id", "expected"),
    [
        *((model_id, 12_288) for model_id in QUESTION_MODELS),
        ("us.anthropic.claude-sonnet-5-5", 12_288),
        ("anthropic.claude-haiku-5-5", 12_288),
        ("anthropic.claude-3-haiku-20240307-v1:0", 4096),
        ("custom-test-model", 4096),
    ],
)
def test_only_final_composition_gets_the_model_supported_larger_budget(
    streamed, model_id, expected
):
    now = datetime.now(UTC)
    turn = AgentTurn(
        id="turn-budget",
        project_id="project",
        user="reader",
        request_id="budget-request-001",
        conversation_id="conversation",
        question="문서에서 공개한 가격을 알려 주세요.",
        model_id=model_id,
        created_at=now,
        deadline=now + timedelta(minutes=5),
        scope=AnsweredScope(),
        limits=AgentLimits(output_tokens=2048),
    )
    model = StreamingRecorder() if streamed else CompletingRecorder()
    service = SimpleNamespace(save=lambda *_args, **_kwargs: None)
    loop = AgentLoop(service, model, SimpleNamespace())

    async def scenario():
        await loop.response(turn, [])
        turn.source_revisions = {"price": {"analysis_version": 1}}
        await loop.response(turn, [])
        await loop.response(turn, [], forced="compose_answer")

    asyncio.run(scenario())
    assert [call[2] for call in model.calls] == [2048, SOURCE_RESPONSE_TOKENS, expected]
    assert model.calls[-1][1] == "compose_answer"
    assert model.calls[-1][0] == ("stream_compose" if streamed else "complete")
    assert FORCED_COMPOSE_TOKENS == 4096 < FINAL_COMPOSE_TOKENS == 12_288 <= MAX_OUTPUT_TOKENS


def test_the_answer_of_a_split_question_has_the_room_of_one_read_from_documents():
    """The response after its parts writes the answer of all of them; one figure's answer is
    short, and a part still running or failed gave nothing to write."""
    now = datetime.now(UTC)

    def turn(result, *read):
        words = [{"toolResult": {"toolUseId": "ask-1", "content": [{"text": untrusted(result)}]}}]
        return AgentTurn(
            id="turn-parts",
            project_id="project",
            user="reader",
            request_id="parts-request-001",
            conversation_id="conversation",
            question="How many orders does each store have, and which three are late most often?",
            model_id="custom-test-model",
            created_at=now,
            deadline=now + timedelta(minutes=5),
            scope=AnsweredScope(),
            limits=AgentLimits(output_tokens=2048),
            messages=[{"role": "user", "content": words}],
            question_ids=["asked", *read],
        )

    def split(status):
        parts = [{"question_id": f"part-{n}", "status": status} for n in (1, 2)]
        return {"question_id": "asked", "status": "split", "part_results": parts}

    model = CompletingRecorder()
    service = SimpleNamespace(save=lambda *_args, **_kwargs: None)
    loop = AgentLoop(service, model, SimpleNamespace())
    one = {"question_id": "asked", "status": "answered", "rows": [["9"]]}

    async def scenario():
        for held in (
            turn(split("answered"), "part-1", "part-2"),
            turn(split("failed"), "part-1", "part-2"),
            turn(one),
        ):
            await loop.response(held, [])

    asyncio.run(scenario())
    assert [call[2] for call in model.calls] == [SOURCE_RESPONSE_TOKENS, 2048, 2048]


class LongKoreanModel(SectionModel):
    """A deterministic provider fixture accounts 1,000 output tokens per paragraph.

    This is contract accounting, not a claim about a live model's tokenizer. The old
    4,096 cap stops after four paragraphs; all eight fit the final writer's new cap.
    """

    def __init__(self, document_id, *, first_seen=None, tokens_per_section=1000):
        super().__init__(document_id)
        explanation = (
            "제공된 가격 문서에 공개된 금액은 10달러입니다. 이 설명은 읽은 자료의 범위에 "
            "해당하며 실제 청구 금액이나 별도 계약 조건을 확정하지 않습니다. "
            "문서에 없는 할인이나 추가 비용은 확인한 사실처럼 덧붙이지 않습니다. "
        )
        self.sections = [
            {"text": f"확인 사항 {index + 1}. " + explanation * 8, "references": [document_id]}
            for index in range(8)
        ]
        self.first_seen = first_seen
        self.tokens_per_section = tokens_per_section
        self.research_caps = []
        self.final_caps = []

    async def complete(self, model_id, messages, tools, output_tokens):
        self.research_caps.append(output_tokens)
        return await super().complete(model_id, messages, tools, output_tokens)

    async def stream_compose(
        self, model_id, messages, tools, output_tokens, on_section, *, low_latency=False
    ):
        self.composes += 1
        self.final_caps.append(output_tokens)
        for index, piece in enumerate(self.sections):
            if (index + 1) * self.tokens_per_section > output_tokens:
                return ModelReply(content=[], stop="max_tokens", output_tokens=output_tokens)
            await on_section(piece)
            if index == 0 and self.first_seen is not None:
                await asyncio.wait_for(self.first_seen.wait(), 2)
        result = tool("compose_answer", {"sections": self.sections}, "long-source-answer")
        result.stop = "tool_use"
        result.output_tokens = len(self.sections) * self.tokens_per_section
        return result


@pytest.mark.parametrize("model_id", QUESTION_MODELS)
def test_long_korean_source_answer_streams_and_finishes_once_without_losing_its_prefix(
    app, client, as_user, model_id
):
    p = project(app, client, as_user)
    doc = document(app, p)
    receipt = create(
        client,
        as_user,
        p,
        question="가격 문서에 나온 금액을 자료의 범위에 맞게 설명해 주세요.",
        response_language="ko",
        model_id=model_id,
    )
    first_seen = asyncio.Event()
    model = LongKoreanModel(doc.id, first_seen=first_seen)
    assert 6000 < sum(len(piece["text"]) for piece in model.sections) < 16000

    async def scenario():
        events = []
        async for event in stream(
            AgentServices(Services(api=app, poll_seconds=0.01), model),
            "alice",
            p,
            receipt["turn"]["id"],
        ):
            events.append(event)
            shown = event.get("turn", {})
            if shown.get("published_sections") and not first_seen.is_set():
                assert shown["status"] == "running"
                assert [piece["text"] for piece in shown["published_sections"]] == [
                    model.sections[0]["text"]
                ]
                first_seen.set()
        return events

    events = asyncio.run(asyncio.wait_for(scenario(), 10))
    assert first_seen.is_set()
    ended = snapshots(events)[-1]
    assert ended["status"] == "completed", ended.get("error")
    published = ended["published_sections"]
    assert [piece["text"] for piece in published] == [piece["text"] for piece in model.sections]
    assert len({piece["id"] for piece in published}) == len(model.sections)
    for shown in snapshots(events):
        prefix = shown.get("published_sections", [])
        assert prefix == published[: len(prefix)]
        assert shown["draft"] == ""
    final_text = events[-2]["question"]["answer"]["message"]
    assert all(piece["text"] in final_text for piece in model.sections)
    assert model.composes == 1
    assert model.research_caps == [2048, 4096]
    assert model.final_caps == [12_288]
    assert ended["output_tokens"] == 8000


def test_genuine_cut_at_the_larger_final_cap_still_withholds_the_incomplete_answer(
    app, client, as_user
):
    p = project(app, client, as_user)
    doc = document(app, p)
    receipt = create(client, as_user, p, question="가격 문서 내용을 알려 주세요.")
    model = LongKoreanModel(doc.id, tokens_per_section=1700)
    events = run(app, model, p, receipt["turn"]["id"])
    ended = snapshots(events)[-1]
    assert model.final_caps == [12_288]
    assert model.composes == 1
    assert ended["status"] == "failed"
    assert ended["published_sections"] == []
    assert events[-2]["question"]["answer"] is None
    assert all(shown["draft"] == "" for shown in snapshots(events))


@pytest.mark.parametrize("valid_reference", [True, False])
def test_resumed_successful_compose_uses_validated_arguments_not_the_clipped_preview(
    valid_reference,
):
    now = datetime.now(UTC)
    turn = AgentTurn(
        id="resumed-compose",
        project_id="project",
        user="reader",
        request_id="resumed-compose-001",
        conversation_id="conversation",
        question="가격 문서를 설명해 주세요.",
        model_id=QUESTION_MODELS[0],
        created_at=now,
        deadline=now + timedelta(minutes=5),
        scope=AnsweredScope(),
        response_language="ko",
        source_revisions={"price": {"analysis_version": 1}},
    )
    pieces = LongKoreanModel("price").sections
    arguments = {"sections": pieces}
    sections = resolve(turn, arguments)
    final_text = rendered(sections, "ko")
    preview = model_result(
        {
            "status": "grounded_answer",
            "sections": [section.model_dump(mode="json") for section in sections],
            "message": final_text,
        },
        12_000,
    )
    assert preview["host_truncated"]
    turn.messages = [
        {
            "role": "assistant",
            "content": [
                {
                    "toolUse": {
                        "toolUseId": "final-call",
                        "name": "compose_answer",
                        "input": arguments,
                    }
                }
            ],
        }
    ]
    turn.calls = [
        ToolCall(
            id="final-call",
            name="compose_answer",
            arguments=arguments,
            status="completed",
            result=preview,
        )
    ]
    turn.published_sections = [
        PublishedSection(
            id=f"published:{index}",
            index=index,
            text=section.text,
            kinds=section.kinds,
            references=[{"id": "price", "kind": "source", "document_id": "price"}],
        )
        for index, section in enumerate(sections)
    ]
    if not valid_reference:
        turn.calls[0].arguments["sections"][-1]["references"] = ["unread-document"]
    checks = []

    async def check(current):
        checks.append(current.id)

    async def no_reexecution(*_):
        raise AssertionError("A checkpointed successful compose must not execute again")

    loop = AgentLoop(
        SimpleNamespace(save=lambda *_args, **_kwargs: None),
        CompletingRecorder(),
        SimpleNamespace(execute=no_reexecution),
    )
    loop.check = check
    if not valid_reference:
        with pytest.raises(ValueError, match="Read the evidence"):
            asyncio.run(loop._tools(turn))
        assert turn.text == ""
    else:
        assert asyncio.run(loop._tools(turn)) is False
        assert turn.text == final_text
        assert [section["text"] for section in turn.answer_sections] == [
            section.text for section in sections
        ]
        assert "host_truncated" in str(turn.messages[-1])
        assert turn.calls[0].result is None
    assert checks == [turn.id]


@pytest.mark.parametrize(
    ("read", "published"),
    [
        ("sources", True),
        # A project definition read beside the sources (list_metrics) is never rewritten.
        ("project", True),
        # A calculation's sections may still be held to its rows shown (sections_held).
        ("calculation", False),
    ],
)
def test_sections_publish_unless_the_turn_read_what_a_later_check_may_rewrite(read, published):
    now = datetime.now(UTC)
    turn = AgentTurn(
        id="turn-eligible",
        project_id="project",
        user="reader",
        request_id="eligible-request-001",
        conversation_id="conversation",
        question="공급업체 평가 기준은 무엇인가요?",
        model_id="global.anthropic.claude-sonnet-5-5",
        created_at=now,
        deadline=now + timedelta(minutes=5),
        scope=AnsweredScope(),
        source_revisions={"price": {"analysis_version": 1}},
    )
    if read == "project":
        turn.graph_references = {"metric-1": {"kind": "project", "knowledge_version": 1}}
    if read == "calculation":
        turn.calls = [
            ToolCall(id="c", name="ask", arguments={}, question_id="q-1", status="completed")
        ]
    asked = []

    class Writer(CompletingRecorder):
        async def stream_compose(
            self, model_id, messages, tools, output_tokens, on_section, *, low_latency=False
        ):
            asked.append(low_latency)
            await on_section({"text": "The criteria are listed.", "references": ["price"]})
            return ModelReply(content=[])

    loop = AgentLoop(
        SimpleNamespace(save=lambda *_args, **_kwargs: None),
        Writer(),
        SimpleNamespace(),
        can_publish_sections=lambda _turn: True,
    )

    async def check(_turn):
        pass

    loop.check = check
    asyncio.run(loop.response(turn, [], forced="compose_answer"))
    assert asked == [published]
    assert len(turn.published_sections) == (1 if published else 0)
