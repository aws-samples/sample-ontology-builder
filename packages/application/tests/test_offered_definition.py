"""A document's definition picked of a question back is that document's alone where the code
offered it in the document's own words (Option.documents), of a word the document or the
person says: whatever else the question's model had read, it wrote none of it."""

from datetime import UTC, datetime

import pytest

from application.questions.question_store import Question, TermAnswer
from application.questions.question_terms import as_offered
from core.knowledge.model import TermKnowledge

NOW = datetime(2026, 12, 24, tzinfo=UTC)


def question(text: str, id: str = "q1", **more) -> Question:
    return Question(
        id=id,
        project_id="p",
        conversation_id="c1",
        question=text,
        asked_by="kim",
        asked_at=NOW,
        status="answered",
        **more,
    )


def picked(word: str, documents: list[str]) -> TermKnowledge:
    return TermKnowledge(
        term=word,
        meaning="'prime vendor' as the guide defines it: one the board has approved",
        source="conversation:c1",
        added_by="kim",
        added_at=NOW,
        documents=documents,
    )


@pytest.mark.parametrize(
    "word, asked, more, offered",
    [
        # The person's word, spaced or ended otherwise than they wrote it.
        ("Active vendor", "How many active vendors are there?", {}, True),
        ("활성거래처", "활성 거래처는 몇 곳인가요?", {}, True),
        # The document's own word, whatever was asked.
        ("Prime vendor", "How many good ones are there?", {}, True),
        # One neither says is the model's.
        ("board-approved supplier", "How many good ones are there?", {}, False),
        # Asked in a model's words: a part of a question, a calculation of an agent's.
        ("Active vendor", "How many active vendors are there?", {"parent_id": "q0"}, False),
        ("Active vendor", "How many active vendors are there?", {"agent_turn_id": "t1"}, False),
        (
            "Active vendor",
            "Count of vendors with active_flag = 'Y'",
            {"agent_turn_id": "t1", "person_words": "How many active vendors?"},
            True,
        ),
    ],
)
def test_a_documents_definition_is_offered_of_a_word_no_model_wrote(word, asked, more, offered):
    answered = TermAnswer(question_id="q1", option=0, remember=True)
    again = question(asked, id="q2", term_answer=answered, **more)
    assert as_offered(again, picked(word, ["guide"]), []) is offered
    # What was asked back of is in the conversation as well.
    before = question("How many of the board-approved suppliers are active?")
    if word == "board-approved supplier":
        assert as_offered(again, picked(word, ["guide"]), [before]) is True


def test_what_a_model_offered_or_the_person_said_is_not_a_documents_definition_as_offered():
    asked = "How many active vendors are there?"
    chosen = question(asked, term_answer=TermAnswer(question_id="q0", option=0, remember=True))
    assert as_offered(chosen, picked("Active vendor", []), []) is False
    said = question(asked, term_answer=TermAnswer(question_id="q0", text="ours", remember=True))
    assert as_offered(said, picked("Active vendor", ["guide"]), []) is False
    assert as_offered(question(asked), picked("Active vendor", ["guide"]), []) is False
