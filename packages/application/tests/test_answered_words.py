"""The words a person taught by replying to questions back are sent to the intent model with
what they were asked of each (question_terms.answered_words): a word asked how it is
computed says so, so a reply without its formula is asked for it once, never twice, and a
word only asked which column it is can still be asked for its formula (computed_terms)."""

from datetime import UTC, datetime

from application.questions.question_store import Question, TermAnswer
from application.questions.question_terms import answered_words
from core.knowledge.model import TermKnowledge
from core.query.answer import Answer
from core.query.spec import Clarification

WHEN = datetime(2026, 12, 4, tzinfo=UTC)


def _question(id, **fields):
    return Question(
        id=id,
        project_id="p",
        conversation_id="c",
        question="Which signals have the highest Signal Health Score?",
        asked_by="alice",
        asked_at=WHEN,
        **fields,
    )


def _asked(id, clarification):
    answer = Answer(
        question="q", status="needs_clarification", knowledge_version=1, clarification=clarification
    )
    return _question(id, status="clarified", answer=answer)


def _reply(id, to, text):
    return _question(id, status="running", term_answer=TermAnswer(question_id=to, text=text))


def _term(term, meaning):
    return TermKnowledge(
        term=term, meaning=meaning, source="conversation:c", added_by="alice", added_at=WHEN
    )


def test_a_word_asked_how_it_is_computed_says_so_and_one_asked_which_column_does_not():
    column = Clarification(term="Signal Health Score", question="Which column?", options=[])
    formula = column.model_copy(update={"question": "How?", "reads_as": "computed"})
    first, second = _asked("q1", column), _asked("q2", formula)
    chain = [(_reply("r1", "q1", "none, it is calculated"), first)]
    taught = [_term("Signal Health Score", "a calculated score")]
    assert answered_words(taught, chain) == [
        {"term": "Signal Health Score", "meaning": "a calculated score", "asked": "meaning"}
    ]
    chain.append((_reply("r2", "r1", "I don't know it"), second))
    assert answered_words(taught, chain)[0]["asked"] == "formula"
