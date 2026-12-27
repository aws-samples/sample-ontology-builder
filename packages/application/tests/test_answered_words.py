"""The words a person taught by replying to questions back are sent to the intent model with
what they were asked of each (question_terms.answered_words): a word asked how it is
computed says so, so a reply without its formula is asked for it once, never twice, and a
word only asked which column it is can still be asked for its formula (computed_terms)."""

from datetime import UTC, datetime

import pytest

from application.knowledge.change_store import InMemoryChangeRepository
from application.questions.question_store import KnowledgeAdded, Question, TermAnswer
from application.questions.question_terms import _add_term, answered_words, proposed
from core.knowledge.model import Assumption, TermKnowledge
from core.query.answer import Answer
from core.query.spec import Clarification
from core.query.told_parts import beside, replies_of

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
        {
            "term": "Signal Health Score",
            "meaning": "a calculated score",
            "asked": "meaning",
            "replies_to": "Which column?",
        }
    ]
    chain.append((_reply("r2", "r1", "I don't know it"), second))
    [sent] = answered_words(taught, chain)
    assert sent["asked"] == "formula" and sent["replies_to"] == "Which column?\nHow?"


def test_a_word_is_sent_with_the_question_it_answers_in_this_question_or_a_turn_before_it():
    told = [_term("recently", "yes"), _term("score", "a + b"), _term("sorted", "yes")]
    first = Clarification(term="recently", question="The last 90 days?", options=[])
    again = first.model_copy(update={"question": "By the payment date?"})
    score = Clarification(term="Score", question="How is it computed?", options=[])
    before = [(_reply("r1", "q1", "yes"), _asked("q1", first))]
    chain = [(_reply("r2", "q2", "a + b"), _asked("q2", score))]
    sent = {w["term"]: w.get("replies_to") for w in answered_words(told, chain, before)}
    assert sent == {
        "recently": "The last 90 days?",
        "score": "How is it computed?",
        "sorted": None,
    }
    # Asked again in this question, it is this question's asking that it answers.
    chain.append((_reply("r3", "q3", "yes"), _asked("q3", again)))
    assert answered_words(told[:1], chain, before)[0]["replies_to"] == "By the payment date?"


def test_an_answer_to_knoria_s_proposals_is_sent_as_agreed_or_as_offered_and_never_taught():
    offered = ["A 4, B 3, C 2, D 1", "A 3, B 2, C 1, D 0"]
    agreed = _term("grade score", "grade score: A 4, B 3, C 2, D 1").model_copy(
        update={"assumption": Assumption(offered=offered, agreed=offered[0])}
    )
    none = _term("grade score", "I don't know").model_copy(
        update={"assumption": Assumption(offered=offered)}
    )
    [sent] = answered_words([agreed], [])
    assert sent["assumption"] == offered[0] and "offered" not in sent
    [sent] = answered_words([none], [])
    assert sent["offered"] == " | ".join(offered) and "assumption" not in sent
    # Carried to the conversation's later questions with the answer it was applied as.
    carried = KnowledgeAdded(term=agreed.term, meaning=agreed.meaning, assumption=agreed.assumption)
    assert carried.model_dump(mode="json")["assumption"]["agreed"] == offered[0]
    with pytest.raises(ValueError, match="never taught"):
        proposed(InMemoryChangeRepository(), "p", 1, agreed)


def test_a_word_answered_twice_keeps_both_replies_as_the_person_s_own_words():
    terms: dict[str, TermKnowledge] = {}
    _add_term(terms, _term("recently", beside("the last 90 days", "90 days please")))
    _add_term(terms, _term("recently", beside("by the payment date", "by payment date")))
    assert replies_of(terms["recently"].meaning) == ("90 days please", "by payment date")
    # Words with no reading beside them are the person's as they stand.
    assert replies_of("90 days") == ("90 days",)
