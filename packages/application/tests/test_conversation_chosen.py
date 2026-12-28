"""A member of a family the person picked answering a choice asked back earlier in the
conversation (conversation_state.chosen_of): conversation state the next game-less question
reads."""

from datetime import UTC, datetime, timedelta

from application.questions.conversation_state import chosen_of, picked_of
from application.questions.question_store import Question, TermAnswer
from core.knowledge.model import TermKnowledge, TermRef
from core.query.answer import Answer
from core.query.spec import Clarification, Option
from core.query.told_parts import beside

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
    # A pick after the question, a reply that takes none, or a term's (not a choice's): none.
    assert chosen_of([asked, picked], turn("q0", -1)) == []
    words = turn("q5", 1, reply=TermAnswer(question_id="q1", text="neither of them"))
    assert chosen_of([asked, words], now) == []
    termed = turn("q6", 0, kind="term")
    assert (
        chosen_of([termed, turn("q7", 1, reply=TermAnswer(question_id="q6", option=0))], now) == []
    )


def test_one_taken_in_words_is_as_good_as_picked():
    """By its name, or as the words were read to take it: kept with the turn, or just read."""
    asked, now = turn("q1", 0), turn("q4", 3)
    named = turn("q2", 1, reply=TermAnswer(question_id="q1", text=" b "))
    assert chosen_of([asked, named], now) == ["dw.bravo_user_mst"]

    def read(*took):
        meaning = beside("고른 범위", "두 번째요", took)
        return TermKnowledge(
            term="NRU", meaning=meaning, source="conversation:c", added_by="u", added_at=T0
        )

    words = turn("q5", 1, reply=TermAnswer(question_id="q1", text="두 번째요"))
    kept = words.model_copy(update={"applied_answer": read((2, "B"))})
    assert chosen_of([asked, words], now) == []
    assert chosen_of([asked, kept], now) == ["dw.bravo_user_mst"]
    # Of the question being answered, what was just read; of no other turn.
    assert chosen_of([asked, words], words, read((2, "B"))) == ["dw.bravo_user_mst"]
    assert chosen_of([asked, words, now], now, read((2, "B"))) == []
    # Two of them, or an option since written otherwise, is no one of those offered.
    asking = asked.answer.clarification
    assert picked_of(words, asking, read((1, "A"), (2, "B"))) is None
    assert picked_of(words, asking, read((2, "C"))) is None
    # One clicked, or named, is what it is whatever the words were read as.
    for reply in (TermAnswer(question_id="q1", option=0), TermAnswer(question_id="q1", text="A")):
        assert picked_of(turn("q6", 1, reply=reply), asking, read((2, "B"))) == 0


def test_every_member_apart_picked_is_carried_as_one_pick_of_them_all():
    from core.query.alike_tables import EACH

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


def test_a_reading_of_a_term_s_values_is_carried_with_its_term():
    """A matched-values reading picked (matched_values) is carried keyed by the term it
    was asked of, so a later question of another term is never read by it."""
    import json

    from core.query.matched_values import VALUES

    ref = TermRef(table="dw.conditions", column="description", values=["Diabetes mellitus"])
    asked = turn("q1", 0)
    assert asked.answer is not None and asked.answer.clarification is not None
    asked.answer.clarification = Clarification(
        kind="choice", term="diabetes", question="어디까지 셀까요?",
        options=[Option(label="낱말로 든 값만", refers=[ref])],
    )  # fmt: skip
    picked = turn("q2", 1, reply=TermAnswer(question_id="q1", option=0))
    [carried] = chosen_of([asked, picked], turn("q3", 2))
    assert carried.startswith(VALUES)
    assert json.loads(carried[len(VALUES) :]) == [
        "diabetes", "dw.conditions", "description", ["Diabetes mellitus"],
    ]  # fmt: skip


def test_a_year_picked_is_kept_for_the_conversation():
    """A year asked back for a period said without one (relative_days.PeriodAsked) is
    carried as the conversation's pick of that year: by the year the option carries (as
    relative_days builds it), not its words."""
    from core.query.relative_days import YEAR_PICKED

    asked = turn("q1", 0)
    assert asked.answer is not None
    asked.answer.clarification = Clarification(
        kind="choice", term="7월", question="어느 해의 7월로 볼까요?",
        options=[
            Option(label="2013년 7월", meaning="연도 없이 말한 7월은(는) 2013년의 7월입니다.",
                   year=2013),
            Option(label="2012년 7월", meaning="연도 없이 말한 7월은(는) 2012년의 7월입니다.",
                   year=2012),
        ],
    )  # fmt: skip
    picked = turn("q2", 1, reply=TermAnswer(question_id="q1", option=1))
    assert chosen_of([asked, picked], turn("q3", 2)) == [f"{YEAR_PICKED}2012"]


def test_the_days_picked_for_a_recently_are_kept_for_the_conversation():
    """How far back a "recently" goes, asked with a few lengths and their days
    (relative_days.recent_days): the days picked are the conversation's, as they were offered."""
    asked = turn("q1", 0)
    assert asked.answer is not None
    offered = {7: ("2026-06-24", "2026-06-30"), 30: ("2026-06-01", "2026-06-30")}
    asked.answer.clarification = Clarification(
        kind="choice", term="최근", question="어느 기간으로 볼까요?",
        options=[Option(label=f"최근 {n}일", days=days) for n, days in offered.items()],
    )  # fmt: skip
    asked = Question.model_validate_json(asked.model_dump_json())  # as stored
    for reply in (
        TermAnswer(question_id="q1", option=1),
        TermAnswer(question_id="q1", text="최근 30일"),
    ):
        picked = turn("q2", 1, reply=reply)
        assert chosen_of([asked, picked], turn("q3", 2)) == ["days:2026-06-01~2026-06-30"]


def test_options_differing_in_their_table_alone_pick_the_table():
    """The options were each game's table, read by one value (its churned users): the game
    picked is its table, or the family is asked again; a reading of values differing
    between the options stays a reading."""
    from core.query.matched_values import VALUES

    asked = turn("q1", 0)
    assert asked.answer is not None and asked.answer.clarification is not None
    asked.answer.clarification.options = [
        Option(label=g, refers=[TermRef(table=f"dw.{g}_user_mst", column="type", values=["CHURN"])])
        for g in ("alpha", "bravo")
    ]
    picked = turn("q2", 1, reply=TermAnswer(question_id="q1", option=1))
    assert chosen_of([asked, picked], turn("q3", 2)) == ["dw.bravo_user_mst"]
    asked.answer.clarification.options[0].refers[0].values = ["NEW"]
    [marker] = chosen_of([asked, picked], turn("q3", 2))
    assert marker.startswith(VALUES)


def test_only_the_last_visible_direct_answers_own_words_apply_to_a_row_only_followup():
    from application.questions.conversation_state import previous_of
    from core.query.exact_numbers import final_rounding

    question = "List the ratings."
    precision = "Rank by rating. Round the final rating to 2 decimals."
    original = turn("q0", 0).model_copy(update={"question": question, "status": "pending"})
    old = turn("other", 1).model_copy(update={"question": "Unrelated leaderboard"})
    previous = turn("q1", 2, reply=TermAnswer(question_id=original.id, text=precision))
    previous.question = question
    previous.answer = Answer(
        question=question,
        knowledge_version=1,
        engine="direct",
        status="answered",
        sql="SELECT rating FROM fleet.scores",
    )
    follow = turn("follow", 3)
    follow.question = "Restrict the report to the north region."
    before = previous_of([original, old, previous], follow)
    assert before and before.rank_words == (question, precision) and not before.display_words
    assert final_rounding(before.rank_words) == "rating"
    for changed in (
        original.model_copy(update={"asked_by": "another person"}),
        original.model_copy(update={"conversation_id": "elsewhere"}),
        original.model_copy(update={"withheld": True}),
    ):
        before = previous_of([changed, old, previous], follow)
        assert before and precision not in before.rank_words
    follow.question = "Show a new report."
    before = previous_of([original, previous], follow)
    assert before and not before.rank_words
