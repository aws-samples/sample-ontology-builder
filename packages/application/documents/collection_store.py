"""Versioned bundle imports and their published document membership."""

import builtins
import threading
from collections.abc import Iterable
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
    # Bundle document keys omit their constant prefix to keep two 5,000-file
    # memberships under DynamoDB's per-item limit.
    pending_document_ids: list[str] = Field(default_factory=list)
    retained_document_ids: list[str] = Field(default_factory=list)

    def pending_ids(self) -> set[str]:
        return {
            "bundle-document-" + key
            if len(key) == 28 and all(c in "0123456789abcdef" for c in key)
            else key
            for key in self.pending_document_ids
        }

    def contains_pending(self, document_id: str) -> bool:
        return (
            document_id.removeprefix("bundle-document-") in self.pending_document_ids
            or document_id in self.pending_document_ids
        )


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


def selected_publications(head: Collection, imported: CollectionImport | None) -> set[str]:
    """Completed current selections outrank their older objects' creation times."""
    if (
        imported is not None
        and imported.id == head.pending_import
        and imported.id != head.active_import
        and (
            imported.phase in {"analyzing", "review"}
            or (imported.phase == "failed" and not head.active_import)
        )
    ):
        return head.pending_ids()
    return set(head.document_ids)


def publication_order(document: Document, selected: set[str]) -> tuple[bool, bool, datetime, str]:
    return (
        document.analysis_version is not None,
        document.id in selected,
        document.uploaded_at,
        document.id,
    )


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


class RecentDocuments:
    """A project's documents as `documents` lists them, kept SECONDS for the next read of
    the same project: a question reads them for its rules and again for its evidence, and
    a project of 801 documents took 0.6 s each (2026-11-30). A document published within
    the window is read by the next question past it."""

    SECONDS = 30.0

    def __init__(self, documents: Any, seconds: float = SECONDS, clock: Any = None) -> None:
        import threading
        import time

        self.documents, self.seconds = documents, seconds
        self.clock = clock or time.monotonic
        self._kept: dict[str, tuple[float, builtins.list[Document]]] = {}
        self._lock = threading.Lock()

    def __getattr__(self, name: str) -> Any:
        return getattr(self.documents, name)

    def list(self, project_id: str, **kwargs: Any) -> builtins.list[Document]:
        if kwargs:
            return self.documents.list(project_id, **kwargs)
        now = self.clock()
        with self._lock:
            kept = self._kept.get(project_id)
        if kept is not None and now - kept[0] < self.seconds:
            return builtins.list(kept[1])
        found = self.documents.list(project_id)
        with self._lock:
            self._kept[project_id] = (now, found)
        return builtins.list(found)


class VisibleDocuments:
    """Read facade; raw repositories remain available to deletion and import workers."""

    def __init__(self, documents: Any, collections: CollectionRepository) -> None:
        self.documents, self.collections = documents, collections

    def __getattr__(self, name: str) -> Any:
        return getattr(self.documents, name)

    def get(self, project_id: str, document_id: str):
        document = self.documents.get(project_id, document_id)
        return self.present(document)

    def get_many(self, project_id: str, ids: builtins.list[str]) -> builtins.list[Document]:
        return [
            shown
            for document in self.documents.get_many(project_id, ids)
            if (shown := self.present(document)) is not None
        ]

    def among(self, project_id: str, ids: Iterable[str]) -> builtins.list[Document]:
        """Those of `ids` that `list` shows, the project's other documents not read: of a page
        and the one an import under way replaces it with, both asked of, the one in its place."""
        asked = builtins.list(dict.fromkeys(ids))
        if not asked:
            return []
        return self.list(project_id, candidates=self.documents.get_many(project_id, asked))

    def present(self, document):
        if document is None:
            return None
        project_id = document.project_id
        if document.source:
            head = self.collections.get(project_id, document.source.collection_id)
            if head is None:
                return None
            active = document.id in {*head.document_ids, *head.retained_document_ids}
            pending = (
                document.analysis_version is not None
                and (
                    head.contains_pending(document.id)
                    or head.pending_import == document.source.import_id
                )
                and (item := self.collections.get_import(project_id, head.pending_import))
                and (
                    item.phase in {"analyzing", "review"}
                    or (item.phase == "failed" and not head.active_import)
                )
            )
            if not active and not pending:
                return None
        if document.previous_publication:
            return document.model_copy(
                update={
                    **document.previous_publication.model_dump(),
                    "sha256": document.previous_publication.sha256,
                    "file_version": document.previous_publication.file_version,
                    "status": "analyzed",
                }
            )
        return document

    def list(
        self, project_id: str, *, standalone: bool = False, collection_id: str = "", candidates=None
    ) -> builtins.list[Document]:
        if collection_id:
            head = self.collections.get(project_id, collection_id)
            heads = [head] if head else []
        else:
            heads = self.collections.list(project_id)
        imports = {
            head.pending_import: self.collections.get_import(project_id, head.pending_import)
            for head in heads
            if head.pending_import
        }
        selected = {
            head.id: selected_publications(head, imports.get(head.pending_import)) for head in heads
        }
        active = {id for head in heads for id in [*head.document_ids, *head.retained_document_ids]}
        pending = {
            head.pending_import
            for head in heads
            if head.pending_import
            and (item := imports[head.pending_import])
            and (
                item.phase in {"analyzing", "review"}
                or (item.phase == "failed" and not head.active_import)
            )
        }
        pending_ids = {
            id for head in heads if head.pending_import in pending for id in head.pending_ids()
        }
        chosen = {}
        for document in (
            candidates
            if candidates is not None
            else self.documents.list(project_id, standalone=standalone)
        ):
            source = document.source
            if collection_id and (source is None or source.collection_id != collection_id):
                continue
            if (
                source
                and document.id not in active
                and not (
                    (document.id in pending_ids or source.import_id in pending)
                    and document.analysis_version is not None
                )
            ):
                continue
            publication = document.previous_publication
            if publication:
                document = document.model_copy(
                    update={
                        **publication.model_dump(),
                        "sha256": publication.sha256,
                        "file_version": publication.file_version,
                        "status": "analyzed",
                    }
                )
            key = (source.collection_id, source.path) if source else ("", document.id)
            previous = chosen.get(key)
            # A completed replacement page supersedes its previous page; incomplete
            # replacements never mask a readable publication.
            preferred = selected.get(source.collection_id, set()) if source else set()
            if previous is None or publication_order(document, preferred) > publication_order(
                previous, preferred
            ):
                chosen[key] = document
        return list(chosen.values())


def answer_metadata(document: Document, source_knowledge: Any) -> Document:
    if source_knowledge.blocked(document):
        return document.model_copy(update={"claims_withheld": True, "summary": "", "concepts": {}})
    return document
