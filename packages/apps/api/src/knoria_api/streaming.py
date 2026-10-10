"""What a stream from an AgentCore Runtime (the steward, the answerer) shares: a beat while
it is silent.

CloudFront closes an origin response that stays silent past its read timeout (60 s on
/steward/* and /answerer/*); a measurement, an Athena query or a long tool call is
silent for longer, so the stream says it is still working well inside it.
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import suppress
from typing import Any

# Seconds of silence after which a stream says it is still working.
HEARTBEAT = 15.0


async def beating(
    events: AsyncIterator[dict[str, Any]], every: float
) -> AsyncIterator[dict[str, Any] | None]:
    """The events, with None whenever `every` seconds pass without one.

    One task reads the stream to its end: the steward's agent keeps context (its trace)
    across steps, which a new task per step would break."""
    queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

    async def read() -> None:
        try:
            async for event in events:
                await queue.put(("event", event))
        except Exception as error:
            await queue.put(("error", error))
        else:
            await queue.put(("end", None))

    reader = asyncio.create_task(read())
    try:
        while True:
            try:
                kind, value = await asyncio.wait_for(queue.get(), timeout=every)
            except TimeoutError:
                yield None
                continue
            if kind == "end":
                return
            if kind == "error":
                raise value
            yield value
    finally:
        reader.cancel()
        # Let request-owned MCP/HTTP contexts close in the task that opened them.
        with suppress(asyncio.CancelledError):
            await reader
