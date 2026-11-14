"""The agent stream's additive events (docs/AGENT-PROGRESS-EVENTS.md): `progress`, one
current step with its history, and `result_ready`, a data result shown before the final
answer only once nothing left in the turn can change it. Old events are as they were."""

import json

import pytest

from application.questions.agent_loop import ModelReply
from application.questions.agent_models import AgentLimits, TurnView
from packages.apps.answerer.tests.test_agent import SALES, TEST_COMMENTARY, Model, create, run, tool
from packages.apps.answerer.tests.test_answerer import CLARIFY, COUNTED

# What the stream sent before these events: an old client's whole contract.
OLD = {"accepted", "agent_turn", "stage", "answer", "done", "working", "error"}
NEW = {"progress", "result_ready", "calculation_ready", "narration"}


@pytest.fixture
def enabled(app):
    app.state.agent_chat = True
    app.state.agent_service.limits = AgentLimits(admission_wait_seconds=2)
    return app.state.agent_service


def kinds(events):
    return [e["type"] for e in events]


@pytest.mark.parametrize("first_read_unavailable", [False, True])
def test_checked_calculation_is_visible_while_evidence_and_worker_remain_running(
    app,
    client,
    as_user,
    connected,
    model,
    enabled,
    services,
    source_queries,
    monkeypatch,
    first_read_unavailable,
):
    import asyncio
    import threading

    from core.analysis.athena import QueryResult
    from core.documents.evidence import EvidenceRead
    from knoria_answerer import agent_stream
    from knoria_answerer.agent_stream import AgentServices, stream

    release = threading.Event()
    read_attempts = []
    loop = None
    ready_event = agent_stream.calculation_ready_event

    def temporarily_unavailable(*args):
        read_attempts.append(args[-1].preview_id)
        if first_read_unavailable and len(read_attempts) == 1:
            # The next observer checkpoint retries the same certificate after a
            # scoped read could not produce an event. No new calculation is needed.
            asyncio.run_coroutine_threadsafe(agent_stream.changed(args[-2]), loop)
            return None
        return ready_event(*args)

    monkeypatch.setattr(agent_stream, "calculation_ready_event", temporarily_unavailable)

    def evidence(*_):
        assert release.wait(timeout=10)
        return EvidenceRead()

    app.state.question_runner.evidence = evidence
    source_queries.result = QueryResult(["n"], [["3"]], 73)
    model.spec = COUNTED
    routing = Model(
        tool("ask", {"question": "결제 건수"}),
        ModelReply([{"text": "결제 건수를 조회했습니다."}]),
    )
    receipt = create(client, as_user, connected)
    turn_id = receipt["turn"]["id"]
    agent_services = AgentServices(services, routing)

    async def scenario():
        nonlocal loop
        loop = asyncio.get_running_loop()
        events = []
        async for event in stream(agent_services, "alice", connected, turn_id):
            events.append(event)
            if event["type"] != "calculation_ready":
                continue
            preview = event["question"]["calculation_preview"]
            stored = app.state.questions.get(connected, event["part_id"])
            assert stored.status == "running"
            assert stored.lease is not None and stored.finished_at is None
            assert event["question"]["answer"] is None
            assert preview["id"] == event["preview_id"]
            assert preview["answer"]["rows"]
            assert event["question"]["revision"] >= preview["revision"]
            assert "run_token" not in json.dumps(event)
            # A second reader reconnects to the stored certificate without re-execution.
            again = stream(agent_services, "alice", connected, turn_id)
            try:
                async for replay in again:
                    if replay["type"] == "calculation_ready":
                        assert replay["preview_id"] == event["preview_id"]
                        break
            finally:
                await again.aclose()
            release.set()
        return events

    try:
        events = asyncio.run(asyncio.wait_for(scenario(), timeout=15))
    finally:
        release.set()
    assert kinds(events).index("calculation_ready") < kinds(events).index("result_ready")
    assert kinds(events)[-2:] == ["answer", "done"]
    preview = next(event for event in events if event["type"] == "calculation_ready")
    assert read_attempts.count(preview["preview_id"]) >= (3 if first_read_unavailable else 2)
    final = next(event for event in events if event["type"] == "result_ready")
    assert (
        preview["question"]["calculation_preview"]["answer"]["rows"]
        == final["question"]["answer"]["rows"]
    )
    stored = app.state.questions.get(connected, final["part_id"])
    assert stored.pending_calculation is None and stored.lease is None
    assert enabled.get(connected, turn_id, "alice").calculation_previews == []


def test_progress_is_one_current_step_with_history_and_a_settled_result_precedes_the_answer(
    app, client, as_user, connected, model, enabled, scoped
):
    (sales,) = scoped(connected, [SALES])
    model.spec = COUNTED
    routing = Model(
        tool("list_metrics", {}),
        tool("get_metric", {"metric_id": sales}, "call-2"),
        tool("ask", {"question": "결제 건수"}, "call-3"),
        ModelReply([{"text": "결제 건수를 조회했습니다."}]),
    )
    receipt = create(client, as_user, connected)
    events = run(app, routing, connected, receipt["turn"]["id"])
    turn = enabled.get(connected, receipt["turn"]["id"], "alice")
    assert set(kinds(events)) <= OLD | NEW and kinds(events)[0] == "accepted"
    assert kinds(events)[-2:] == ["answer", "done"]

    progress = [e for e in events if e["type"] == "progress"]
    codes = [e["step"] for e in progress]
    for wanted in ("understanding", "checking_definition", "reading_data", "reviewing_results"):
        assert wanted in codes
    # One current step at a time: each event's current step is the last of its history,
    # whose earlier steps are all finished, in order.
    for event in progress:
        assert event["history"][-1]["sequence"] == event["sequence"]
        assert all(step["finished_at"] for step in event["history"][:-1])
        assert [s["sequence"] for s in event["history"]] == sorted(
            {s["sequence"] for s in event["history"]}
        )
        assert event["elapsed_ms"] >= 0 and event["started_at"]
    sequences = [e["sequence"] for e in progress]
    assert sequences == sorted(sequences)
    # The definition step says the metric by its catalog label, never its id.
    definition = next(e for e in progress if e["step"] == "checking_definition" and e["words"])
    label = definition["words"]["metric"]
    assert label == "건수" and f"'{label}'" in definition["text"]
    assert sales not in json.dumps(progress, ensure_ascii=False)

    ready = [e for e in events if e["type"] == "result_ready"]
    assert [e["part_id"] for e in ready] == turn.question_ids
    assert kinds(events).index("result_ready") < kinds(events).index("answer")
    shown = ready[0]["question"]
    assert shown["status"] == "answered" and shown["agent_turn_id"] == turn.id
    stored = client.get(
        f"/projects/{connected}/chat/questions/{turn.question_ids[0]}", headers=as_user("alice")
    ).json()
    assert shown["answer"]["rows"] == stored["answer"]["rows"]
    assert shown["answer"]["columns"] == stored["answer"]["columns"]
    assert (ready[0]["index"], ready[0]["of"]) == (0, 1)

    last = progress[-1]
    assert last["finished"] and all(step["finished_at"] for step in last["history"])
    assert 0 <= last["first_result_ms"] <= last["total_ms"]
    assert ready[0]["elapsed_ms"] == last["first_result_ms"]
    assert turn.first_result_at == turn.ready[0].ready_at

    # Reconnecting replays the same steps and results, never runs anything again.
    again = run(app, routing, connected, turn.id)
    assert [e["part_id"] for e in again if e["type"] == "result_ready"] == turn.question_ids
    assert [e for e in again if e["type"] == "progress"][-1]["history"] == last["history"]


def test_narration_accumulates_the_agents_preface_and_the_data_facts(
    app, client, as_user, connected, model, enabled, scoped
):
    """The agent's sentence before a tool call and what its data result decided arrive as
    `narration` lines, each once, numbered in order, before the answer; a reconnect replays
    the same lines."""
    (sales,) = scoped(connected, [SALES])
    model.spec = COUNTED
    preface = "'건수'를 결제 기록으로 보겠습니다."
    routing = Model(
        tool("list_metrics", {}),
        ModelReply(
            [
                {"text": preface},
                {
                    "toolUse": {
                        "toolUseId": "call-2",
                        "name": "ask",
                        "input": {"question": "결제 건수"},
                    }
                },
            ]
        ),
        ModelReply([{"text": "결제 건수를 조회했습니다."}]),
    )
    receipt = create(client, as_user, connected)
    events = run(app, routing, connected, receipt["turn"]["id"])
    said = [e for e in events if e["type"] == "narration"]
    assert said and kinds(events).index("narration") < kinds(events).index("answer")
    assert [e["sequence"] for e in said] == list(range(1, len(said) + 1))
    assert [(line["text"], line["final"]) for line in said if line["source"] == "agent"] == [
        (TEST_COMMENTARY, True),
        (preface, True),
    ]
    host = {e["kind"]: e for e in said if e["source"] == "host"}
    assert host["metric"]["words"]["metric"] == "건수" and "'건수'" in host["metric"]["text"]
    assert {"rows", "no_rows"} & set(host)
    assert sales not in json.dumps(said, ensure_ascii=False)
    again = run(app, routing, connected, receipt["turn"]["id"])
    assert [e for e in again if e["type"] == "narration"] == said


def test_old_events_are_unchanged_by_the_new_ones(app, client, as_user, connected, model, enabled):
    model.spec = COUNTED
    routing = Model(
        tool("ask", {"question": "결제 건수"}),
        ModelReply([{"text": "결제 건수를 조회했습니다."}]),
    )
    receipt = create(client, as_user, connected)
    events = run(app, routing, connected, receipt["turn"]["id"])
    old = [e for e in events if e["type"] in OLD]
    assert [e for e in events if e["type"] not in OLD | NEW] == []
    # The new events only interleave: the old ones keep their order and their shape.
    assert old[0]["type"] == "accepted" and kinds(old)[-2:] == ["answer", "done"]
    fields = set(TurnView.model_fields)
    assert fields == {
        "id",
        "conversation_id",
        "status",
        "cancel_requested",
        "created_at",
        "finished_at",
        "model_id",
        "calls",
        "question_ids",
        "model_calls",
        "input_tokens",
        "output_tokens",
        "model_usd",
        "revision",
        "draft",
        "progress",
        # Completed readers receive the same scoped detailed history as SSE.
        "progress_detail",
        "withheld",
        # Added: the turn's narration kept after it ends, ignored by an old reader.
        "narration",
        # The latest observed plans replace prior attempts; they are not narration.
        "current_plans",
        "calculation_previews",
        # Added: the passages a document answer cites, for its card (agent_evidence).
        "document_evidence",
        # Additive, cumulative paragraphs available before final completion.
        "published_sections",
    }
    restored = client.get(
        f"/projects/{connected}/chat/turns/{receipt['turn']['id']}",
        headers=as_user("alice"),
    ).json()["turn"]["progress_detail"]
    assert restored["history"] == [e for e in events if e["type"] == "progress"][-1]["history"]
    for event in old:
        if event["type"] == "agent_turn":
            assert set(event["turn"]) == fields
    revisions = [e["turn"]["revision"] for e in old if e["type"] == "agent_turn"]
    assert revisions == sorted(revisions)
    answer = old[-2]
    assert answer["question"]["status"] == "chat"
    assert answer["question"]["answer"]["message"] == "결제 건수를 조회했습니다."
    shown = client.get(
        f"/projects/{connected}/chat/turns/{receipt['turn']['id']}", headers=as_user("alice")
    ).json()
    assert set(shown["turn"]) == fields  # the turn API is as it was


def test_a_calculation_that_asks_back_is_never_shown_early(
    app, client, as_user, connected, model, enabled
):
    model.spec = CLARIFY
    routing = Model(tool("ask", {"question": "하늘별 결제 건수"}))
    receipt = create(client, as_user, connected, question="하늘별 결제 건수 알려줘")
    events = run(app, routing, connected, receipt["turn"]["id"])
    turn = enabled.get(connected, receipt["turn"]["id"], "alice")
    child = app.state.questions.get(connected, turn.question_ids[0])
    assert child.status == "needs_clarification"
    assert "result_ready" not in kinds(events) and turn.ready == []
    # Its first useful result is the ask-back, the turn's answer.
    assert turn.first_result_at == turn.finished_at
    assert events[-2]["question"]["answer"]["message"] == child.answer.clarification.question


def test_a_split_shows_its_settled_part_alone_never_the_part_that_asks_back(
    app, client, as_user, connected, model, enabled, scoped
):
    compound = "결제 건수와 그 게임의 유저 수"
    ambiguous = "그 게임의 유저 수"

    class Asking(type(model)):
        def converse(self, **request):
            text = json.loads(request["messages"][-1]["content"][0]["text"])["question"]
            if text == ambiguous:
                asked = {"kind": "choice", "term": "그 게임", "question": "어느 게임인가요?"}
                spec = {"answerable": False, "clarify": asked}
            elif text == compound:
                spec = {"answerable": False, "reason": "두 계산", "parts": ["결제 건수", ambiguous]}
            else:
                spec = scoped(connected, COUNTED)
            return {
                "output": {"message": {"content": [{"toolUse": {"input": spec}}]}},
                "usage": {"inputTokens": 1, "outputTokens": 1},
            }

    app.state.question_runner.model_client = Asking
    app.state.question_runner.split_questions = True
    receipt = create(client, as_user, connected, question=compound)
    offered = run(app, Model(tool("ask", {"question": compound})), connected, receipt["turn"]["id"])
    first = enabled.get(connected, receipt["turn"]["id"], "alice")
    gate = app.state.questions.get(connected, first.question_ids[0])
    assert gate.status == "needs_clarification" and gate.parts == []
    assert gate.answer.scope_selection is not None
    assert "result_ready" not in kinds(offered) and first.ready == []
    confirmed = create(
        client,
        as_user,
        connected,
        nonce="split-progress-confirm",
        question=compound,
        conversation_id=first.conversation_id,
        reply_to=gate.id,
        reply={"scope_selection_id": gate.answer.scope_selection.id, "selected_parts": [0, 1]},
    )
    after_choice = Model()
    events = run(app, after_choice, connected, confirmed["turn"]["id"])
    assert after_choice.requests == []
    turn = enabled.get(connected, confirmed["turn"]["id"], "alice")
    parent = app.state.questions.get(connected, turn.question_ids[0])
    parts = {id: app.state.questions.get(connected, id) for id in parent.parts}
    answered = [id for id, part in parts.items() if part.status == "answered"]
    asking = [id for id, part in parts.items() if part.status == "needs_clarification"]
    assert len(answered) == 1 and len(asking) == 1
    ready = [e for e in events if e["type"] == "result_ready"]
    assert [e["part_id"] for e in ready] == answered
    assert ready[0]["of"] == 2 and ready[0]["index"] == parent.parts.index(answered[0])
    assert [p.part_id for p in turn.ready] == answered
    assert kinds(events).index("result_ready") < kinds(events).index("answer")
    # The split's data step counted its parts as they finished.
    data = [e for e in events if e["type"] == "progress" and e["step"] == "reading_data"]
    assert any(e["words"].get("total") == 2 for e in data)


def test_progress_speaks_the_turn_language(app, client, as_user, connected, model, enabled):
    model.spec = COUNTED
    receipt = create(client, as_user, connected, response_language="ja")
    routing = Model(tool("ask", {"question": "決済件数"}), ModelReply([{"text": "照会しました。"}]))
    events = run(app, routing, connected, receipt["turn"]["id"])
    progress = [e for e in events if e["type"] == "progress"]
    assert progress and all(e["language"] == "ja" for e in progress)
    assert any(e["text"] == "データを照会しています" for e in progress)


def test_a_withheld_turn_sends_no_progress_or_results(
    app, client, as_user, connected, model, enabled
):
    model.spec = COUNTED
    receipt = create(client, as_user, connected)
    run(
        app,
        Model(tool("ask", {"question": "결제 건수"}), ModelReply([{"text": "끝."}])),
        connected,
        receipt["turn"]["id"],
    )
    readable = enabled.readable
    enabled.readable = lambda turn, scope=None: False
    try:
        events = run(app, Model(), connected, receipt["turn"]["id"])
    finally:
        enabled.readable = readable
    assert NEW.isdisjoint(kinds(events))


def test_a_preface_taken_back_never_sends_a_lower_step_number(
    app, client, as_user, connected, enabled
):
    """A response streamed as text, then ended with a tool call: its compose step is taken
    back, but the step numbers a reader already got never go down nor are issued again
    (REVIEW d035bb96e #6)."""
    import asyncio

    from knoria_answerer.agent_stream import AgentServices, stream
    from knoria_answerer.stream import Services

    receipt = create(client, as_user, connected)
    seen_compose = asyncio.Event()

    class Prefacing(Model):
        async def stream(self, model_id, messages, tools, output_tokens, on_text):
            reply = self.responses.pop(0)
            text = [b["text"] for b in reply.content if "text" in b]
            if text:
                await on_text(text[0])
                await asyncio.wait_for(seen_compose.wait(), 2)
            return reply

    # Past one sentence: written as an answer, then ended with a tool call.
    preface = ModelReply(
        [
            {"text": "자료를 확인하겠습니다. 등록된 지표부터 봅니다."},
            {"toolUse": {"toolUseId": "call-1", "name": "list_metrics", "input": {}}},
        ]
    )
    routing = Prefacing(preface, ModelReply([{"text": "등록된 지표는 두 개입니다."}]))

    async def scenario():
        events = []
        async for event in stream(
            AgentServices(Services(api=app, poll_seconds=0.01), routing),
            "alice",
            connected,
            receipt["turn"]["id"],
        ):
            events.append(event)
            if event["type"] == "progress" and event["step"] == "composing":
                seen_compose.set()
        return events

    events = asyncio.run(asyncio.wait_for(scenario(), 10))
    progress = [e for e in events if e["type"] == "progress"]
    assert "composing" in [e["step"] for e in progress]  # the preface was observed
    numbers = [e["sequence"] for e in progress]
    assert numbers == sorted(numbers), numbers
    # A number names one step: never a different step under a number already sent.
    named: dict[int, str] = {}
    for event in progress:
        for step in event["history"]:
            assert step["sequence"] <= event["sequence"]
        first = named.setdefault(event["sequence"], event["step"])
        assert first == event["step"] or first == "composing", (event["sequence"], first)
    turn = enabled.get(connected, receipt["turn"]["id"], "alice")
    assert [s.sequence for s in turn.steps] == sorted({s.sequence for s in turn.steps})
    assert "composing" not in [s.step for s in turn.steps[:-1]]


def test_a_one_sentence_preface_before_the_tools_is_never_said_as_composing(
    app, client, as_user, connected, enabled
):
    """The prompt's one brief sentence before the tools streams as the step the turn is
    in; the final answer's text, past one sentence, is the composing step."""
    import asyncio

    from knoria_answerer.agent_stream import AgentServices, stream
    from knoria_answerer.stream import Services

    receipt = create(client, as_user, connected)

    class Prefacing(Model):
        async def stream(self, model_id, messages, tools, output_tokens, on_text):
            reply = self.responses.pop(0)
            for block in reply.content:
                if "text" in block:
                    for piece in block["text"].split("|"):
                        await on_text(piece)
                        await asyncio.sleep(0.4)  # past the draft's flush interval
            return reply

    preface = ModelReply(
        [
            {"text": "등록된 지표를 확인하겠습니다."},
            {"toolUse": {"toolUseId": "call-1", "name": "list_metrics", "input": {}}},
        ]
    )
    answer = ModelReply([{"text": "등록된 지표는 두 개입니다.| 첫째는 결제 건수입니다."}])
    routing = Prefacing(preface, answer)

    async def scenario():
        events = []
        async for event in stream(
            AgentServices(Services(api=app, poll_seconds=0.01), routing),
            "alice",
            connected,
            receipt["turn"]["id"],
        ):
            events.append(event)
        return events

    events = asyncio.run(asyncio.wait_for(scenario(), 10))
    steps = [e["step"] for e in events if e["type"] == "progress"]
    assert "composing" in steps
    assert "checking_definition" in steps[: steps.index("composing")]


def test_a_document_the_reader_can_no_longer_see_is_not_named_again(
    app, client, as_user, connected, enabled
):
    """A turn that read a document ends (failed: the document went away), and its
    progress replayed on reconnect names it no more: every step's words pass the reader's
    current document access, as the live events do (REVIEW d035bb96e #7)."""
    from datetime import UTC, datetime

    from application.questions.agent_models import ToolCall
    from application.questions.agent_steps import close, step_to
    from core.documents.model import Document

    name = "비공개 인수 검토 자료.pdf"
    app.state.documents.put(
        Document(
            id="doc-private",
            project_id=connected,
            name=name,
            media_type="application/pdf",
            uploaded_by="alice",
            uploaded_at=datetime.now(UTC),
            status="analyzed",
            analysis_version=1,
        )
    )
    receipt = create(client, as_user, connected)
    turn = enabled.claim(enabled.get(connected, receipt["turn"]["id"], "alice"))
    turn.calls.append(
        ToolCall(id="read", name="get_document_evidence", arguments={"document_id": "doc-private"})
    )
    step_to(turn, "understanding")
    step_to(turn, "reading_documents", "read", {"document": name})
    turn.status, turn.error = "failed", "답변에 사용한 자료가 삭제되거나 철회되었습니다."
    turn.finished_at = datetime.now(UTC)
    close(turn, turn.finished_at)
    enabled.save(turn)

    visible = run(app, Model(), connected, turn.id)
    assert name in json.dumps([e for e in visible if e["type"] == "progress"], ensure_ascii=False)

    app.state.documents.delete(connected, "doc-private")
    events = run(app, Model(), connected, turn.id)
    progress = [e for e in events if e["type"] == "progress"]
    assert progress, "the steps are still told, without the name"
    assert name not in json.dumps(progress, ensure_ascii=False)
    read = next(s for s in progress[-1]["history"] if s["step"] == "reading_documents")
    assert read["words"] == {} and read["text"] == "자료를 읽고 있습니다"


def test_a_stop_between_progress_and_a_result_sends_no_result(
    app, client, as_user, connected, model, enabled
):
    """A turn stopped while a reader was being sent its progress is sent no result after
    (the stop is read again before each result_ready)."""
    import asyncio

    from knoria_answerer.agent_stream import AgentServices, stream
    from knoria_answerer.stream import Services

    model.spec = COUNTED
    receipt = create(client, as_user, connected)
    run(
        app,
        Model(tool("ask", {"question": "결제 건수"}), ModelReply([{"text": "끝."}])),
        connected,
        receipt["turn"]["id"],
    )

    # The finished turn is read as one still being stopped: the replay's progress goes
    # first, then the stop lands.
    async def scenario():
        events = []
        async for event in stream(
            AgentServices(Services(api=app, poll_seconds=0.01), Model()),
            "alice",
            connected,
            receipt["turn"]["id"],
        ):
            events.append(event)
            if event["type"] == "progress":
                held = enabled.turns.get(connected, receipt["turn"]["id"])
                held.cancel_requested = True
                enabled.turns.save(held)
        return events

    events = asyncio.run(asyncio.wait_for(scenario(), 10))
    assert "progress" in kinds(events) and "result_ready" not in kinds(events)
