"""Registration drafts are revisioned separately from knowledge and evaluation runs."""

import builtins
import threading
from typing import Protocol

from application.knowledge.evaluation_import_models import ImportSession
from application.knowledge.evaluation_store import EvaluationConflict


class ImportRepository(Protocol):
    def get(self, project_id: str, id: str) -> ImportSession | None: ...
    def save(self, session: ImportSession, expected: int) -> None: ...
    def list(self, project_id: str, user: str) -> builtins.list[ImportSession]: ...


class InMemoryImportRepository:
    def __init__(self) -> None:
        self._items: dict[tuple[str, str], ImportSession] = {}
        self._lock = threading.RLock()

    def get(self, project_id: str, id: str) -> ImportSession | None:
        with self._lock:
            found = self._items.get((project_id, id))
            return found.model_copy(deep=True) if found else None

    def save(self, session: ImportSession, expected: int) -> None:
        with self._lock:
            old = self._items.get((session.project_id, session.id))
            if (old.revision if old else 0) != expected:
                raise EvaluationConflict("등록 초안이 변경되었습니다. 최신 내용을 다시 확인하세요.")
            session.revision = expected + 1
            self._items[(session.project_id, session.id)] = session.model_copy(deep=True)

    def list(self, project_id: str, user: str) -> builtins.list[ImportSession]:
        with self._lock:
            found = [
                s.model_copy(deep=True)
                for (p, _), s in self._items.items()
                if p == project_id and s.user == user
            ]
            return sorted(found, key=lambda s: s.created_at, reverse=True)[:20]
