"""A data question a turn asked, met by the turn's stop or by another run before any
worker started it (agent_intake._dispatch)."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from application.questions.question_store import InMemoryQuestionRepository, Question
from application.refusals import Refused
from knoria_api.agent_intake import _dispatch

AT = datetime(2026, 11, 23, 3, 0, tzinfo=UTC)


def asked(questions, **update):
    q = Question(
        id="q1", project_id="p", question="7월 매출", asked_by="alice", asked_at=AT,
        status="running", **update,
    )  # fmt: skip
    questions.put(q)
    return questions.get("p", "q1")


def binding(lease="mine", live_lease="mine", cancel=False):
    live = SimpleNamespace(cancel_requested=cancel, lease=live_lease)
    service = SimpleNamespace(get=lambda *_: live)
    return SimpleNamespace(service=service, turn=SimpleNamespace(id="t1", lease=lease))


def dispatch(questions, q, agent):
    started = []
    principal = SimpleNamespace(sub="alice")
    with pytest.raises(Refused) as refused:
        _dispatch(q, agent, principal, None, questions, lambda *a: started.append(a))
    assert refused.value.status_code == 409 and not started
    return questions.get("p", "q1")


def test_a_stopped_turns_unstarted_question_ends_cancelled_and_frees_its_slot():
    questions = InMemoryQuestionRepository()
    q = asked(questions)
    ended = dispatch(questions, q, binding(cancel=True))
    assert ended.status == "cancelled" and ended.cancel_requested
    assert ended.finished_at is not None and ended.error


def test_a_stopped_turns_started_question_is_asked_to_stop():
    questions = InMemoryQuestionRepository()
    q = asked(questions, started_at=AT)
    stopping = dispatch(questions, q, binding(cancel=True))
    assert stopping.status == "running" and stopping.cancel_requested


def test_another_runs_question_is_left_for_it_to_start():
    # Was marked stopped: the run holding the turn now asked it again by its id, found it
    # stopped, and ended the person's turn cancelled though no one pressed stop.
    questions = InMemoryQuestionRepository()
    q = asked(questions)
    left = dispatch(questions, q, binding(live_lease="theirs"))
    assert left.status == "running" and not left.cancel_requested
