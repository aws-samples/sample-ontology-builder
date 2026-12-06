"""A held definition (core.query.held) is the conversation's: carried to its later turns as it
was minted, with no model call, stored but never served, and never in a change set.
Synthetic conversation only."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_follow_up_base import Learning, answered, asked_back, snapshot, turn

from application.questions.question_store import KnowledgeAdded, Question, TermAnswer, stored_json
from application.questions.question_terms import _add_term, proposed
from core.knowledge.edit import EditError, TermAdd, apply_changes
from core.knowledge.model import TermKnowledge
from core.query.held import HeldDefinition, held_id, held_in
from core.query.spec import Expression

HELD = HeldDefinition(
    id=held_id("conversation:c", "FSI"),
    term="FSI",
    kind="figure",
    table="dw.sales",
    figure=Expression.model_validate(
        {
            "op": "/",
            "left": {"column": {"table": "dw.sales", "column": "assets"}},
            "right": {"column": {"table": "dw.sales", "column": "debts"}},
        }
    ),
    words="FSI is assets over debts",
    whole=True,
).model_dump(mode="json")


def told_turns() -> tuple[list[Question], Question]:
    asking = asked_back(1, "term")
    told = answered(
        2,
        "SELECT 1",
        question="question 1",
        term_answer=TermAnswer(question_id="q1", text="FSI is assets over debts"),
        applied_answer=KnowledgeAdded(term="FSI", meaning="assets over debts", held=HELD),
    )
    follow = turn(3)
    return [asking, told, follow], follow


class NoModel:
    def converse(self, **request):
        raise AssertionError("a held definition is carried with no model call")


def test_a_held_definition_is_carried_to_a_later_turn_with_no_model_call():
    turns, follow = told_turns()
    learning = Learning(turns)
    learning.model_client = NoModel  # type: ignore[assignment]
    known, words = learning._told(follow, snapshot(), turns, set())
    assert [t.held for t in words] == [HELD]
    assert list(held_in(known)) == [HELD["id"]]


def test_it_is_stored_but_never_served():
    turns, _ = told_turns()
    told = turns[1]
    assert "held" not in told.model_dump(mode="json")["applied_answer"]
    schema = Question.model_json_schema()["$defs"]["KnowledgeAdded"]["properties"]
    assert "held" not in schema
    stored = stored_json(told)
    assert json.loads(stored)["applied_answer"]["held"] == HELD
    assert Question.model_validate_json(stored).applied_answer.held == HELD
    # A question teaching none is stored as before.
    plain = turns[2]
    assert stored_json(plain) == plain.model_dump_json(exclude={"revision", "calculation_preview"})


class Changes:
    def __init__(self) -> None:
        self.put_sets: list = []

    def get(self, project_id: str, change_id: str):
        return None

    def put(self, change) -> None:
        self.put_sets.append(change)


def _term(held: dict | None = HELD, source: str = "conversation:c") -> TermKnowledge:
    return TermKnowledge(
        term="FSI",
        meaning="assets over debts",
        source=source,
        added_by="alice",
        added_at=snapshot().created_at,
        held=held,
    )


def test_a_change_set_never_carries_it_and_the_knowledge_refuses_it_from_a_person():
    changes = Changes()
    added = proposed(changes, "p", 1, _term())  # type: ignore[arg-type]
    [change] = changes.put_sets
    assert all(c.term.held is None for c in change.changes)
    assert added.held == HELD
    # A session term holds it in the conversation's snapshot; a project's never does.
    assert apply_changes(snapshot(), [TermAdd(term=_term())]).terms[0].held == HELD
    with pytest.raises(EditError):
        apply_changes(snapshot(), [TermAdd(term=_term(source="review"))])


def test_the_newest_reply_s_definition_stands_none_too():
    terms: dict[str, TermKnowledge] = {}
    _add_term(terms, _term())
    _add_term(terms, _term(held=None))
    assert terms["FSI"].held is None
    _add_term(terms, _term())
    assert terms["FSI"].held == HELD
