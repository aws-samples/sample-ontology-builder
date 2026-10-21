"""An agent's calculation is read with the person's words of the whole conversation so
far (agent_intake.person_words): a service they named in an earlier turn is theirs."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from application.questions.question_intake import ClarificationReply
from knoria_api.agent_intake import person_words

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
