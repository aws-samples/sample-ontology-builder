"""Notification setup observes an authorized turn without delaying its execution."""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from application.observing import PollWaiter
from application.questions.agent_loop import ModelReply
from application.questions.agent_models import AgentLimits
from knoria_answerer import agent_stream
from knoria_answerer.agent_stream import AgentServices, stream
from knoria_answerer.stream import Services
from packages.apps.answerer.tests.test_agent import Model, create


@pytest.fixture
def enabled(app):
    app.state.agent_chat = True
    app.state.agent_service.limits = AgentLimits(admission_wait_seconds=2)
    return app.state.agent_service


def test_work_starts_while_observer_connects_and_queued_text_survives_reconnection(
    app, client, as_user, connected, enabled, monkeypatch
):
    receipt = create(client, as_user, connected)
    turn_id = receipt["turn"]["id"]

    async def scenario():
        connecting = asyncio.Event()
        subscribe = asyncio.Event()
        subscribed = asyncio.Event()
        closed = asyncio.Event()
        model_started = asyncio.Event()
        model_finish = asyncio.Event()
        draft_received = asyncio.Event()
        events = []

        @asynccontextmanager
        async def watch(*_args):
            connecting.set()
            try:
                await subscribe.wait()
                subscribed.set()
                yield PollWaiter(0.01)
            finally:
                closed.set()

        monkeypatch.setattr(app.state, "realtime", SimpleNamespace(watch=lambda *_args: watch))

        class WhileConnecting(Model):
            async def stream(self, model_id, messages, tools, output_tokens, on_text):
                self.requests.append({"model": model_id})
                await on_text("연결을 기다리지 않고 확인합니다.")
                model_started.set()
                await model_finish.wait()
                return ModelReply([{"text": "연결을 기다리지 않고 확인합니다."}])

        model = WhileConnecting()
        services = AgentServices(Services(api=app, poll_seconds=0.01), model)

        async def collect():
            async for event in stream(services, "alice", connected, turn_id):
                assert subscribed.is_set()
                events.append(event)
                if event["type"] == "agent_turn" and event["turn"].get("draft"):
                    draft_received.set()

        task = asyncio.create_task(collect())
        try:
            # The provider reaches its first text while the notification handshake
            # is deliberately blocked. Old execution-after-subscribe ordering cannot.
            await asyncio.wait_for(asyncio.gather(connecting.wait(), model_started.wait()), 2)
            assert not subscribed.is_set()
            assert not events
            subscribe.set()
            await asyncio.wait_for(draft_received.wait(), 2)
            model_finish.set()
            await asyncio.wait_for(task, 10)
        finally:
            subscribe.set()
            model_finish.set()
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        assert events[0]["type"] == "accepted"
        assert events[-2]["question"]["answer"]["message"] == "연결을 기다리지 않고 확인합니다."
        assert closed.is_set()
        assert (connected, turn_id) not in agent_stream._OBSERVERS
        again = [event async for event in stream(services, "alice", connected, turn_id)]
        assert again[-2]["question"] == events[-2]["question"]
        assert len(model.requests) == 1

    asyncio.run(scenario())


def test_failed_observer_does_not_cancel_work_and_reconnect_reads_its_answer(
    app, client, as_user, connected, enabled, monkeypatch
):
    receipt = create(client, as_user, connected)
    turn_id = receipt["turn"]["id"]
    previous_realtime = app.state.realtime

    async def scenario():
        model_started = asyncio.Event()
        model_finish = asyncio.Event()
        closed = asyncio.Event()

        @asynccontextmanager
        async def broken_watch(*_args):
            try:
                await model_started.wait()
                raise RuntimeError("observer unavailable")
                yield PollWaiter(0.01)
            finally:
                closed.set()

        monkeypatch.setattr(
            app.state, "realtime", SimpleNamespace(watch=lambda *_args: broken_watch)
        )

        class Continued(Model):
            async def stream(self, model_id, messages, tools, output_tokens, on_text):
                self.requests.append({"model": model_id})
                model_started.set()
                await model_finish.wait()
                return ModelReply([{"text": "관찰 연결과 별개로 완료했습니다."}])

        model = Continued()
        services = AgentServices(Services(api=app, poll_seconds=0.01), model)

        async def observe():
            return [event async for event in stream(services, "alice", connected, turn_id)]

        try:
            with pytest.raises(RuntimeError, match="observer unavailable"):
                await asyncio.wait_for(observe(), 2)
            assert closed.is_set()
            assert (connected, turn_id) not in agent_stream._OBSERVERS
            running = agent_stream._RUNNING[turn_id]
            assert not running.done()
            model_finish.set()
            await asyncio.wait_for(running, 10)
        finally:
            model_finish.set()
            monkeypatch.setattr(app.state, "realtime", previous_realtime)
        events = await asyncio.wait_for(observe(), 10)
        assert events[-2]["question"]["answer"]["message"] == "관찰 연결과 별개로 완료했습니다."
        assert len(model.requests) == 1

    asyncio.run(scenario())
