"""What a rehearsal's requests were answered, read by the run after it (questions.ahead)."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from application.questions import ahead
from application.questions.agent_models import AgentTurn, ToolCall
from application.questions.ahead import Replies
from application.questions.question_runner import HELD
from application.questions.question_store import (
    AnsweredScope,
    InMemoryQuestionRepository,
    Question,
    RunLease,
    claim,
)
from core.bedrock import tokens_of
from core.query.firewall import EVERYTHING, DataScope
from core.stopping import Cancelled

ASKED = {"modelId": "m", "messages": [{"role": "user", "content": [{"text": "how many"}]}]}
OTHER = {**ASKED, "messages": []}


def said(tokens: int) -> dict:
    return {"usage": {"inputTokens": tokens, "outputTokens": 1}}


def replies() -> Replies:
    return Replies({"project_id": "p"})


def test_one_early_call_only_and_only_the_first_real_request_can_use_it():
    kept = replies()
    kept.begin(ASKED).reply.set_result(said(1))
    assert kept.begin(OTHER) is None
    assert kept.read(dict(ASKED)).reply.result() == said(1)
    assert kept.read(ASKED) is None
    assert kept.counts() == {"sent": 1, "read": 1}
    assert kept.unread() == {}


@pytest.mark.parametrize(
    "changed",
    [
        {**ASKED, "modelId": "other"},
        {**ASKED, "toolConfig": {}},
        {"messages": ASKED["messages"], "modelId": "m"},
        OTHER,
    ],
)
def test_a_different_first_request_discards_the_early_call_even_for_a_later_match(changed):
    kept = replies()
    kept.begin(ASKED).reply.set_result(said(1))
    assert kept.read(changed) is None
    assert kept.read(ASKED) is None and kept.over()
    assert kept.unread() == tokens_of(said(1)["usage"])


def test_a_rehearsal_that_could_not_start_or_failed_does_not_supplant_the_real_call():
    kept = replies()
    kept.begin(ASKED).reply.set_exception(RuntimeError("the model could not be reached"))
    assert kept.read(ASKED) is None and kept.unread() == {}
    late = replies()
    assert late.read(ASKED) is None and late.begin(ASKED) is None
    assert replies().begin({**ASKED, "blob": b"same"}) is None


def test_the_early_slot_cannot_collide_with_a_model_tool_name():
    turn = AgentTurn.model_construct(id="question-id", created_at=datetime.now(UTC))
    assert turn.first_question_id != turn.question_id_for("first-ask")


@pytest.mark.parametrize(
    ("remaining", "status"),
    [(60, HELD), (-60, "reclaimed"), (None, "reclaimed")],
    ids=["live", "expired", "missing"],
)
def test_redelivery_of_a_started_first_question_only_defers_to_a_live_lease(remaining, status):
    now = datetime.now(UTC)
    started = now - timedelta(minutes=5)
    turn = AgentTurn.model_construct(id="turn", created_at=started)
    question = Question(
        id=turn.first_question_id,
        agent_turn_id=turn.id,
        project_id="p",
        asked_by="u",
        question="Count",
        asked_at=started,
        started_at=started,
        status="running",
        lease=(
            RunLease(token="first", until=now + timedelta(seconds=remaining))
            if remaining is not None
            else None
        ),
    )
    questions = InMemoryQuestionRepository()
    questions.put(question)

    def run(event):
        owner = claim(questions, event["project_id"], event["question_id"], timedelta(minutes=5))
        assert owner is not None and owner.lease.token != "first"
        return {"status": "reclaimed"}

    runner = SimpleNamespace(questions=questions, run=run)
    event = {"project_id": question.project_id, "question_id": question.id}
    assert ahead.ask(runner, event)["status"] == status
    assert ahead.ask(runner, event)["status"] == HELD


def test_a_cancelled_plan_never_submits_the_request_it_prepared():
    kept = replies()
    calls = []
    client = SimpleNamespace(converse=lambda **kwargs: calls.append(kwargs))
    planning = ahead._Rehearsing(client, kept, lambda: False)
    with pytest.raises(Cancelled):
        planning.converse(**ASKED)
    assert calls == [] and kept.counts() == {"sent": 0, "read": 0}


@pytest.fixture
def opening():
    now = datetime.now(UTC)
    return AgentTurn(
        project_id="p",
        id="turn",
        user="alice",
        request_id="request",
        conversation_id="c",
        question="Count",
        model_id="model",
        created_at=now,
        deadline=now + timedelta(minutes=5),
        scope=AnsweredScope.of(EVERYTHING),
        knowledge_version=4,
        status="running",
        lease="mine",
        lease_until=now + timedelta(minutes=2),
    )


def test_a_calendar_day_is_not_an_indicator_of_a_follow_up(opening):
    assert opening.opening
    dated = opening.model_copy(update={"calendar_day": opening.reference_day})
    assert dated.opening and ahead.rehearsed(dated).reference_day == dated.reference_day
    for changes in (
        {"continuation_of": "other"},
        {"model_calls": 1},
        {"reply_to": "previous"},
        {"knowledge_version": None},
        {"source_scope": opening.scope},
    ):
        assert not dated.model_copy(update=changes).opening


def test_admission_matches_the_live_turn_and_question_with_current_access(opening):
    planned = ahead.rehearsed(opening)
    call = ToolCall(
        id="call-1",
        name="ask",
        status="running",
        arguments={"question": opening.question},
        question_id=planned.id,
    )
    active = opening.model_copy(update={"model_calls": 1, "calls": [call]})

    def takes(*, turn=active, question=planned, scope=EVERYTHING, version=4, available=True):
        runner = SimpleNamespace(
            questions=SimpleNamespace(get=lambda *_: question),
            knowledge=SimpleNamespace(active=lambda *_: SimpleNamespace(version=version)),
            scopes=lambda *_: scope,
            project_open=lambda *_: available,
        )
        turns = SimpleNamespace(get=lambda *_: turn)
        return ahead._asked(runner, turns, opening, planned)

    assert takes()
    assert not takes(version=5)
    assert not takes(available=False)
    assert not takes(scope=DataScope(tables=frozenset()))
    for changes in (
        {"lease": "another-worker"},
        {"user": "bob"},
        {"model_calls": 2},
        {"lease_until": opening.created_at},
        {"deadline": opening.created_at},
        {"knowledge_version": 5},
        {"model_id": "other"},
        {"response_language": "ko"},
        {"scope": AnsweredScope.of(DataScope(tables=frozenset()))},
        {"calls": []},
        {"calls": [call, call]},
        {"cancel_requested": True},
        {"calls": [call.model_copy(update={"arguments": {"question": "Other"}})]},
        {"calls": [call.model_copy(update={"status": "planned"})]},
        {"calls": [call.model_copy(update={"question_id": "other"})]},
    ):
        assert not takes(turn=active.model_copy(update=changes)), changes
    for changes in (
        {"cancel_requested": True},
        {"asked_by": "bob"},
        {"conversation_id": "other"},
        {"person_words": "earlier request"},
        {"asked_as": "other"},
        {"parent_id": "split"},
        {"question": "different"},
        {"status": "answered"},
    ):
        assert not takes(question=planned.model_copy(update=changes)), changes


class Clock:
    """Advance only the worker's polling loop, without sleeping in the test."""

    now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now = round(self.now + seconds, 6)
        assert self.now <= ahead.WAITS_S + ahead.LOOKS_S


@pytest.mark.parametrize(
    "reason",
    [
        "answered",
        "stopped",
        "removed",
        "reclaimed",
        "other_tool",
        "other_question",
        "rewritten",
        "tool_failed",
        "continues",
        "retry",
    ],
)
def test_a_worker_leaves_as_soon_as_it_sees_no_ask_will_come(opening, monkeypatch, reason):
    call = ToolCall(
        id="one",
        name="ask",
        arguments={"question": opening.question},
        question_id=opening.first_question_id,
    )
    changes = {
        "answered": {"status": "completed"},
        "stopped": {"cancel_requested": True},
        "reclaimed": {"lease": "new_owner"},
        "other_tool": {"calls": [call.model_copy(update={"name": "search_documents"})]},
        "other_question": {"calls": [call.model_copy(update={"question_id": "ordinary"})]},
        "rewritten": {"calls": [call.model_copy(update={"arguments": {"question": "Other"}})]},
        "tool_failed": {"calls": [call.model_copy(update={"status": "failed"})]},
        "continues": {"continuation_of": "other"},
        "retry": {"model_calls": 2},
    }
    changed = None if reason == "removed" else opening.model_copy(update=changes[reason])
    clock = Clock()
    known_at = ahead.TURN_LOOKS_S * 2
    turns = SimpleNamespace(get=lambda *_: opening if clock.now < known_at else changed)
    runner = SimpleNamespace(questions=SimpleNamespace(get=lambda *_: None), operational=False)
    monkeypatch.setattr(ahead, "time", clock)
    monkeypatch.setattr(ahead, "_rehearse", lambda *args: args[-1].end())
    event = {"project_id": opening.project_id, "turn_id": opening.id}
    assert ahead.begin(runner, turns, event) == {"status": "unasked"}
    assert known_at <= clock.now <= known_at + ahead.LOOKS_S


def test_a_live_opening_only_waits_until_the_worker_budget(opening, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(ahead, "time", clock)
    turns = SimpleNamespace(get=lambda *_: opening)
    runner = SimpleNamespace(questions=SimpleNamespace(get=lambda *_: None))
    assert not ahead._asked(runner, turns, opening, ahead.rehearsed(opening))
    assert clock.now == pytest.approx(ahead.WAITS_S)


def test_a_reply_or_recovered_turn_never_starts_planning(opening, monkeypatch):
    runner = SimpleNamespace(questions=SimpleNamespace(get=lambda *_: None), operational=False)
    event = {"project_id": opening.project_id, "turn_id": opening.id}

    def unexpected(*args, **kwargs):
        pytest.fail("an ineligible turn must not start a worker")

    monkeypatch.setattr(ahead, "Thread", unexpected)
    assert ahead.begin(runner, SimpleNamespace(get=lambda *_: None), event) == {"status": "skipped"}
    for changes in (
        {"reply_to": "previous"},
        {"reply_batch": [object()]},
        {"reply": object()},
        {"continuation_of": "previous"},
        {"source_scope": opening.scope},
        {"source_revisions": {"doc": {}}},
        {"collection_revisions": {"area": "old"}},
        {"knowledge_version": None},
        {"lease": ""},
        {"lease_until": None},
        {"status": "queued"},
        {"cancel_requested": True},
        {"id": "other"},
        {"project_id": "other"},
    ):
        turns = SimpleNamespace(get=lambda *_, update=changes: opening.model_copy(update=update))
        assert ahead.begin(runner, turns, event) == {"status": "skipped"}, changes
    runner.questions = SimpleNamespace(get=lambda *_: ahead.rehearsed(opening))
    assert ahead.begin(runner, SimpleNamespace(get=lambda *_: opening), event) == {
        "status": "skipped"
    }


def test_ordinary_or_started_questions_have_no_grace_period(opening, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(ahead, "time", clock)
    planned = ahead.rehearsed(opening)

    def run(question):
        runner = SimpleNamespace(
            questions=SimpleNamespace(get=lambda *_: question),
            run=lambda *_: {"status": "claimed"},
        )
        return ahead.ask(runner, {"project_id": question.project_id, "question_id": question.id})[
            "status"
        ]

    assert run(planned.model_copy(update={"id": "ordinary"})) == "claimed"
    assert run(planned.model_copy(update={"status": "cancelled"})) == "cancelled"
    assert run(planned.model_copy(update={"started_at": opening.created_at})) == "claimed"
    assert clock.now == 0
    assert run(planned) == "claimed"
    assert clock.now == pytest.approx(ahead.LEFT_S)
