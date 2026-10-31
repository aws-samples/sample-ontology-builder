"""Two durable ordinary replies run together; intake and host writes remain serial."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from mcp_contract.agent import ModelTools
from mcp_contract.client import McpCallError, ProjectClient

from application.questions.agent_loop import AgentLoop
from application.questions.agent_store import TurnChanged
from application.questions.question_store import Question, update
from knoria_api.agent_run import run_turn
from packages.apps.answerer.tests.test_agent import Model
from packages.apps.answerer.tests.test_agent_reply_batch import Worker, submit


@pytest.fixture
def enabled(app):
    app.state.agent_chat = True
    return app.state.agent_service


class Controlled:
    def __init__(self, app):
        self.app = app
        self.started = []
        self.finished = set()
        self.peak = 0
        self.worker = Worker(app)

    def start(self, question):
        if any(q.id == question.id for q in self.started):
            return
        self.started.append(question)
        self.peak = max(self.peak, len(self.started) - len(self.finished))
        # As a real worker's claim does, make repeated delivery harmless.
        update(
            self.app.state.questions,
            question.project_id,
            question.id,
            lambda q: q.model_copy(update={"started_at": datetime.now(UTC)}),
        )

    def finish(self, index):
        if index not in self.finished:
            self.finished.add(index)
            self.worker.start(self.started[index])

    def finish_all(self):
        for index in range(len(self.started)):
            self.finish(index)


async def until(predicate):
    async def waiting():
        while not predicate():
            await asyncio.sleep(0.001)

    await asyncio.wait_for(waiting(), 3)


def test_two_jobs_are_admitted_before_either_finishes_and_no_third_starts(
    app, client, as_user, connected, enabled, monkeypatch
):
    worker = Controlled(app)
    _, _, _, receipt = submit(app, client, as_user, connected, count=4, worker=worker)
    turn = enabled.claim(enabled.get(connected, receipt["turn"]["id"], "alice"))
    model = Model()
    reads = 0
    original = ProjectClient.call

    async def counted(self, name, **args):
        nonlocal reads
        if name == "get_question":
            reads += 1
        return await original(self, name, **args)

    monkeypatch.setattr(ProjectClient, "call", counted)

    async def scenario():
        task = asyncio.create_task(run_turn(app, enabled, model, turn, poll_seconds=0.005))
        try:
            await until(lambda: len(worker.started) == 2 and reads >= 4)
            assert not worker.finished
            assert len(turn.progress) <= 3  # unchanged polls never alternate the visible job
            worker.finish(0)
            await until(lambda: len(worker.started) == 3)
            assert worker.peak == 2
            worker.finish(1)
            await until(lambda: len(worker.started) == 4)
            worker.finish_all()
            await asyncio.wait_for(task, 5)
        finally:
            worker.finish_all()
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())
    ended = enabled.get(connected, turn.id, "alice")
    assert ended.status == "completed" and ended.completion_ready
    assert worker.peak == 2 and len(worker.worker.started) == 4
    assert [call.id for call in ended.calls] == [f"user-reply-{i}" for i in range(4)]
    assert model.requests == []


def test_real_admission_429_defers_next_reply_while_accepted_job_is_polled(
    app, client, as_user, connected, enabled, monkeypatch
):
    external = Question(
        id="external-running",
        project_id=connected,
        question="Another entry point",
        asked_by="alice",
        asked_at=datetime.now(UTC),
        status="running",
    )
    app.state.questions.reserve(external)
    app.state.questions.put(external)
    worker = Controlled(app)
    _, _, _, receipt = submit(app, client, as_user, connected, count=2, worker=worker)
    turn = enabled.claim(enabled.get(connected, receipt["turn"]["id"], "alice"))
    original = ProjectClient.call
    blocked = polled = 0

    async def watched(self, name, **args):
        nonlocal blocked, polled
        if name == "get_question" and blocked:
            polled += 1
        try:
            return await original(self, name, **args)
        except McpCallError as error:
            if name == "reply" and error.status == 429:
                blocked += 1
            raise

    monkeypatch.setattr(ProjectClient, "call", watched)

    async def scenario():
        task = asyncio.create_task(run_turn(app, enabled, Model(), turn, poll_seconds=0.01))
        try:
            await until(lambda: blocked and polled)
            assert len(worker.started) == 1
            worker.finish(0)
            await until(lambda: len(worker.started) == 2)
            worker.finish(1)
            await asyncio.wait_for(task, 5)
        finally:
            worker.finish_all()
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())
    ended = enabled.get(connected, turn.id, "alice")
    assert ended.status == "completed" and worker.peak == 1
    assert all(call.status == "completed" for call in ended.calls)
    assert app.state.questions.get(connected, external.id).status == "running"


@pytest.mark.parametrize("lost", ["response", "checkpoint"])
def test_lost_start_recovers_the_same_durable_question_once(
    app, client, as_user, connected, enabled, monkeypatch, lost
):
    _, worker, _, receipt = submit(app, client, as_user, connected)
    turn = enabled.claim(enabled.get(connected, receipt["turn"]["id"], "alice"))
    original = ProjectClient.call
    dropped = False
    posts = []

    async def drop(self, name, **args):
        nonlocal dropped
        result = await original(self, name, **args)
        if name == "reply":
            posts.append(result["question_id"])
            if not dropped:
                dropped = True
                if lost == "response":
                    raise McpCallError(502, "POST response lost after acceptance")
                raise TurnChanged()
        return result

    monkeypatch.setattr(ProjectClient, "call", drop)
    model = Model()
    asyncio.run(run_turn(app, enabled, model, turn, poll_seconds=0.005))
    saved = enabled.get(connected, turn.id, "alice")
    if lost == "checkpoint":
        assert saved.status == "running" and len(worker.started) == 1
        saved.lease_until = datetime.now(UTC) - timedelta(seconds=1)
        enabled.turns.save(saved)
        resumed = enabled.claim(saved)
        asyncio.run(run_turn(app, enabled, model, resumed, poll_seconds=0.005))
    ended = enabled.get(connected, turn.id, "alice")
    assert ended.status == "completed" and len(worker.started) == 2
    assert len(set(posts)) == 2
    assert model.requests == []


@pytest.mark.parametrize(
    "fatal",
    [
        {"tool_error": True, "status_code": 401},
        {"tool_error": True, "status_code": 403},
        {"status": "answered", "withheld": "access changed"},
        {"status": "cancelled"},
    ],
)
def test_later_lane_fatal_checkpoint_precedes_success_and_fences_recovery(
    app, client, as_user, connected, enabled, monkeypatch, fatal
):
    _, worker, _, receipt = submit(app, client, as_user, connected, count=3)
    original_checkpoint = AgentLoop.checkpoint
    interrupted = False

    async def poll(self, calls):
        assert [call.id for call in calls] == ["user-reply-0", "user-reply-1"]
        return [{"status": "answered", "question_id": calls[0].question_id}, dict(fatal)]

    async def checkpoint(self, turn):
        nonlocal interrupted
        await original_checkpoint(self, turn)
        if not interrupted and len(turn.calls) == 2 and turn.calls[1].finished_at:
            interrupted = True
            raise TurnChanged()

    monkeypatch.setattr(ModelTools, "poll_replies", poll)
    monkeypatch.setattr(AgentLoop, "checkpoint", checkpoint)
    turn = enabled.claim(enabled.get(connected, receipt["turn"]["id"], "alice"))
    asyncio.run(run_turn(app, enabled, Model(), turn, poll_seconds=0.005))
    saved = enabled.get(connected, turn.id, "alice")
    assert interrupted and len(worker.started) == 2
    assert saved.calls[0].finished_at is None and saved.calls[1].finished_at is not None
    assert saved.ready == []
    monkeypatch.setattr(AgentLoop, "checkpoint", original_checkpoint)
    saved.lease_until = datetime.now(UTC) - timedelta(seconds=1)
    enabled.turns.save(saved)
    resumed = enabled.claim(saved)
    asyncio.run(run_turn(app, enabled, Model(), resumed, poll_seconds=0.005))
    ended = enabled.get(connected, turn.id, "alice")
    assert ended.status == ("cancelled" if fatal.get("status") == "cancelled" else "failed")
    assert len(worker.started) == 2


def test_explicit_scope_selection_batch_keeps_serial_tools_path(
    app, client, as_user, connected, enabled, monkeypatch
):
    from core.query.scope_selection import scope_selection
    from packages.apps.answerer.tests.test_agent import create
    from packages.apps.answerer.tests.test_agent_reply_batch import batch_body, pending

    questions = pending(app, connected)
    first = questions[0]
    selection = scope_selection(
        first.question, first.answer.knowledge_version, ["Saved first", "Saved second"]
    )
    first.answer.scope_selection = selection
    first.answer.clarification.options = []
    app.state.questions.put(first)
    body = batch_body(questions)
    body["reply_batch"][0]["scope_selection"] = selection.model_dump(mode="json")
    chosen = {"scope_selection_id": selection.id, "selected_parts": [0, 1]}
    body["reply_batch"][0]["reply"] = body["reply"] = chosen
    worker = Worker(app)
    app.state.question_starter = worker
    receipt = create(client, as_user, connected, nonce="scope-batch-keeps-serial", **body)
    called = []
    execute = ModelTools.execute

    async def serial(self, turn, call):
        called.append(call.id)
        return await execute(self, turn, call)

    async def forbidden(*args):
        raise AssertionError("Explicit scope selection may already spawn two child lanes")

    monkeypatch.setattr(ModelTools, "execute", serial)
    monkeypatch.setattr(ModelTools, "start_reply", forbidden)
    turn = enabled.claim(enabled.get(connected, receipt["turn"]["id"], "alice"))
    asyncio.run(run_turn(app, enabled, Model(), turn, poll_seconds=0.005))
    assert enabled.get(connected, turn.id, "alice").status == "completed"
    assert called == ["user-reply-0", "user-reply-1"] and len(worker.started) == 2


def test_tool_port_without_batch_capability_keeps_serial_compatibility(
    app, client, as_user, connected, enabled, monkeypatch
):
    from knoria_api import agent_run

    _, worker, _, receipt = submit(app, client, as_user, connected)
    called = []

    class LegacyTools:
        def __init__(self, *args, **kwargs):
            self.original = ModelTools(*args, **kwargs)

        async def schemas(self):
            return await self.original.schemas()

        async def execute(self, turn, call):
            called.append(call.id)
            return await self.original.execute(turn, call)

    monkeypatch.setattr(agent_run, "ModelTools", LegacyTools)
    turn = enabled.claim(enabled.get(connected, receipt["turn"]["id"], "alice"))
    asyncio.run(run_turn(app, enabled, Model(), turn, poll_seconds=0.005))
    assert enabled.get(connected, turn.id, "alice").status == "completed"
    assert called == ["user-reply-0", "user-reply-1"] and len(worker.started) == 2


def test_admission_wait_limit_leaves_unaccepted_choices_pending(
    app, client, as_user, connected, enabled, monkeypatch
):
    from application.questions import agent_batch

    questions, worker, _, receipt = submit(app, client, as_user, connected)
    baseline = datetime.now(UTC)

    class Clock(datetime):
        current = baseline

        @classmethod
        def now(cls, tz=None):
            return cls.current

    async def occupied(self, turn, call):
        Clock.current += timedelta(seconds=turn.limits.admission_wait_seconds + 1)
        return {"tool_error": True, "status_code": 429, "message": "All slots are occupied"}

    monkeypatch.setattr(agent_batch, "datetime", Clock)
    monkeypatch.setattr(ModelTools, "start_reply", occupied)
    turn = enabled.claim(enabled.get(connected, receipt["turn"]["id"], "alice"))
    asyncio.run(run_turn(app, enabled, Model(), turn, poll_seconds=0.005))
    ended = enabled.get(connected, turn.id, "alice")
    assert ended.status == "completed" and "일부" in ended.text
    assert all(call.result["status_code"] == 429 for call in ended.calls)
    assert all(
        app.state.questions.get(connected, q.id).status == "needs_clarification" for q in questions
    )
    assert worker.started == []


def test_mixed_term_and_choice_batch_keeps_serial_learning_semantics(
    app, client, as_user, connected, enabled, monkeypatch
):
    from packages.apps.answerer.tests.test_agent import create
    from packages.apps.answerer.tests.test_agent_reply_batch import batch_body, pending

    questions = pending(app, connected)
    questions[1].answer.clarification.kind = "term"
    app.state.questions.put(questions[1])
    body = batch_body(questions)
    body["reply_batch"][1]["reply"]["remember"] = True
    worker = Worker(app)
    app.state.question_starter = worker
    receipt = create(client, as_user, connected, nonce="mixed-term-batch-serial", **body)
    called = []
    execute = ModelTools.execute

    async def serial(self, turn, call):
        called.append(call.id)
        return await execute(self, turn, call)

    async def forbidden(*args):
        raise AssertionError("Term teaching remains on the original serial path")

    monkeypatch.setattr(ModelTools, "execute", serial)
    monkeypatch.setattr(ModelTools, "start_reply", forbidden)
    turn = enabled.claim(enabled.get(connected, receipt["turn"]["id"], "alice"))
    asyncio.run(run_turn(app, enabled, Model(), turn, poll_seconds=0.005))
    ended = enabled.get(connected, turn.id, "alice")
    assert ended.status == "completed" and called == ["user-reply-0", "user-reply-1"]
    taught = app.state.questions.get(connected, ended.calls[1].question_id)
    assert taught.term_answer.remember is True and taught.term_answer.question_id == questions[1].id


@pytest.mark.parametrize("code", [401, 403])
def test_lost_post_recovery_denial_stops_before_another_lane_starts(
    app, client, as_user, connected, enabled, monkeypatch, code
):
    questions, worker, _, receipt = submit(app, client, as_user, connected)
    original = ProjectClient.call
    accepted = False

    async def lost_then_denied(self, name, **args):
        nonlocal accepted
        if name == "get_question" and accepted:
            raise McpCallError(code, "The accepted receipt is no longer readable")
        result = await original(self, name, **args)
        if name == "reply":
            accepted = True
            raise McpCallError(502, "POST response was lost")
        return result

    monkeypatch.setattr(ProjectClient, "call", lost_then_denied)
    turn = enabled.claim(enabled.get(connected, receipt["turn"]["id"], "alice"))
    asyncio.run(run_turn(app, enabled, Model(), turn, poll_seconds=0.005))
    ended = enabled.get(connected, turn.id, "alice")
    assert ended.status == "failed" and len(worker.started) == 1
    assert ended.calls[0].result["status_code"] == code
    assert app.state.questions.get(connected, questions[1].id).status == "needs_clarification"
