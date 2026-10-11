"""Small context job records; material and binding bodies live in immutable artifacts."""

import builtins
import threading
from datetime import UTC, datetime
from typing import Literal, Protocol

from pydantic import BaseModel

from core.source_context.model import MaterialInput, MaterialRef, UploadOrigin

# Who runs the storage calls (adapters/tests/test_aws_calls.py): api, worker.

Phase = Literal[
    "waiting_documents",
    "preparing",
    "ready",
    "waiting_catalog",
    "review",
    "confirming",
    "confirmed",
    "analyzing",
    "applied",
    "failed",
    "stale",
    "cancelled",
]


class ContextChanged(Exception):
    """An older view or worker cannot overwrite a newer context decision."""


class ContextDraft(BaseModel):
    id: str
    project_id: str
    created_by: str
    created_at: datetime
    updated_at: datetime
    materials: list[MaterialInput]
    material_refs: list[MaterialRef] = []
    phase: Phase = "waiting_documents"
    version: int = 0
    source_id: str = ""
    source_fingerprint: str = ""
    existing_source: bool = False
    base_version: int | None = None
    head_version: int | None = None
    attempt: int = 0
    catalog_key: str = ""
    body_key: str = ""
    # How each dataset's collection was chosen (ContextMatches), beside body_key. A release
    # that does not know it writes the draft back without it: read as chosen by the person
    # where a collection is set (application.projects.source_context.person_choices).
    match_key: str = ""
    confirmed_revision: str = ""
    confirmed_at: datetime | None = None
    confirmed_by: str = ""
    analysis_id: str = ""
    error: str = ""
    lease: str = ""
    lease_until: datetime | None = None

    def busy(self, now: datetime | None = None) -> bool:
        return bool(
            self.lease and self.lease_until and self.lease_until > (now or datetime.now(UTC))
        )


class ContextHead(BaseModel):
    project_id: str
    source_id: str
    draft_id: str
    configured_revision: str
    catalog_key: str
    version: int = 0


class ContextRun(BaseModel):
    project_id: str
    run_id: str
    source_id: str
    revision: str
    catalog_key: str


class ContextRepository(Protocol):
    def get(self, project: str, draft: str) -> ContextDraft | None: ...
    def put(self, draft: ContextDraft, expected: int | None) -> ContextDraft: ...
    def list(self, project: str) -> builtins.list[ContextDraft]: ...
    def head(self, project: str, source: str) -> ContextHead | None: ...
    def put_head(self, head: ContextHead, expected: int | None) -> ContextHead: ...
    def run(self, project: str, run: str) -> ContextRun | None: ...
    def put_run(self, run: ContextRun) -> None: ...
    def purpose(self, project: str, document: str) -> str: ...
    def reserve_material(self, project: str, document: str, purpose: str) -> None: ...
    def origin(self, project: str, upload: str) -> UploadOrigin: ...
    def put_origin(self, project: str, upload: str, origin: UploadOrigin) -> None: ...


class InMemoryContextRepository:
    def __init__(self) -> None:
        self._drafts: dict[tuple[str, str], ContextDraft] = {}
        self._heads: dict[tuple[str, str], ContextHead] = {}
        self._runs: dict[tuple[str, str], ContextRun] = {}
        self._purposes: dict[tuple[str, str], str] = {}
        self._origins: dict[tuple[str, str], UploadOrigin] = {}
        self._lock = threading.RLock()

    def get(self, project: str, draft: str) -> ContextDraft | None:
        with self._lock:
            value = self._drafts.get((project, draft))
            return value.model_copy(deep=True) if value else None

    def put(self, draft: ContextDraft, expected: int | None) -> ContextDraft:
        with self._lock:
            key = (draft.project_id, draft.id)
            old = self._drafts.get(key)
            if (old.version if old else None) != expected:
                raise ContextChanged(draft.id)
            value = draft.model_copy(update={"version": (expected or 0) + 1}, deep=True)
            self._drafts[key] = value
            return value.model_copy(deep=True)

    def list(self, project: str) -> builtins.list[ContextDraft]:
        with self._lock:
            return sorted(
                [d.model_copy(deep=True) for (p, _), d in self._drafts.items() if p == project],
                key=lambda d: d.created_at,
                reverse=True,
            )

    def head(self, project: str, source: str) -> ContextHead | None:
        with self._lock:
            found = self._heads.get((project, source))
            return found.model_copy(deep=True) if found else None

    def put_head(self, head: ContextHead, expected: int | None) -> ContextHead:
        with self._lock:
            key = (head.project_id, head.source_id)
            before = self._heads.get(key)
            if (before.version if before else None) != expected:
                raise ContextChanged(head.source_id)
            value = head.model_copy(update={"version": (expected or 0) + 1})
            self._heads[key] = value
            return value.model_copy(deep=True)

    def run(self, project: str, run: str) -> ContextRun | None:
        with self._lock:
            found = self._runs.get((project, run))
            return found.model_copy(deep=True) if found else None

    def put_run(self, run: ContextRun) -> None:
        with self._lock:
            key = (run.project_id, run.run_id)
            old = self._runs.get(key)
            if old and old != run:
                raise ContextChanged(run.run_id)
            self._runs[key] = run.model_copy(deep=True)

    def purpose(self, project: str, document: str) -> str:
        with self._lock:
            return self._purposes.get((project, document), "")

    def reserve_material(self, project: str, document: str, purpose: str) -> None:
        with self._lock:
            key = (project, document)
            if key in self._purposes and self._purposes[key] != purpose:
                raise ContextChanged(document)
            self._purposes[key] = purpose

    def origin(self, project: str, upload: str) -> UploadOrigin:
        with self._lock:
            return self._origins.get((project, upload), UploadOrigin()).model_copy(deep=True)

    def put_origin(self, project: str, upload: str, origin: UploadOrigin) -> None:
        with self._lock:
            key = (project, upload)
            old = self._origins.get(key)
            if old is not None and old != origin:
                raise ContextChanged(upload)
            self._origins[key] = origin.model_copy(deep=True)
