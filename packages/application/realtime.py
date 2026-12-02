"""Authenticated change notifications. Results continue through their scoped read APIs.

A subscription is acknowledged only after it is durable. Readers then read a snapshot;
notifications that race with that read stay queued. Reconnecting repeats this handshake,
never the command that started a job.
"""

import hashlib
import json
import logging
import secrets
import time
from collections.abc import Callable
from contextlib import suppress
from threading import RLock
from typing import Literal, Protocol

from pydantic import BaseModel, Field

from application.projects.access import Role, require
from application.projects.repository import ProjectRepository
from application.refusals import Refused
from core.query.firewall import EVERYTHING, DataScope
from core.query.row_scope import rows_stored

log = logging.getLogger(__name__)

PROTOCOL = "knoria.progress.v1"
TICKET_SECONDS = 60
SESSION_SECONDS = 3600
MAX_MESSAGE_BYTES = 8192
# A send the gateway throttled or failed for the moment is tried again this often, then the
# connection is dropped: its client reconnects (its next ping is refused) and reads again.
SEND_TRIES = 3
SEND_BACKOFF_SECONDS = (0.05, 0.2)
Kind = Literal[
    "analysis",
    "analysis_progress",
    "source",
    "document",
    "document_collection",
    "question",
    "agent_turn",
    "knowledge_chat",
    "evaluation",
    "evaluation_import",
    "source_context",
    "upload",
    "knowledge",
    "access",
]
PRIVATE = frozenset({"question", "agent_turn", "knowledge_chat", "evaluation_import"})
WHOLE = frozenset(
    {
        "analysis",
        "analysis_progress",
        "source",
        "document",
        "document_collection",
        "evaluation",
        "evaluation_import",
        "source_context",
        "upload",
    }
)
EDITOR = frozenset({"source_context", "evaluation_import", "upload"})


class Topic(BaseModel):
    kind: Kind
    resource_id: str = Field(default="", max_length=256)


class Subscription(BaseModel):
    project_id: str = Field(min_length=1, max_length=160, pattern=r"^[a-zA-Z0-9_-]+$")
    topics: list[Topic] = Field(max_length=32)
    # Set by the service, never trusted from a client's message.
    grant: str = ""


class Selection(BaseModel):
    action: Literal["subscribe"]
    revision: int = Field(ge=1, le=2**53 - 1)
    subscriptions: list[Subscription] = Field(max_length=8)


class Ticket(BaseModel):
    user: str
    expires_at: int
    session_until: int


class Connection(BaseModel):
    id: str
    user: str
    expires_at: int
    revision: int = 0
    subscriptions: list[Subscription] = []
    rejected: list[Subscription] = []


class Change(BaseModel):
    id: str
    project_id: str
    kind: Kind
    resource_id: str = ""
    related_id: str = ""
    # The producer's internal routing hint, never sent to a client.
    user: str = ""

    def message(self) -> dict[str, object]:
        return {"type": "changed", **self.model_dump(exclude={"user"})}

    def matches(self, topic: Topic) -> bool:
        return self.kind == topic.kind and (
            not topic.resource_id or self.resource_id == topic.resource_id
        )


class TicketIssuer(Protocol):
    def issue(self, digest: str, ticket: Ticket) -> None: ...


class Registry(TicketIssuer, Protocol):
    def consume(self, digest: str, now: int) -> Ticket | None: ...
    def connect(self, connection: Connection) -> None: ...
    def get(self, id: str) -> Connection | None: ...
    def replace(self, connection: Connection, expected: int) -> bool: ...
    def remove(self, id: str) -> None: ...
    def members(self, project_id: str) -> list[Connection]: ...


class InMemoryRegistry:
    def __init__(self) -> None:
        self._tickets: dict[str, Ticket] = {}
        self._connections: dict[str, Connection] = {}
        self._lock = RLock()

    def issue(self, digest: str, ticket: Ticket) -> None:
        with self._lock:
            self._tickets[digest] = ticket

    def consume(self, digest: str, now: int) -> Ticket | None:
        with self._lock:
            ticket = self._tickets.pop(digest, None)
            return ticket if ticket and ticket.expires_at > now else None

    def connect(self, connection: Connection) -> None:
        with self._lock:
            self._connections.setdefault(connection.id, connection.model_copy(deep=True))

    def get(self, id: str) -> Connection | None:
        with self._lock:
            found = self._connections.get(id)
            return found.model_copy(deep=True) if found else None

    def replace(self, connection: Connection, expected: int) -> bool:
        with self._lock:
            found = self._connections.get(connection.id)
            if not found or found.revision != expected:
                return False
            self._connections[connection.id] = connection.model_copy(deep=True)
            return True

    def remove(self, id: str) -> None:
        with self._lock:
            self._connections.pop(id, None)

    def members(self, project_id: str) -> list[Connection]:
        with self._lock:
            return [
                c.model_copy(deep=True)
                for c in self._connections.values()
                if any(s.project_id == project_id for s in c.subscriptions)
            ]


class Authority:
    def __init__(self, projects: ProjectRepository) -> None:
        self.projects = projects
        self.grant_revision: Callable[[str], int] = lambda _: 0

    def _access(self, project_id: str, user: str) -> tuple[Role, DataScope]:
        _, role = require(self.projects, project_id, user, Role.VIEWER)
        return role, self.projects.scope_of(project_id, user)

    @staticmethod
    def allows(role: Role, scope: DataScope, topic: Topic) -> bool:
        return (topic.kind not in WHOLE or scope == EVERYTHING) and (
            topic.kind not in EDITOR or role.allows(Role.EDITOR)
        )

    def select(self, project_id: str, user: str, topics: list[Topic]) -> tuple[list[Topic], str]:
        role, scope = self._access(project_id, user)
        # Revocation wins over any queued event, including when scope narrows before
        # the membership's stream record arrives.
        fingerprint = hashlib.sha256(
            json.dumps(
                [
                    role.value,
                    sorted(scope.tables) if scope.tables is not None else None,
                    sorted(scope.denied_columns),
                    sorted(scope.no_star),
                    *([rows_stored(scope.rows)] if scope.rows else []),
                    self.grant_revision(project_id),
                ],
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        return [t for t in topics if self.allows(role, scope, t)], fingerprint

    def grant(self, project_id: str, user: str, topics: list[Topic]) -> str:
        allowed, fingerprint = self.select(project_id, user, topics)
        if allowed != topics:
            raise Refused(403, "변경을 구독할 권한이 없습니다.")
        return fingerprint


def digest(ticket: str) -> str:
    return hashlib.sha256(ticket.encode()).hexdigest()


def issue_ticket(
    registry: TicketIssuer, user: str, expires_at: int | None, now: int | None = None
) -> tuple[str, int]:
    now = int(time.time()) if now is None else now
    until = min(
        now + SESSION_SECONDS,
        expires_at if expires_at is not None else now + SESSION_SECONDS,
    )
    if until <= now:
        raise Refused(401, "로그인이 필요합니다.")
    token = "ticket." + secrets.token_urlsafe(32)
    registry.issue(
        digest(token),
        Ticket(user=user, expires_at=min(now + TICKET_SECONDS, until), session_until=until),
    )
    return token, until


class Gone(Exception):
    """The peer has gone; its subscription must be removed."""


class Unreachable(Exception):
    """The gateway refuses to send to the peer (forbidden): it is dropped, not retried."""


class Transient(Exception):
    """A send the gateway throttled or could not make now: worth a short retry."""


class Service:
    def __init__(
        self,
        registry: Registry,
        authority: Authority,
        send: Callable[[str, dict[str, object]], None],
        close: Callable[[str], None],
        now: Callable[[], int] = lambda: int(time.time()),
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.registry, self.authority = registry, authority
        self.send, self.close, self.now, self.sleep = send, close, now, sleep

    def connect(self, id: str, protocols: str) -> None:
        offered = [p.strip() for p in protocols.split(",")]
        tokens = [p for p in offered if p.startswith("ticket.") and len(p) <= 128]
        if PROTOCOL not in offered or len(tokens) != 1:
            raise Refused(401, "로그인이 필요합니다.")
        ticket = self.registry.consume(digest(tokens[0]), self.now())
        if ticket is None or ticket.session_until <= self.now():
            raise Refused(401, "로그인이 필요합니다.")
        self.registry.connect(Connection(id=id, user=ticket.user, expires_at=ticket.session_until))

    def _send(self, id: str, message: dict[str, object]) -> bool:
        """Sent, or False with the connection removed (gone) or dropped (refused, or still
        throttled after SEND_TRIES). Any other error is the caller's."""
        for attempt in range(SEND_TRIES):
            try:
                self.send(id, message)
                return True
            except Gone:
                self.registry.remove(id)
                return False
            except Unreachable:
                self._drop(id, "unreachable")
                return False
            except Transient:
                if attempt + 1 == SEND_TRIES:
                    self._drop(id, "throttled")
                    return False
                self.sleep(SEND_BACKOFF_SECONDS[min(attempt, len(SEND_BACKOFF_SECONDS) - 1)])
        return False

    def _drop(self, id: str, why: str) -> None:
        """Forget the connection and close it if the gateway lets us. A socket left open
        is refused on its next ping (no registration), and its client reconnects."""
        log.info("realtime.connection_dropped reason=%s", why)
        try:
            self.registry.remove(id)
        except Exception:
            log.warning("realtime.drop_unregistered reason=%s", why)
        with suppress(Exception):
            self.close(id)

    def _revoke(self, connection: Connection, project_id: str = "") -> None:
        try:
            self._send(connection.id, {"type": "access_changed", "project_id": project_id})
        finally:
            self.registry.remove(connection.id)
            with suppress(Gone, Unreachable, Transient):
                self.close(connection.id)

    def _live(self, id: str) -> Connection:
        connection = self.registry.get(id)
        if connection is None:
            raise Refused(401, "연결을 다시 열어 주세요.")
        if connection.expires_at <= self.now():
            self._revoke(connection)
            raise Refused(401, "연결을 다시 열어 주세요.")
        return connection

    def subscribe(self, id: str, selection: Selection) -> None:
        if len({s.project_id for s in selection.subscriptions}) != len(selection.subscriptions):
            raise Refused(422, "프로젝트별로 한 번만 구독해 주세요.")
        for _ in range(4):
            connection = self._live(id)
            if connection.revision >= selection.revision:
                self._ack(connection, selection.revision)
                return
            subscriptions, rejected = [], []
            for selected in selection.subscriptions:
                try:
                    allowed, grant = self.authority.select(
                        selected.project_id, connection.user, selected.topics
                    )
                except Refused:
                    allowed, grant = [], ""
                if allowed:
                    subscriptions.append(
                        selected.model_copy(update={"grant": grant, "topics": allowed})
                    )
                refused = [t for t in selected.topics if t not in allowed]
                if refused:
                    rejected.append(selected.model_copy(update={"grant": grant, "topics": refused}))
            updated = connection.model_copy(
                update={
                    "subscriptions": subscriptions,
                    "revision": selection.revision,
                    "rejected": rejected,
                }
            )
            if self.registry.replace(updated, connection.revision):
                # Close the authorization gap between reading membership and registering
                # the subscription (the membership event may have arrived in between).
                accepted = {s.project_id for s in updated.subscriptions}
                denied = [s for s in updated.rejected if s.project_id not in accepted]
                if not all(self._allowed(updated, s) for s in updated.subscriptions) or not all(
                    self._allowed(updated, s, rejected=True) for s in denied
                ):
                    return
                # A snapshot read after this ack covers everything before subscription.
                self._ack(updated, selection.revision)
                return
        raise Refused(409, "구독을 다시 요청해 주세요.")

    def _ack(self, connection: Connection, revision: int) -> None:
        grants = {s.project_id: s.grant for s in connection.rejected}
        grants.update({s.project_id: s.grant for s in connection.subscriptions})
        self._send(
            connection.id,
            {
                "type": "subscribed",
                "revision": revision,
                "rejected": [s.model_dump(exclude={"grant"}) for s in connection.rejected],
                "grants": grants,
            },
        )

    def _allowed(
        self, connection: Connection, subscription: Subscription, *, rejected: bool = False
    ) -> bool:
        try:
            if rejected:
                _, grant = self.authority.select(
                    subscription.project_id, connection.user, subscription.topics
                )
            else:
                grant = self.authority.grant(
                    subscription.project_id, connection.user, subscription.topics
                )
        except Refused:
            grant = ""
        if connection.expires_at <= self.now() or grant != subscription.grant:
            self._revoke(connection, subscription.project_id)
            return False
        return True

    def heartbeat(self, id: str) -> None:
        connection = self._live(id)
        accepted = {s.project_id for s in connection.subscriptions}
        denied = [s for s in connection.rejected if s.project_id not in accepted]
        if all(self._allowed(connection, s) for s in connection.subscriptions) and all(
            self._allowed(connection, s, rejected=True) for s in denied
        ):
            self._send(id, {"type": "pong"})

    def deliver(self, changes: list[Change]) -> set[str]:
        """The projects whose subscribers could not be read: their changes are to be tried
        again. One connection's failure never fails the others, nor its project."""
        # Invalidations are coalesced; the API still holds every phase and final result.
        grouped: dict[str, dict[tuple[str, str, str], Change]] = {}
        for change in changes:
            grouped.setdefault(change.project_id, {})[
                (change.kind, change.resource_id, change.user)
            ] = change
        failed: set[str] = set()
        for project_id, latest in grouped.items():
            try:
                members = self.registry.members(project_id)
            except Exception as error:
                log.warning("realtime.members_unavailable error=%s", type(error).__name__)
                failed.add(project_id)
                continue
            for connection in members:
                try:
                    self._deliver(connection, project_id, list(latest.values()))
                except Exception as error:
                    # Its client recovers on its own: a long silence is read again, and a
                    # lost connection reconnects and reads. Nothing in it is retried here.
                    log.warning("realtime.connection_skipped error=%s", type(error).__name__)
        return failed

    def _deliver(self, connection: Connection, project_id: str, latest: list[Change]) -> None:
        subscription = next(
            (s for s in connection.subscriptions if s.project_id == project_id), None
        )
        if subscription is None or not self._allowed(connection, subscription):
            return
        for change in latest:
            if change.kind == "access":
                # The role/scope above is current even for earlier data events.
                if not self._send(connection.id, {"type": "resync", "project_id": project_id}):
                    return
            elif (
                (change.kind not in PRIVATE or change.user == connection.user)
                and any(change.matches(t) for t in subscription.topics)
                and not self._send(connection.id, change.message())
            ):
                return
