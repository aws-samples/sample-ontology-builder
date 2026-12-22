"""The chat opened: the question worker woken for a member, once in a while, and nothing
else done or said."""

import asyncio
from types import SimpleNamespace

import pytest

from knoria_answerer import main
from knoria_answerer import wake as waking
from knoria_answerer.agent_stream import AgentServices


@pytest.fixture(autouse=True)
def asleep():
    waking._WOKEN.clear()
    yield
    waking._WOKEN.clear()


@pytest.fixture
def woken(services):
    """The projects its worker was woken for."""
    projects: list[str] = []
    services.api.state.question_starter = SimpleNamespace(wake=projects.append)
    return projects


def said(services, user, project):
    async def run():
        agent = AgentServices(services, model=None)
        return [event async for event in waking.wake(agent, user, project)]

    return asyncio.run(run())


def test_a_member_s_open_chat_wakes_the_worker_and_asks_nothing(
    services, connected, model, source_queries, woken
):
    model.calls.clear()
    source_queries.sql.clear()
    assert said(services, "alice", connected) == [{"type": "done"}]
    assert woken == [connected]
    assert model.calls == [] and source_queries.sql == []


def test_one_wake_holds_for_a_while(services, connected, woken, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(waking, "time", SimpleNamespace(monotonic=lambda: now[0]))
    said(services, "alice", connected)
    now[0] += waking.HOLDS_S - 1
    assert said(services, "alice", connected) == [{"type": "done"}]
    assert woken == [connected]
    now[0] += 1
    said(services, "alice", connected)
    assert woken == [connected, connected]


def test_who_is_not_a_member_wakes_nothing_and_is_told_what_a_turn_would_say(
    services, connected, woken
):
    [refused] = said(services, "mallory", connected)
    assert (refused["type"], refused["status"]) == ("error", 404)
    assert said(services, "mallory", "no-such-project")[0]["message"] == refused["message"]
    assert woken == []


def test_a_worker_that_cannot_be_woken_is_no_failure(services, connected):
    def broken(project):
        raise RuntimeError("throttled")

    services.api.state.question_starter = SimpleNamespace(wake=broken)
    assert said(services, "alice", connected) == [{"type": "done"}]


def test_the_runtime_admits_the_wake_of_who_is_signed_in(services, connected, woken, monkeypatch):
    monkeypatch.setattr(
        main,
        "_authenticator",
        lambda: SimpleNamespace(authenticate=lambda _: SimpleNamespace(sub="alice")),
    )
    monkeypatch.setattr(main, "agent_services", lambda: AgentServices(services, model=None))

    async def run():
        context = SimpleNamespace(request_headers={"Authorization": "Bearer alice"})
        return [
            event
            async for event in main.invoke({"action": "wake", "project_id": connected}, context)
        ]

    assert asyncio.run(run()) == [{"type": "done"}]
    assert woken == [connected]
