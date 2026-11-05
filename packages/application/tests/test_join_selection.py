"""A role choice resumes the offered query and never teaches a global default."""

import sys
from datetime import UTC, datetime, timedelta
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


def test_old_role_does_not_apply_to_a_later_unrelated_question():
    known, _rows, before, current = questions()
    later = current.model_copy(
        update={"id": "later", "question": "도착 주별 항공편 수", "term_answer": None}
    )
    assert selected_spec(later, [before, current, later], known) is None
    assert chosen_of([before, current, later], later) == []


@pytest.mark.parametrize("change", ["meaning", "field", "text", "user"])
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
    elif change == "text":
        current.term_answer = TermAnswer(question_id=before.id, text="origin")
    else:
        current = current.model_copy(update={"asked_by": "someone-else"})
    with pytest.raises(Refused):
        selected_spec(current, [before, current], known)
