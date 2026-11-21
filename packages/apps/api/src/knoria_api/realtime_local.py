"""The same subscription service for local ASGI connections and in-process workers."""

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from typing import Any, cast

from application.observing import ChangeWaiter
from application.projects.repository import ProjectRepository
from application.realtime import (
    SESSION_SECONDS,
    Authority,
    Change,
    Connection,
    Gone,
    InMemoryRegistry,
    Kind,
    Selection,
    Service,
    Subscription,
    Topic,
)
from knoria_api.realtime_client import RECOVERY_SECONDS

Message = dict[str, object] | None
log = logging.getLogger(__name__)


class QueueWaiter:
    def __init__(self, queue: asyncio.Queue[Message]) -> None:
        self.queue = queue

    async def wait(self, timeout: float | None = None) -> None:
        limit = RECOVERY_SECONDS if timeout is None else min(timeout, RECOVERY_SECONDS)
        with suppress(TimeoutError):
            await asyncio.wait_for(self.queue.get(), max(0.001, limit))


class LocalRealtime:
    def __init__(self, projects: ProjectRepository) -> None:
        self.registry = InMemoryRegistry()
        self._peers: dict[str, tuple[asyncio.AbstractEventLoop, asyncio.Queue[Message]]] = {}
        self.service = Service(self.registry, Authority(projects), self.send, self.close)

    def add(self, id: str) -> asyncio.Queue[Message]:
        queue: asyncio.Queue[Message] = asyncio.Queue(maxsize=128)
        self._peers[id] = (asyncio.get_running_loop(), queue)
        return queue

    def remove(self, id: str) -> None:
        self._peers.pop(id, None)
        self.registry.remove(id)

    def _enqueue(self, id: str, message: Message) -> None:
        peer = self._peers.get(id)
        if peer is None:
            raise Gone()
        loop, queue = peer

        def keep() -> None:
            if queue.full():
                while not queue.empty():
                    queue.get_nowait()
                # Lost invalidations require a new snapshot, never silent truncation.
                queue.put_nowait({"type": "resync"})
            queue.put_nowait(message)

        if loop.is_closed():
            self.remove(id)
            raise Gone()
        loop.call_soon_threadsafe(keep)

    def send(self, id: str, message: dict[str, object]) -> None:
        self._enqueue(id, message)

    def close(self, id: str) -> None:
        self._enqueue(id, None)

    def emit(self, change: Change) -> None:
        self.service.deliver([change])

    @asynccontextmanager
    async def watch(
        self, user: str, project: str, topic: Topic, expires_at: int | None = None
    ) -> AsyncIterator[ChangeWaiter]:
        id = uuid.uuid4().hex
        queue = self.add(id)
        now = self.service.now()
        self.registry.connect(
            Connection(
                id=id,
                user=user,
                expires_at=min(
                    expires_at if expires_at is not None else now + SESSION_SECONDS,
                    now + SESSION_SECONDS,
                ),
            )
        )
        try:
            self.service.subscribe(
                id,
                Selection(
                    action="subscribe",
                    revision=1,
                    subscriptions=[Subscription(project_id=project, topics=[topic])],
                ),
            )
            while (message := await queue.get()) is not None:
                if message.get("type") == "subscribed":
                    break
            yield QueueWaiter(queue)
        finally:
            self.remove(id)


WRITES = frozenset(
    {
        "put",
        "put_if_current",
        "put_new",
        "save",
        "create",
        "delete",
        "settle_overdue",
        "restarted",
        "add_progress",
        "add_scanned",
        "add_extracted",
        "begin",
        "record",
        "finish",
        "claim",
        "release",
        "put_version",
        "activate",
        "add_member",
        "remove_member",
        "set_scope",
        "rename",
        "set_languages",
        "set_transcribe_media",
        "close",
        "claim_json",
        "start_json",
        "finish_json",
        "own_json",
        "release_json",
        "create_run",
        "claim_run",
        "save_run",
        "save_checkpoint",
        "save_result",
        "cancel",
        "resume",
        "fail_queued",
        "review_result",
        "put_head",
        "put_run",
        "put_revision",
        "put_import",
    }
)


class Observed:
    """Repository decoration only for local stores; production uses committed DB streams."""

    def __init__(self, repo: Any, kind: Kind, emit: Callable[[Change], None]) -> None:
        self.repo, self.kind, self.emit = repo, kind, emit

    def __getattr__(self, name: str) -> Any:
        method = getattr(self.repo, name)
        if name not in WRITES or not callable(method):
            return method

        def write(*args: Any, **kwargs: Any) -> Any:
            result = method(*args, **kwargs)
            if result is not False and args:
                item = args[0]
                if isinstance(item, str):
                    project = item
                    id = str(args[1]) if len(args) > 1 else ""
                    owner, related = "", ""
                else:
                    project = getattr(item, "project_id", getattr(item, "id", ""))
                    id = getattr(item, "id", str(getattr(item, "version", "")))
                    owner = getattr(
                        item, "asked_by", getattr(item, "user", getattr(item, "started_by", ""))
                    )
                    related = getattr(item, "source_id", getattr(item, "conversation_id", ""))
                if project:
                    try:
                        self.emit(
                            Change(
                                id=uuid.uuid4().hex,
                                project_id=project,
                                kind=self.kind,
                                resource_id=id if self.kind != "access" else "",
                                user=owner,
                                related_id=related,
                            )
                        )
                    except Exception:
                        log.warning("realtime.local_notification_failed kind=%s", self.kind)
            return result

        return write


def observed[T](repo: T, kind: Kind, local: LocalRealtime | None) -> T:
    return cast(T, Observed(repo, kind, local.emit)) if local is not None else repo
