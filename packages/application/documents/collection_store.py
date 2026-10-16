"""Versioned bundle imports and their published document membership."""

import builtins
import threading
from datetime import datetime
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field

from application.knowledge.source_epoch import SourceEpoch
from core.documents.model import Document, DocumentKnowledgeBasis


class Collection(BaseModel):
    id: str
    project_id: str
    name: str
    created_at: datetime
    created_by: str
    version: int = 0
    active_import: str = ""
    published_token: str = ""
    pending_import: str = ""
    document_ids: list[str] = Field(default_factory=list)


class CollectionImport(BaseModel):
    id: str
    collection_id: str
    project_id: str
    created_at: datetime
    created_by: str
    version: int = 0
    phase: Literal[
        "uploaded", "preparing", "ready", "analyzing", "review", "failed", "cancelled"
    ] = "uploaded"
    started_at: datetime | None = None
    archive_version: str | None = None
    archive_sha256: str = ""
    total: int = 0
    completed: int = 0
    failed: int = 0
    unchanged: int = 0
    cursor: int = 0
    attempt: int = 0
    selection_key: str = ""
    run_token: str = ""
    finished_ids: list[str] = Field(default_factory=list)
    removed_paths: list[str] = Field(default_factory=list)
    error: str = ""
    change_ids: list[str] = Field(default_factory=list)
    proposal_lease_until: datetime | None = None
    warnings: list[str] = Field(default_factory=list)
    knowledge_basis: DocumentKnowledgeBasis | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    # Where its files came from when the server wrote them: "web" (a web source's
    # crawl, application.documents.web_sources). A browser's upload says nothing.
    origin: str = Field(default="", exclude_if=lambda value: not value)
    # The most its documents' model reading may cost (dollars; 0, none: a web source's
    # caps), and why its analysis stopped short of its documents (it reached it).
    budget_usd: float = Field(default=0.0, exclude_if=lambda value: not value)
    stopped: str = Field(default="", exclude_if=lambda value: not value)


class CollectionChanged(Exception):
    pass


class CollectionRepository(Protocol):
    def get(self, project: str, id: str) -> Collection | None: ...
    def list(self, project: str) -> builtins.list[Collection]: ...
    def put(self, value: Collection, expected: int | None) -> Collection: ...
    def get_import(self, project: str, id: str) -> CollectionImport | None: ...
    def put_import(self, value: CollectionImport, expected: int | None) -> CollectionImport: ...


class InMemoryCollectionRepository:
    def __init__(self) -> None:
        self.source_epoch = SourceEpoch()
        self.heads = {}
        self.imports = {}
        self.lock = threading.RLock()

    def _put(self, items, value, expected):
        with self.lock:
            key = (value.project_id, value.id)
            before = items.get(key)
            if (before.version if before else None) != expected:
                raise CollectionChanged(value.id)
            saved = value.model_copy(update={"version": (expected or 0) + 1}, deep=True)
            items[key] = saved
            return saved.model_copy(deep=True)

    def get(self, project, id):
        with self.lock:
            value = self.heads.get((project, id))
            return value.model_copy(deep=True) if value else None

    def list(self, project):
        with self.lock:
            return [v.model_copy(deep=True) for (p, _), v in self.heads.items() if p == project]

    def put(self, value, expected):
        with self.source_epoch.lock:
            saved = self._put(self.heads, value, expected)
            self.source_epoch.advance(value.project_id)
            return saved

    def get_import(self, project, id):
        with self.lock:
            value = self.imports.get((project, id))
            return value.model_copy(deep=True) if value else None

    def put_import(self, value, expected):
        return self._put(self.imports, value, expected)


class VisibleDocuments:
    """Read facade; raw repositories remain available to deletion and import workers."""

    def __init__(self, documents: Any, collections: CollectionRepository) -> None:
        self.documents, self.collections = documents, collections

    def __getattr__(self, name: str) -> Any:
        return getattr(self.documents, name)

    def list(self, project_id: str, *, standalone: bool = False) -> builtins.list[Document]:
        active = {id for head in self.collections.list(project_id) for id in head.document_ids}
        return [
            d
            for d in self.documents.list(project_id, standalone=standalone)
            if not d.source or d.id in active
        ]
