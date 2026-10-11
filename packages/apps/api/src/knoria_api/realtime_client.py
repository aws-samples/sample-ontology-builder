"""Server-side WebSocket observer, with a bounded recovery read after prolonged silence."""

import asyncio
import json
import logging
import random
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress

from websockets.asyncio.client import connect
from websockets.typing import Subprotocol

from application.observing import ChangeWaiter
from application.realtime import PROTOCOL, Selection, Subscription, Topic

log = logging.getLogger(__name__)
RECOVERY_SECONDS = 60.0


class SocketWaiter:
    def __init__(
        self,
        url: str,
        mint: Callable[[], tuple[str, int]],
        project: str,
        topic: Topic,
        fallback_seconds: float,
    ) -> None:
        self.url, self.mint, self.project, self.topic = url, mint, project, topic
        self.fallback_seconds = max(2.0, fallback_seconds)
        self.changed = asyncio.Event()
        self.ready = asyncio.Event()
        self.connected = False
        self._seen: dict[str, None] = {}

    async def wait(self, timeout: float | None = None) -> None:
        limit = RECOVERY_SECONDS if self.connected else self.fallback_seconds
        if timeout is not None:
            limit = min(limit, timeout)
        with suppress(TimeoutError):
            await asyncio.wait_for(self.changed.wait(), max(0.001, limit))
        self.changed.clear()

    async def run(self) -> None:
        failures = 0
        while True:
            try:
                ticket, until = await asyncio.to_thread(self.mint)
                async with connect(
                    self.url,
                    subprotocols=[Subprotocol(PROTOCOL), Subprotocol(ticket)],
                    open_timeout=5,
                    close_timeout=1,
                    ping_interval=None,
                    max_size=24_000,
                    max_queue=16,
                    compression=None,
                ) as socket:
                    await socket.send(
                        # Share the receiver's bounded protocol model.
                        Selection(
                            action="subscribe",
                            revision=1,
                            subscriptions=[
                                Subscription(project_id=self.project, topics=[self.topic])
                            ],
                        ).model_dump_json(exclude={"subscriptions": {"__all__": {"grant"}}})
                    )
                    # No initial snapshot until this acknowledgement (or offline fallback).
                    async with asyncio.timeout(5):
                        while True:
                            ack = json.loads(await socket.recv())
                            if ack.get("type") == "subscribed" and ack.get("revision") == 1:
                                break
                            if ack.get("type") not in ("changed", "resync"):
                                raise ValueError("subscription refused")
                            # Fanout can race ahead of the subscription acknowledgement.
                            # The first snapshot after the ack covers these changes.
                            self.changed.set()
                    self.connected = True
                    self.ready.set()
                    self.changed.set()
                    failures = 0
                    # Application pings check both delivery health and current access.
                    # Protocol pings alone do not reach API Gateway's integration.
                    ping_at, pong_due = time.monotonic() + 25, None
                    while time.time() < until - 15:
                        now = time.monotonic()
                        if pong_due is not None and now >= pong_due:
                            raise TimeoutError("heartbeat")
                        if now >= ping_at:
                            await socket.send('{"action":"ping"}')
                            ping_at, pong_due = now + 25, now + 10
                        limit = min(ping_at, pong_due or ping_at) - now
                        try:
                            message = json.loads(
                                await asyncio.wait_for(socket.recv(), max(0.01, limit))
                            )
                        except TimeoutError:
                            continue
                        kind = message.get("type")
                        if kind == "pong":
                            pong_due = None
                        elif kind in ("access_changed", "error"):
                            self.changed.set()
                            raise ValueError("access changed")
                        elif kind == "resync":
                            self.changed.set()
                        elif (
                            kind == "changed"
                            and message.get("project_id") == self.project
                            and message.get("kind") == self.topic.kind
                            and (
                                not self.topic.resource_id
                                or message.get("resource_id") == self.topic.resource_id
                            )
                        ):
                            id = message.get("id")
                            if isinstance(id, str) and id not in self._seen:
                                self._seen[id] = None
                                if len(self._seen) > 1024:
                                    del self._seen[next(iter(self._seen))]
                                self.changed.set()
            except asyncio.CancelledError:
                raise
            except Exception:
                # A broken observer never cancels, restarts, or fails the observed job.
                failures += 1
                log.info("realtime.observer_reconnecting attempt=%d", failures)
            finally:
                self.connected = False
                self.changed.set()
            await asyncio.sleep(random.uniform(0.5, min(30, 2 ** min(failures, 5))))


@asynccontextmanager
async def watch(
    url: str, mint: Callable[[], tuple[str, int]], project: str, topic: Topic, seconds: float
) -> AsyncIterator[ChangeWaiter]:
    observer = SocketWaiter(url, mint, project, topic, seconds)
    task = asyncio.create_task(observer.run())
    try:
        # A gateway that is offline must not hold up the initial durable read.
        with suppress(TimeoutError):
            await asyncio.wait_for(observer.ready.wait(), 2)
        yield observer
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
