"""Project-scoped atomic rows for the observation and decision registry."""

import copy
import json
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any, Protocol


class ExpansionConflict(ValueError):
    pass


@dataclass(frozen=True)
class Row:
    key: str
    revision: int
    data: dict[str, Any]


class ExpansionRepository(Protocol):
    def get(self, project: str, key: str) -> Row | None: ...

    def revision(self, project: str) -> int:
        """A number each write of the project's rows moves once it is written (transact),
        read as it is now in any process: what a reader of them keeps a read by (the
        documents' definitions a question reads, question_runner._definitions_held)."""
        ...

    def page(
        self,
        project: str,
        prefix: str,
        limit: int = 50,
        after: str = "",
    ) -> tuple[list[Row], str | None]: ...
    def transact(
        self,
        project: str,
        expected: dict[str, int | None],
        puts: dict[str, dict[str, Any]],
        deletes: set[str] | None = None,
        *,
        knowledge_version: int | None = None,
    ) -> None: ...


def every(records: ExpansionRepository, project: str, prefix: str) -> Iterator[Row]:
    """Every row of the project whose key begins with `prefix`, read a page at a time."""
    after = ""
    while True:
        rows, following = records.page(project, prefix, 100, after)
        yield from rows
        if following is None:
            return
        after = following


def validate_transaction(
    expected: dict[str, int | None],
    puts: dict[str, dict[str, Any]],
    deletes: set[str] | None,
) -> None:
    touched = set(puts) | set(deletes or ())
    if not touched <= expected.keys() or len(expected) > 25 or set(puts) & set(deletes or ()):
        raise ValueError("Invalid registry transaction")
    if any(len(json.dumps(body, ensure_ascii=False).encode()) > 350_000 for body in puts.values()):
        raise ValueError("Registry rows must keep large evidence in immutable artifacts")


class InMemoryExpansionRepository:
    def __init__(self, lock: Any = None) -> None:
        self._lock = lock or threading.RLock()
        self._rows: dict[tuple[str, str], Row] = {}
        self._revisions: dict[str, int] = {}
        self.knowledge_version: Callable[[str], int | None] = lambda _project: None

    def get(self, project, key):
        with self._lock:
            return copy.deepcopy(self._rows.get((project, key)))

    def revision(self, project: str) -> int:
        with self._lock:
            return self._revisions.get(project, 0)

    def page(self, project, prefix, limit=50, after=""):
        if after and not after.startswith(prefix):
            raise ValueError("Cursor is outside the requested registry partition")
        with self._lock:
            rows = sorted(
                (
                    row
                    for (p, key), row in self._rows.items()
                    if p == project and key.startswith(prefix) and key > after
                ),
                key=lambda row: row.key,
            )
            selected = rows[:limit]
            return copy.deepcopy(selected), selected[-1].key if len(rows) > limit else None

    def transact(self, project, expected, puts, deletes=None, *, knowledge_version=None):
        validate_transaction(expected, puts, deletes)
        with self._lock:
            if (
                knowledge_version is not None
                and self.knowledge_version(project) != knowledge_version
            ):
                raise ExpansionConflict("Knowledge changed during review reconciliation")
            for key, revision in expected.items():
                actual = self._rows.get((project, key))
                if (actual.revision if actual else None) != revision:
                    raise ExpansionConflict("The reviewed registry state changed")
            for key, body in puts.items():
                self._rows[(project, key)] = Row(key, (expected[key] or 0) + 1, copy.deepcopy(body))
            for key in deletes or ():
                self._rows.pop((project, key), None)
            self._revisions[project] = self._revisions.get(project, 0) + 1
