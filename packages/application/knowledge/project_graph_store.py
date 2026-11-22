"""Sharded projection heads with fenced workers and immutable output references."""

import threading
import time
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from typing import Any, Protocol

from core.knowledge.proposal_identity import fingerprint

BUCKETS = 32


class GraphChanged(RuntimeError):
    """Inputs, lease or the publication generation changed."""


@dataclass(frozen=True)
class Guard:
    """An actual original-store field, checked in the publication transaction."""

    pk: str
    sk: str
    field: str
    value: Any
    absent: bool = False


@dataclass(frozen=True)
class Ticket:
    project: str
    unit: str
    generation: int
    input: str
    worker: str
    expires: float
    guards: tuple[Guard, ...]


@dataclass(frozen=True)
class ProjectionHead:
    unit: str
    input: str
    artifact: str
    generation: int
    document_id: str = ""
    overview: str = ""
    overview_ref: str = ""
    lookup: str = ""
    search_ref: str = ""
    knowledge_version: int | None = None
    link_concepts: tuple[str, ...] | None = None
    # What connects its documents (core.project_graph.connection_index), inline or an
    # artifact's key; none on a head published before it was kept.
    connections: str = ""
    connections_ref: str = ""


def bucket(unit: str) -> int:
    return int(fingerprint(unit)[:8], 16) % BUCKETS


def partition(project: str, unit: str) -> str:
    return f"PROJECT_GRAPH#{project}#{bucket(unit):02d}"


class GraphRepository(Protocol):
    def claim(
        self,
        project: str,
        unit: str,
        input: str,
        worker: str,
        guards: tuple[Guard, ...],
        lease_seconds: int = 120,
    ) -> Ticket: ...
    def publish(self, ticket: Ticket, artifact: str, **metadata) -> ProjectionHead: ...
    def get(self, project: str, unit: str) -> ProjectionHead | None: ...
    def heads(self, project: str) -> list[ProjectionHead]: ...
    def cancel(self, project: str, unit: str) -> None: ...


class InMemoryGraphRepository:
    """Tests/local use the same source-store locks while checking all input guards."""

    def __init__(
        self,
        reads: Callable[[Guard], Any],
        locked: Callable[[], AbstractContextManager] = nullcontext,
        clock: Callable[[], float] = time.time,
    ):
        self.reads, self.locked, self.clock = reads, locked, clock
        self._lock = threading.RLock()
        self._tickets: dict[tuple[str, str], Ticket] = {}
        self._heads: dict[tuple[str, str], ProjectionHead] = {}

    def _check(self, guards):
        for guard in guards:
            actual = self.reads(guard)
            if (actual is not None) if guard.absent else (actual != guard.value):
                raise GraphChanged("Original projection input changed")

    def claim(self, project, unit, input, worker, guards, lease_seconds=120):
        with self.locked(), self._lock:
            self._check(guards)
            previous = self._tickets.get((project, unit))
            ticket = Ticket(
                project,
                unit,
                previous.generation + 1 if previous else 1,
                input,
                worker,
                self.clock() + lease_seconds,
                guards,
            )
            self._tickets[(project, unit)] = ticket
            return ticket

    def publish(self, ticket, artifact, **metadata):
        with self.locked(), self._lock:
            self._check(ticket.guards)
            if (
                self._tickets.get((ticket.project, ticket.unit)) != ticket
                or self.clock() >= ticket.expires
            ):
                raise GraphChanged("Projection worker expired or was superseded")
            head = ProjectionHead(
                ticket.unit, ticket.input, artifact, ticket.generation, **metadata
            )
            self._heads[(ticket.project, ticket.unit)] = head
            return head

    def get(self, project, unit):
        with self._lock:
            return self._heads.get((project, unit))

    def heads(self, project):
        with self._lock:
            return sorted(
                (head for (p, _), head in self._heads.items() if p == project),
                key=lambda head: head.unit,
            )

    def cancel(self, project, unit):
        with self._lock:
            old = self._tickets.get((project, unit))
            if old:
                self._tickets[(project, unit)] = Ticket(
                    project,
                    unit,
                    old.generation + 1,
                    old.input,
                    "",
                    0,
                    (),
                )
