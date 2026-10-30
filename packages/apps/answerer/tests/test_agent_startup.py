"""Required startup reads overlap, but a model starts only after both finish."""

import asyncio

import pytest
from mcp_contract.client import ProjectClient

from application.questions.agent_loop import ModelReply
from application.questions.agent_models import AgentLimits
from knoria_answerer.agent_stream import AgentServices, stream
from knoria_answerer.stream import Services
from knoria_api.agent_run import run_turn
from packages.apps.answerer.tests.test_agent import Model, create


@pytest.fixture
def enabled(app):
    app.state.agent_chat = True
    app.state.agent_service.limits = AgentLimits(admission_wait_seconds=2)
    return app.state.agent_service


@pytest.mark.parametrize("held", ["history", "schemas"])
def test_required_reads_overlap_and_schemas_are_not_fetched_again(
    app, client, as_user, connected, enabled, monkeypatch, held
):
    receipt = create(client, as_user, connected)
    original_data = ProjectClient.data
    original_schemas = ProjectClient.tool_schemas

    async def scenario():
        started = {kind: asyncio.Event() for kind in ("history", "schemas")}
        release = asyncio.Event()
        completed = set()
        counts = {kind: 0 for kind in started}

        async def read(kind, operation):
            counts[kind] += 1
            started[kind].set()
            await asyncio.gather(*(event.wait() for event in started.values()))
            if kind == held:
                await release.wait()
            result = await operation()
            completed.add(kind)
            return result

        async def data(self, *args, **kwargs):
            return await read("history", lambda: original_data(self, *args, **kwargs))

        async def schemas(self):
            return await read("schemas", lambda: original_schemas(self))

        monkeypatch.setattr(ProjectClient, "data", data)
        monkeypatch.setattr(ProjectClient, "tool_schemas", schemas)

        class AfterReads(Model):
            async def complete(self, *args):
                assert completed == {"history", "schemas"}
                return await super().complete(*args)

        model = AfterReads(ModelReply([{"text": "확인했습니다."}]))

        async def collect():
            return [
                event
                async for event in stream(
                    AgentServices(Services(api=app, poll_seconds=0.01), model),
                    "alice",
                    connected,
                    receipt["turn"]["id"],
                )
            ]

        task = asyncio.create_task(collect())
        try:
            # This barrier cannot open when either required read waits for the other
            # to finish. It proves overlap without asserting wall-clock speed.
            await asyncio.wait_for(asyncio.gather(*(event.wait() for event in started.values())), 2)
            assert not model.requests
            assert held not in completed
            release.set()
            events = await asyncio.wait_for(task, 10)
        finally:
            release.set()
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        assert counts == {"history": 1, "schemas": 1}
        assert len(model.requests) == 1
        assert events[-2]["question"]["answer"]["message"] == "확인했습니다."

    asyncio.run(scenario())


@pytest.mark.parametrize("failed", ["history", "schemas"])
def test_failed_startup_read_settles_its_peer_without_starting_a_model(
    app, client, as_user, connected, enabled, monkeypatch, failed
):
    receipt = create(client, as_user, connected)
    turn = enabled.claim(enabled.get(connected, receipt["turn"]["id"], "alice"))
    original_data = ProjectClient.data
    original_schemas = ProjectClient.tool_schemas

    async def scenario():
        started = {kind: asyncio.Event() for kind in ("history", "schemas")}
        rejected = asyncio.Event()
        release = asyncio.Event()
        peer_finished = asyncio.Event()

        async def read(kind, operation):
            started[kind].set()
            await asyncio.gather(*(event.wait() for event in started.values()))
            if kind == failed:
                rejected.set()
                raise RuntimeError("startup read failed")
            await release.wait()
            result = await operation()
            peer_finished.set()
            return result

        async def data(self, *args, **kwargs):
            return await read("history", lambda: original_data(self, *args, **kwargs))

        async def schemas(self):
            return await read("schemas", lambda: original_schemas(self))

        monkeypatch.setattr(ProjectClient, "data", data)
        monkeypatch.setattr(ProjectClient, "tool_schemas", schemas)
        model = Model()
        task = asyncio.create_task(run_turn(app, enabled, model, turn, poll_seconds=0.01))
        try:
            await asyncio.wait_for(rejected.wait(), 2)
            assert not task.done()
            assert not peer_finished.is_set()
            assert not model.requests
            release.set()
            with pytest.raises(RuntimeError, match="startup read failed"):
                await asyncio.wait_for(task, 10)
        finally:
            release.set()
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        assert peer_finished.is_set()
        assert not model.requests

    asyncio.run(scenario())


def test_cancellation_during_startup_still_prevents_the_first_model_call(
    app, client, as_user, connected, enabled, monkeypatch
):
    receipt = create(client, as_user, connected)
    original_data = ProjectClient.data

    async def cancelled_history(self, *args, **kwargs):
        history = await original_data(self, *args, **kwargs)
        enabled.cancel(connected, receipt["turn"]["id"], "alice")
        return history

    monkeypatch.setattr(ProjectClient, "data", cancelled_history)
    model = Model()

    async def scenario():
        return [
            event
            async for event in stream(
                AgentServices(Services(api=app, poll_seconds=0.01), model),
                "alice",
                connected,
                receipt["turn"]["id"],
            )
        ]

    events = asyncio.run(asyncio.wait_for(scenario(), 10))
    assert not model.requests
    assert events[-2]["question"]["status"] == "cancelled"


def test_cancelled_startup_stops_both_reads_before_closing_the_session(
    app, client, as_user, connected, enabled, monkeypatch
):
    receipt = create(client, as_user, connected)
    turn = enabled.claim(enabled.get(connected, receipt["turn"]["id"], "alice"))

    async def scenario():
        started = {kind: asyncio.Event() for kind in ("history", "schemas")}
        finished = set()

        async def read(kind):
            started[kind].set()
            try:
                await asyncio.Event().wait()
            finally:
                finished.add(kind)

        async def data(self, *args, **kwargs):
            return await read("history")

        async def schemas(self):
            return await read("schemas")

        monkeypatch.setattr(ProjectClient, "data", data)
        monkeypatch.setattr(ProjectClient, "tool_schemas", schemas)
        model = Model()
        task = asyncio.create_task(run_turn(app, enabled, model, turn, poll_seconds=0.01))
        try:
            await asyncio.wait_for(asyncio.gather(*(event.wait() for event in started.values())), 2)
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert finished == {"history", "schemas"}
        assert not model.requests

    asyncio.run(scenario())
