"""An agent's calculation is read with the person's words of the whole conversation so
far (agent_intake.person_words) when the turn reads on from it: a service they named in
an earlier turn is theirs in a follow-up, never in an unrelated later question. Who they
said they are is the conversation's (agent_intake.asked_as)."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from application.questions.question_intake import ClarificationReply
from knoria_api.agent_intake import asked_as, person_words

NOW = datetime(2026, 10, 22, 9, tzinfo=UTC)


def turn(id: str, question: str, minutes: int, **extra) -> SimpleNamespace:
    return SimpleNamespace(
        id=id, project_id="p", user="u", conversation_id="c", question=question,
        created_at=NOW + timedelta(minutes=minutes), reply=extra.get("reply"),
    )  # fmt: skip


def test_earlier_turns_of_the_conversation_are_the_person_s_words_too():
    first = turn("t1", "Bravo 단말 몇 대야", 0)
    replied = turn("t2", "그럼 패치는", 1, reply=ClarificationReply(text="Bravo 쪽으로"))
    now = turn("t3", "2024년 이전은?", 2)
    later = turn("t4", "Alpha도", 3)
    service = SimpleNamespace(
        turns=SimpleNamespace(list=lambda p, c, u: [first, replied, now, later])
    )
    said = person_words(service, now)
    assert said.splitlines() == [
        "Bravo 단말 몇 대야",
        "그럼 패치는",
        "Bravo 쪽으로",
        "2024년 이전은?",
    ]


def test_an_unrelated_later_question_is_read_by_its_own_words():
    """Two earlier turns naming one service do not carry it into a question about
    another service's devices."""
    first = turn("t1", "I am user-0042. Which Bravo licenses are nearly full?", 0)
    second = turn("t2", "I am user-0042. Bravo 다운로드 대기 조건은?", 1)
    now = turn(
        "t3", "Critical 취약점에 노출된 단말 중 보안 이슈가 접수된 단말 있어? (abc-test-07)", 2
    )
    service = SimpleNamespace(turns=SimpleNamespace(list=lambda p, c, u: [first, second, now]))
    assert person_words(service, now) == now.question
    # Who they said they are stays the conversation's.
    assert asked_as(service, now) == "user-0042"
    # A follow-up still reads on.
    again = turn("t4", "그럼 EU는?", 3)
    service = SimpleNamespace(
        turns=SimpleNamespace(list=lambda p, c, u: [first, second, now, again])
    )
    assert person_words(service, again).splitlines()[-1] == "그럼 EU는?"
    assert "Bravo" in person_words(service, again)


def test_the_person_s_words_are_never_cut_this_turn_s_whole_earlier_ones_whole_or_left_out():
    """Was the last 4000 characters of them all: a long question lost its start. This
    turn's question and reply are each within the input limit and always kept whole; an
    earlier turn's words are kept whole while they fit, the newest first."""
    from core.query.question_limit import QUESTION_CHARACTERS
    from knoria_api.agent_intake import PERSON_WORDS

    long = "가" * QUESTION_CHARACTERS
    first = turn("t1", "Bravo " + "나" * (QUESTION_CHARACTERS - 6), 0)
    second = turn("t2", "그럼 패치는", 1)
    now = turn("t3", long, 2, reply=ClarificationReply(text="다" * 100))
    service = SimpleNamespace(turns=SimpleNamespace(list=lambda p, c, u: [first, second, now]))
    said = person_words(service, now)
    assert said.endswith(long + "\n" + "다" * 100)
    assert said.startswith("그럼 패치는\n")
    assert "Bravo" not in said and len(said) <= PERSON_WORDS
    # Both at the limit: this turn's words whole, though nothing earlier fits beside them.
    full = "다" * QUESTION_CHARACTERS
    now = turn("t3", long, 2, reply=ClarificationReply(text=full))
    service = SimpleNamespace(turns=SimpleNamespace(list=lambda p, c, u: [first, second, now]))
    assert person_words(service, now) == long + "\n" + full
    alone = turn("t3", long, 2)
    assert (
        person_words(SimpleNamespace(turns=SimpleNamespace(list=lambda p, c, u: [alone])), alone)
        == long
    )
