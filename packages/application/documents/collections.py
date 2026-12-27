"""Prepare, analyze and publish document collections without replacing historical evidence.

A collection is imported from a folder a person picks: each file is uploaded on its own
(at most core.documents.bundle.MAX_FILE_BYTES, its length signed into its link), under
the import's prefix by its place in the listing, never by a name the browser chose. Its
preparation reads what each file is (core.documents.bundle.inspect), streams each CSV
once into pages of rows for calculation, and records the documents to analyze. Its
analysis queues them (application.documents.document_queue): one document at a time
across the whole stage, its pages many at once; the last to end starts the import's
finish, which publishes the collection's members with one conditional write and then
deletes the vectors of the documents it no longer has.
"""

import json
import logging
import uuid
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import cast

from application.analysis.deadlines import (
    BUDGET_REACHED,
    CANCELLED,
    PIPELINE_TIMEOUT_SECONDS,
    QUEUE_TIMEOUT_SECONDS,
)
from application.documents import proposal_review
from application.documents.collection_store import (
    Collection,
    CollectionChanged,
    CollectionImport,
    CollectionRepository,
)
from application.documents.collection_tables import read_table, write_table
from application.documents.document_queue import (
    RETIRED,
    CollectionJob,
    DocumentQueue,
    QueueJob,
    queued,
)
from application.documents.document_store import (
    CollectionFiles,
    DocumentFiles,
    DocumentRepository,
    load_analysis,
    original_key,
)
from application.documents.import_spend import ImportSpend
from application.documents.knowledge_input import capture_basis
from application.documents.review_plans import ReviewPlans
from application.knowledge.change_evidence import store as store_evidence
from application.knowledge.change_store import ChangeBusy, ChangeRepository, new_change_set
from application.knowledge.knowledge_store import KnowledgeRepository, load_snapshot
from core.documents.bundle import INSPECT_BYTES, Stored, bounded, digest, inspect, listing
from core.documents.collection_knowledge import proposal_groups
from core.documents.model import Document, DocumentSource

log = logging.getLogger(__name__)

# What a document of a collection is read with: a change of it reads every one again.
READER = "bundle-reader-2"
# Upload links one request hands out, and how long each lasts.
UPLOAD_LINKS = 200
UPLOAD_TTL_S = 3600
# Files read at once while preparing: digests streamed, small files read whole.
READERS = 8


# The tiers a web source's manifest may name (core.web.tiers; E pages are no files).
WEB_TIERS = {"A", "B", "C", "D"}


def reading_of(item: CollectionImport, metadata: dict[str, str]) -> str:
    """How a document of the import is read: its tier, only when the server wrote the
    import's files (a web source's manifest names it); a folder a person uploaded is read
    as every folder is, whatever its columns say."""
    tier = metadata.get("tier", "")
    return tier if item.origin == "web" and tier in WEB_TIERS else ""


def prefix(project: str, collection: str, import_id: str) -> str:
    return f"projects/{project}/document-collections/{collection}/imports/{import_id}"


def upload_key(root: str, index: int) -> str:
    """Where the listing's `index`-th file is uploaded: chosen by the server, the file's
    path kept in the listing only."""
    return f"{root}/files/{index:05d}"


class Collections:
    def __init__(
        self,
        records: CollectionRepository,
        documents: DocumentRepository,
        files: DocumentFiles,
        knowledge: KnowledgeRepository,
        artifacts,
        changes: ChangeRepository | None = None,
        analysis_profile: str = READER,
        queue: DocumentQueue | None = None,
        # Deletes a document's search vectors, every version (DocumentSearch.forget).
        drop_vectors: Callable[[Document], int] | None = None,
        expansion=None,
        # What each import's documents have cost on the model (DocumentPipeline adds).
        spend: ImportSpend | None = None,
        source_knowledge=None,
        # Has what was read with a page that is there no more read again (documents_gone).
        documents_gone: Callable[[str], None] | None = None,
    ):
        self.records, self.documents, self.files = records, documents, files
        self.knowledge, self.artifacts, self.changes = knowledge, artifacts, changes
        self.analysis_profile = analysis_profile
        self.queue, self.drop_vectors = queue, drop_vectors
        self.expansion = expansion
        self.source_knowledge = source_knowledge
        self.spend = spend
        self.documents_gone = documents_gone

    def head(self, project, id) -> Collection:
        found = self.records.get(project, id)
        if found is None:
            raise LookupError("Collection not found")
        return found

    def imported(self, project, id) -> CollectionImport:
        found = self.records.get_import(project, id)
        if found is None:
            raise LookupError("Import not found")
        # An import's analysis lasts as long as its documents' turns in the queue.
        limit = QUEUE_TIMEOUT_SECONDS if found.phase == "analyzing" else PIPELINE_TIMEOUT_SECONDS
        if (
            found.phase in {"preparing", "analyzing"}
            and found.started_at
            and (datetime.now(UTC) - found.started_at).total_seconds() > limit + 600
        ):
            if not getattr(self.records, "writable", True):
                return found.model_copy(
                    update={"phase": "failed", "error": "자료 처리 제한 시간을 넘었습니다."}
                )
            try:
                failed = self.records.put_import(
                    found.model_copy(
                        update={
                            "phase": "failed",
                            "error": (
                                "자료 처리 제한 시간을 넘었습니다. "
                                "완료된 문서는 유지됩니다. 다시 시도해 주세요."
                            ),
                        }
                    ),
                    found.version,
                )
                self._given_up(failed)
                return failed
            except CollectionChanged:
                return self.imported(project, id)
        return found

    def manifest(self, imported: CollectionImport) -> dict:
        return json.loads(
            self.files.get_json(
                prefix(imported.project_id, imported.collection_id, imported.id) + "/manifest.json"
            )
        )

    def _listing(self, imported: CollectionImport) -> dict:
        return json.loads(
            self.files.get_json(
                prefix(imported.project_id, imported.collection_id, imported.id) + "/listing.json"
            )
        )

    def _current(self, event, phase=None):
        item = self.imported(event["project_id"], event["import_id"])
        head = self.head(item.project_id, item.collection_id)
        if (
            ("token" in event and event["token"] != item.run_token)
            or head.pending_import != item.id
            or (phase and item.phase != phase)
        ):
            raise CollectionChanged("Import is no longer current")
        return head, item

    # Upload.

    def create(
        self,
        project: str,
        name: str,
        user: str,
        collection_id: str = "",
        files: list[tuple[str, int]] | None = None,
    ) -> tuple[Collection, CollectionImport, dict]:
        """A new import of the picked folder's files (each path and size): the listing
        of those to upload, and of those not uploaded with why."""
        picked = listing(files or [])
        now = datetime.now(UTC)
        if collection_id:
            head = self.head(project, collection_id)
            if head.pending_import:
                current = self.imported(project, head.pending_import)
                if current.phase in {"uploaded", "preparing", "ready", "analyzing"}:
                    raise CollectionChanged("Finish or cancel the current import first")
            if not head.active_import:
                from application.documents.collection_store import VisibleDocuments

                head = head.model_copy(
                    update={
                        "retained_document_ids": [
                            d.id
                            for d in VisibleDocuments(self.documents, self.records).list(project)
                            if d.source
                            and d.source.collection_id == head.id
                            and d.analysis_version is not None
                        ]
                    }
                )
        else:
            head = self.records.put(
                Collection(
                    id="collection-" + uuid.uuid4().hex[:20],
                    project_id=project,
                    name=name,
                    created_at=now,
                    created_by=user,
                ),
                None,
            )
        item = CollectionImport(
            id="import-" + uuid.uuid4().hex[:20],
            collection_id=head.id,
            project_id=project,
            created_at=now,
            created_by=user,
        )
        root = prefix(project, head.id, item.id)
        listed = {
            "files": [
                {"path": f.path, "size": f.size, "key": upload_key(root, i)}
                for i, f in enumerate(picked.files)
            ],
            "skipped": picked.skipped,
        }
        self.files.put_json(root + "/listing.json", json.dumps(listed, ensure_ascii=False))
        item = self.records.put_import(item.model_copy(update={"total": len(picked.files)}), None)
        head = self.records.put(
            head.model_copy(update={"pending_import": item.id, "pending_document_ids": []}),
            head.version,
        )
        return head, item, {"uploads": len(picked.files), "skipped": picked.skipped}

    def import_files(
        self,
        project: str,
        name: str,
        user: str,
        files: dict[str, bytes],
        *,
        origin: str,
        collection_id: str = "",
        budget_usd: float = 0.0,
    ) -> CollectionImport:
        """An import of files the server holds (a web source's folder): listed as a
        picked folder is, each written to its upload key, then marked uploaded as a
        browser's last upload is (preparing, a new token)."""
        _, item, _ = self.create(
            project, name, user, collection_id, [(p, len(b)) for p, b in files.items()]
        )
        item = self.records.put_import(
            item.model_copy(update={"origin": origin, "budget_usd": budget_usd}), item.version
        )
        for entry in self._listing(item)["files"]:
            self.files.write(entry["key"], files[entry["path"]], "application/octet-stream")
        return self.uploaded(project, item.id, item.version)

    def upload_links(self, project: str, id: str, offset: int, limit: int) -> dict:
        """Links to upload the listing's files from `offset`, each signed for its size."""
        _, item = self._current({"project_id": project, "import_id": id})
        if item.phase not in {"uploaded", "failed"}:
            raise CollectionChanged("This import is no longer taking files")
        files = self._listing(item)["files"]
        chosen = files[offset : offset + min(limit, UPLOAD_LINKS)]
        return {
            "total": len(files),
            "links": [
                {
                    "path": f["path"],
                    "size": f["size"],
                    "url": self.files.upload_url(
                        f["key"], "application/octet-stream", UPLOAD_TTL_S, f["size"]
                    ),
                }
                for f in chosen
            ],
        }

    def uploaded(self, project: str, id: str, version: int) -> CollectionImport:
        _, item = self._current({"project_id": project, "import_id": id})
        if item.version != version or item.phase not in {"uploaded", "failed"}:
            raise CollectionChanged("Import changed before preparation")
        return self.records.put_import(
            item.model_copy(
                update={
                    "phase": "preparing",
                    "run_token": uuid.uuid4().hex,
                    "started_at": datetime.now(UTC),
                    "error": "",
                }
            ),
            item.version,
        )

    # Preparation (the worker).

    def prepare(self, event: dict) -> dict:
        head, item = self._current(event)
        if item.phase == "ready":
            return {"project_id": item.project_id, "import_id": item.id, "done": True}
        if item.phase != "preparing":
            raise CollectionChanged("Import preparation has ended")
        files = cast(CollectionFiles, self.files)
        root = prefix(item.project_id, head.id, item.id)
        listed = self._listing(item)

        def pinned(entry: dict) -> dict:
            stored = files.stat(entry["key"])
            if stored is None or stored.size != entry["size"]:
                return {**entry, "missing": True}
            return {**entry, "version": stored.version}

        with ThreadPoolExecutor(max_workers=16) as pool:
            entries = list(pool.map(pinned, listed["files"]))
        missing = [e["path"] for e in entries if e.get("missing")]
        if missing:
            shown = ", ".join(missing[:5]) + (
                f" 외 {len(missing) - 5}개" if len(missing) > 5 else ""
            )
            raise ValueError(f"올라오지 않은 파일이 있습니다: {shown}. 폴더를 다시 올려 주세요.")
        by_path = {e["path"]: e for e in entries}
        place = {e["path"]: i for i, e in enumerate(entries)}

        def hashed(entry: dict) -> Stored:
            self._current(event, "preparing")
            with files.open(entry["key"], entry["version"]) as body:
                sha = _sha256(body)
            return Stored(entry["path"], entry["size"], sha)

        with ThreadPoolExecutor(max_workers=READERS) as pool:
            stored = list(pool.map(hashed, entries))
        sha_of = {s.path: s.sha256 for s in stored}

        def read(path: str) -> bytes:
            entry = by_path[path]
            if entry["size"] > INSPECT_BYTES:
                raise ValueError("A file this large is not read whole")
            return files.read(entry["key"], entry["version"])

        bundle = inspect(stored, read)
        warnings = list(bundle.warnings)

        def tabled(path: str) -> dict | None:
            self._current(event, "preparing")
            entry = by_path[path]
            try:
                return write_table(
                    files,
                    f"{root}/tables/{place[path]:05d}",
                    path,
                    entry["key"],
                    entry["version"],
                    sha_of[path],
                )
            except ValueError as error:
                warnings.append(f"CSV not read as a table: {path}: {error}")
                return None

        with ThreadPoolExecutor(max_workers=4) as pool:
            tables = [t for t in pool.map(tabled, bundle.tables) if t is not None]
        groupings = {t["path"]: t["grouping"] for t in tables}
        for unit in bundle.units:
            if unit.path in groupings:
                unit.metadata = bounded({**groupings[unit.path], **unit.metadata})
        previous = {}
        if head.active_import:
            previous = {
                u["path"]: u
                for u in self.manifest(self.imported(item.project_id, head.active_import))["units"]
            }
        documents = self.documents.list(item.project_id)
        active_ids = {*head.document_ids, *head.retained_document_ids}
        active = {d.id: d for d in documents if d.id in active_ids}
        lineage = {}
        for document in documents:
            if document.source and document.source.collection_id == head.id:
                lineage.setdefault(document.source.path, set()).update(
                    [document.id, *document.source.previous_document_ids]
                )
        previous = {path: unit for path, unit in previous.items() if unit["document_id"] in active}
        for document in active.values():
            if document.source:
                previous[document.source.path] = {
                    "path": document.source.path,
                    "document_id": document.id,
                    "sha256": document.source.fingerprint,
                    "title": document.source.title,
                }

        def save_unit(unit):
            self._current(event, "preparing")
            fingerprint = digest(f"{unit.sha256}|{self.analysis_profile}|{READER}".encode())
            identity = digest(f"{head.id}\n{unit.path}\n{fingerprint}".encode())[:28]
            id = "bundle-document-" + identity
            old = self.documents.get(item.project_id, id)
            change = (
                "unchanged"
                if previous.get(unit.path, {}).get("sha256") == fingerprint
                else "changed"
                if unit.path in previous
                else "new"
            )
            if old is None:
                source = DocumentSource(
                    fingerprint=fingerprint,
                    collection_id=head.id,
                    import_id=item.id,
                    path=unit.path,
                    title=unit.title,
                    document_type=unit.document_type,
                    metadata=unit.metadata,
                    referenced_media=unit.referenced_media,
                    inputs=[unit.path],
                    previous_document_ids=sorted(lineage.get(unit.path, set()) - {id}),
                    reading=reading_of(item, unit.metadata),
                )
                document = Document(
                    id=id,
                    project_id=item.project_id,
                    name=unit.path.rsplit("/", 1)[-1],
                    media_type=unit.media_type,
                    uploaded_by=item.created_by,
                    uploaded_at=item.created_at,
                    size=unit.size,
                    sha256=unit.file_sha256,
                    source=source,
                )
                entry = by_path[unit.path]
                files.copy(entry["key"], entry["version"], original_key(document), unit.media_type)
                kept = files.stat(original_key(document))
                self.documents.put_new(
                    document.model_copy(update={"file_version": kept.version if kept else None})
                )
            elif old.source:
                updated = old.model_copy(
                    update={
                        "source": old.source.model_copy(
                            update={
                                "previous_document_ids": sorted(
                                    lineage.get(unit.path, set()) - {id}
                                )
                            }
                        )
                    }
                )
                if self.documents.put_if_current(updated) and self.source_knowledge is not None:
                    self.source_knowledge._legacy_rejection(updated)
            return {
                "path": unit.path,
                "document_id": id,
                "sha256": fingerprint,
                "title": unit.title,
                "document_type": unit.document_type,
                "metadata": unit.metadata,
                "change": change,
                "previous_id": previous.get(unit.path, {}).get("document_id", ""),
            }

        with ThreadPoolExecutor(max_workers=READERS) as pool:
            units = list(pool.map(save_unit, bundle.units))
        paths = {u["path"] for u in units}
        missing_units = [u for path, u in previous.items() if path not in paths]
        # Include previously retained missing documents in the next comparison too.
        for id, document in active.items():
            if (
                document.source
                and document.source.path not in previous
                and document.source.path not in paths
            ):
                missing_units.append(
                    {
                        "path": document.source.path,
                        "document_id": id,
                        "title": document.source.title,
                    }
                )
        manifest = {
            "units": units,
            "missing": missing_units,
            "skipped": [*listed["skipped"], *bundle.skipped],
            "warnings": warnings,
            "tables": tables,
            "files": [
                {
                    "path": e["path"],
                    "sha256": sha_of[e["path"]],
                    "bytes": e["size"],
                    "key": e["key"],
                    "version": e["version"],
                }
                for e in entries
            ],
        }
        self.files.put_json(root + "/manifest.json", json.dumps(manifest, ensure_ascii=False))
        _, item = self._current(event, "preparing")
        item = self.records.put_import(
            item.model_copy(
                update={
                    "phase": "ready",
                    "archive_sha256": digest(
                        json.dumps(sorted(sha_of.items()), ensure_ascii=False).encode()
                    ),
                    "total": len(units),
                    "unchanged": sum(u["change"] == "unchanged" for u in units),
                    "warnings": warnings[:100],
                }
            ),
            item.version,
        )
        return {"project_id": item.project_id, "import_id": item.id, "done": True}

    # Analysis.

    def confirm(self, project, id, version, removals) -> CollectionImport:
        head, item = self._current({"project_id": project, "import_id": id})
        if (
            item.version != version
            or item.phase not in {"ready", "review"}
            or (item.proposal_lease_until and item.proposal_lease_until > datetime.now(UTC))
        ):
            raise CollectionChanged("Import changed before analysis")
        plan = self.manifest(item)
        allowed = {u["path"] for u in plan["missing"]}
        if not set(removals) <= allowed:
            raise ValueError("A removed path was not part of the reviewed import")
        selected = json.dumps(sorted(set(removals)))
        selection_key = (
            prefix(project, item.collection_id, id)
            + "/selections/"
            + digest(selected.encode())
            + ".json"
        )
        self.files.put_json(selection_key, selected)
        self.records.put(
            head.model_copy(
                update={
                    "pending_document_ids": [
                        u["document_id"].removeprefix("bundle-document-") for u in plan["units"]
                    ]
                }
            ),
            head.version,
        )
        return self.records.put_import(
            item.model_copy(
                update={
                    "phase": "analyzing",
                    "run_token": uuid.uuid4().hex,
                    "started_at": datetime.now(UTC),
                    "cursor": 0,
                    "completed": 0,
                    "failed": 0,
                    "attempt": item.attempt + 1,
                    "finished_ids": [],
                    "selection_key": selection_key,
                    "error": "",
                    "knowledge_basis": capture_basis(self.knowledge, project),
                }
            ),
            item.version,
        )

    def enqueue(self, event: dict) -> dict:
        """Queue the import's documents to analyze, in its order; those analyzed already
        are counted done. {"finish": True} when none is left to wait for. Asked again
        (its stage retried), a document queued already is sent again as it was: the
        queue takes one job a document attempt once."""
        _, item = self._current(event, "analyzing")
        if item.knowledge_basis is None:
            raise CollectionChanged("입력 지식 버전이 없는 가져오기입니다. 분석을 새로 시작하세요.")
        if self.queue is None:
            raise RuntimeError("Collections: no document queue assembled")
        units = self.manifest(item)["units"]
        collection = CollectionJob(import_id=item.id, token=item.run_token, attempt=item.attempt)
        found = {
            u["document_id"]: self.documents.get(item.project_id, u["document_id"]) for u in units
        }
        # Analyzed and searchable: done. Analyzed, its vectors deleted since (a collection
        # excluded it): its turn indexes it again, without reading it again.
        done = [d for d in found.values() if d and d.status == "analyzed"]
        searchable = {d.id for d in done if d.search_index != RETIRED}
        if self.source_knowledge is not None:
            for document in done:
                if document.id in searchable:
                    self.source_knowledge.ensure_publication(document)
        reindex = [d for d in done if d.id not in searchable]
        fresh = [d for d in found.values() if d and d.status not in {"analyzed", "processing"}]
        waiting = [d for d in found.values() if d and d.status == "processing"]
        given = iter(self.queue.tickets(len(reindex) + len(fresh)))
        jobs = [
            QueueJob(
                project_id=item.project_id,
                document_id=d.id,
                started_at=(d.started_at or d.uploaded_at).isoformat(),
                ticket=next(given),
                kind="reindex",
                collection=collection,
            )
            for d in reindex
        ]
        lost = {id for id, d in found.items() if d is None}
        for document in fresh:
            started = queued(document, next(given), knowledge_basis=item.knowledge_basis)
            try:
                self.documents.start(started, document.status, expected=document)
            except Exception:
                log.exception("collection document %s could not be queued", document.id)
                lost.add(document.id)
                continue
            waiting.append(started)
        jobs.extend(
            QueueJob(
                project_id=item.project_id,
                document_id=d.id,
                started_at=d.started_at.isoformat(),
                ticket=d.queue_ticket,
                collection=collection,
            )
            for d in waiting
            if d.queue_ticket is not None and d.started_at is not None
        )
        jobs.sort(key=lambda j: j.ticket)
        _, item = self._current(event, "analyzing")
        item = self.records.put_import(
            item.model_copy(
                update={
                    "cursor": len(units),
                    "completed": len(searchable),
                    "failed": len(lost),
                    "finished_ids": sorted(searchable | lost),
                }
            ),
            item.version,
        )
        self.queue.send(jobs)
        return {
            "project_id": item.project_id,
            "import_id": item.id,
            "token": item.run_token,
            "finish": item.completed + item.failed >= item.total,
        }

    def record_document(self, event: dict) -> dict:
        """A queued document of the import ended: counted once. {"finish": True} for the
        import's last."""
        for _ in range(12):
            _, item = self._current(event, "analyzing")
            if item.attempt != event["attempt"] or event["document_id"] in item.finished_ids:
                return {"recorded": True, "finish": False}
            doc = self.documents.get(item.project_id, event["document_id"])
            complete = bool(doc and doc.status == "analyzed")
            if complete and self.source_knowledge is not None:
                self.source_knowledge.ensure_publication(doc)
            try:
                saved = self.records.put_import(
                    item.model_copy(
                        update={
                            "completed": item.completed + int(complete),
                            "failed": item.failed + int(not complete),
                            "finished_ids": [*item.finished_ids, event["document_id"]],
                        }
                    ),
                    item.version,
                )
                return {"recorded": True, "finish": saved.completed + saved.failed >= saved.total}
            except CollectionChanged:
                continue
        raise CollectionChanged("Concurrent completion; retry this event")

    def finish(self, event: dict) -> dict:
        head, item = self._current(event)
        if item.phase == "review" and head.active_import == item.id:
            self._restore_graphs(head)
            self._read_without_the_gone(head.project_id)
            return {"done": True, "documents": len(head.document_ids)}
        if item.phase != "analyzing":
            raise CollectionChanged("Import analysis has ended")
        if item.completed + item.failed < item.total:
            raise ValueError("Documents of this import are still being analyzed")
        plan = self.manifest(item)
        current = {d.id: d for d in self.documents.list(item.project_id)}
        accepted = []
        for unit in plan["units"]:
            document = current.get(unit["document_id"])
            if document and document.status == "analyzed":
                accepted.append(document.id)
            elif unit.get("previous_id") in current:
                accepted.append(unit["previous_id"])
        removed_paths = (
            json.loads(self.files.get_json(item.selection_key)) if item.selection_key else []
        )
        accepted.extend(u["document_id"] for u in plan["missing"] if u["path"] not in removed_paths)

        def read(id):
            doc = current[id]
            analysis = (
                load_analysis(self.files, item.project_id, id, doc.analysis_version)
                if doc.analysis_version
                else None
            )
            return doc, analysis

        with ThreadPoolExecutor(max_workers=8) as pool:
            whole = [(d, a) for d, a in pool.map(read, accepted) if a is not None]
        root = prefix(item.project_id, head.id, item.id)
        if self.expansion is not None:
            from application.knowledge.expansion_intake import observe_document

            # Each reading as its publish registered it, its entities and relations
            # included: stripped of them it is another analysis than the one registered
            # (refused in review mode, a warning for every document in observe mode).
            for document, analysis in whole:
                observe_document(self.expansion, document, analysis)
        # What the proposals and the summary read: no entity nor relation of them.
        readings = [(d, a.model_copy(update={"entities": [], "relations": []})) for d, a in whole]
        del whole
        groups = proposal_groups(readings)
        self.files.put_json(root + "/proposals.json", json.dumps(groups, ensure_ascii=False))
        summary = {
            "documents": len(accepted),
            "types": dict(Counter(d.source.document_type for d, _ in readings if d.source)),
            "proposals": len(groups),
            "conflicts": sum(g["conflict"] for g in groups),
            "findings": [
                {
                    "document_id": d.id,
                    "title": d.source.title if d.source else d.name,
                    "summary": a.summary,
                    "findings": [f.model_dump() for f in a.overview.findings] if a.overview else [],
                }
                for d, a in readings
            ],
        }
        self.files.put_json(root + "/summary.json", json.dumps(summary, ensure_ascii=False))
        # Publish membership with one conditional write. Old files and graphs remain addressable.
        head = self.records.put(
            head.model_copy(
                update={
                    "active_import": item.id,
                    "published_token": item.run_token,
                    "document_ids": sorted(set(accepted)),
                    "retained_document_ids": [],
                }
            ),
            head.version,
        )
        self.records.put_import(item.model_copy(update={"phase": "review"}), item.version)
        self._restore_graphs(head)
        if self.changes:
            for change in self.changes.pending(item.project_id):
                if (
                    change.origin.startswith(f"collection:{head.id}:")
                    and change.origin != f"collection:{head.id}:{item.id}"
                ):
                    try:
                        claim = self.changes.claim(item.project_id, change.id)
                    except ChangeBusy:
                        continue
                    try:
                        current = self.changes.get(item.project_id, change.id)
                        if current is not None and current.status == "pending":
                            self.changes.put(
                                current.model_copy(
                                    update={
                                        "status": "discarded",
                                        "decided_by": "system:collection_reimport",
                                        "decided_at": datetime.now(UTC),
                                    }
                                ),
                                claimed=claim,
                            )
                    finally:
                        self.changes.release(item.project_id, change.id, claim)
        self.retire(head)
        self._read_without_the_gone(head.project_id)
        return {"done": True, "documents": len(accepted)}

    def _read_without_the_gone(self, project: str) -> None:
        """What was read with a page the collection no longer has is read again."""
        if self.documents_gone is not None:
            self.documents_gone(project)

    def _restore_graphs(self, head) -> None:
        if self.source_knowledge is None:
            return
        from application.documents.source_knowledge import PREFIX, unit

        # Reused retired documents have vectors restored without model analysis.
        # Repair only missing manifests; normal completion does no content reads.
        manifests = {}
        cursor = ""
        while True:
            rows, following = self.source_knowledge.records.page(
                head.project_id, PREFIX, 100, cursor
            )
            manifests.update(
                (row.key, row.data) for row in rows if row.data.get("collection_id") == head.id
            )
            if following is None:
                break
            cursor = following
        for document in self.documents.get_many(head.project_id, head.document_ids):
            manifest = manifests.get(PREFIX + unit(document))
            if (
                manifest is None
                or manifest["document_id"] != document.id
                or manifest["analysis_version"] != document.analysis_version
            ):
                self.source_knowledge.reindex(document)

    def retire(self, head: Collection) -> int:
        """Deletes the vectors of every document of the collection it no longer has: a
        version a newer import replaced, a path removed or excluded, one whose analysis
        failed. Only once the members are published, so a search never has a gap; and
        searches return members alone, so a vector not yet deleted is never a result.
        One not deleted is said and tried again at the next publish (it is not marked
        RETIRED); the import is not failed for it. How many were deleted."""
        if self.drop_vectors is None:
            return 0
        drop = self.drop_vectors
        members = set(head.document_ids)
        stale = [
            d
            for d in self.documents.list(head.project_id)
            if d.source
            and d.source.collection_id == head.id
            and d.id not in members
            and d.status != "processing"
            and d.search_index != RETIRED
        ]

        def one(document: Document) -> bool:
            try:
                if self.source_knowledge is not None:
                    self.source_knowledge.remove(document)
                drop(document)
                current = self.documents.get(document.project_id, document.id)
                if current is not None and current.status != "processing":
                    # Searched again only once its vectors are put again (a later import
                    # that includes it: its turn indexes it, QueueTurns reindex).
                    self.documents.put_if_current(
                        current.model_copy(
                            update={"search_indexed": False, "search_index": RETIRED}
                        )
                    )
                return True
            except Exception:
                log.exception("collection vectors of %s were not deleted", document.id)
                return False

        with ThreadPoolExecutor(max_workers=8) as pool:
            return sum(pool.map(one, stale))

    def fail(self, event: dict) -> dict:
        try:
            head, item = self._current(event)
        except CollectionChanged, LookupError:
            return {"stale": True}
        if head.active_import == item.id and head.published_token == item.run_token:
            if item.phase != "review":
                self.records.put_import(item.model_copy(update={"phase": "review"}), item.version)
            return {"kept": True}
        if item.phase in {"ready", "review", "cancelled"}:
            return {"kept": True}
        if item.phase == "failed" and item.error:
            return {"failed": True}
        self.records.put_import(
            item.model_copy(
                update={"phase": "failed", "error": str(event.get("error", "Import failed"))[:2000]}
            ),
            item.version,
        )
        self._unqueue(item)
        self._given_up(item)
        return {"failed": True}

    def _given_up(self, item: CollectionImport) -> None:
        """The pages of an import that ended without them are shown no more, and those the
        collection had are."""
        if self.source_knowledge is not None:
            self.source_knowledge.reconcile_collection(item.project_id, item.collection_id)
        self._read_without_the_gone(item.project_id)

    def _unqueue(self, item: CollectionImport) -> None:
        """The import's documents still waiting their turn, failed: their jobs, taken
        later, find them so and run nothing."""
        if not item.total or item.phase == "uploaded":
            return
        try:
            units = self.manifest(item)["units"]
        except Exception:
            return  # never prepared: nothing was queued
        for unit in units:
            document = self.documents.get(item.project_id, unit["document_id"])
            if document and document.status == "processing" and document.queue_ticket is not None:
                self.documents.put_if_current(
                    document.model_copy(
                        update={"status": "failed", "error": CANCELLED, "queue_ticket": None}
                    )
                )

    def visible(self, project: str) -> list[Document]:
        active = {id for head in self.records.list(project) for id in head.document_ids}
        return [d for d in self.documents.list(project) if not d.source or d.id in active]

    def cancel(self, project, id, version):
        """Ends the import: one analyzing stops queuing its documents (those waiting are
        failed; the one being read ends as it is). What was published stays."""
        _, item = self._current({"project_id": project, "import_id": id})
        if item.version != version or item.phase == "preparing":
            raise CollectionChanged("This import cannot be cancelled now")
        cancelled = self.records.put_import(
            item.model_copy(update={"phase": "cancelled"}), item.version
        )
        if item.phase == "analyzing":
            self._unqueue(item)
        self._given_up(item)
        return cancelled

    def over_budget(self, job: QueueJob) -> str | None:
        """BUDGET_REACHED when the job's import has a budget its documents' model reading
        has reached: said once on the import (`stopped`), why its analysis ended short."""
        if job.collection is None or self.spend is None:
            return None
        item = self.records.get_import(job.project_id, job.collection.import_id)
        if item is None or not item.budget_usd:
            return None
        spent = self.spend.get(item.project_id, item.id)
        if spent < item.budget_usd:
            return None
        if not item.stopped:
            # Another lane may say it first, or a document be counted meanwhile.
            with suppress(CollectionChanged):
                self.records.put_import(
                    item.model_copy(
                        update={
                            "stopped": (
                                f"[{BUDGET_REACHED}] 모델 비용 ${spent:.2f}가 상한 "
                                f"${item.budget_usd:.2f}에 닿아 남은 문서를 읽지 않았습니다."
                            )
                        }
                    ),
                    item.version,
                )
        return BUDGET_REACHED

    def current_job(self, job: QueueJob) -> bool:
        """Whether a queued document's import is still analyzing, with this run."""
        if job.collection is None:
            return True
        try:
            self._current(
                {
                    "project_id": job.project_id,
                    "import_id": job.collection.import_id,
                    "token": job.collection.token,
                },
                "analyzing",
            )
        except CollectionChanged, LookupError:
            return False
        return True

    def propose(
        self, project, id, version, selections: dict[str, str], review_token: str | None = None
    ) -> list[str]:
        if self.expansion is not None and self.expansion.mode == "review":
            raise ValueError("새 지식 검토함에서 정의와 전제를 함께 검토하세요.")
        item = self.imported(project, id)
        head = self.head(project, item.collection_id)
        if item.proposal_lease_until and item.proposal_lease_until > datetime.now(UTC):
            raise CollectionChanged("Another proposal request is still running")
        if (
            item.phase != "review"
            or item.version != version
            or head.active_import != item.id
            or self.changes is None
        ):
            raise CollectionChanged("Review the current completed import")
        review = self.review(project, id)
        if review_token is not None and review_token != review["review_token"]:
            raise CollectionChanged("검토한 뒤 제안이나 지식이 바뀌었습니다.")
        groups = review["groups"]
        by_id = {g["id"]: g for g in groups}
        if not selections.keys() <= by_id.keys():
            raise ValueError("Unknown proposal group")
        snapshot = review["_snapshot"]
        origin = f"collection:{head.id}:{id}"
        for key, alternative in selections.items():
            group = by_id[key]
            option = next((a for a in group["alternatives"] if a["id"] == alternative), None)
            if option is None:
                raise ValueError("Unknown proposal alternative")
            if option["state"] not in {"new", "pending", "choose"}:
                raise CollectionChanged("선택한 정의의 상태가 바뀌었습니다. 다시 확인하세요.")
            for dependency in option.get("requires", []):
                if dependency["group_id"] not in selections:
                    raise ValueError(f"관계에 필요한 개념을 함께 선택하세요: {dependency['name']}")
        existing_sets = [c for c in self.changes.pending(project) if c.origin == origin]
        scoped = proposal_review.scope_of(origin)
        planner = review["_plans"]
        planned = []
        reused = []
        for plan in planner.plans(selections):
            status = planner.state(plan)
            if status["state"] == "rejected":
                raise CollectionChanged("같은 전제로 제외한 조합입니다. 제외 기억을 해제하세요.")
            if status["state"] == "pending":
                reused.append(status["change_id"])
                continue
            planned.append((plan.unit, plan.sources, plan.key))
        rejected = self.changes.rejected(project, scoped, [key for _, _, key in planned])
        if rejected:
            raise ValueError(
                "같은 전제로 제외한 제안입니다. 제외 기억을 해제한 뒤 다시 검토하세요."
            )
        if len(planned) > 100:
            raise ValueError("한 번에 검토할 독립 묶음은 100개까지 선택하세요.")
        if (self.knowledge.pointer(project) or 0) != review[
            "knowledge_version"
        ] or self.knowledge.source_revision(project) != review["source_revision"]:
            raise CollectionChanged("검토 전제가 바뀌었습니다.")
        item = self.records.put_import(
            item.model_copy(
                update={"proposal_lease_until": datetime.now(UTC) + timedelta(seconds=60)}
            ),
            item.version,
        )
        ids = list(dict.fromkeys([*(record.id for record in existing_sets), *reused]))
        for offset, (group, sources, review_key) in enumerate(planned):
            token = digest(
                json.dumps(
                    [project, origin, [(c.model_dump(), refs) for c, refs, _ in group]],
                    sort_keys=True,
                    default=str,
                ).encode()
            )[:24]
            change_id = "collection-change-" + token
            existing = self.changes.get(project, change_id)
            if existing is not None and existing.status == "discarded":
                change_id += f"-{item.version}"
                existing = self.changes.get(project, change_id)
            if existing is None:
                primary = proposal_review.meaning(group[-1][0])
                label = primary.get("term", primary.get("name", offset + 1))
                change = new_change_set(
                    project,
                    [c for c, _, _ in group],
                    title=f"{head.name} · {label}"[:120],
                    author=item.created_by,
                    base_version=snapshot.version if snapshot else 0,
                    origin=origin,
                    evidence_by_change={i: refs for i, (_, refs, _) in enumerate(group)},
                )
                self.changes.put(
                    store_evidence(
                        self.artifacts,
                        change.model_copy(
                            update={
                                "id": change_id,
                                "review_scope": scoped,
                                "review_key": review_key,
                                "review_sources": sources,
                            }
                        ),
                    )
                )
            ids.append(change_id)
        self.records.put_import(
            item.model_copy(
                update={
                    "change_ids": list(dict.fromkeys([*item.change_ids, *ids])),
                    "proposal_lease_until": None,
                }
            ),
            item.version,
        )
        return ids

    def review(self, project: str, id: str) -> dict:
        """A current view over an immutable import: completed/rejected items are marked."""
        from core.documents.collection_knowledge import normalize_groups
        from core.knowledge.proposal_identity import alternative_key, fingerprint

        item = self.imported(project, id)
        head = self.head(project, item.collection_id)
        if item.phase != "review":
            raise CollectionChanged("Import is not ready for review")
        revision = self.knowledge.source_revision(project)
        active = self.knowledge.active(project)
        snapshot = load_snapshot(self.artifacts, active) if active else None
        raw = json.loads(self.files.get_json(prefix(project, head.id, id) + "/proposals.json"))
        groups = normalize_groups(raw)
        origin = f"collection:{head.id}:{id}"
        scope = proposal_review.scope_of(origin)
        # Modern proposal files already hold their immutable source fingerprints.
        # Only old entries missing those fields need live document metadata.
        missing_sources = list(
            dict.fromkeys(
                source["document_id"]
                for group in groups
                for option in group["alternatives"]
                for source in option["sources"]
                if "original_family" not in source or "fingerprint" not in source
            )
        )
        documents = (
            {d.id: d for d in self.documents.get_many(project, missing_sources)}
            if missing_sources
            else {}
        )
        concepts = {c.name for c in snapshot.concepts} if snapshot else set()
        concept_groups = {g["name"]: g for g in groups if g["kind"] == "concept"}
        for group in groups:
            variants = sorted(
                alternative_key(group["kind"], o["value"]) for o in group["alternatives"]
            )
            for option in group["alternatives"]:
                for source in option["sources"]:
                    doc = documents.get(source["document_id"])
                    if doc is not None:
                        for k, v in proposal_review.source_from_document(doc).items():
                            source.setdefault(k, v)
                option["original_families"] = len(
                    {
                        s.get("original_family")
                        for s in option["sources"]
                        if s.get("original_family")
                    }
                )
                option["unclassified_sources"] = sum(
                    not s.get("original_family") for s in option["sources"]
                )
                option["_source"] = fingerprint(
                    [
                        proposal_review.option_sources(option["sources"]),
                        variants,
                        option.get("grounding", ""),
                    ]
                )
                option["_change"], option["state"] = proposal_review.change_for(
                    group["kind"],
                    option["value"],
                    snapshot,
                    origin,
                    item.created_by,
                    item.created_at,
                    option["evidence"],
                )
                option["_offered"], _ = proposal_review.change_for(
                    group["kind"],
                    option["value"],
                    None,
                    origin,
                    item.created_by,
                    item.created_at,
                    option["evidence"],
                )
                if option.get("ambiguous_variants"):
                    option["_change"] = None
                    option["state"] = "blocked"
                    option["blocked_reason"] = "literal_variants"
                option["requires"] = []
        for group in groups:
            for option in group["alternatives"]:
                if option["_change"] is None:
                    continue
                if group["kind"] == "relation":
                    for end in dict.fromkeys((option["value"]["domain"], option["value"]["range"])):
                        proposed = concept_groups.get(end)
                        if end in concepts:
                            if proposed and all(
                                o["state"] == "blocked" for o in proposed["alternatives"]
                            ):
                                option["state"] = "blocked"
                            continue
                        if proposed is None:
                            option["state"] = "blocked"
                            continue
                        possible = [o for o in proposed["alternatives"] if o["_change"] is not None]
                        option["requires"].append(
                            {"group_id": proposed["id"], "name": end, "alternatives": possible}
                        )
        for group in groups:
            for option in group["alternatives"]:
                option["_state"] = option["state"]
        previous = {}

        def previous_snapshot(number):
            if number not in previous:
                record = self.knowledge.get(project, number)
                previous[number] = load_snapshot(self.artifacts, record) if record else None
            return previous[number]

        planner = ReviewPlans(project, scope, groups, snapshot, self.changes, previous_snapshot)
        planner.annotate()

        def public(value):
            if isinstance(value, dict):
                return {
                    k: (
                        [
                            {
                                "group_id": dependency["group_id"],
                                "name": dependency["name"],
                                # Each prerequisite also appears as a top-level group.
                                # Do not copy its full source/evidence lists per relation.
                                "alternatives": [
                                    {
                                        field: public(option[field])
                                        for field in ("id", "value", "state")
                                    }
                                    for option in dependency["alternatives"]
                                ],
                            }
                            for dependency in v
                        ]
                        if k == "requires"
                        else public(v)
                    )
                    for k, v in value.items()
                    if not k.startswith("_")
                }
            if isinstance(value, list):
                return [public(v) for v in value]
            return value

        visible = public(groups)
        version = active.version if active else 0
        if (self.knowledge.pointer(project) or 0) != version or self.knowledge.source_revision(
            project
        ) != revision:
            raise CollectionChanged("Review basis changed")
        token = fingerprint([id, item.version, version, revision, visible])
        for group in visible:
            for option in group["alternatives"]:
                option["evidence_count"] = len(option["evidence"])
                option["source_count"] = len(option["sources"])
                option["evidence"] = option["evidence"][:24]
                option["sources"] = option["sources"][:5]
                for dep in option["requires"]:
                    dep["alternatives"] = [
                        {k: o[k] for k in ("id", "value", "state")} for o in dep["alternatives"]
                    ]
        return {
            "groups": groups,
            "items": visible,
            "knowledge_version": version,
            "_snapshot": snapshot,
            "_plans": planner,
            "source_revision": revision,
            "review_token": token,
            "counts": dict(Counter(o["state"] for g in groups for o in g["alternatives"])),
        }

    # Reading.

    def table(
        self,
        project,
        import_id,
        path,
        offset=0,
        limit=50,
        group_by="",
        aggregate_as="rows",
        value_column="",
    ) -> dict:
        item = self.imported(project, import_id)
        plan = self.manifest(item)
        table = next((t for t in plan["tables"] if t["path"] == path), None)
        if table is None or "prefix" not in table:
            raise LookupError("Table not found in this import")
        return read_table(self.files, table, offset, limit, group_by, aggregate_as, value_column)

    def file_link(self, project: str, import_id: str, path: str) -> str:
        item = self.imported(project, import_id)
        found = next((f for f in self.manifest(item)["files"] if f["path"] == path), None)
        if found is None or "key" not in found:
            raise LookupError("File not found in this import")
        return self.files.view_url(found["key"], 3600, found.get("version"))

    def searchable(self, project: str, collection_id: str) -> list[Document]:
        from application.documents.collection_store import VisibleDocuments

        head = self.head(project, collection_id)
        if head.pending_import:
            self.imported(project, head.pending_import)
        return [
            doc
            for doc in VisibleDocuments(self.documents, self.records).list(
                project, collection_id=collection_id
            )
            if doc.status == "analyzed"
        ]


def _sha256(body) -> str:
    import hashlib

    found = hashlib.sha256()
    for chunk in iter(lambda: body.read(1024 * 1024), b""):
        found.update(chunk)
    return found.hexdigest()
