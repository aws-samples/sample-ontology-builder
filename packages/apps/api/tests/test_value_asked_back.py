"""A number asked back in a unit (a distance a definition left unstated, core.query.defined_near)
is read as the person wrote it, never by a model: the words asked and the reply are the answer
the question is read again with."""

from datetime import UTC, datetime

import pytest

from application.questions.question_store import Question, TermAnswer
from core.query.answer import Answer
from core.query.spec import Clarification


def question(id, **fields):
    return Question(
        id=id,
        project_id="value-project",
        conversation_id="value-conversation",
        question="역세권 집 수",
        asked_by="alice",
        asked_at=datetime(2026, 12, 2, tzinfo=UTC),
        **fields,
    )


def test_a_distance_asked_back_is_read_as_written_without_a_model_call(app, monkeypatch):
    runner = app.state.question_runner
    monkeypatch.setattr(runner, "model_client", lambda: pytest.fail("unexpected model call"))
    asked = Clarification(kind="value", term="역세권 · 역 근처", question="몇 m?", unit="m")
    before = question(
        "asked",
        status="clarified",
        answer=Answer(
            question="역세권 집 수",
            status="needs_clarification",
            knowledge_version=1,
            clarification=asked,
        ),
    )
    reply = question(
        "reply", status="running", term_answer=TermAnswer(question_id="asked", text=" 300m ")
    )
    found = runner._term(reply, before, None, now=True)
    assert (found.term, found.meaning, found.added_by) == ("역세권 · 역 근처", "300m", "alice")
