"""A conversation's earlier turns, as the next question is read with them: none of them
an empty text, which the model refuses with the whole request (2026-09-30)."""

from datetime import UTC, datetime, timedelta

from knoria_api.conversation_state import _summary, history_of
from knoria_api.question_store import Question
from knoria_core.query.answer import Answer

AT = datetime(2026, 9, 30, tzinfo=UTC)


def turn(i: int, **update) -> Question:
    return Question(
        id=f"q{i}",
        project_id="p",
        conversation_id="c",
        question=f"질문 {i}",
        asked_by="alice",
        asked_at=AT + timedelta(minutes=i),
        status="answered",
        **update,
    )


def test_a_turn_with_no_spec_is_said_by_what_it_showed_and_one_that_said_nothing_is_left_out():
    shown = turn(
        1,
        answer=Answer(
            question="질문 1",
            status="answered",
            columns=["게임", "매출"],
            rows=[["a", "1"], ["b", "2"]],
            knowledge_version=1,
        ),
    )
    silent = turn(2, answer=Answer(question="질문 2", status="answered", knowledge_version=1))
    worded = turn(
        3,
        answer=Answer(question="질문 3", status="answered", message="  ", knowledge_version=1),
        error="",
    )
    asked = turn(4)

    assert _summary(shown) == "답: 컬럼 게임, 매출 / 2행"
    assert _summary(silent) == ""
    earlier = history_of([shown, silent, worded, asked], asked)
    assert [t["question"] for t in earlier] == ["질문 1"]
    assert all(t["summary"].strip() and t["question"].strip() for t in earlier)
