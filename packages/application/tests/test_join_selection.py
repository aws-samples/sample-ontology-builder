"""A role choice resumes the offered query and never teaches a global default."""

import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from application.analysis.analysis import Stop
from application.artifacts import InMemoryArtifactStore
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository
from application.projects.source_store import InMemorySourceRepository
from application.questions.conversation_state import chosen_of
from application.questions.join_selection import selected_spec
from application.questions.question_runner import QuestionRunner
from application.questions.question_store import InMemoryQuestionRepository, Question, TermAnswer
from application.questions.scoped_sql import Billed
from application.refusals import Refused
from core.query.firewall import EVERYTHING

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_join_choices import ask, offered
from test_query_semantics import on_duck


def questions():
    known, _spec, rows, result = offered()
    before = Question(
        id="first",
        project_id="p",
        conversation_id="conversation",
        question=result.question,
        asked_by="member",
        asked_at=datetime.now(UTC),
        status="clarified",
        answer=result,
    )
    option = next(
        i for i, item in enumerate(result.clarification.options) if item.join_path.via == ["origin"]
    )
    current = Question(
        id="reply",
        project_id="p",
        conversation_id=before.conversation_id,
        question=before.question,
        asked_by=before.asked_by,
        asked_at=before.asked_at + timedelta(seconds=1),
        status="running",
        term_answer=TermAnswer(question_id=before.id, option=option, remember=True),
    )
    return known, rows, before, current


def test_runner_executes_saved_role_without_reinterpreting_or_learning_it(monkeypatch):
    known, rows, before, current = questions()
    store = InMemoryQuestionRepository()
    store.put(before)
    store.put(current)

    def forbidden(*_args, **_kwargs):
        pytest.fail("a saved role is not a model interpretation or a learned term")

    runner = QuestionRunner(
        store,
        InMemoryKnowledgeRepository(),
        InMemoryArtifactStore(),
        InMemorySourceRepository(),
        "unused",
        model_client=forbidden,
        query_factory=forbidden,
    )
    monkeypatch.setattr(runner, "snapshot", lambda *_: known)
    monkeypatch.setattr(runner, "relations", lambda *_: lambda name: name)
    monkeypatch.setattr(runner, "_learn", forbidden)
    seen = []

    def execute(_project, _text, snapshot, *_args, **options):
        assert options["relationship_replay"] is True
        spec = options["engine"].spec
        seen.append(spec)
        return ask(snapshot, spec, on_duck(snapshot, rows))

    monkeypatch.setattr(runner, "ask", execute)
    result = runner._answered(
        current, EVERYTHING, None, Stop("p", current.id, lambda: False), Billed()
    )
    assert result["status"] == "answered"
    assert {row[0]: int(row[1]) for row in result["answer"].rows} == {"CA": 2, "NY": 1}
    assert seen[0].dimensions[0].via == ["origin"]
    assert result["knowledge_added"] is None and result["applied_answer"] is None
    assert chosen_of([before, current], current) == []


def test_plan_revision_changes_and_retry_clears_it_in_the_same_progress_write():
    from application.questions.question_store import planned_of, with_progress
    from core.query.notes import note

    known, _rows, before, current = questions()
    spec = selected_spec(current, [before, current], known)
    plan = planned_of(
        spec,
        [note("join.selected", reference="주", relationship="출발 공항")],
        attempt=1,
    )
    running = with_progress(current, stage="queryspec", step="query", tried=[], planned=plan)
    assert running.planned.revision == running.progress[-1].sequence == 1
    assert running.planned.groups == ["주"]
    assert running.planned.relationships == ["주: 출발 공항"]
    assert (
        with_progress(running, stage="queryspec", step="query", tried=[], planned=plan) == running
    )
    retry = with_progress(running, stage="queryspec", step="retry", tried=[])
    assert retry.planned is None and retry.progress[-1].sequence == 2
    next_plan = plan.model_copy(update={"attempt": 2})
    again = with_progress(retry, stage="queryspec", step="query", tried=[], planned=next_plan)
    assert again.planned.revision == 3 and again.planned.attempt == 2
    later = with_progress(again, stage="ontop", step="", tried=["queryspec"])
    assert later.planned is None


def test_running_plan_is_scoped_and_cleared_before_retry_or_another_path(monkeypatch):
    from application.questions.answer_scope import within_scope
    from application.questions.question_store import AnsweredScope
    from core.query.firewall import DataScope
    from core.query.spec_running import plans

    known, rows, before, current = questions()
    scope = DataScope(tables=frozenset(table.id for table in known.tables))
    before = before.model_copy(update={"answered_within": AnsweredScope.of(scope)})
    store = InMemoryQuestionRepository()
    store.put(before)
    store.put(current)
    runner = QuestionRunner(
        store,
        InMemoryKnowledgeRepository(),
        InMemoryArtifactStore(),
        InMemorySourceRepository(),
        "unused",
        model_client=lambda: None,
        query_factory=lambda *_: None,
    )
    monkeypatch.setattr(runner, "snapshot", lambda *_: known)
    monkeypatch.setattr(runner, "relations", lambda *_: lambda name: name)

    def execute(_project, _text, snapshot, *_args, **options):
        spec = options["engine"].spec
        options["on_path"]("queryspec")
        options["on_step"]("interpret")
        plans(spec, [])
        options["on_step"]("query")
        stored = store.get("p", current.id)
        assert stored.planned.attempt == 1
        assert within_scope(stored, scope, lambda name: name).planned == stored.planned
        narrower = DataScope(tables=frozenset({"d.flights"}))
        assert within_scope(stored, narrower, lambda name: name).planned is None
        options["on_step"]("retry")
        assert store.get("p", current.id).planned is None
        plans(spec, [])
        options["on_step"]("query")
        assert store.get("p", current.id).planned.attempt == 2
        options["on_path"]("ontop")
        assert store.get("p", current.id).planned is None
        return ask(snapshot, spec, on_duck(snapshot, rows))

    monkeypatch.setattr(runner, "ask", execute)
    result = runner._answered(current, scope, None, Stop("p", current.id, lambda: False), Billed())
    assert result["status"] == "answered"


def test_verified_role_replay_skips_linking_but_compiles_and_runs_the_same_query(monkeypatch):
    from importlib import import_module

    import application.questions.question_runner as module
    from core.query.engines import ReplayEngine
    from core.query.linking import Linked
    from core.query.review import Review

    known, rows, before, current = questions()
    spec = selected_spec(current, [before, current], known)
    assert spec is not None
    runner = QuestionRunner(
        InMemoryQuestionRepository(),
        InMemoryKnowledgeRepository(),
        InMemoryArtifactStore(),
        InMemorySourceRepository(),
        "unused",
        model_client=lambda: None,
        query_factory=lambda *_: None,
    )
    reviewed = []

    def review(_question, _read, sql, *_args, **_kwargs):
        reviewed.append(sql)
        return Review(answers=True), {}

    monkeypatch.setattr(import_module("core.query.answer"), "review", review)
    monkeypatch.setattr(runner, "_kept_newest", lambda *_: {})
    monkeypatch.setattr(runner, "_measure_on_demand", lambda *_: None)
    monkeypatch.setattr(runner, "sql_runner", lambda *_: on_duck(known, rows))
    searches = []
    monkeypatch.setattr(module.linking, "needed", lambda *_: True)

    def linked(*_args, **_options):
        searches.append(True)
        return Linked(frozenset(t.id for t in known.tables), [], 8)

    monkeypatch.setattr(module.linking, "link", linked)
    standard = runner.ask("p", current.question, known, engine=ReplayEngine(spec))
    assert searches == [True]
    searches.clear()
    optimized = runner.ask(
        "p",
        current.question,
        known,
        engine=ReplayEngine(spec),
        relationship_replay=True,
    )
    assert searches == []
    assert optimized.status == standard.status == "answered"
    assert optimized.sql == standard.sql
    assert optimized.rows == standard.rows
    assert optimized.notes == standard.notes
    assert reviewed == [standard.sql, optimized.sql]
    assert {row[0]: int(row[1]) for row in optimized.rows} == {"CA": 2, "NY": 1}

    # The opt-in alone cannot turn a different engine or a role-free spec into a replay.
    for other in (None, ReplayEngine(before.answer.spec)):
        with pytest.raises(ValueError, match="selected spec"):
            runner.ask("p", current.question, known, engine=other, relationship_replay=True)


def test_old_role_does_not_apply_to_a_later_unrelated_question():
    known, _rows, before, current = questions()
    later = current.model_copy(
        update={"id": "later", "question": "도착 주별 항공편 수", "term_answer": None}
    )
    assert selected_spec(later, [before, current, later], known) is None
    assert chosen_of([before, current, later], later) == []


WORDS = "Neither: count each flight once, by the week it left."


def test_a_relationship_choice_answered_in_words_is_read_as_those_words(monkeypatch):
    """A person who answers a relationship choice in words (none of the routes, perhaps)
    is answered with those words, read as a word asked back is: no route is picked, and
    the question is asked again with what they said."""
    import application.questions.question_terms as terms
    from core.knowledge.model import TermKnowledge
    from core.query.join_choice import apply

    known, rows, before, current = questions()
    current = current.model_copy(
        update={"term_answer": TermAnswer(question_id=before.id, text=WORDS)}
    )
    assert selected_spec(current, [before, current], known) is None
    store = InMemoryQuestionRepository()
    store.put(before)
    store.put(current)
    runner = QuestionRunner(
        store,
        InMemoryKnowledgeRepository(),
        InMemoryArtifactStore(),
        InMemorySourceRepository(),
        "unused",
        model_client=lambda: None,
        query_factory=lambda *_: None,
    )
    monkeypatch.setattr(runner, "snapshot", lambda *_: known)
    monkeypatch.setattr(runner, "relations", lambda *_: lambda name: name)
    read = []

    def from_text(clarification, text, *_args, source, added_by):
        read.append((clarification, text))
        return TermKnowledge(
            term=clarification.term,
            meaning=text,
            source=source,
            added_by=added_by,
            added_at=datetime.now(UTC),
        )

    monkeypatch.setattr(terms, "term_from_text", from_text)
    seen = []

    def execute(_project, _text, snapshot, *_args, **options):
        seen.append(options)
        chosen = before.answer.clarification.options[0].join_path
        return ask(snapshot, apply(snapshot, before.answer.spec, chosen), on_duck(snapshot, rows))

    monkeypatch.setattr(runner, "ask", execute)
    result = runner._answered(
        current, EVERYTHING, None, Stop("p", current.id, lambda: False), Billed()
    )
    assert result["status"] == "answered"
    assert read == [(before.answer.clarification, WORDS)]
    [options] = seen
    assert not options.get("relationship_replay")
    assert {"term": before.answer.clarification.term, "meaning": WORDS}.items() <= next(
        iter(options["answered"])
    ).items()
    # Not remembered unless asked to, and no pick carried to later questions.
    assert result["knowledge_added"] is None
    assert result["applied_answer"].meaning == WORDS
    assert chosen_of([before, current], current) == []


def test_the_reply_is_accepted_in_words_but_not_empty_or_beyond_the_options():
    from application.projects.repository import InMemoryProjectRepository, Project
    from application.questions.question_intake import ClarificationReply, replied
    from application.questions.question_store import (
        AnsweredScope,
        Conversation,
        InMemoryConversationRepository,
    )

    _known, _rows, before, _current = questions()
    now = datetime.now(UTC)
    projects = InMemoryProjectRepository()
    projects.create(Project("p", "Project", "", now, now), "member")
    conversations = InMemoryConversationRepository()
    conversations.put(
        Conversation(
            id=before.conversation_id,
            project_id="p",
            title="",
            created_by="member",
            created_at=now,
            updated_at=now,
        )
    )
    store = InMemoryQuestionRepository()
    asking = before.model_copy(
        update={
            "asked_at": datetime(2026, 1, 19, 16, tzinfo=UTC),
            "status": "needs_clarification",
            "answered_within": AnsweredScope.of(EVERYTHING),
            "reference_day": None,
        }
    )
    store.put(asking)

    def reply(body: ClarificationReply):
        return replied(
            projects, conversations, store, "p", asking.id, "member", body, names=lambda n: n
        )

    for refused in (ClarificationReply(), ClarificationReply(option=9)):
        with pytest.raises(Refused) as error:
            reply(refused)
        assert error.value.status_code == 422
    again = reply(ClarificationReply(text=WORDS))
    assert (again.status, again.term_answer.option, again.term_answer.text) == (
        "running",
        None,
        WORDS,
    )
    assert store.get("p", asking.id).status == "clarified"
    assert again.reference_day == date(2026, 1, 20)


@pytest.mark.parametrize("change", ["meaning", "field", "user"])
def test_stale_or_invalid_relationship_replies_are_rejected(change):
    known, _rows, before, current = questions()
    if change == "meaning":
        known = known.model_copy(
            update={
                "joins": [
                    item.model_copy(update={"parent_conditions": [("state", "CA")]})
                    for item in known.joins
                ]
            }
        )
    elif change == "field":
        selected = before.answer.clarification.options[current.term_answer.option].join_path
        selected.field = "measures.0"
    else:
        current = current.model_copy(update={"asked_by": "someone-else"})
    with pytest.raises(Refused):
        selected_spec(current, [before, current], known)
