import asyncio
from datetime import UTC, datetime

import pytest

from application.questions.question_store import Question
from knoria_answerer.stream import _progress
from knoria_api.auth import Principal
from knoria_api.mcp_bridge import project_client


@pytest.mark.parametrize("app", [True], indirect=True)
def test_progress_waits_for_events_instead_of_the_short_poll_interval(app, project_id):
    initial = Question(
        id="q",
        project_id=project_id,
        question="example",
        asked_by="alice",
        asked_at=datetime.now(UTC),
        status="running",
    )
    app.state.questions.put(initial)

    async def scenario():
        async with project_client(app, Principal("alice", "alice"), project_id) as observer:
            calls = []
            read = observer.data
            first = asyncio.Event()

            async def data(kind, object_id="", **kwargs):
                result = await read(kind, object_id, **kwargs)
                calls.append((kind, object_id))
                first.set()
                return result

            observer.data = data

            async def consume():
                return [event async for event in _progress(observer, "q", 0.005)]

            waiting = asyncio.create_task(consume())
            try:
                await asyncio.wait_for(first.wait(), 2)
                await asyncio.sleep(0.06)  # Would have made many old 5 ms polling reads.
                assert calls == [("question_progress", "q")]
                app.state.questions.put(
                    initial.model_copy(update={"status": "failed", "error": "done"})
                )
                await asyncio.wait_for(waiting, 2)
                assert calls == [("question_progress", "q"), ("question_progress", "q")]
                assert len(app.state.questions.list(project_id, 20)) == 1
            finally:
                waiting.cancel()
                await asyncio.gather(waiting, return_exceptions=True)

    asyncio.run(scenario())
