"""A turn's first question begun before its agent asks it (application.questions.ahead): what
the model is asked, what is answered and what is kept are what they are without it, however
the agent asks and whichever worker comes to the question first."""

import asyncio
import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from adapters.models.observed import ObservedClient
from application.questions import ahead, cost_metrics
from application.questions.agent_loop import AgentLoop, ModelReply
from application.questions.agent_models import AgentLimits
from packages.apps.answerer.tests.test_agent import Model, create, run, tool
from packages.apps.answerer.tests.test_answerer import CLARIFY, COUNTED

# Nothing here turns on how an observer is told of a change.
pytestmark = pytest.mark.parametrize("app", [False], indirect=True, ids=["poll"])

WORDS = "결제 건수"
OTHER_WORDS = "결제가 모두 몇 건인지"
SAID = ModelReply([{"text": "결제 건수를 조회했습니다."}])
# What is one run's alone in a kept question.
RUN = {"id", "agent_turn_id", "asked_at", "started_at", "finished_at", "lease", "progress"}


class Worker:
    """The question worker, each event a run on a thread of its own, as Lambda delivers it."""

    def __init__(self, app):
        self.app, self.pool = app, ThreadPoolExecutor(max_workers=6)
        self.begun, self.asked = [], []

    def ahead(self, project_id, turn_id):
        event = {"project_id": project_id, "turn_id": turn_id}
        runner, turns = self.app.state.question_runner, self.app.state.agent_service.turns
        self.begun.append(self.pool.submit(ahead.begin, runner, turns, event))
        return True

    def start(self, question):
        event = {"project_id": question.project_id, "question_id": question.id}
        self.asked.append(self.pool.submit(ahead.ask, self.app.state.question_runner, event))

    def ended(self):
        """How each run ended: those begun ahead, then the questions' own."""
        begun = [run.result(30)["status"] for run in self.begun]
        return begun, [run.result(30)["status"] for run in self.asked]


class Chat:
    """One person's turns over the app, run to their end; what each asked is read after."""

    def __init__(self, app, client, as_user, project, model, queries):
        self.app, self.client, self.as_user, self.project = app, client, as_user, project
        self.model, self.queries = model, queries
        self.turns = 0

    def turn(self, *responses, **said):
        self.turns += 1
        nonce = f"agent-request-{self.turns:05}"
        made = create(self.client, self.as_user, self.project, nonce, **said)["turn"]["id"]
        assert run(self.app, Model(*responses), self.project, made)[-1]["type"] == "done"
        ended = self.app.state.agent_service.get(self.project, made, "alice")
        assert ended.status == "completed", ended.error
        return ended

    def asking(self, words=WORDS, **said):
        """A turn whose agent asks `words` at once."""
        return self.turn(tool("ask", {"question": words}), SAID, **said)

    def questions(self, turn):
        return [self.app.state.questions.get(self.project, id) for id in turn.question_ids]

    def answers(self, turn):
        kept = [
            q.model_dump(mode="json", exclude=RUN | {"conversation_id"})
            for q in self.questions(turn)
        ]
        for question in kept:
            question["answer"].pop("elapsed_ms")
        return kept

    def requests(self):
        """What the model was asked since this was last read, to the character."""
        told = [json.dumps(call, ensure_ascii=False) for call in self.model.calls]
        self.model.calls = []
        return told


@pytest.fixture
def chat(app, client, as_user, connected, model, source_queries):
    app.state.agent_chat = True
    app.state.agent_service.limits = AgentLimits(admission_wait_seconds=2)
    model.spec = COUNTED
    source_queries.sql.clear()
    made = Chat(app, client, as_user, connected, model, source_queries)
    made.requests()
    return made


@pytest.fixture
def worker(app):
    app.state.question_starter = made = Worker(app)
    app.state.plan_ahead = True
    yield made
    made.pool.shutdown(wait=True)


@pytest.fixture
def unread(monkeypatch):
    """What was said spent on replies no run read."""
    said = []
    spent = cost_metrics.spent

    def heard(tokens, model_id, engine, *, uses=1):
        if engine == ahead.AHEAD:
            said.append(tokens)
        spent(tokens, model_id, engine, uses=uses)

    monkeypatch.setattr(cost_metrics, "spent", heard)
    return said


def test_a_question_asked_as_it_was_written_is_answered_by_what_was_planned_ahead(
    app, chat, worker, unread, monkeypatch
):
    app.state.plan_ahead = False
    plain = chat.asking()
    asked, answered = chat.requests(), chat.answers(plain)
    assert plain.question_ids == [plain.question_id_for("call-1")] and not worker.begun

    app.state.plan_ahead = True
    _rehearsal_first(chat, monkeypatch, lambda: worker.begun[0].result(5))
    turn = chat.asking()
    assert turn.question_ids == [turn.first_question_id]
    # The worker begun with the turn answered it; the question's own left it to that one.
    begun, own = worker.ended()
    assert begun == ["answered"] and own[-1] in {"held", "answered"}
    # The model was asked the same, no more often, and the data once for each question.
    assert chat.requests() == asked and len(asked) == 1
    assert chat.answers(turn) == answered
    assert len(chat.queries.sql) == 2 and len(set(chat.queries.sql)) == 1
    assert unread == []


def test_a_question_asked_in_other_words_is_planned_as_it_was_asked(app, chat, worker, unread):
    app.state.plan_ahead = False
    answered = chat.answers(chat.asking(OTHER_WORDS))
    [asked] = chat.requests()

    app.state.plan_ahead = True
    turn = chat.asking(OTHER_WORDS)
    # Even a small rewrite is an ordinary question. Only an already-started plan costs extra.
    assert turn.question_ids == [turn.question_id_for("call-1")]
    assert worker.ended()[0][0] in {"skipped", "unasked"}
    sent = chat.requests()
    assert len(sent) in (1, 2) and sent.count(asked) == 1
    assert chat.answers(turn) == answered and answered[0]["question"] == OTHER_WORDS
    assert len(chat.queries.sql) == 2
    assert [(tokens["input"], tokens["output"]) for tokens in unread] == [(1, 1)] * (len(sent) - 1)


@pytest.mark.parametrize("first", ["an answer", "another tool"])
def test_a_turn_that_asks_nothing_at_first_leaves_nothing_of_what_was_planned(
    app, chat, worker, unread, first
):
    later = (tool("list_metrics", {}), tool("ask", {"question": WORDS}, "call-2"), SAID)
    turn = chat.turn(*((SAID,) if first == "an answer" else later))
    assert worker.ended()[0][0] in {"skipped", "unasked"}
    # It is no question of the turn's: none is kept under the number it was planned as.
    assert app.state.questions.get(chat.project, turn.first_question_id) is None
    # One asked later is numbered and answered as any is.
    asked = [] if first == "an answer" else [turn.question_id_for("call-2")]
    assert turn.question_ids == asked and worker.ended()[1] == ["answered"] * len(asked)
    assert len(chat.queries.sql) == len(asked) and len(chat.requests()) == len(unread) + len(asked)
    assert len(unread) <= 1


def test_a_batch_of_questions_does_not_adopt_an_early_plan(chat, worker):
    both = tool("ask", {"question": WORDS})
    both.content.extend(tool("ask", {"question": OTHER_WORDS}, "call-2").content)
    turn = chat.turn(both, SAID)
    assert turn.question_ids == [turn.question_id_for("call-1"), turn.question_id_for("call-2")]
    begun, own = worker.ended()
    assert begun[0] in {"unasked", "skipped"} and own == ["answered"] * 2
    assert len(chat.queries.sql) == 2


@pytest.mark.parametrize("lost", ["never came", "not begun"])
def test_a_worker_that_never_comes_loses_the_question_nothing(chat, worker, lost, monkeypatch):
    def nothing(project_id, turn_id):
        if lost == "not begun":
            raise RuntimeError("the function is throttled")
        return True

    monkeypatch.setattr(worker, "ahead", nothing)
    turn = chat.asking()
    # Its own worker answers it, numbered for the one that did not come or as any is.
    expected = turn.first_question_id if lost == "never came" else turn.question_id_for("call-1")
    assert turn.question_ids == [expected]
    assert worker.ended() == ([], ["answered"]) and len(chat.queries.sql) == 1


def _rehearsal_first(chat, monkeypatch, ended):
    """Whatever the host runs first: the agent asks once the early request was sent, and the
    question's own job is delivered once the early worker is done with it (`ended`)."""
    sent = threading.Event()
    converse, complete, ask = chat.model.converse, Model.complete, ahead.ask

    def asked_of(**request):
        sent.set()
        return converse(**request)

    async def reply(model, *args, **kwargs):
        if not model.requests:
            assert await asyncio.to_thread(sent.wait, 5), "no request was sent ahead"
        return await complete(model, *args, **kwargs)

    def ordinary(runner, event):
        ended()
        return ask(runner, event)

    monkeypatch.setattr(chat.model, "converse", asked_of)
    monkeypatch.setattr(Model, "complete", reply)
    monkeypatch.setattr(ahead, "ask", ordinary)


def test_a_reply_still_to_come_is_waited_for_and_never_asked_for_twice(
    app, chat, worker, unread, monkeypatch
):
    """The question's run comes to a request its rehearsal is still waiting on."""
    came, plain, read = threading.Event(), chat.model.converse, ahead.Replies.read

    def seen(self, request):
        kept = read(self, request)
        came.set()
        return kept

    def slow(**request):
        assert came.wait(5), "no run came to the request"
        return plain(**request)

    monkeypatch.setattr(ahead.Replies, "read", seen)
    chat.model.converse = slow
    _rehearsal_first(chat, monkeypatch, lambda: worker.begun[0].result(5))
    app.state.question_runner.model_client = lambda: ObservedClient(chat.model)
    turn = chat.asking()
    assert worker.ended()[0] == ["answered"] and len(chat.requests()) == 1 and unread == []
    # Its trace says the call as the provider's is said, and how long before it was sent.
    [question] = turn.question_ids
    kept = app.state.artifacts._items
    traces = [json.loads(kept[k]) for k in kept if f"/questions/{question}/traces/" in k]
    [call] = [span for trace in traces for span in trace["spans"] if span["kind"] == "model"]
    assert call["ahead_ms"] > 0 and call["usage"] == {"inputTokens": 1, "outputTokens": 1}
    assert call["purpose"] == "record_query" and call["request_hash"]


def _failed_rehearsal(chat, worker, monkeypatch, *, pending):
    """Fail the early call, never the question's own first attempt."""
    planned = asyncio.Event()
    ready, reading = threading.Event(), threading.Event()
    plan, complete = AgentLoop._plan_ahead, Model.complete
    rehearse, read, ask = ahead._rehearse, ahead.Replies.read, ahead.ask
    plain = chat.model.converse
    attempts, waiting = [], []

    async def acknowledge(loop, turn):
        accepted = await plan(loop, turn)
        assert accepted
        planned.set()
        return accepted

    def early(*args):
        rehearse(*args)
        ready.set()

    async def reply(model, *args, **kwargs):
        if not model.requests:
            # A receipt alone does not mean the worker has started.
            await asyncio.wait_for(planned.wait(), 5)
            assert await asyncio.to_thread(ready.wait, 5)
        return await complete(model, *args, **kwargs)

    def once(**request):
        attempts.append(json.dumps(request, ensure_ascii=False))
        if len(attempts) == 1:
            if pending:
                ready.set()
                assert reading.wait(5)
            raise RuntimeError("the model could not be reached")
        return plain(**request)

    def observe(replies, request):
        sent = read(replies, request)
        waiting.append(sent is not None and not sent.reply.done())
        reading.set()
        return sent

    def ordinary(runner, event):
        # Deliver the duplicate job only once the early worker has finished.
        worker.begun[0].result(5)
        return ask(runner, event)

    monkeypatch.setattr(AgentLoop, "_plan_ahead", acknowledge)
    monkeypatch.setattr(Model, "complete", reply)
    monkeypatch.setattr(ahead, "_rehearse", early)
    monkeypatch.setattr(ahead.Replies, "read", observe)
    monkeypatch.setattr(ahead, "ask", ordinary)
    monkeypatch.setattr(chat.model, "converse", once)
    turn = chat.asking()
    [question] = chat.questions(turn)
    assert turn.question_ids == [turn.first_question_id]
    assert worker.ended() == (["answered"], ["answered"]) and question.status == "answered"
    assert waiting == [pending]
    [success] = chat.requests()
    assert attempts == [success, success] and len(chat.queries.sql) == 1


def test_a_reply_that_never_came_is_asked_for_by_the_question_itself(chat, worker, monkeypatch):
    _failed_rehearsal(chat, worker, monkeypatch, pending=False)


def test_a_reply_failing_while_the_question_waits_is_retried(chat, worker, monkeypatch):
    _failed_rehearsal(chat, worker, monkeypatch, pending=True)


def test_a_follow_up_reads_history_without_another_rehearsal(chat, worker, unread, monkeypatch):
    _rehearsal_first(chat, monkeypatch, lambda: worker.begun[0].result(5))
    before = chat.asking()
    chat.requests()
    follow = "그중 이번 달만"
    turn = chat.asking(follow, question=follow, conversation_id=before.conversation_id)
    [asked] = chat.requests()
    assert WORDS in asked and turn.question_ids == [turn.question_id_for("call-1")]
    assert worker.ended()[0] == ["answered"] and unread == []


def test_a_question_asked_back_is_planned_ahead_and_its_reply_is_not(
    app, chat, worker, unread, monkeypatch
):
    """A reply is taken in without the agent's model: there is nothing of it to go ahead of."""
    app.state.question_runner.second_look = False
    chat.model.spec = CLARIFY
    asking = "하늘별 결제 건수"
    with monkeypatch.context() as first:
        planned = _order_first_ask(chat, worker, first, late_ack=False)
        back = chat.turn(tool("ask", {"question": asking}), question=asking)
        assert planned.is_set() and back.question_ids == [back.first_question_id]
        assert worker.ended() == (["needs_clarification"], ["needs_clarification"])
    [question] = chat.questions(back)
    assert question.status == "needs_clarification"
    assert len(chat.requests()) == 1 and unread == []
    chat.model.spec = COUNTED
    talk = {"conversation_id": back.conversation_id}
    chat.turn(SAID, reply_to=question.id, reply={"option": 0}, **talk)
    assert len(worker.begun) == 1 and worker.ended()[1][-1] == "answered"


def test_a_late_receipt_leaves_clarification_to_the_regular_question(
    app, chat, worker, unread, monkeypatch
):
    app.state.question_runner.second_look = False
    chat.model.spec = CLARIFY
    asking = "하늘별 결제 건수"
    with monkeypatch.context() as first:
        _order_first_ask(chat, worker, first, late_ack=True)
        back = chat.turn(tool("ask", {"question": asking}), question=asking)
        assert back.question_ids == [back.question_id_for("call-1")]
        assert worker.ended() == (["unasked"], ["needs_clarification"])
    [question] = chat.questions(back)
    assert question.status == "needs_clarification"
    early, ordinary = chat.requests()
    assert early == ordinary and len(unread) == 1 and not chat.queries.sql
    chat.model.spec = COUNTED
    chat.turn(SAID, reply_to=question.id, reply={"option": 0}, conversation_id=back.conversation_id)
    assert worker.ended() == (["unasked"], ["needs_clarification", "answered"])
    assert len(chat.queries.sql) == 1


def test_a_stopped_turn_is_left_and_nothing_of_it_is_asked(app, chat, worker):
    turn_id = create(chat.client, chat.as_user, chat.project)["turn"]["id"]
    turns = app.state.agent_service.turns
    turn = turns.get(chat.project, turn_id)
    turn.cancel_requested = True
    turns.save(turn)
    worker.ahead(chat.project, turn_id)
    assert worker.ended() == (["skipped"], []) and chat.requests() == chat.queries.sql == []


def test_what_is_planned_is_what_the_question_is_recorded_as(app, chat, worker, monkeypatch):
    """The rehearsal's question and the intake's: apart by when each was made alone."""
    planned, taken_in = [], []
    made, reserve = ahead.rehearsed, app.state.questions.reserve

    def rehearsed(*args):
        planned.append(made(*args))
        return planned[-1]

    def reserved(question):
        taken_in.append(question.model_copy(deep=True))
        return reserve(question)

    monkeypatch.setattr(ahead, "rehearsed", rehearsed)
    monkeypatch.setattr(app.state.questions, "reserve", reserved)
    _rehearsal_first(chat, monkeypatch, lambda: worker.begun[0].result(5))
    first = chat.asking(response_language="ko")
    said = "나는 홍길동이야. 그중 이번 달만"
    chat.asking(said, question=said, conversation_id=first.conversation_id)
    worker.ended()
    assert len(planned) == 1 and len(taken_in) == 2
    apart = {"asked_at"}
    assert planned[0].model_dump(exclude=apart) == taken_in[0].model_dump(exclude=apart)
    assert planned[0].person_words == WORDS and planned[0].response_language == "ko"
    assert taken_in[1].person_words == f"{WORDS}\n{said}"


def test_local_starter_reuses_the_request_and_releases_its_slot(chat, app, monkeypatch):
    from application.questions.question_starters import BackgroundQuestionStarter
    from core.model_budget import using_budget

    billed = []

    class Budget:
        def reserve_model(self, request):
            billed.append("opened")
            return 1

        def finish_model(self, ticket, response):
            billed.append((ticket, response["usage"]))

    app.state.plan_ahead = True
    app.state.question_runner.model_client = lambda: ObservedClient(chat.model)
    starter = BackgroundQuestionStarter(
        app.state.question_runner, turns=app.state.agent_service.turns
    )
    app.state.question_starter = starter
    seen, ended = [], threading.Event()
    begin = ahead.begin

    def record(runner, turns, event):
        # Another request with the only speculative worker occupied starts as usual.
        assert not starter.ahead("different-project", "another-turn")
        seen.append(begin(runner, turns, event))
        ended.set()
        return seen[-1]

    monkeypatch.setattr(ahead, "begin", record)
    _rehearsal_first(chat, monkeypatch, lambda: ended.wait(5))
    try:
        with using_budget(Budget()):
            turn = chat.asking()
    finally:
        starter.close()
    assert billed == ["opened", (1, {"inputTokens": 1, "outputTokens": 1})]
    assert turn.question_ids == [turn.first_question_id]
    assert seen == [{"status": "answered"}]
    assert len(chat.requests()) == len(chat.queries.sql) == 1


def test_a_slow_invocation_acknowledgment_does_not_delay_admission(chat, worker, monkeypatch):
    """Hold the acknowledgment until the ordinary question itself has been sent."""
    accepted = threading.Event()
    started = []
    start = worker.start

    def late(*_):
        started.append(accepted.wait(5))
        return True

    def ordinary(question):
        start(question)
        accepted.set()

    monkeypatch.setattr(worker, "ahead", late)
    monkeypatch.setattr(worker, "start", ordinary)
    turn = chat.asking()
    assert started == [True]
    assert turn.question_ids == [turn.question_id_for("call-1")]
    assert worker.ended() == ([], ["answered"])
    assert len(chat.requests()) == len(chat.queries.sql) == 1


def _order_first_ask(chat, worker, monkeypatch, *, late_ack):
    """Run the real workers. Control which side of admission the acknowledgment reaches."""
    planned = asyncio.Event()
    sent, admitted = threading.Event(), threading.Event()
    plan, complete = AgentLoop._plan_ahead, Model.complete
    converse, ask = chat.model.converse, ahead.ask

    async def acknowledge(loop, turn):
        accepted = await plan(loop, turn)
        assert accepted
        if late_ack:
            assert await asyncio.to_thread(admitted.wait, 5)
        planned.set()
        return accepted

    def rehearse(**request):
        response = converse(**request)
        sent.set()
        return response

    async def reply(model, *args, **kwargs):
        if not model.requests:
            # A fast fake model must not race the worker's first request.
            assert await asyncio.to_thread(sent.wait, 5)
        # In the late case the receipt reaches the agent between its two replies.
        if model.requests or not late_ack:
            await asyncio.wait_for(planned.wait(), 5)
        return await complete(model, *args, **kwargs)

    def ordinary(runner, event):
        admitted.set()
        if not late_ack:
            # Deliver this job second, regardless of the host scheduler.
            worker.begun[0].result(5)
        return ask(runner, event)

    monkeypatch.setattr(AgentLoop, "_plan_ahead", acknowledge)
    monkeypatch.setattr(chat.model, "converse", rehearse)
    monkeypatch.setattr(Model, "complete", reply)
    monkeypatch.setattr(ahead, "ask", ordinary)
    return planned


def _ask_original(chat, worker, monkeypatch, *, late_ack):
    planned = _order_first_ask(chat, worker, monkeypatch, late_ack=late_ack)
    first = chat.turn(tool("ask", {"use_original": True}), SAID)
    assert planned.is_set()
    [kept] = chat.questions(first)
    assert kept.status == "answered" and kept.question == WORDS
    assert first.calls[0].arguments == {"question": WORDS}
    raw = next(b["toolUse"] for m in first.messages for b in m["content"] if "toolUse" in b)
    assert raw["input"]["use_original"] is True and "question" not in raw["input"]
    return first


def test_agent_can_ask_the_original_once_without_changing_its_transcript(
    chat, worker, monkeypatch, unread
):
    first = _ask_original(chat, worker, monkeypatch, late_ack=False)
    assert first.question_ids == [first.first_question_id]
    assert worker.ended() == (["answered"], ["answered"])
    assert len(chat.requests()) == len(chat.queries.sql) == 1
    assert unread == []


def test_late_acknowledgment_keeps_the_original_and_leaves_the_early_reply_unread(
    chat, worker, monkeypatch, unread
):
    first = _ask_original(chat, worker, monkeypatch, late_ack=True)
    assert first.question_ids == [first.question_id_for("call-1")]
    assert worker.ended() == (["unasked"], ["answered"])
    early, ordinary = chat.requests()
    assert early == ordinary
    assert len(chat.queries.sql) == 1
    assert [(tokens["input"], tokens["output"]) for tokens in unread] == [(1, 1)]


def test_original_reference_cannot_replace_an_explicit_question(chat, worker):
    turn = chat.turn(tool("ask", {"question": OTHER_WORDS, "use_original": True}), SAID)
    assert not chat.questions(turn)
    assert not chat.queries.sql


@pytest.mark.parametrize("scope", ["new", "follow_up", "disabled"])
def test_original_choice_is_first_call_only_and_keeps_the_regular_contract(
    chat, app, worker, scope
):
    app.state.plan_ahead = scope != "disabled"
    kwargs = {}
    if scope == "follow_up":
        kwargs["conversation_id"] = chat.asking().conversation_id
    receipt = create(chat.client, chat.as_user, chat.project, "agent-standalone-001", **kwargs)
    question = {"question": OTHER_WORDS}
    model = Model(tool("ask", question), SAID)
    assert run(app, model, chat.project, receipt["turn"]["id"])[-1]["type"] == "done"
    stored = app.state.agent_service.get(chat.project, receipt["turn"]["id"], "alice")
    assert chat.questions(stored)[0].question == OTHER_WORDS
    specs = [
        spec["toolSpec"]["inputSchema"]["json"]
        for req in model.requests
        for spec in req["tools"]
        if spec["toolSpec"]["name"] == "ask"
    ]
    assert len(specs) >= 2
    assert not {"oneOf", "anyOf", "allOf"}.intersection(specs[0])
    assert ("use_original" in specs[0]["properties"]) == (scope == "new")
    assert all(
        "use_original" not in spec["properties"] and "question" in spec["required"]
        for spec in specs[1:]
    )


def test_mixed_tool_batch_cannot_expand_a_reference_to_the_entire_question(chat, worker):
    request = tool("ask", {"use_original": True})
    request.content.extend(tool("ask", {"question": OTHER_WORDS}, id="call-2").content)
    turn = chat.turn(request, SAID)
    assert [q.question for q in chat.questions(turn)] == [OTHER_WORDS]
    assert len(chat.queries.sql) == 1


def test_explicit_rewrite_with_false_flag_keeps_the_rewrite(chat, worker):
    turn = chat.turn(tool("ask", {"question": OTHER_WORDS, "use_original": False}), SAID)
    assert chat.questions(turn)[0].question == OTHER_WORDS
    assert turn.calls[0].arguments == {"question": OTHER_WORDS}
    assert turn.question_ids != [turn.first_question_id]
    assert len(chat.queries.sql) == 1


@pytest.mark.parametrize("value", [False, 1, "true", None])
def test_non_reference_cannot_fill_a_missing_question(chat, worker, value):
    turn = chat.turn(tool("ask", {"use_original": value}), SAID)
    assert not chat.questions(turn)
    assert not chat.queries.sql
