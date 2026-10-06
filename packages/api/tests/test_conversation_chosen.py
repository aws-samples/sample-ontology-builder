"""A member of a family the person picked answering a choice asked back earlier in the
conversation (conversation_state.chosen_of): conversation state the next game-less question
reads."""

from datetime import UTC, datetime, timedelta

from knoria_api.conversation_state import chosen_of
from knoria_api.question_store import Question, TermAnswer
from knoria_core.knowledge.model import TermRef
from knoria_core.query.answer import Answer
from knoria_core.query.spec import Clarification, Option

T0 = datetime(2026, 10, 5, 3, 0, tzinfo=UTC)


def turn(qid: str, minutes: int, *, kind="choice", reply: TermAnswer | None = None) -> Question:
    clarification = Clarification(
        kind=kind,
        term="NRU",
        question="어느 범위로 볼까요?",
        options=[
            Option(label="A", refers=[TermRef(table="dw.alpha_user_mst")]),
            Option(label="B", refers=[TermRef(table="dw.bravo_user_mst")]),
        ],
    )
    return Question(
        id=qid, project_id="p", conversation_id="c", question="어제 NRU", asked_by="u",
        asked_at=T0 + timedelta(minutes=minutes), status="answered",
        answer=Answer(question="어제 NRU", status="needs_clarification", knowledge_version=1,
                      clarification=clarification),
        term_answer=reply,
    )  # fmt: skip


def test_the_picks_answering_choices_asked_earlier_are_kept_oldest_first():
    asked = turn("q1", 0)
    picked = turn("q2", 1, reply=TermAnswer(question_id="q1", option=1))
    again = turn("q3", 2, reply=TermAnswer(question_id="q1", option=0))
    now = turn("q4", 3)
    assert chosen_of([asked, picked, again, now], now) == [
        "dw.bravo_user_mst",
        "dw.alpha_user_mst",
    ]
    # A pick after the question, a reply in words, or a term's (not a choice's): none.
    assert chosen_of([asked, picked], turn("q0", -1)) == []
    words = turn("q5", 1, reply=TermAnswer(question_id="q1", text="B"))
    assert chosen_of([asked, words], now) == []
    termed = turn("q6", 0, kind="term")
    assert (
        chosen_of([termed, turn("q7", 1, reply=TermAnswer(question_id="q6", option=0))], now) == []
    )


def test_every_member_apart_picked_is_carried_as_one_pick_of_them_all():
    from knoria_core.query.alike_tables import EACH

    asked = turn("q1", 0)
    both = Option(
        label="범위마다 따로 보기",
        refers=[TermRef(table="dw.alpha_user_mst"), TermRef(table="dw.bravo_user_mst")],
    )
    asked.answer.clarification.options.append(both)
    picked = turn("q2", 1, reply=TermAnswer(question_id="q1", option=2))
    assert chosen_of([asked, picked], turn("q3", 2)) == [
        EACH + "dw.alpha_user_mst,dw.bravo_user_mst"
    ]
