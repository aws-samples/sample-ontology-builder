"""Each step writes the question's fields it owns over the question as it is then (rel#9):
what another step wrote meanwhile is kept, and a step that keeps meeting writes says so.
"""

import logging
from datetime import UTC, datetime

import pytest

from application.projects.repository import Project
from application.questions.question_store import OntopRun, Question, QuestionChanged, update
from core.query.answer import Answer


@pytest.fixture(autouse=True)
def member_project(app):
    """The worker answers a current member's question in an existing project."""
    now = datetime.now(UTC)
    app.state.projects.create(
        Project(id="p", name="Project", description="", created_at=now, updated_at=now),
        owner_sub="alice",
    )


def asked(status: str = "running", **fields) -> Question:
    return Question(
        id="question-1",
        project_id="p",
        conversation_id="",
        question="매출",
        asked_by="alice",
        asked_at=datetime.now(UTC),  # within its deadline
        status=status,
        **fields,
    )


def answer() -> Answer:
    return Answer(question="매출", status="answered", sql="SELECT 1", knowledge_version=1)


def test_what_is_written_while_the_worker_answers_survives_its_answer(app, monkeypatch):
    runner = app.state.question_runner
    questions = runner.questions
    questions.put(asked())

    def answering(question, scope, watch=None, spent=None, billed=None):
        # Written by someone else while the answer is computed.
        update(questions, "p", "question-1", lambda q: q.model_copy(update={"remembered": [0]}))
        return {"status": "answered", "answer": answer(), "error": ""}

    monkeypatch.setattr(runner, "_answer", answering)
    assert runner.run({"project_id": "p", "question_id": "question-1"}) == {"status": "answered"}

    stored = questions.get("p", "question-1")
    assert stored.status == "answered" and stored.answer is not None
    assert stored.remembered == [0]  # kept: not the worker's to write


def test_an_answer_that_keeps_meeting_writes_is_said_lost_not_dropped(app, monkeypatch, caplog):
    from application.questions import question_store

    runner = app.state.question_runner
    questions = runner.questions
    questions.put(asked())
    monkeypatch.setattr(question_store, "_pause", lambda attempt: None)
    monkeypatch.setattr(
        runner,
        "_answer",
        lambda q, scope, watch=None, spent=None, billed=None: {
            "status": "answered",
            "answer": answer(),
            "error": "",
        },
    )
    put = questions.put
    tries = []

    def raced(question):
        if question.status == "answered":  # the finish: someone always wrote first
            tries.append(1)
            raise QuestionChanged("p", question.id)
        put(question)

    monkeypatch.setattr(questions, "put", raced)
    caplog.set_level(logging.ERROR, logger="application.questions.question_runner")

    assert runner.run({"project_id": "p", "question_id": "question-1"}) == {"status": "lost"}
    assert len(tries) == 6  # FINISH_TRIES
    assert "question.finish_lost question=question-1" in caplog.text


def test_a_comparison_s_result_writes_its_own_field_over_the_answer_as_it_is(app, monkeypatch):
    from knoria_worker import analysis_worker

    runner = app.state.question_runner
    monkeypatch.setattr(analysis_worker, "_questions", lambda: runner)
    questions = runner.questions
    now = datetime.now(UTC)
    questions.put(
        asked(
            "answered",
            answer=answer(),
            finished_at=now,
            ontop=OntopRun(status="running", started_at=now),
        )
    )

    def scopes(*_args):
        # Confirmed by an editor while Ontop answers (it goes on to fail: no Ontop here).
        update(questions, "p", "question-1", lambda q: q.model_copy(update={"verified_id": "v-1"}))
        raise LookupError("no Ontop here")

    monkeypatch.setattr(runner, "translate", lambda *_args: {})
    monkeypatch.setattr(runner, "scopes", scopes)
    analysis_worker._compare({"project_id": "p", "question_id": "question-1"})

    stored = questions.get("p", "question-1")
    assert stored.ontop is not None and stored.ontop.status == "failed"
    assert stored.verified_id == "v-1" and stored.answer is not None
    assert stored.status == "answered"


def test_a_step_shown_while_the_answer_runs_takes_nothing_written_meanwhile(app, monkeypatch):
    runner = app.state.question_runner
    questions = runner.questions
    questions.put(asked())
    seen = {}

    def answering(question, scope, watch=None, spent=None, billed=None):
        update(questions, "p", "question-1", lambda q: q.model_copy(update={"remembered": [1]}))
        # The path shown after it: its stage and step alone.
        from application.questions import question_runner

        question_runner.update(
            questions, "p", "question-1", lambda q: q.model_copy(update={"stage": "ontop"})
        )
        seen["mid"] = questions.get("p", "question-1")
        return {"status": "answered", "answer": answer(), "error": ""}

    monkeypatch.setattr(runner, "_answer", answering)
    runner.run({"project_id": "p", "question_id": "question-1"})
    assert seen["mid"].remembered == [1] and seen["mid"].stage == "ontop"
    stored = questions.get("p", "question-1")
    assert stored.remembered == [1] and stored.stage == ""  # the finish clears its own


def test_the_paths_tried_are_shown_as_the_cascade_falls_through_and_cleared_at_the_end(
    app, monkeypatch
):
    runner = app.state.question_runner
    questions = runner.questions
    questions.put(asked())
    monkeypatch.setattr(runner, "snapshot", lambda *_args: None)
    monkeypatch.setattr(runner, "later", lambda *_args, **_kwargs: ())
    seen: list[tuple[str, str, list[str]]] = []

    def ask(*_args, on_path, on_step, **_kwargs):
        def look():
            q = questions.get("p", "question-1")
            seen.append((q.stage, q.step, q.tried))

        on_path("queryspec")
        on_step("interpret")
        look()
        on_path("ontop")
        look()
        on_path("direct")
        look()
        # A cascade begun again (a wider table pick) has tried nothing yet.
        on_path("queryspec")
        look()
        return answer()

    monkeypatch.setattr(runner, "ask", ask)
    runner.run({"project_id": "p", "question_id": "question-1"})
    assert seen == [
        ("queryspec", "interpret", []),
        ("ontop", "", ["queryspec"]),
        ("direct", "", ["queryspec", "ontop"]),
        ("queryspec", "", []),
    ]
    stored = questions.get("p", "question-1")
    assert stored.status == "answered" and stored.stage == "" and stored.tried == []
