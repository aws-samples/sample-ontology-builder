"""The first response is asked after one check and one save of the turn: a check is a few
reads (turn, question, scope, knowledge), and the loop made four and two saves with no
work between them before the first model call (2026-10-28: 0.55 s of the turn's first
event, locally against the deployed tables)."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from application.knowledge.knowledge_store import InMemoryKnowledgeRepository
from application.questions.agent_loop import AgentLoop
from application.questions.agent_models import AgentLimits, AgentTurn
from application.questions.question_store import AnsweredScope
from core.query.firewall import EVERYTHING


def turn() -> AgentTurn:
    now = datetime.now(UTC)
    return AgentTurn(
        id="t", project_id="p", user="owner", request_id="request-00000001",
        conversation_id="c", question="q", model_id="fake", created_at=now,
        deadline=now + timedelta(minutes=5), scope=AnsweredScope.of(EVERYTHING),
        status="running", limits=AgentLimits(), knowledge_version=None,
        messages=[{"role": "user", "content": [{"text": "q"}]}],
    )  # fmt: skip


class Stop(Exception):
    pass


def run(cancel_on_save: int | None = None) -> tuple[list[str], AgentTurn]:
    events: list[str] = []
    asked = turn()

    def get(*_):
        events.append("check")
        return asked

    def save(t, **_):
        events.append("save")
        if cancel_on_save is not None and events.count("save") == cancel_on_save:
            t.cancel_requested = True

    def rescoped(_turn, *, check_evidence=True):
        assert check_evidence
        return True

    service = SimpleNamespace(
        get=get,
        questions=SimpleNamespace(get=lambda *_: None),
        rescoped=rescoped,
        knowledge=InMemoryKnowledgeRepository(),
        save=save,
        settle=lambda t: t,
    )

    class Model:
        async def complete(self, *_args, **_kw):
            events.append("model")
            raise Stop()

    class Tools:
        async def schemas(self):
            return []

    loop = AgentLoop(service, Model(), Tools())  # type: ignore[arg-type]
    asyncio.run(loop.run(asked))
    return events, asked


def test_the_first_response_is_asked_after_one_check_and_one_save():
    events, _ = run()
    assert events[: events.index("model") + 1] == ["check", "save", "model"]


def test_a_cancel_read_by_the_save_before_the_call_starts_no_model_call():
    events, asked = run(cancel_on_save=1)
    assert "model" not in events
    assert asked.status == "cancelled"
