"""A conversation's earlier turns, as the next question is read with them: none of them
an empty text, which the model refuses with the whole request (2026-09-30)."""

from datetime import UTC, datetime, timedelta

from application.questions.conversation_state import _summary, history_of
from application.questions.question_store import Question
from core.query.answer import Answer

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


def test_a_chat_turn_is_kept_in_the_history_by_what_it_said():
    said = Answer(
        question="채팅 1",
        status="chat",
        message="답 1",
        knowledge_version=1,
    )
    named = turn(1, answer=said).model_copy(update={"question": "채팅 1", "status": "chat"})
    asked = turn(2).model_copy(update={"question": "채팅 2"})

    earlier = history_of([named, asked], asked)
    assert earlier == [{"question": "채팅 1", "summary": "답 1"}]


def test_internal_calculations_are_not_independent_user_messages_in_the_next_query():
    parent = turn(
        1,
        answer=Answer(
            question="원래 질문",
            status="chat",
            message="함께 확인한 결과",
            knowledge_version=1,
        ),
    ).model_copy(update={"status": "chat", "parts": ["q2"]})
    child = turn(
        2,
        agent_turn_id=parent.id,
        answer=Answer(
            question="내부 계산",
            status="answered",
            columns=["값"],
            rows=[["1"]],
            knowledge_version=1,
        ),
    )
    current = turn(3)
    assert history_of([parent, child], current) == [
        {"question": parent.question, "summary": "함께 확인한 결과"},
    ]
    # The same guarantee for data questions written before the marker existed.
    child.agent_turn_id = ""
    assert history_of([parent, child], current) == [
        {"question": parent.question, "summary": "함께 확인한 결과"},
    ]
