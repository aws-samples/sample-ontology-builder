"""A slow split sibling cannot hide a choice or restart an already planned query set."""

import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from mcp_contract.agent import ModelTools

from application.questions.agent_loop import AgentLoop
from application.questions.agent_models import AgentLimits, AgentTurn, ToolCall
from application.questions.agent_store import TurnChanged
from application.questions.question_store import AnsweredScope, Question, update
from application.refusals import Refused
from core.query.answer import Answer
from core.query.firewall import EVERYTHING
from core.query.scope_selection import scope_selection, selected_parts
from core.query.spec import Clarification, Option
from knoria_answerer.agent_stream import AgentServices, stream
from knoria_answerer.stream import Services
from packages.apps.answerer.tests.test_agent import Model, create, run, tool


@pytest.fixture
def enabled(app):
    app.state.agent_chat = True
    app.state.agent_service.limits = AgentLimits(admission_wait_seconds=2)
    return app.state.agent_service


class StoredSplit:
    """A fake durable worker: one slow query, one result, one real persisted choice."""

    def __init__(
        self,
        app,
        *,
        scope=False,
        reply_status="answered",
        reply_message="This child could not complete.",
    ):
        self.app, self.scope, self.reply_status = app, scope, reply_status
        self.reply_message = reply_message
        self.started = []
        self.parent = None
        self.parts = []
        self.reply_parts = []

    def child(self, parent, suffix, text, status, answer=None):
        child = Question(
            id=f"{parent.id}-{suffix}",
            project_id=parent.project_id,
            conversation_id=parent.conversation_id,
            question=text,
            asked_by=parent.asked_by,
            asked_at=parent.asked_at,
            status=status,
            parent_id=parent.id,
            agent_turn_id=parent.agent_turn_id,
            answered_within=AnsweredScope.of(EVERYTHING),
            answer=answer,
        )
        self.app.state.questions.put(child)
        return child

    def start(self, question):
        self.started.append(question.id)
        if question.term_answer:
            if self.scope:
                original = self.app.state.questions.get(
                    question.project_id, question.term_answer.question_id
                )
                texts = selected_parts(
                    original.answer.scope_selection,
                    question.term_answer.scope_selection_id,
                    question.term_answer.selected_parts,
                )
                self.reply_parts = [
                    self.child(
                        question,
                        str(index),
                        text,
                        "answered",
                        Answer(
                            question=text, status="answered", knowledge_version=1, rows=[[text]]
                        ),
                    )
                    for index, text in enumerate(texts)
                ]
                answer = Answer(
                    question=question.question,
                    status="split",
                    knowledge_version=1,
                    parts=texts,
                )
                parts = [child.id for child in self.reply_parts]
            else:
                answer = Answer(
                    question=question.question,
                    status=self.reply_status,
                    knowledge_version=1,
                    columns=["result"],
                    rows=[["selected child result"]] if self.reply_status == "answered" else [],
                    message="" if self.reply_status == "answered" else self.reply_message,
                )
                parts = []
            update(
                self.app.state.questions,
                question.project_id,
                question.id,
                lambda q: q.model_copy(
                    update={
                        "status": answer.status,
                        "answer": answer,
                        "parts": parts,
                        "answered_within": AnsweredScope.of(EVERYTHING),
                    }
                ),
            )
            return
        self.parent = question
        selection = scope_selection("Choose this child's regions", 1, ["EU query", "US query"])
        choice = Answer(
            question="Choose this child's regions" if self.scope else "JAI device record",
            status="needs_clarification",
            knowledge_version=1,
            clarification=Clarification(
                kind="choice",
                term="device",
                question="Choose the regions" if self.scope else "Which customer scope?",
                options=[]
                if self.scope
                else [Option(label="Current customer", meaning="Use current customer")],
            ),
            scope_selection=selection if self.scope else None,
        )
        self.parts = [
            self.child(question, "slow", "Slow ledger query", "running"),
            self.child(
                question,
                "ready",
                "Already completed query",
                "answered",
                Answer(
                    question="Already completed query",
                    status="answered",
                    knowledge_version=1,
                    columns=["count"],
                    rows=[["12"]],
                ),
            ),
            self.child(question, "choice", choice.question, "needs_clarification", choice),
        ]
        update(
            self.app.state.questions,
            question.project_id,
            question.id,
            lambda q: q.model_copy(
                update={
                    "status": "split",
                    "parts": [child.id for child in self.parts],
                    "answer": Answer(
                        question=q.question,
                        status="split",
                        knowledge_version=1,
                        parts=[child.question for child in self.parts],
                    ),
                    "answered_within": AnsweredScope.of(EVERYTHING),
                }
            ),
        )

    def compare(self, question):
        raise AssertionError("A clarification must not start comparison")


def first_choice(app, client, as_user, connected, worker):
    app.state.question_starter = worker
    routing = Model(tool("ask", {"question": "Query all planned services"}))
    receipt = create(client, as_user, connected, question="Show every requested service")

    async def scenario():
        return [
            event
            async for event in stream(
                AgentServices(Services(api=app, poll_seconds=0.01), routing),
                "alice",
                connected,
                receipt["turn"]["id"],
            )
        ]

    # The fake slow child NEVER finishes during this call. Waiting for it would time out.
    events = asyncio.run(asyncio.wait_for(scenario(), 3))
    return receipt, routing, events


def test_pending_sibling_does_not_hide_choice_and_survives_parent_completion(
    app, client, as_user, connected, enabled
):
    worker = StoredSplit(app)
    receipt, routing, events = first_choice(app, client, as_user, connected, worker)
    turn = enabled.get(connected, receipt["turn"]["id"], "alice")
    assert turn.status == "completed" and turn.text.endswith("Which customer scope?")
    assert "12" in turn.text
    assert len(routing.requests) == 1
    assert enabled.turns.active("alice") is None
    assert {worker.parent.id, *(part.id for part in worker.parts)} <= set(turn.question_ids)
    slow, ready, choice = [app.state.questions.get(connected, part.id) for part in worker.parts]
    assert slow.status == "running" and not slow.cancel_requested
    assert ready.answer.rows == [["12"]] and choice.status == "needs_clarification"
    assert [event["part_id"] for event in events if event["type"] == "result_ready"] == [ready.id]
    assert len(worker.started) == 1
    run(app, routing, connected, turn.id)
    assert len(worker.started) == 1 and len(routing.requests) == 1
    # The durable worker may finish after the agent stream has ended.
    update(
        app.state.questions,
        connected,
        slow.id,
        lambda q: q.model_copy(
            update={
                "status": "answered",
                "answer": Answer(question=q.question, status="answered", knowledge_version=1),
            }
        ),
    )
    late = client.get(f"/projects/{connected}/chat/questions/{slow.id}", headers=as_user("alice"))
    assert late.status_code == 200 and late.json()["status"] == "answered"
    assert app.state.questions.get(connected, ready.id).answer.rows == [["12"]]


@pytest.mark.parametrize("scope", [False, True])
def test_reply_to_one_child_keeps_its_results_without_replanning_other_services(
    app, client, as_user, connected, enabled, scope
):
    worker = StoredSplit(app, scope=scope)
    receipt, _, _ = first_choice(app, client, as_user, connected, worker)
    prior = enabled.get(connected, receipt["turn"]["id"], "alice")
    choice = worker.parts[-1]
    reply = (
        {"scope_selection_id": choice.answer.scope_selection.id, "selected_parts": [1, 0]}
        if scope
        else {"option": 0}
    )
    body = {
        "question": "Show every requested service",
        "conversation_id": prior.conversation_id,
        "reply_to": choice.id,
        "reply": reply,
    }
    second = create(client, as_user, connected, nonce="child-reply-request", **body)
    # Any planner call would issue the broad query again; it must never be consulted.
    routing = Model(tool("ask", {"question": "Restart every other service"}))
    events = run(app, routing, connected, second["turn"]["id"])
    current = enabled.get(connected, second["turn"]["id"], "alice")
    assert current.status == "completed" and current.completion_ready and current.reply_applied
    assert current.text == "" and current.model_calls == 0 and routing.requests == []
    assert len(worker.started) == 2
    assert [call.name for call in current.calls] == ["reply"]
    result = app.state.questions.get(connected, current.calls[0].question_id)
    if scope:
        assert result.status == "split"
        assert [part.question for part in worker.reply_parts] == ["EU query", "US query"]
        assert {part.id for part in worker.reply_parts} <= set(current.question_ids)
    else:
        assert result.status == "answered" and result.answer.rows == [["selected child result"]]
    assert result.id in events[-2]["question"]["parts"]
    assert app.state.questions.get(connected, worker.parts[0].id).status == "running"
    assert not app.state.questions.get(connected, worker.parts[0].id).cancel_requested
    repeated = create(client, as_user, connected, nonce="child-reply-request", **body)
    assert repeated["turn"]["id"] == current.id
    run(app, routing, connected, current.id)
    assert len(worker.started) == 2 and routing.requests == []


@pytest.mark.parametrize("status", ["failed", "not_answerable", "cancelled"])
def test_child_reply_failure_or_cancellation_does_not_replan_or_cancel_siblings(
    app, client, as_user, connected, enabled, status
):
    worker = StoredSplit(app, reply_status=status)
    receipt, _, _ = first_choice(app, client, as_user, connected, worker)
    prior = enabled.get(connected, receipt["turn"]["id"], "alice")
    second = create(
        client,
        as_user,
        connected,
        nonce="failed-child-reply",
        question="Show every requested service",
        conversation_id=prior.conversation_id,
        reply_to=worker.parts[-1].id,
        reply={"option": 0},
    )
    routing = Model(tool("ask", {"question": "Restart other services"}))
    run(app, routing, connected, second["turn"]["id"])
    current = enabled.get(connected, second["turn"]["id"], "alice")
    assert current.status == ("cancelled" if status == "cancelled" else "completed")
    assert routing.requests == [] and len(worker.started) == 2
    slow = app.state.questions.get(connected, worker.parts[0].id)
    assert slow.status == "running" and not slow.cancel_requested


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        ("en", "The calculation could not be completed with the selected conditions."),
        ("ja", "選択した条件で計算を完了できませんでした。"),
    ],
)
def test_empty_child_failure_uses_the_selected_language_without_another_model_call(
    app, client, as_user, connected, enabled, language, expected
):
    worker = StoredSplit(app, reply_status="not_answerable", reply_message="")
    receipt, _, _ = first_choice(app, client, as_user, connected, worker)
    prior = enabled.get(connected, receipt["turn"]["id"], "alice")
    second = create(
        client,
        as_user,
        connected,
        nonce="localized-child-reply",
        question="Show every requested service",
        conversation_id=prior.conversation_id,
        response_language=language,
        reply_to=worker.parts[-1].id,
        reply={"option": 0},
    )
    routing = Model()
    events = run(app, routing, connected, second["turn"]["id"])
    assert events[-2]["question"]["answer"]["message"] == expected
    assert routing.requests == []


def test_sibling_found_inside_default_settles_choice_before_deciding_to_return_early():
    now = datetime.now(UTC)
    turn = AgentTurn(
        id="turn",
        project_id="project",
        user="reader",
        request_id="split-wait-request",
        conversation_id="conversation",
        question="Find device",
        model_id="test",
        created_at=now,
        deadline=now + timedelta(minutes=5),
        scope=AnsweredScope.of(EVERYTHING),
    )
    rows = {
        "parent": {"question_id": "parent", "status": "split", "parts": ["ask", "found", "slow"]},
        "ask": {
            "question_id": "ask",
            "status": "needs_clarification",
            "clarification": {
                "term": "device-123",
                "question": "범위를 고르세요.",
                # As outside_default.asked_back carries it: the code's, not its words.
                "outside": {"values": ["customer-1"], "language": "ko"},
                "options": [
                    {
                        "meaning": (
                            "'device-123'은(는) 기본 필터 '우리 회사'(customer-1)의 행에서 찾음"
                        )
                    },
                    {
                        "meaning": (
                            "'device-123'은(는) 기본 필터 '우리 회사'를 걸지 않고 "
                            "볼 수 있는 전체 고객사의 행에서 찾음"
                        )
                    },
                ],
            },
        },
        "found": {
            "question_id": "found",
            "status": "answered",
            "rows": [["device-123"]],
            "sql": "SELECT device_id FROM devices WHERE device_id = 'device-123'",
        },
        "slow": {"question_id": "slow", "status": "running"},
    }
    waits = []

    async def wait(_timeout):
        waits.append(1)
        rows["slow"]["status"] = "answered"

    @asynccontextmanager
    async def watch(*_args):
        yield SimpleNamespace(wait=wait)

    async def read(_name, *, question_id):
        return deepcopy(rows[question_id])

    async def no_change(_turn):
        pass

    tools = ModelTools(
        SimpleNamespace(watch=watch, call=read),
        lambda _call: None,
        no_change,
        no_change,
    )
    result = asyncio.run(
        tools._wait_question(
            turn, ToolCall(id="call", name="ask", arguments={}, question_id="parent")
        )
    )
    assert waits == [1]
    assert [part["status"] for part in result["part_results"]] == ["answered"] * 3
    assert "clarification" not in result["part_results"][0]


def test_terminal_child_reply_checkpoint_resumes_without_repeating_work_or_planning(
    app, client, as_user, connected, enabled, monkeypatch
):
    from knoria_api.agent_run import run_turn

    worker = StoredSplit(app)
    receipt, _, _ = first_choice(app, client, as_user, connected, worker)
    prior = enabled.get(connected, receipt["turn"]["id"], "alice")
    second = create(
        client,
        as_user,
        connected,
        nonce="checkpointed-child-reply",
        question="Show every requested service",
        conversation_id=prior.conversation_id,
        reply_to=worker.parts[-1].id,
        reply={"option": 0},
    )
    original = AgentLoop.checkpoint

    async def interrupted(self, turn):
        await original(self, turn)
        if turn.status == "running" and turn.reply_applied and turn.completion_ready:
            raise TurnChanged()

    monkeypatch.setattr(AgentLoop, "checkpoint", interrupted)
    turn = enabled.get(connected, second["turn"]["id"], "alice")
    claimed = enabled.claim(turn)
    assert claimed is not None
    asyncio.run(run_turn(app, enabled, Model(), claimed, poll_seconds=0.01))
    saved = enabled.get(connected, claimed.id, "alice")
    assert saved.status == "running" and saved.reply_applied and saved.completion_ready
    assert len(worker.started) == 2
    monkeypatch.setattr(AgentLoop, "checkpoint", original)
    saved.lease_until = datetime.now(UTC) - timedelta(seconds=1)
    enabled.turns.save(saved)
    routing = Model(tool("ask", {"question": "Restart other services"}))
    run(app, routing, connected, saved.id)
    assert enabled.get(connected, saved.id, "alice").status == "completed"
    assert len(worker.started) == 2 and routing.requests == []


@pytest.mark.parametrize(
    "result",
    [
        {"status": "answered", "withheld": "access.narrowed"},
        {"tool_error": True, "status_code": 403, "message": "Access denied"},
    ],
)
def test_unreadable_child_reply_is_not_completed_as_a_success(result):
    original = SimpleNamespace(parent_id="split-parent", asked_by="alice", conversation_id="c")
    service = SimpleNamespace(questions=SimpleNamespace(get=lambda *_: original))
    turn = SimpleNamespace(project_id="p", reply_to="child", user="alice", conversation_id="c")
    loop = AgentLoop(service, Model(), SimpleNamespace())
    call = ToolCall(id="user-reply", name="reply", arguments={}, result=result)
    with pytest.raises(Refused) as refused:
        asyncio.run(loop._finish_child_reply(turn, call))
    assert refused.value.status_code == 403
