"""One durable host turn applies independent reviewed replies, never a shared scope."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from mcp_contract.agent import ModelTools
from mcp_contract.client import McpCallError, ProjectClient

from application.questions.agent_loop import AgentLoop
from application.questions.agent_models import AgentLimits
from application.questions.agent_store import TurnChanged
from application.questions.question_store import AnsweredScope, Conversation, Question, update
from core.query.answer import Answer
from core.query.firewall import EVERYTHING, DataScope
from core.query.spec import Clarification, Option
from knoria_api.agent_run import run_turn
from packages.apps.answerer.tests.test_agent import Model, create, run, tool


@pytest.fixture
def enabled(app):
    app.state.agent_chat = True
    app.state.agent_service.limits = AgentLimits(admission_wait_seconds=1)
    return app.state.agent_service


def pending(app, project, count=2):
    now = datetime.now(UTC)
    app.state.conversations.put(
        Conversation(
            id="batch-conversation",
            project_id=project,
            title="Independent scopes",
            created_by="alice",
            created_at=now,
            updated_at=now,
        )
    )
    questions = []
    for index in range(count):
        question = Question(
            id=f"pending-scope-{index}",
            project_id=project,
            conversation_id="batch-conversation",
            question=f"Service {index} device record",
            asked_by="alice",
            asked_at=now,
            status="needs_clarification",
            parent_id="planned-services",
            agent_turn_id="original-agent",
            answered_within=AnsweredScope.of(EVERYTHING),
            answer=Answer(
                question=f"Service {index} device record",
                status="needs_clarification",
                knowledge_version=app.state.knowledge.active(project).version,
                clarification=Clarification(
                    kind="choice",
                    term=f"service-{index}",
                    question=f"Choose service {index}'s scope",
                    options=[
                        Option(label="Own records", meaning=f"Service {index} own rows"),
                        Option(label="All permitted records", meaning=f"Service {index} all rows"),
                    ],
                ),
            ),
        )
        app.state.questions.put(question)
        questions.append(question)
    return questions


def batch_body(questions):
    items = [
        {
            "question_id": question.id,
            "knowledge_version": question.answer.knowledge_version,
            "clarification": question.answer.clarification.model_dump(mode="json"),
            "scope_selection": None,
            "reply": {"option": index % 2, "remember": False},
        }
        for index, question in enumerate(questions)
    ]
    return {
        "question": "Review the selected service scopes",
        "conversation_id": questions[0].conversation_id,
        "reply_to": items[0]["question_id"],
        "reply": items[0]["reply"],
        "reply_batch": items,
    }


class Worker:
    def __init__(self, app, *, asks_again=False, after=None):
        self.app, self.asks_again, self.after = app, asks_again, after
        self.started = []

    def start(self, question):
        reply = question.term_answer
        assert reply is not None
        self.started.append((question.id, reply.question_id, reply.option))
        again = self.asks_again and len(self.started) == 1
        answer = Answer(
            question=question.question,
            status="needs_clarification" if again else "answered",
            knowledge_version=1,
            columns=[] if again else ["source question", "option"],
            rows=[] if again else [[reply.question_id, str(reply.option)]],
            clarification=Clarification(
                kind="choice", term="another condition", question="Choose the remaining condition"
            )
            if again
            else None,
        )
        update(
            self.app.state.questions,
            question.project_id,
            question.id,
            lambda q: q.model_copy(
                update={
                    "status": answer.status,
                    "answer": answer,
                    "answered_within": AnsweredScope.of(EVERYTHING),
                }
            ),
        )
        if self.after:
            self.after(question)

    def compare(self, question):
        raise AssertionError("Batch replies do not request comparisons")


def submit(app, client, as_user, project, *, count=2, worker=None):
    questions = pending(app, project, count)
    worker = worker or Worker(app)
    app.state.question_starter = worker
    body = batch_body(questions)
    receipt = create(client, as_user, project, nonce="reviewed-reply-batch", **body)
    return questions, worker, body, receipt


def test_reviewed_batch_applies_each_distinct_choice_sequentially_with_no_model(
    app, client, as_user, connected, enabled
):
    questions, worker, body, receipt = submit(app, client, as_user, connected)
    model = Model(tool("ask", {"question": "This must not be replanned"}))
    events = run(app, model, connected, receipt["turn"]["id"])
    turn = enabled.get(connected, receipt["turn"]["id"], "alice")
    assert turn.status == "completed" and turn.completion_ready and turn.reply_applied
    assert model.requests == [] and turn.model_calls == 0
    assert [call.id for call in turn.calls] == ["user-reply-0", "user-reply-1"]
    assert all(call.status == "completed" and call.finished_at for call in turn.calls)
    assert all(call.result and call.result["status"] == "answered" for call in turn.calls)
    assert [entry[1:] for entry in worker.started] == [(questions[0].id, 0), (questions[1].id, 1)]
    assert turn.reply_to == questions[0].id and turn.reply.option == 0
    for index, call in enumerate(turn.calls):
        result = app.state.questions.get(connected, call.question_id)
        assert result.id == turn.question_id_for(call.id)
        assert result.term_answer.question_id == questions[index].id
        assert result.answer.rows == [[questions[index].id, str(index)]]
        assert app.state.questions.get(connected, questions[index].id).status == "clarified"
        assert call.question_id in events[-2]["question"]["parts"]
    assert enabled.turns.active("alice") is None
    again = create(client, as_user, connected, nonce="reviewed-reply-batch", **body)
    assert again["turn"]["id"] == turn.id
    run(app, model, connected, turn.id)
    assert len(worker.started) == 2 and model.requests == []


def test_changed_middle_item_remains_pending_while_other_batch_receipts_survive(
    app, client, as_user, connected, enabled
):
    questions, worker, _, receipt = submit(app, client, as_user, connected, count=3)
    changed = questions[1].model_copy(deep=True)
    changed.answer.clarification.question = "The scope choices changed after review"
    app.state.questions.put(changed)
    model = Model()
    run(app, model, connected, receipt["turn"]["id"])
    turn = enabled.get(connected, receipt["turn"]["id"], "alice")
    assert turn.status == "completed" and turn.completion_ready
    assert [call.status for call in turn.calls] == ["completed", "failed", "completed"]
    assert turn.calls[1].result["status_code"] == 409
    assert [entry[1] for entry in worker.started] == [questions[0].id, questions[2].id]
    assert app.state.questions.get(connected, questions[1].id).status == "needs_clarification"
    assert app.state.questions.get(connected, turn.calls[1].question_id) is None
    assert all(
        app.state.questions.get(connected, turn.calls[index].question_id).status == "answered"
        for index in (0, 2)
    )
    assert "일부" in turn.text and model.requests == []


@pytest.mark.parametrize("cut", ["accepted", "finished"])
def test_reclaimed_batch_uses_fixed_receipts_without_applying_first_item_twice(
    app, client, as_user, connected, enabled, monkeypatch, cut
):
    _, worker, _, receipt = submit(app, client, as_user, connected)
    original = AgentLoop.checkpoint
    stopped = False

    async def interrupt(self, turn):
        nonlocal stopped
        await original(self, turn)
        first = next((call for call in turn.calls if call.id == "user-reply-0"), None)
        if stopped or first is None:
            return
        reached = (
            first.question_id in turn.question_ids and first.finished_at is None
            if cut == "accepted"
            else first.finished_at is not None
        )
        if reached:
            stopped = True
            raise TurnChanged()

    monkeypatch.setattr(AgentLoop, "checkpoint", interrupt)
    claimed = enabled.claim(enabled.get(connected, receipt["turn"]["id"], "alice"))
    assert claimed is not None
    model = Model()
    asyncio.run(run_turn(app, enabled, model, claimed, poll_seconds=0.01))
    saved = enabled.get(connected, claimed.id, "alice")
    assert stopped and saved.status == "running"
    assert len(worker.started) == (1 if cut == "accepted" else 2)
    monkeypatch.setattr(AgentLoop, "checkpoint", original)
    saved.lease_until = datetime.now(UTC) - timedelta(seconds=1)
    enabled.turns.save(saved)
    run(app, model, connected, saved.id)
    resumed = enabled.get(connected, saved.id, "alice")
    assert resumed.status == "completed" and resumed.completion_ready
    assert len(worker.started) == 2
    assert len({id for id, _, _ in worker.started}) == 2
    assert model.requests == []


def test_accepted_item_read_failure_keeps_its_result_and_continues_other_items(
    app, client, as_user, connected, enabled, monkeypatch
):
    questions, worker, _, receipt = submit(app, client, as_user, connected)
    original = ProjectClient.call
    failed = False

    async def read(self, name, **args):
        nonlocal failed
        if name == "get_question" and worker.started and not failed:
            failed = True
            raise McpCallError(503, "Temporary result read failure")
        return await original(self, name, **args)

    monkeypatch.setattr(ProjectClient, "call", read)
    run(app, Model(), connected, receipt["turn"]["id"])
    turn = enabled.get(connected, receipt["turn"]["id"], "alice")
    assert turn.status == "completed" and len(worker.started) == 2
    assert [call.status for call in turn.calls] == ["failed", "completed"]
    assert all(app.state.questions.get(connected, q.id).status == "clarified" for q in questions)
    assert all(
        app.state.questions.get(connected, call.question_id).status == "answered"
        for call in turn.calls
    )


def test_new_question_from_one_reply_is_not_automatically_answered_by_later_choices(
    app, client, as_user, connected, enabled
):
    questions, worker, _, receipt = submit(
        app, client, as_user, connected, worker=Worker(app, asks_again=True)
    )
    model = Model()
    run(app, model, connected, receipt["turn"]["id"])
    turn = enabled.get(connected, receipt["turn"]["id"], "alice")
    assert turn.status == "completed" and len(worker.started) == 2
    first_result = app.state.questions.get(connected, turn.calls[0].question_id)
    assert first_result.status == "needs_clarification"
    assert first_result.answer.clarification.question == "Choose the remaining condition"
    assert worker.started[1][1] == questions[1].id
    assert model.requests == []


def test_permission_change_stops_the_batch_before_any_later_reply(
    app, client, as_user, connected, enabled
):
    def narrow(question):
        app.state.projects.set_scope(connected, "alice", DataScope(tables=frozenset()))

    questions, worker, _, receipt = submit(
        app, client, as_user, connected, worker=Worker(app, after=narrow)
    )
    model = Model()
    claimed = enabled.claim(enabled.get(connected, receipt["turn"]["id"], "alice"))
    assert claimed is not None
    # Exercise the worker fence independently of the observer's reconnect heartbeat
    # after the observer itself loses access to the original scope.
    asyncio.run(run_turn(app, enabled, model, claimed, poll_seconds=0.01))
    turn = enabled.get(connected, receipt["turn"]["id"], "alice")
    assert turn.status == "failed" and len(worker.started) == 1
    assert app.state.questions.get(connected, questions[1].id).status == "needs_clarification"
    assert model.requests == []


def test_cancellation_after_first_receipt_prevents_the_next_batch_reply(
    app, client, as_user, connected, enabled
):
    questions, worker, _, receipt = submit(app, client, as_user, connected)

    def cancel(_question):
        pending_turn = enabled.get(connected, receipt["turn"]["id"], "alice")
        pending_turn.cancel_requested = True
        enabled.turns.save(pending_turn)

    worker.after = cancel
    claimed = enabled.claim(enabled.get(connected, receipt["turn"]["id"], "alice"))
    assert claimed is not None
    model = Model()
    asyncio.run(run_turn(app, enabled, model, claimed, poll_seconds=0.01))
    turn = enabled.get(connected, receipt["turn"]["id"], "alice")
    assert turn.status == "cancelled" and len(worker.started) == 1
    assert app.state.questions.get(connected, questions[1].id).status == "needs_clarification"
    assert app.state.questions.get(connected, worker.started[0][0]).status == "answered"
    assert model.requests == []


@pytest.mark.parametrize(
    "fatal",
    [
        {"tool_error": True, "status_code": 401, "message": "Sign in again"},
        {"tool_error": True, "status_code": 403, "message": "Access denied"},
        {"status": "answered", "withheld": "scope changed"},
        {"status": "cancelled"},
    ],
)
def test_reclaimed_batch_honors_a_terminal_item_checkpoint_before_dispatching_more(
    app, client, as_user, connected, enabled, monkeypatch, fatal
):
    questions, worker, _, receipt = submit(app, client, as_user, connected)
    original = AgentLoop.checkpoint
    executed = []
    interrupted = False

    async def rejected(self, turn, call):
        executed.append(call.id)
        assert call.id == "user-reply-0", "A terminal item must prevent later dispatch"
        return dict(fatal)

    async def checkpoint(self, turn):
        nonlocal interrupted
        await original(self, turn)
        first = next((call for call in turn.calls if call.id == "user-reply-0"), None)
        if not interrupted and first is not None and first.finished_at is not None:
            interrupted = True
            raise TurnChanged()

    monkeypatch.setattr(ModelTools, "start_reply", rejected)
    monkeypatch.setattr(AgentLoop, "checkpoint", checkpoint)
    claimed = enabled.claim(enabled.get(connected, receipt["turn"]["id"], "alice"))
    assert claimed is not None
    asyncio.run(run_turn(app, enabled, Model(), claimed, poll_seconds=0.01))
    saved = enabled.get(connected, claimed.id, "alice")
    assert interrupted and saved.status == "running"
    assert saved.calls[0].finished_at is not None
    monkeypatch.setattr(AgentLoop, "checkpoint", original)
    saved.lease_until = datetime.now(UTC) - timedelta(seconds=1)
    enabled.turns.save(saved)
    resumed = enabled.claim(saved)
    assert resumed is not None
    asyncio.run(run_turn(app, enabled, Model(), resumed, poll_seconds=0.01))
    ended = enabled.get(connected, saved.id, "alice")
    assert ended.status == ("cancelled" if fatal.get("status") == "cancelled" else "failed")
    assert executed == ["user-reply-0"] and worker.started == []
    assert app.state.questions.get(connected, questions[1].id).status == "needs_clarification"


def test_reviewed_batch_skips_unrelated_model_history_and_evidence(
    app, client, as_user, connected, enabled, monkeypatch
):
    from knoria_api import agent_run

    _, worker, _, receipt = submit(app, client, as_user, connected)
    model = Model()
    claimed = enabled.claim(enabled.get(connected, receipt["turn"]["id"], "alice"))
    assert claimed is not None
    original = ProjectClient.data

    async def no_history(self, kind, *args, **kwargs):
        assert kind != "conversation", "Reviewed replies need no model conversation history"
        return await original(self, kind, *args, **kwargs)

    def no_inherited_evidence(*args, **kwargs):
        raise AssertionError("A host-only batch must not inherit unrelated model evidence")

    monkeypatch.setattr(ProjectClient, "data", no_history)
    monkeypatch.setattr(agent_run, "earlier_context", no_inherited_evidence)
    asyncio.run(run_turn(app, enabled, model, claimed, poll_seconds=0.01))
    turn = enabled.get(connected, claimed.id, "alice")
    assert turn.status == "completed" and turn.completion_ready
    assert len(worker.started) == 2 and model.requests == []
    assert turn.source_revisions == {} and turn.collection_revisions == {}


def test_batch_history_bypass_still_validates_already_pinned_sources(
    app, client, as_user, connected, enabled
):
    _, worker, _, receipt = submit(app, client, as_user, connected)
    claimed = enabled.claim(enabled.get(connected, receipt["turn"]["id"], "alice"))
    assert claimed is not None
    # A recovered turn's own evidence remains authoritative even though a fresh
    # host batch does not need to fetch or import evidence from earlier turns.
    claimed.source_revisions = {"removed-document": {"analysis_version": 1}}
    enabled.save(claimed)
    model = Model()
    asyncio.run(run_turn(app, enabled, model, claimed, poll_seconds=0.01))
    turn = enabled.get(connected, claimed.id, "alice")
    assert turn.status == "failed" and worker.started == []
    assert model.requests == []
    assert "자료" in turn.error
