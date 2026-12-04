"""Documents: their records, their files, the segments they are cut into, their analyses.

Everything of a document lives in the documents bucket under its prefix (not in the
knowledge's artifacts, which are never deleted), so deleting a document deletes it.
"""

import builtins
import contextlib
import io
import threading
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import IO, Protocol

from application.artifacts import ArtifactNotFound
from application.knowledge.source_epoch import SourceEpoch
from core.documents.header_roles import HeaderRoles
from core.documents.model import Document, DocumentAnalysis, Segment
from core.knowledge.model import STORED

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py): worker, api,


def document_prefix(project_id: str, document_id: str) -> str:
    return f"projects/{project_id}/documents/{document_id}"


def original_key(document: Document) -> str:
    return f"{document_prefix(document.project_id, document.id)}/original/{document.name}"


def content_prefix(project_id: str, document_id: str, version: int | None = None) -> str:
    root = document_prefix(project_id, document_id)
    return f"{root}/content/v{version:04d}" if version is not None else root


def segment_key(project_id: str, document_id: str, index: int, version: int | None = None) -> str:
    return f"{content_prefix(project_id, document_id, version)}/segments/{index:05d}.json"


def page_key(project_id: str, document_id: str, index: int, version: int | None = None) -> str:
    return f"{content_prefix(project_id, document_id, version)}/pages/{index:05d}.png"


def analysis_key(project_id: str, document_id: str, version: int) -> str:
    return f"{document_prefix(project_id, document_id)}/analysis/v{version:04d}.json"


class JsonFiles(Protocol):
    """Where a document's segments and analyses are kept as JSON: its files
    (DocumentFiles), or an artifact store (application.artifacts)."""

    def put_json(self, key: str, body: str) -> None: ...
    def get_json(self, key: str) -> str:
        """Read JSON bytes as text; absent objects raise ArtifactNotFound."""
        ...


def save_segment(
    artifacts: JsonFiles, project_id: str, document_id: str, s: Segment, version: int | None = None
) -> None:
    artifacts.put_json(segment_key(project_id, document_id, s.index, version), s.model_dump_json())


def load_segment(
    artifacts: JsonFiles, project_id: str, document_id: str, index: int, version: int | None = None
) -> Segment:
    return Segment.model_validate_json(
        artifacts.get_json(segment_key(project_id, document_id, index, version))
    )


def save_analysis(artifacts: JsonFiles, analysis: DocumentAnalysis) -> None:
    key = analysis_key(analysis.project_id, analysis.document_id, analysis.version)
    artifacts.put_json(key, analysis.model_dump_json())


def load_analysis(
    artifacts: JsonFiles, project_id: str, document_id: str, version: int
) -> DocumentAnalysis:
    return DocumentAnalysis.model_validate_json(
        artifacts.get_json(analysis_key(project_id, document_id, version)), context=STORED
    )


def header_roles_key(project_id: str, document_id: str, version: int) -> str:
    """A workbook's header rows as its analysis read them (core.documents.header_roles)."""
    return f"{document_prefix(project_id, document_id)}/headers/v{version:04d}.json"


def save_header_roles(
    artifacts: JsonFiles, project_id: str, document_id: str, version: int, roles: HeaderRoles
) -> None:
    artifacts.put_json(header_roles_key(project_id, document_id, version), roles.model_dump_json())


def load_header_roles(
    artifacts: JsonFiles, project_id: str, document_id: str, version: int
) -> HeaderRoles:
    """The header rows the analysis `version` read; none for a version read before they
    were kept (or no workbook): its sheets then hold no table read by a header."""
    try:
        return HeaderRoles.model_validate_json(
            artifacts.get_json(header_roles_key(project_id, document_id, version))
        )
    except ArtifactNotFound, KeyError, FileNotFoundError:
        return HeaderRoles()


def outline_key(project_id: str, document_id: str, version: int | None = None) -> str:
    return f"{content_prefix(project_id, document_id, version)}/outline.json"


class DocumentRepository(Protocol):
    def publication_guard(self, project_id: str, document_id: str) -> str | None: ...
    def put_new(self, document: Document) -> bool: ...

    def put_if_current(self, document: Document) -> bool:
        """Update only while the document's analysis attempt is still current."""
        ...

    def put(self, document: Document) -> None:
        """Write `document`; its extracted count stays the counter's (add_extracted)."""

    def restarted(self, read: Document, document: Document) -> bool:
        """Write `document` (an attempt begun again from now: a queued one's turn) only
        while the stored one is still as `read` was, its status and start; whether it was."""
        ...

    def start(self, document: Document, seen: str, *, expected: Document | None = None) -> None:
        """Write `document` as its analysis starts, its count from zero, only while its
        status is still `seen` (as the request read it); DocumentBusy otherwise."""

    def get(self, project_id: str, document_id: str) -> Document | None: ...
    def get_many(self, project_id: str, ids: builtins.list[str]) -> builtins.list[Document]:
        """Read only requested documents, omitting missing or withdrawn records."""
        ...

    def list(self, project_id: str, *, standalone: bool = False) -> builtins.list[Document]:
        """Newest first."""

    def delete(self, project_id: str, document_id: str) -> None: ...
    def withdraw(self, document: Document) -> Document:
        """Hide a document before purging it, atomically advancing source revision."""
        ...

    def withdrawn(self, project_id: str, document_id: str) -> Document | None: ...
    def withdrawn_list(self, project_id: str) -> builtins.list[Document]: ...
    def add_extracted(
        self,
        project_id: str,
        document_id: str,
        count: int,
        batch: int,
        expected: Document | None = None,
    ) -> None:
        """Count the segments of `batch`, whose extraction finished, once: parallel
        workers add at once, and a batch the state machine asks again is not more."""


class DocumentBusy(Exception):
    """The document changed since it was read: another request started it."""

    code = "document.busy"


class InMemoryDocumentRepository:
    """The DynamoDB store's stand-in for tests, held to it by test_store_contract.py:
    a stand-in that fails it is wrong, not the store."""

    def __init__(self) -> None:
        self.source_epoch = SourceEpoch()
        self._withdrawn: dict[tuple[str, str], Document] = {}
        self._items: dict[tuple[str, str], Document] = {}
        self._batches: dict[tuple[str, str], set[int]] = {}
        self._lock = threading.Lock()

    def put_new(self, document: Document) -> bool:
        with self._lock:
            key = (document.project_id, document.id)
            if key in self._items or key in self._withdrawn:
                return False
            self._items[key] = document.model_copy(deep=True)
            return True

    def publication_guard(self, project_id: str, document_id: str) -> str | None:
        with self._lock:
            document = self._items.get((project_id, document_id))
            return document.model_dump_json(exclude={"extracted"}) if document else None

    def put(self, document: Document) -> None:
        with self._lock:
            key = (document.project_id, document.id)
            if key in self._withdrawn:
                raise DocumentBusy(document.id)
            kept = self._items.get(key)
            counted = kept.extracted if kept else document.extracted
            self._items[key] = document.model_copy(update={"extracted": counted})

    def put_if_current(self, document: Document) -> bool:
        with self._lock:
            key = (document.project_id, document.id)
            current = self._items.get(key)
            if current is None or current.started_at != document.started_at:
                return False
            self._items[key] = document.model_copy(update={"extracted": current.extracted})
            return True

    def settle_overdue(self, read: Document, settled: Document) -> bool:
        with self._lock:
            key = (read.project_id, read.id)
            now = self._items.get(key)
            if now is None or (now.status, now.started_at) != (read.status, read.started_at):
                return False
            self._items[key] = settled.model_copy(update={"extracted": now.extracted})
            return True

    def restarted(self, read: Document, document: Document) -> bool:
        return self.settle_overdue(read, document)

    def start(self, document: Document, seen: str, *, expected: Document | None = None) -> None:
        with self._lock:
            key = (document.project_id, document.id)
            kept = self._items.get(key)
            if kept is None or kept.status != seen:
                raise DocumentBusy(document.id)
            if expected is not None and (
                kept.started_at,
                kept.processing_version,
                kept.analysis_version,
            ) != (expected.started_at, expected.processing_version, expected.analysis_version):
                raise DocumentBusy(document.id)
            self._items[key] = document.model_copy(update={"extracted": 0})
            self._batches.pop(key, None)  # an analysis counts its own batches, from 1

    def get(self, project_id: str, document_id: str) -> Document | None:
        return self._items.get((project_id, document_id))

    def get_many(self, project_id: str, ids: builtins.list[str]) -> builtins.list[Document]:
        return [document for id in dict.fromkeys(ids) if (document := self.get(project_id, id))]

    def list(self, project_id: str, *, standalone: bool = False) -> builtins.list[Document]:
        mine = [
            d
            for (p, _), d in self._items.items()
            if p == project_id and (not standalone or d.source is None)
        ]
        return sorted(mine, key=lambda d: d.uploaded_at, reverse=True)

    def delete(self, project_id: str, document_id: str) -> None:
        self._items.pop((project_id, document_id), None)

    def withdrawn(self, project_id: str, document_id: str) -> Document | None:
        return self._withdrawn.get((project_id, document_id))

    def withdrawn_list(self, project_id: str) -> builtins.list[Document]:
        with self._lock:
            return [d for (project, _), d in self._withdrawn.items() if project == project_id]

    def withdraw(self, document: Document) -> Document:
        key = (document.project_id, document.id)
        with self.source_epoch.lock, self._lock:
            if key in self._withdrawn:
                return self._withdrawn[key]
            current = self._items.get(key)
            if (
                current is None
                or current.status == "processing"
                or current.model_dump(exclude={"extracted"})
                != document.model_dump(exclude={"extracted"})
            ):
                raise DocumentBusy(document.id)
            self._withdrawn[key] = self._items.pop(key).model_copy(deep=True)
            self.source_epoch.advance(document.project_id)
            return self._withdrawn[key]

    def add_extracted(
        self,
        project_id: str,
        document_id: str,
        count: int,
        batch: int,
        expected: Document | None = None,
    ) -> None:
        with self._lock:
            key = (project_id, document_id)
            current = self._items.get(key)
            if current is None or (
                expected is not None and current.started_at != expected.started_at
            ):
                return
            done = self._batches.setdefault(key, set())
            if batch in done:
                return
            done.add(batch)
            document = self._items[key]
            self._items[key] = document.model_copy(update={"extracted": document.extracted + count})


@dataclass(frozen=True)
class Stored:
    """A file as the bucket holds it now: its size, and its version (None: a bucket that
    keeps none), what a read or a link names to be of this file and no later one."""

    size: int
    version: str | None = None


class DocumentFiles(Protocol):
    """A document's files: the original, page images, segments and analyses as JSON,
    and links a browser can use."""

    def put_json(self, key: str, body: str) -> None: ...
    def get_json(self, key: str) -> str:
        """Read JSON bytes as text; absent objects raise ArtifactNotFound."""
        ...

    def upload_url(self, key: str, media_type: str, expires_s: int, size: int | None = None) -> str:
        """A link to put the file to; with `size`, signed for exactly that many bytes
        (the store refuses a body of another length)."""
        ...

    def view_url(self, key: str, expires_s: int, version: str | None = None) -> str: ...
    def stat(self, key: str, version: str | None = None) -> Stored | None: ...
    def read(self, key: str, version: str | None = None) -> bytes: ...
    def write(self, key: str, body: bytes, media_type: str) -> None: ...
    def delete_prefix(self, prefix: str) -> None: ...


class CollectionFiles(DocumentFiles, Protocol):
    """The files a collection's preparation reads (the worker's alone): large ones as a
    stream, never whole, and copied by the store."""

    def open(self, key: str, version: str | None = None) -> AbstractContextManager[IO[bytes]]:
        """The file as a stream, read as it is consumed."""
        ...

    def copy(self, source: str, version: str | None, target: str, media_type: str) -> None:
        """`source` (at `version`) written to `target` by the store, not through memory."""
        ...


class InMemoryDocumentFiles:
    """Versioned as the bucket is: each write a version (v1, v2, ...) of its key."""

    def __init__(self) -> None:
        self.items: dict[str, list[bytes]] = {}

    def put_json(self, key: str, body: str) -> None:
        self.write(key, body.encode(), "application/json")

    def get_json(self, key: str) -> str:
        try:
            return self.read(key).decode()
        except KeyError:
            raise ArtifactNotFound(key) from None

    def upload_url(self, key: str, media_type: str, expires_s: int, size: int | None = None) -> str:
        return f"memory://upload/{key}" + (f"?length={size}" if size is not None else "")

    def view_url(self, key: str, expires_s: int, version: str | None = None) -> str:
        return f"memory://view/{key}" + (f"?version={version}" if version else "")

    def stat(self, key: str, version: str | None = None) -> Stored | None:
        kept = self.items.get(key)
        if not kept:
            return None
        if version is not None:
            try:
                index = int(version.removeprefix("v")) - 1
            except ValueError:
                return None
            if version != f"v{index + 1}" or not 0 <= index < len(kept):
                return None
            return Stored(len(kept[index]), version)
        return Stored(len(kept[-1]), f"v{len(kept)}")

    def read(self, key: str, version: str | None = None) -> bytes:
        kept = self.items[key]
        return kept[int(version.removeprefix("v")) - 1] if version else kept[-1]

    def open(self, key: str, version: str | None = None) -> AbstractContextManager[IO[bytes]]:
        return contextlib.closing(io.BytesIO(self.read(key, version)))

    def copy(self, source: str, version: str | None, target: str, media_type: str) -> None:
        self.write(target, self.read(source, version), media_type)

    def write(self, key: str, body: bytes, media_type: str) -> None:
        self.items.setdefault(key, []).append(body)

    def delete_prefix(self, prefix: str) -> None:
        for key in [k for k in self.items if k.startswith(prefix)]:
            del self.items[key]
