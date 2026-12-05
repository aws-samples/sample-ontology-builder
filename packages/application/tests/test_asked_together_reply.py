"""One reply to a question back asking several words at once (Clarification.also) defines
each of them: the asked word read as before, each other one read as the reply's own words,
in this question and in the conversation's later turns alike, and each counted as asked
how it is computed when it was (question_terms). Synthetic conversation only."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_follow_up_base import Learning, answered, snapshot, turn

from application.questions import question_terms
from application.questions.question_store import KnowledgeAdded, Question, TermAnswer
from application.questions.question_terms import answered_words
from core.knowledge.model import TermKnowledge
from core.query.answer import Answer
from core.query.spec import AlsoAsked, Clarification

REPLY = "FSI is assets over debts; ROE is net income over equity."


def asking(i: int) -> Question:
    return turn(
        i,
        status="clarified",
        answer=Answer(
            question=f"question {i}",
            status="needs_clarification",
            clarification=Clarification(
                term="FSI",
                question="How are FSI and ROE computed?",
                reads_as="computed",
                also=[AlsoAsked(term="ROE", reads_as="computed")],
            ),
            knowledge_version=1,
        ),
    )


def test_a_later_turn_reads_every_word_one_reply_defined():
    told = answered(
        2,
        "SELECT 1",
        question="question 1",
        term_answer=TermAnswer(question_id="q1", text=REPLY),
        applied_answer=KnowledgeAdded(term="FSI", meaning="assets over debts"),
    )
    follow = turn(3)
    turns = [asking(1), told, follow]
    known, words = Learning(turns)._told(follow, snapshot(), turns, set())
    assert [(t.term, t.meaning) for t in words] == [("FSI", "assets over debts"), ("ROE", REPLY)]
    assert {"FSI", "ROE"} <= {t.term for t in known.terms}


def test_the_reply_itself_is_read_for_each_word_and_each_counts_as_asked_its_formula(
    monkeypatch,
):
    def read(clarification, text, *_args, source, added_by):
        return TermKnowledge(
            term=clarification.term,
            meaning="assets over debts",
            source=source,
            added_by=added_by,
            added_at=turn(0).asked_at,
        )

    monkeypatch.setattr(question_terms, "term_from_text", read)
    asked = asking(1)
    reply = turn(2, question="question 1", term_answer=TermAnswer(question_id="q1", text=REPLY))
    learning = Learning([asked, reply])
    learning.model_client = lambda: None  # type: ignore[method-assign]
    learning.model_id = "m"
    _, found, words = learning._learn(reply, snapshot())
    assert found.term == "FSI"  # the word asked is the one proposed for review
    assert [(t.term, t.meaning) for t in words] == [("FSI", "assets over debts"), ("ROE", REPLY)]
    sent = answered_words(words, learning._replies(reply))
    assert [w["asked"] for w in sent] == ["formula", "formula"]


def test_an_option_picked_answers_its_one_word():
    from application.questions.question_terms import also_answered

    picked = turn(2, term_answer=TermAnswer(question_id="q1", option=0))
    held = asking(1).answer
    assert held is not None and held.clarification is not None
    clarification = held.clarification
    assert also_answered(clarification, REPLY, picked) == []
    in_words = turn(2, term_answer=TermAnswer(question_id="q1", text=REPLY))
    assert [t.term for t in also_answered(clarification, "  ", in_words)] == []
