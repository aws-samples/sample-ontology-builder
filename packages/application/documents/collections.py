"""Prepare, analyze and publish document collections without replacing historical evidence."""

import json
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

from application.analysis.deadlines import COLLECTION_TIMEOUT_SECONDS, PIPELINE_TIMEOUT_SECONDS
from application.documents.collection_store import (
    Collection,
    CollectionChanged,
    CollectionImport,
    CollectionRepository,
)
from application.documents.document_store import (
    DocumentFiles,
    DocumentRepository,
    load_analysis,
    original_key,
)
from application.knowledge.change_store import ChangeRepository, new_change_set
from application.knowledge.knowledge_store import KnowledgeRepository, load_snapshot
from core.documents.bundle import MAX_ARCHIVE_BYTES, csv_rows, digest, inspect
from core.documents.collection_knowledge import proposal_groups
from core.documents.model import Document, DocumentSource
from core.knowledge.edit import ConceptAdd, RelationTypeAdd, TermAdd, TermUpdate
from core.knowledge.model import RelationType, TermKnowledge

BATCH = 40


def prefix(project: str, collection: str, import_id: str) -> str:
    return f"projects/{project}/document-collections/{collection}/imports/{import_id}"


class Collections:
    def __init__(
        self,
        records: CollectionRepository,
        documents: DocumentRepository,
        files: DocumentFiles,
        knowledge: KnowledgeRepository,
        artifacts,
        changes: ChangeRepository | None = None,
        analysis_profile: str = "bundle-reader-1",
    ):
        self.records, self.documents, self.files = records, documents, files
        self.knowledge, self.artifacts, self.changes = knowledge, artifacts, changes
        self.analysis_profile = analysis_profile

    def head(self, project, id) -> Collection:
        found = self.records.get(project, id)
        if found is None:
            raise LookupError("Collection not found")
        return found

    def imported(self, project, id) -> CollectionImport:
        found = self.records.get_import(project, id)
        if found is None:
            raise LookupError("Import not found")
        limit = (
            COLLECTION_TIMEOUT_SECONDS if found.phase == "analyzing" else PIPELINE_TIMEOUT_SECONDS
        )
        if (
            found.phase in {"preparing", "analyzing"}
            and found.started_at
            and (datetime.now(UTC) - found.started_at).total_seconds() > limit + 60
        ):
            if not getattr(self.records, "writable", True):
                return found.model_copy(
                    update={"phase": "failed", "error": "자료 처리 제한 시간을 넘었습니다."}
                )
            try:
                return self.records.put_import(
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
            except CollectionChanged:
                return self.imported(project, id)
        return found

    def manifest(self, imported: CollectionImport) -> dict:
        return json.loads(
            self.files.get_json(
                prefix(imported.project_id, imported.collection_id, imported.id) + "/manifest.json"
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

    def create(
        self, project: str, name: str, user: str, collection_id: str = ""
    ) -> tuple[Collection, CollectionImport, str]:
        now = datetime.now(UTC)
        if collection_id:
            head = self.head(project, collection_id)
            if head.pending_import:
                current = self.imported(project, head.pending_import)
                if current.phase in {"uploaded", "preparing", "ready", "analyzing"}:
                    raise CollectionChanged("Finish or cancel the current import first")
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
        item = self.records.put_import(item, None)
        head = self.records.put(head.model_copy(update={"pending_import": item.id}), head.version)
        url = self.files.upload_url(
            prefix(project, head.id, item.id) + "/archive.zip", "application/zip", 3600
        )
        return head, item, url

    def uploaded(self, project: str, id: str, version: int) -> CollectionImport:
        _, item = self._current({"project_id": project, "import_id": id})
        if item.version != version or item.phase not in {"uploaded", "failed"}:
            raise CollectionChanged("Import changed before preparation")
        key = prefix(project, item.collection_id, id) + "/archive.zip"
        stored = self.files.stat(key)
        if stored is None or stored.size > MAX_ARCHIVE_BYTES:
            raise ValueError("Upload a ZIP archive up to 128 MiB first")
        return self.records.put_import(
            item.model_copy(
                update={
                    "archive_version": item.archive_version or stored.version,
                    "phase": "preparing",
                    "run_token": uuid.uuid4().hex,
                    "started_at": datetime.now(UTC),
                    "error": "",
                }
            ),
            item.version,
        )

    def prepare(self, event: dict) -> dict:
        head, item = self._current(event)
        if item.phase == "ready":
            return {"project_id": item.project_id, "import_id": item.id, "done": True}
        if item.phase != "preparing":
            raise CollectionChanged("Import preparation has ended")
        root = prefix(item.project_id, head.id, item.id)
        raw = self.files.read(root + "/archive.zip", item.archive_version)
        bundle = inspect(raw)
        previous = {}
        if head.active_import:
            previous = {
                u["path"]: u
                for u in self.manifest(self.imported(item.project_id, head.active_import))["units"]
            }
        active = {
            d.id: d for d in self.documents.list(item.project_id) if d.id in set(head.document_ids)
        }
        previous = {path: unit for path, unit in previous.items() if unit["document_id"] in active}
        for document in active.values():
            if document.source:
                previous[document.source.path] = {
                    "path": document.source.path,
                    "document_id": document.id,
                    "sha256": document.source.fingerprint,
                    "title": document.source.title,
                }
        entries = []

        # A retry writes the same verified bytes to the same import-owned keys.
        def save_raw(pair):
            self._current(event, "preparing")
            path, body = pair
            self.files.write(root + "/raw/" + path, body, "application/octet-stream")

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(save_raw, bundle.files.items()))

        def save_unit(unit):
            self._current(event, "preparing")
            fingerprint = digest(f"{unit.sha256}|{self.analysis_profile}|bundle-reader-1".encode())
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
                metadata = {
                    k: v for k, v in unit.metadata.items() if k in DocumentSource.model_fields
                }
                source = DocumentSource(
                    fingerprint=fingerprint,
                    collection_id=head.id,
                    import_id=item.id,
                    path=unit.path,
                    inputs=unit.inputs,
                    **metadata,
                )
                name = unit.path.rsplit("/", 1)[-1]
                document = Document(
                    id=id,
                    project_id=item.project_id,
                    name=name,
                    media_type=unit.media_type,
                    uploaded_by=item.created_by,
                    uploaded_at=item.created_at,
                    size=len(unit.data),
                    sha256=digest(unit.data),
                    source=source,
                )
                self.files.write(original_key(document), unit.data, unit.media_type)
                stored = self.files.stat(original_key(document))
                self.documents.put_new(
                    document.model_copy(update={"file_version": stored.version if stored else None})
                )
            return {
                "path": unit.path,
                "document_id": id,
                "sha256": fingerprint,
                "title": unit.title,
                "metadata": unit.metadata,
                "inputs": unit.inputs,
                "change": change,
                "previous_id": previous.get(unit.path, {}).get("document_id", ""),
            }

        with ThreadPoolExecutor(max_workers=8) as pool:
            entries = list(pool.map(save_unit, bundle.units))
        missing = [u for path, u in previous.items() if path not in {u.path for u in bundle.units}]
        # Include previously retained missing documents in the next comparison too.
        for id, document in active.items():
            if (
                document.source
                and document.source.path not in previous
                and document.source.path not in {u["path"] for u in entries}
            ):
                missing.append(
                    {
                        "path": document.source.path,
                        "document_id": id,
                        "title": document.source.title,
                    }
                )
        manifest = {
            "units": entries,
            "missing": missing,
            "skipped": bundle.skipped,
            "warnings": bundle.warnings,
            "tables": bundle.tables,
            "files": [
                {"path": p, "sha256": digest(b), "bytes": len(b)} for p, b in bundle.files.items()
            ],
        }
        self.files.put_json(root + "/manifest.json", json.dumps(manifest, ensure_ascii=False))
        _, item = self._current(event, "preparing")
        item = self.records.put_import(
            item.model_copy(
                update={
                    "phase": "ready",
                    "archive_sha256": digest(raw),
                    "total": len(entries),
                    "unchanged": sum(u["change"] == "unchanged" for u in entries),
                    "warnings": bundle.warnings,
                }
            ),
            item.version,
        )
        return {"project_id": item.project_id, "import_id": item.id, "done": True}

    def confirm(self, project, id, version, removals) -> CollectionImport:
        _, item = self._current({"project_id": project, "import_id": id})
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
                }
            ),
            item.version,
        )

    def batch(self, event: dict) -> dict:
        _, item = self._current(event, "analyzing")
        plan = self.manifest(item)
        entries = plan["units"][item.cursor : item.cursor + BATCH]
        return {
            "project_id": item.project_id,
            "import_id": item.id,
            "cursor": item.cursor,
            "token": item.run_token,
            "documents": [
                u["document_id"]
                for u in entries
                if (
                    (doc := self.documents.get(item.project_id, u["document_id"])) is None
                    or doc.status != "analyzed"
                )
            ],
            "done": not entries,
        }

    def start_document(self, event: dict) -> dict:
        _, item = self._current(event, "analyzing")
        document = self.documents.get(item.project_id, event["document_id"])
        if (
            document is None
            or not document.source
            or document.source.collection_id != item.collection_id
        ):
            raise LookupError("Import document not found")
        if document.status == "analyzed":
            return {"skip": True, **event, "attempt": item.attempt}
        if document.status != "processing":
            now = datetime.now(UTC)
            started = document.model_copy(
                update={
                    "status": "processing",
                    "stage": "prepare",
                    "extracted": 0,
                    "error": "",
                    "started_at": now,
                    "processing_started_at": now,
                    "processing_version": max(
                        document.processing_version, document.analysis_version or 0
                    )
                    + 1,
                    "previous_publication": document.publication(),
                }
            )
            self.documents.start(started, document.status)
            document = started
        return {
            "skip": False,
            "token": item.run_token,
            "import_id": item.id,
            "attempt": item.attempt,
            "project_id": item.project_id,
            "document_id": document.id,
            "started_at": document.started_at.isoformat(),
            "execution_name": document.id
            + "-"
            + digest(document.started_at.isoformat().encode())[:16],
        }

    def record_document(self, event: dict) -> dict:
        for _ in range(12):
            _, item = self._current(event, "analyzing")
            if item.attempt != event["attempt"] or event["document_id"] in item.finished_ids:
                return {"recorded": True}
            doc = self.documents.get(item.project_id, event["document_id"])
            complete = bool(doc and doc.status == "analyzed")
            try:
                self.records.put_import(
                    item.model_copy(
                        update={
                            "completed": item.completed + int(complete),
                            "failed": item.failed + int(not complete),
                            "finished_ids": [*item.finished_ids, event["document_id"]],
                        }
                    ),
                    item.version,
                )
                return {"recorded": True}
            except CollectionChanged:
                continue
        raise CollectionChanged("Concurrent completion; retry this event")

    def record_batch(self, event: dict) -> dict:
        _, item = self._current(event, "analyzing")
        if event["cursor"] != item.cursor:
            return {"project_id": item.project_id, "import_id": item.id}
        entries = self.manifest(item)["units"][item.cursor : item.cursor + BATCH]
        pending = [u["document_id"] for u in entries if u["document_id"] not in item.finished_ids]
        completed = sum(
            (d := self.documents.get(item.project_id, id)) is not None and d.status == "analyzed"
            for id in pending
        )
        self.records.put_import(
            item.model_copy(
                update={
                    "cursor": item.cursor + len(entries),
                    "finished_ids": [*item.finished_ids, *pending],
                    "completed": item.completed + completed,
                    "failed": item.failed + len(pending) - completed,
                }
            ),
            item.version,
        )
        return {"project_id": item.project_id, "import_id": item.id}

    def finish(self, event: dict) -> dict:
        head, item = self._current(event)
        if item.phase == "review" and head.active_import == item.id:
            return {"done": True, "documents": len(head.document_ids)}
        if item.phase != "analyzing":
            raise CollectionChanged("Import analysis has ended")
        plan = self.manifest(item)
        if item.cursor < len(plan["units"]):
            raise ValueError("Document batches have not finished")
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
        readings = []

        def read(id):
            doc = current[id]
            analysis = (
                load_analysis(self.files, item.project_id, id, doc.analysis_version)
                if doc.analysis_version
                else None
            )
            if analysis:
                analysis = analysis.model_copy(update={"entities": [], "relations": []})
            return doc, analysis

        with ThreadPoolExecutor(max_workers=8) as pool:
            readings = [(d, a) for d, a in pool.map(read, accepted) if a is not None]
        root = prefix(item.project_id, head.id, item.id)
        groups = proposal_groups(readings)
        self.files.put_json(root + "/proposals.json", json.dumps(groups, ensure_ascii=False))
        summary = {
            "documents": len(accepted),
            "products": dict(Counter(d.source.product for d, _ in readings if d.source)),
            "types": dict(Counter(d.source.document_type for d, _ in readings if d.source)),
            "synthetic": sum(bool(d.source and d.source.synthetic) for d, _ in readings),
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
                }
            ),
            head.version,
        )
        self.records.put_import(item.model_copy(update={"phase": "review"}), item.version)
        if self.changes:
            for change in self.changes.pending(item.project_id):
                if (
                    change.origin.startswith(f"collection:{head.id}:")
                    and change.origin != f"collection:{head.id}:{item.id}"
                ):
                    self.changes.put(change.model_copy(update={"status": "discarded"}))
        return {"done": True, "documents": len(accepted)}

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
        return {"failed": True}

    def visible(self, project: str) -> list[Document]:
        active = {id for head in self.records.list(project) for id in head.document_ids}
        return [d for d in self.documents.list(project) if not d.source or d.id in active]

    def cancel(self, project, id, version):
        _, item = self._current({"project_id": project, "import_id": id})
        if item.version != version or item.phase == "analyzing":
            raise CollectionChanged("An active analysis cannot be cancelled here")
        return self.records.put_import(item.model_copy(update={"phase": "cancelled"}), item.version)

    def propose(self, project, id, version, selections: dict[str, str]) -> list[str]:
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
        groups = json.loads(self.files.get_json(prefix(project, head.id, id) + "/proposals.json"))
        by_id = {g["id"]: g for g in groups}
        if not selections.keys() <= by_id.keys():
            raise ValueError("Unknown proposal group")
        active = self.knowledge.active(project)
        snapshot = load_snapshot(self.artifacts, active) if active else None
        concepts = {c.name for c in snapshot.concepts} if snapshot else set()
        relations = {r.name for r in snapshot.relation_types} if snapshot else set()
        terms = {t.term.casefold(): t for t in snapshot.terms} if snapshot else {}
        chosen = []
        origin = f"collection:{head.id}:{id}"
        for key, alternative in selections.items():
            group = by_id[key]
            option = next((a for a in group["alternatives"] if a["id"] == alternative), None)
            if option is None:
                raise ValueError("Unknown proposal alternative")
            value = option["value"]
            change = None
            if group["kind"] == "concept" and value["name"] not in concepts:
                change = ConceptAdd(
                    name=value["name"],
                    label=value["label"],
                    description=value["description"],
                    source=origin,
                )
            elif group["kind"] == "relation" and value["name"] not in relations:
                change = RelationTypeAdd(
                    relation=RelationType(
                        name=value["name"],
                        label=value["label"],
                        domain=value["domain"],
                        range=value["range"],
                        source=origin,
                    )
                )
            elif group["kind"] == "term":
                name = (
                    f"{group['product']} · {value['term']}" if group["product"] else value["term"]
                )
                previous = terms.get(name.casefold())
                if previous and previous.meaning != value["meaning"]:
                    change = TermUpdate(term=previous.term, meaning=value["meaning"])
                elif previous is None:
                    change = TermAdd(
                        term=TermKnowledge(
                            term=name,
                            meaning=value["meaning"],
                            source=option["evidence"][0],
                            added_by=item.created_by,
                            added_at=item.created_at,
                        )
                    )
            if change:
                chosen.append((change, option["evidence"][:24]))
        existing_sets = [c for c in self.changes.pending(project) if c.origin == origin]
        signatures = {
            json.dumps(c.model_dump(mode="json"), sort_keys=True)
            for record in existing_sets
            for c in record.changes
        }
        chosen = [
            (c, refs)
            for c, refs in chosen
            if json.dumps(c.model_dump(mode="json"), sort_keys=True) not in signatures
        ]
        item = self.records.put_import(
            item.model_copy(
                update={"proposal_lease_until": datetime.now(UTC) + timedelta(seconds=60)}
            ),
            item.version,
        )
        ids = [record.id for record in existing_sets]
        for offset in range(0, len(chosen), 40):
            group = chosen[offset : offset + 40]
            token = digest(
                json.dumps([c.model_dump() for c, _ in group], sort_keys=True, default=str).encode()
            )[:24]
            change_id = "collection-change-" + token
            existing = self.changes.get(project, change_id)
            if existing is not None and existing.status == "discarded":
                change_id += f"-{item.version}"
                existing = self.changes.get(project, change_id)
            if existing is None:
                change = new_change_set(
                    project,
                    [c for c, _ in group],
                    title=f"{head.name} · {offset + 1}-{offset + len(group)}",
                    author=item.created_by,
                    base_version=snapshot.version if snapshot else 0,
                    origin=origin,
                    evidence=list(dict.fromkeys(e for _, refs in group for e in refs)),
                    evidence_by_change={i: refs for i, (_, refs) in enumerate(group)},
                )
                self.changes.put(change.model_copy(update={"id": change_id}))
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

    def table(
        self,
        project,
        import_id,
        path,
        offset=0,
        limit=50,
        group_by="",
        aggregate="rows",
        value_column="",
    ) -> dict:
        item = self.imported(project, import_id)
        plan = self.manifest(item)
        table = next((t for t in plan["tables"] if t["path"] == path), None)
        if table is None:
            raise LookupError("Table not found in this import")
        data = self.files.read(prefix(project, item.collection_id, item.id) + "/raw/" + path)
        if digest(data) != table["sha256"]:
            raise ValueError("Table source changed")
        columns, rows = csv_rows(data)
        if group_by or aggregate != "rows":
            from core.documents.bundle_tables import aggregate_rows

            fields, values = aggregate_rows(
                columns, rows, group_by, "count" if aggregate == "rows" else aggregate, value_column
            )
            return {
                "columns": fields,
                "rows": values[offset : offset + limit],
                "total": len(values),
                "source_rows": len(rows),
                "source_sha256": table["sha256"],
                "synthetic": "synthetic" in path.lower(),
                "operation": aggregate,
                "value_column": value_column,
            }
        return {
            "columns": columns,
            "rows": rows[offset : offset + limit],
            "total": len(rows),
            "source_sha256": table["sha256"],
            "synthetic": "synthetic" in path.lower(),
        }

    def searchable(self, project: str, collection_id: str) -> list[Document]:
        head = self.head(project, collection_id)
        ids = set(head.document_ids)
        if head.pending_import:
            item = self.imported(project, head.pending_import)
            if item.phase in {"analyzing", "review"}:
                ids.update(u["document_id"] for u in self.manifest(item)["units"])
        by_path = {}
        for doc in sorted(self.documents.list(project), key=lambda d: d.uploaded_at):
            if doc.id in ids and doc.status == "analyzed" and doc.source:
                by_path[doc.source.path] = doc
        return list(by_path.values())
