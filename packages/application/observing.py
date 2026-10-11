"""Host-side waits for durable changes; no observation starts or retries a job."""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Protocol


class ChangeWaiter(Protocol):
    async def wait(self, timeout: float | None = None) -> None: ...


Watch = Callable[[str, str, float], AbstractAsyncContextManager[ChangeWaiter]]


class PollWaiter:
    """Compatibility fallback for a server without notifications."""

    def __init__(self, seconds: float) -> None:
        self.seconds = seconds

    async def wait(self, timeout: float | None = None) -> None:
        await asyncio.sleep(
            max(0.001, self.seconds if timeout is None else min(timeout, self.seconds))
        )


@asynccontextmanager
async def polling_watch(kind: str, resource_id: str, seconds: float) -> AsyncIterator[ChangeWaiter]:
    yield PollWaiter(seconds)
