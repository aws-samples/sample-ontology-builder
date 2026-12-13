"""Small, versioned source-graph manifests in the existing project record store."""

import base64
import json
import random
import time
from typing import Any

from application.documents.collection_store import selected_publications
from application.documents.document_store import document_prefix, load_analysis, load_segment
from application.knowledge.expansion_store import ExpansionConflict, ExpansionRepository
from core.documents.model import Document, DocumentAnalysis, DocumentPublication, Segment
from core.documents.source_knowledge import PAGE_SIZE, build
from core.knowledge.proposal_identity import fingerprint

PREFIX = "SOURCE_GRAPH#"


def backoff(attempt: int) -> None:
    time.sleep(random.uniform(0.002, min(0.25, 0.005 * (2 ** min(attempt, 6)))))


def blocked_keys(records: ExpansionRepository, project: str) -> dict[str, set[str]]:
    """Every block record of the project, by prefix (SOURCE_BLOCK#: a document's id;
    SOURCE_UNIT_BLOCK#: its unit), read a page at a time: one listing, not two reads a
    document."""
    blocked: dict[str, set[str]] = {}
    for prefix in ("SOURCE_BLOCK#", "SOURCE_UNIT_BLOCK#"):
        keys: set[str] = set()
        after = ""
        while True:
            rows, following = records.page(project, prefix, 100, after)
            keys.update(row.key.removeprefix(prefix) for row in rows)
            if following is None:
                break
            after = following
        blocked[prefix] = keys
    return blocked


class Blocked:
    """Whether a project's document has its derived claims withheld, as
    SourceKnowledgeStore.blocked says, from one listing of its block records
    (blocked_keys): for listing many documents (list_documents' answer view)."""

    def __init__(self, keys: dict[str, set[str]]) -> None:
        self._documents, self._units = keys["SOURCE_BLOCK#"], keys["SOURCE_UNIT_BLOCK#"]

    def blocked(self, document: Document | None) -> bool | None:
        if document is None:
            return None
        return document.id in self._documents or unit(document) in self._units


def usable_claim_documents(
    records: ExpansionRepository,
    project: str,
    documents: list[Document],
) -> list[Document]:
    """Source search may still read originals; derived RDF must respect rejected extraction."""
    blocked = Blocked(blocked_keys(records, project))
    return [doc for doc in documents if not blocked.blocked(doc)]


def unit(document: Document) -> str:
    source = document.source
    return (
        fingerprint(["collection", source.collection_id, source.path])
        if source
        else fingerprint(["document", document.id])
    )


def published(document: Document) -> DocumentPublication | None:
    """During a retry the previous complete publication is the readable version."""
    return document.previous_publication or document.publication()


class SourceKnowledgeStore:
    def __init__(
        self, records: Any, files: Any, documents: Any, collections: Any, knowledge: Any
    ) -> None:
        self.records, self.files, self.documents = records, files, documents
        self.collections, self.knowledge = collections, knowledge

    def blocking(self, project_id: str) -> Blocked:
        """blocked for many of the project's documents, from one listing."""
        return Blocked(blocked_keys(self.records, project_id))

    def blocked(self, document):
        if document is None:
            return None
        return self.records.get(
            document.project_id, "SOURCE_BLOCK#" + document.id
        ) or self.records.get(document.project_id, "SOURCE_UNIT_BLOCK#" + unit(document))

    def visible(self, document, heads=None, imports=None):
        if document is None or published(document) is None:
            return False
        if not document.source:
            return True
        source = document.source
        head = (
            heads.get(source.collection_id)
            if heads is not None
            else self.collections.get(document.project_id, source.collection_id)
        )
        if head is None:
            return False
        if document.id in {*head.document_ids, *head.retained_document_ids}:
            return True
        if not head.contains_pending(document.id) and head.pending_import != source.import_id:
            return False
        imported = (
            imports.get(head.pending_import)
            if imports is not None
            else self.collections.get_import(document.project_id, head.pending_import)
        )
        return imported is not None and (
            imported.phase in {"analyzing", "review"}
            or (imported.phase == "failed" and not head.active_import)
        )

    def publish(
        self, document: Document, analysis: DocumentAnalysis, segments: list[Segment]
    ) -> dict[str, Any]:
        self._legacy_rejection(document)
        graph = build(document, analysis, segments)
        blocked = self.blocked(document)
        if blocked:
            graph = graph.model_copy(
                update={
                    "nodes": [],
                    "edges": [],
                    "issues": [*graph.issues, "source.legacy_rejection_scope_unknown"],
                    "fingerprint": fingerprint([graph.fingerprint, blocked.revision]),
                }
            )
        current = self.documents.get(document.project_id, document.id)
        publication = published(current) if current else None
        if (
            publication is None
            or publication.analysis_version != analysis.version
            or not self.visible(current)
        ):
            raise ExpansionConflict("Only the complete current document may be indexed")
        existing = self.records.get(document.project_id, PREFIX + unit(document))
        if (
            existing
            and existing.data["document_id"] == document.id
            and existing.data["analysis_version"] == analysis.version
        ):
            if existing.data["fingerprint"] != graph.fingerprint:
                raise ExpansionConflict("The published analysis has different source knowledge")
            self._project(document, analysis, segments)
            return existing.data
        root = (
            f"{document_prefix(document.project_id, document.id)}/source-knowledge/"
            f"v{analysis.version:04d}"
        )
        # Every page is immutable. No current pointer moves until all pages exist.
        pages = []
        nodes = sorted(graph.nodes, key=lambda node: (node.kind != "entity", node.label, node.id))
        locations = {node.id: index // PAGE_SIZE for index, node in enumerate(nodes)}
        neighbors = {}
        for edge in graph.edges:
            for endpoint in (edge.subject, edge.object):
                neighbors.setdefault(endpoint, set()).add(locations[edge.subject])
        for offset in range(0, len(nodes), PAGE_SIZE):
            batch = nodes[offset : offset + PAGE_SIZE]
            ids = {node.id for node in batch}
            edges = [edge for edge in graph.edges if edge.subject in ids]
            key = f"{root}/{offset // PAGE_SIZE:05d}.json"
            self.files.put_json(
                key,
                json.dumps(
                    {
                        "nodes": [node.model_dump(mode="json") for node in batch],
                        "edges": [edge.model_dump(mode="json") for edge in edges],
                    },
                    ensure_ascii=False,
                ),
            )
            pages.append(key)
        metadata = graph.model_dump(mode="json", exclude={"nodes", "edges"})
        self.files.put_json(
            f"{root}/manifest.json",
            json.dumps(
                {
                    **metadata,
                    "pages": pages,
                    "nodes": len(nodes),
                    "edges": len(graph.edges),
                    "locations": locations,
                    "neighbor_pages": {id: sorted(pages) for id, pages in neighbors.items()},
                },
                ensure_ascii=False,
            ),
        )
        entry = {
            **metadata,
            "pages": pages,
            "nodes": len(nodes),
            "edges": len(graph.edges),
            "collection_id": document.source.collection_id if document.source else "",
        }
        key = PREFIX + unit(document)
        for attempt in range(12):
            current = self.documents.get(document.project_id, document.id)
            publication = published(current) if current else None
            if (
                publication is None
                or publication.analysis_version != analysis.version
                or not self.visible(current)
            ):
                raise ExpansionConflict("Only the complete current document may be indexed")
            old = self.records.get(document.project_id, key)
            meta = self.records.get(document.project_id, "SOURCE_GRAPH_META")
            if (
                old
                and old.data.get("fingerprint") == graph.fingerprint
                and old.data.get("analysis_version") == analysis.version
            ):
                self._project(document, analysis, segments)
                return old.data
            # Retain one previous unit pointer while a replacement import is pending.
            previous = None
            if old:
                for candidate in (old.data, old.data.get("previous")):
                    if (
                        candidate
                        and candidate["document_id"] != document.id
                        and self.visible(
                            self.documents.get(document.project_id, candidate["document_id"])
                        )
                    ):
                        previous = candidate
                        break
            updated = {
                **entry,
                "previous": (
                    {k: v for k, v in previous.items() if k != "previous"} if previous else None
                ),
            }
            totals = dict(meta.data if meta else {"documents": 0, "nodes": 0, "edges": 0})
            for count in ("nodes", "edges"):
                totals[count] += entry[count] - (old.data[count] if old else 0)
            totals["documents"] += 0 if old else 1
            try:
                self.records.transact(
                    document.project_id,
                    {
                        key: old.revision if old else None,
                        "SOURCE_GRAPH_META": meta.revision if meta else None,
                    },
                    {key: updated, "SOURCE_GRAPH_META": totals},
                )
                self._project(document, analysis, segments)
                return entry
            except ExpansionConflict:
                backoff(attempt)
                continue
        raise ExpansionConflict("Source graph changed while publishing")

    def _project(self, document, analysis, segments):
        self.index_field_dictionaries(document, analysis.version, segments)
        projection = getattr(self, "project_projection", None)
        if projection is not None:
            projection(document, analysis, segments)

    def index_field_dictionaries(
        self, document: Document, version: int, segments: list[Segment]
    ) -> None:
        from application.documents.field_dictionaries import publish

        publish(self.records, self.files, document, version, segments)

    def prepare_claims(self, document):
        """Preserve legacy rejection scope before another derived index reads it."""
        self._legacy_rejection(document)

    def _legacy_rejection(self, document):
        if self.blocked(document):
            return
        # Content changes create a new document ID; rejection belongs to the source
        # path, not to the bytes of a single reading. Inspect that lineage as well.
        if document.source:
            for previous_id in document.source.previous_document_ids:
                self._legacy_document_rejection(document, previous_id)
                if self.blocked(document):
                    return
        self._legacy_document_rejection(document, document.id)

    def _legacy_document_rejection(self, document, document_id):
        # Historical rejections may predate unit-scoped blocks. Reanalysis cannot
        # bypass them merely because their rejection scope has not been classified.
        prefix = "SOURCE#" + fingerprint(["document", document_id]) + "#"
        after = ""
        seen = set()
        while True:
            rows, following = self.records.page(document.project_id, prefix, 100, after)
            for row in rows:
                candidate_id = row.data.get("candidate_id")
                if not candidate_id or candidate_id in seen:
                    continue
                seen.add(candidate_id)
                candidate = self.records.get(document.project_id, "CANDIDATE#" + candidate_id)
                if candidate is None:
                    self.block(
                        document, "unavailable:" + candidate_id, "source.history_unavailable"
                    )
                    return
                if candidate.data["status"] != "rejected":
                    continue
                decision_id = candidate.data.get("decision_id", "")
                scope = (
                    self.records.get(document.project_id, "REJECTION_SCOPE#" + decision_id)
                    if decision_id
                    else None
                )
                if scope and scope.data.get("scope") == "project":
                    continue
                self.block(
                    document, candidate.data["case_id"], "source.legacy_rejection_scope_unknown"
                )
                return
            if following is None:
                return
            after = following

    def reindex(self, document: Document) -> dict[str, Any]:
        publication = published(document)
        if publication is None:
            return {"status": "not_published"}
        if document.previous_publication:
            document = document.model_copy(
                update={
                    "sha256": publication.sha256,
                    "file_version": publication.file_version,
                    "content_version": publication.content_version,
                    "segments": publication.segments,
                }
            )
        analysis = load_analysis(
            self.files, document.project_id, document.id, publication.analysis_version
        )
        segments = [
            load_segment(
                self.files, document.project_id, document.id, index, publication.content_version
            )
            for index in range(publication.segments)
        ]
        return self.publish(document, analysis, segments)

    def ensure_publication(self, document: Document) -> None:
        publication = published(document)
        if publication is None:
            return
        row = self.records.get(document.project_id, PREFIX + unit(document))
        if (
            row is None
            or row.data["document_id"] != document.id
            or row.data["analysis_version"] != publication.analysis_version
        ):
            self.reindex(document)

    def remove(self, document):
        from application.documents.field_dictionaries import forget

        forget(self.records, document)
        key = PREFIX + unit(document)
        for attempt in range(12):
            old = self.records.get(document.project_id, key)
            if old is None or old.data["document_id"] != document.id:
                return
            meta = self.records.get(document.project_id, "SOURCE_GRAPH_META")
            totals = dict(meta.data if meta else {"documents": 0, "nodes": 0, "edges": 0})
            for count in ("nodes", "edges"):
                totals[count] = max(0, totals[count] - old.data[count])
            totals["documents"] = max(0, totals["documents"] - 1)
            try:
                self.records.transact(
                    document.project_id,
                    {
                        key: old.revision,
                        "SOURCE_GRAPH_META": meta.revision if meta else None,
                    },
                    {"SOURCE_GRAPH_META": totals},
                    {key},
                )
                return
            except ExpansionConflict:
                backoff(attempt)
                continue
        raise ExpansionConflict("Source graph changed while withdrawing")

    def reconcile_collection(self, project, collection):
        """A cancelled replacement restores the previous readable unit, not an empty graph."""
        after = ""
        while True:
            rows, following = self.records.page(project, PREFIX, 100, after)
            for listed in rows:
                if listed.data.get("collection_id") != collection:
                    continue
                for attempt in range(12):
                    row = self.records.get(project, listed.key)
                    if row is None:
                        break
                    document = self.documents.get(project, row.data["document_id"])
                    if self.visible(document):
                        break
                    previous = row.data.get("previous")
                    valid = previous and self.visible(
                        self.documents.get(project, previous["document_id"])
                    )
                    replacement = {**previous, "previous": None} if valid else None
                    meta = self.records.get(project, "SOURCE_GRAPH_META")
                    totals = dict(meta.data if meta else {"documents": 0, "nodes": 0, "edges": 0})
                    for key in ("nodes", "edges"):
                        totals[key] += (replacement[key] if replacement else 0) - row.data[key]
                    totals["documents"] -= 0 if replacement else 1
                    puts = {"SOURCE_GRAPH_META": totals}
                    if replacement:
                        puts[row.key] = replacement
                    try:
                        self.records.transact(
                            project,
                            {
                                row.key: row.revision,
                                "SOURCE_GRAPH_META": meta.revision if meta else None,
                            },
                            puts,
                            None if replacement else {row.key},
                        )
                        break
                    except ExpansionConflict:
                        backoff(attempt)
                        continue
                else:
                    raise ExpansionConflict(
                        "Collection graph changed while restoring its publication"
                    )
            if following is None:
                return
            after = following

    def block(self, document, case_id, reason):
        key = "SOURCE_BLOCK#" + document.id
        unit_key = "SOURCE_UNIT_BLOCK#" + unit(document)
        for attempt in range(12):
            old = self.records.get(document.project_id, key)
            unit_block = self.records.get(document.project_id, unit_key)
            meta = self.records.get(document.project_id, "SOURCE_GRAPH_META")
            graph = self.records.get(document.project_id, PREFIX + unit(document))
            cases = sorted(
                {
                    *(old.data.get("cases", []) if old else []),
                    *(unit_block.data.get("cases", []) if unit_block else []),
                    case_id,
                }
            )
            data = {"cases": cases, "reason": reason}
            matching = graph is not None
            if old and old.data == data and unit_block and unit_block.data == data and not matching:
                return
            totals = dict(meta.data if meta else {"documents": 0, "nodes": 0, "edges": 0})
            expected = {
                key: old.revision if old else None,
                unit_key: unit_block.revision if unit_block else None,
                "SOURCE_GRAPH_META": meta.revision if meta else None,
            }
            if matching:
                expected[graph.key] = graph.revision
                for count in ("nodes", "edges"):
                    totals[count] = max(0, totals[count] - graph.data[count])
                totals["documents"] = max(0, totals["documents"] - 1)
            try:
                self.records.transact(
                    document.project_id,
                    expected,
                    {
                        key: data,
                        unit_key: data,
                        "SOURCE_GRAPH_META": totals,
                    },
                    {graph.key} if matching else None,
                )
                return
            except ExpansionConflict:
                backoff(attempt)
                continue
        raise ExpansionConflict("Source rejection changed while transitioning")

    def revision(self, project):
        meta = self.records.get(project, "SOURCE_GRAPH_META")
        active = self.knowledge.active(project)
        return (
            fingerprint(
                [
                    project,
                    active.version if active else None,
                ]
            ),
            active,
            meta,
        )

    def page(self, project: str, cursor: str = "", document_id: str = "") -> dict[str, Any]:
        revision, active, meta = self.revision(project)
        after, page_number = "", 0
        expected_publication = ""
        selected_unit = ""
        selected_version = None
        if cursor:
            try:
                if len(cursor) > 2500:
                    raise ValueError
                saved = json.loads(base64.urlsafe_b64decode(cursor))
                if (
                    saved["project"] != project
                    or saved["document"] != document_id
                    or saved["revision"] != revision
                ):
                    raise ExpansionConflict("Source graph changed; read its first page again")
                after, page_number = saved["after"], saved["page"]
                expected_publication = saved.get("publication", "")
                selected_unit = saved.get("unit", "")
                selected_version = saved.get("unit_version")
                if selected_unit and not selected_unit.startswith(PREFIX):
                    raise ValueError
                if not isinstance(page_number, int) or page_number < 0:
                    raise ValueError
            except ExpansionConflict:
                raise
            except (ValueError, KeyError, TypeError) as error:
                raise ValueError("Invalid graph cursor") from error
        heads = {head.id: head for head in self.collections.list(project)}
        # Bounded scans allow deletion/withdrawal without reading every document.
        if selected_unit and page_number:
            selected = self.records.get(project, selected_unit)
            if selected:
                entries, following = [selected], selected_unit
            else:
                entries, following = self.records.page(project, PREFIX, 12, selected_unit)
                page_number = 0
        else:
            entries, following = self.records.page(project, PREFIX, 12, after)
        ids = list(
            dict.fromkeys(
                id
                for entry in entries
                for id in (
                    entry.data["document_id"],
                    (entry.data.get("previous") or {}).get("document_id", ""),
                )
                if id
            )
        )
        documents = {doc.id: doc for doc in self.documents.get_many(project, ids)}
        result_nodes, result_edges, source_revisions = [], [], []
        selections: dict[str, set[str]] = {}
        next_after, next_page = following, 0
        for entry in entries:
            candidates = [entry.data, entry.data.get("previous")]
            collection_id = entry.data.get("collection_id", "")
            if collection_id and (head := heads.get(collection_id)):
                if collection_id not in selections:
                    imported = (
                        self.collections.get_import(project, head.pending_import)
                        if head.pending_import
                        else None
                    )
                    selections[collection_id] = selected_publications(head, imported)
                preferred = selections[collection_id]
                candidates.sort(
                    key=lambda value: bool(value and value["document_id"] in preferred),
                    reverse=True,
                )
            data = next(
                (
                    value
                    for value in candidates
                    if value
                    and (not document_id or value["document_id"] == document_id)
                    and self.visible(documents.get(value["document_id"]), heads)
                    and not self.blocked(documents.get(value["document_id"]))
                    and published(documents[value["document_id"]]).analysis_version
                    == value["analysis_version"]
                ),
                None,
            )
            if not data or not data["pages"]:
                after = entry.key
                page_number = 0
                continue
            if page_number and (
                (expected_publication and expected_publication != data["fingerprint"])
                or (selected_version is not None and selected_version != data["analysis_version"])
            ):
                raise ExpansionConflict(
                    "This source publication changed; read its first page again"
                )
            if page_number >= len(data["pages"]):
                raise ValueError("Invalid source graph page")
            content = json.loads(self.files.get_json(data["pages"][page_number]))
            source = {
                key: data[key]
                for key in (
                    "document_id",
                    "analysis_version",
                    "content_version",
                    "source_version",
                    "original_family",
                    "name",
                    "scope",
                    "fingerprint",
                    "coverage",
                )
            }
            current = self.documents.get(project, data["document_id"])
            if (
                not self.visible(current)
                or self.blocked(current)
                or published(current).analysis_version != data["analysis_version"]
            ):
                raise ExpansionConflict("This source became unavailable while reading")
            source_revisions.append(source)
            for node in content["nodes"]:
                result_nodes.append(
                    {
                        **{key: value for key, value in node.items() if key != "evidence"},
                        "source_ref": source["document_id"],
                        "analysis_version": source["analysis_version"],
                        "basis": "source",
                        "page": page_number,
                        "evidence_count": len(node["evidence"]),
                    }
                )
            for edge in content["edges"]:
                result_edges.append(
                    {
                        **{key: value for key, value in edge.items() if key != "evidence"},
                        "source_ref": source["document_id"],
                        "analysis_version": source["analysis_version"],
                        "page": page_number,
                        "evidence_count": len(edge["evidence"]),
                    }
                )
            if page_number + 1 < len(data["pages"]):
                next_after, next_page = after, page_number + 1
            else:
                next_after, next_page = entry.key, 0
                if entry == entries[-1] and following is None:
                    next_after = None
            break
        if self.revision(project)[0] != revision:
            raise ExpansionConflict("Source graph changed while reading")
        following_cursor = (
            base64.urlsafe_b64encode(
                json.dumps(
                    {
                        "project": project,
                        "document": document_id,
                        "revision": revision,
                        "after": next_after,
                        "page": next_page,
                        "publication": source_revisions[-1]["fingerprint"] if next_page else "",
                        "unit": entry.key if next_page else "",
                        "unit_version": source_revisions[-1]["analysis_version"]
                        if next_page
                        else None,
                    }
                ).encode()
            ).decode()
            if next_after is not None
            else None
        )
        return {
            "graph_revision": revision,
            "canonical_version": active.version if active else None,
            "has_usable_knowledge": bool(result_nodes or active),
            "source_revisions": source_revisions,
            "indexed": meta.data if meta else {"documents": 0, "nodes": 0, "edges": 0},
            "nodes": result_nodes,
            "edges": result_edges,
            "next": following_cursor,
        }

    def evidence(self, project, document_id, version, page, node_id):
        document = self.documents.get(project, document_id)
        if not self.visible(document) or published(document).analysis_version != version:
            raise LookupError("Source publication is no longer available")
        if self.blocked(document):
            raise LookupError("Source extraction needs its prior rejection clarified")
        key = (
            f"{document_prefix(project, document_id)}/source-knowledge/"
            f"v{version:04d}/{page:05d}.json"
        )
        data = json.loads(self.files.get_json(key))
        entry = next(
            (item for item in [*data["nodes"], *data["edges"]] if item["id"] == node_id), None
        )
        if entry is None:
            raise LookupError("Source claim not found")
        return {
            "document_id": document_id,
            "analysis_version": version,
            "content_version": published(document).content_version,
            "evidence": entry["evidence"],
        }

    def neighbors(self, project, document_id, version, node_id):
        document = self.documents.get(project, document_id)
        if not self.visible(document) or published(document).analysis_version != version:
            raise LookupError("Source publication is no longer available")
        if self.blocked(document):
            raise LookupError("Source extraction needs its prior rejection clarified")
        root = f"{document_prefix(project, document_id)}/source-knowledge/v{version:04d}"
        manifest = json.loads(self.files.get_json(root + "/manifest.json"))
        if node_id not in manifest["locations"]:
            raise LookupError("Source node not found")
        pages = manifest["neighbor_pages"].get(node_id, [])
        # Neighbor expansion never downloads an entire large document graph.
        requested = pages[:8]
        contents = [json.loads(self.files.get_json(manifest["pages"][page])) for page in requested]
        edges = [
            edge
            for content in contents
            for edge in content["edges"]
            if node_id in (edge["subject"], edge["object"])
        ][:40]
        ids = {id for edge in edges for id in (edge["subject"], edge["object"])}
        other_pages = sorted({manifest["locations"][id] for id in ids})
        source = {
            key: manifest[key]
            for key in (
                "document_id",
                "analysis_version",
                "content_version",
                "source_version",
                "original_family",
                "name",
                "scope",
                "fingerprint",
                "coverage",
            )
        }
        nodes = []
        for page in other_pages:
            content = json.loads(self.files.get_json(manifest["pages"][page]))
            nodes.extend(
                {
                    **{key: value for key, value in node.items() if key != "evidence"},
                    "source_ref": source["document_id"],
                    "analysis_version": source["analysis_version"],
                    "basis": "source",
                    "page": page,
                    "evidence_count": len(node["evidence"]),
                }
                for node in content["nodes"]
                if node["id"] in ids
            )
        return {
            "nodes": nodes,
            "edges": [
                {
                    **{key: value for key, value in edge.items() if key != "evidence"},
                    "source_ref": source["document_id"],
                    "analysis_version": source["analysis_version"],
                    "page": manifest["locations"][edge["subject"]],
                    "evidence_count": len(edge["evidence"]),
                }
                for edge in edges
            ],
            "more": len(pages) > len(requested) or len(edges) == 40,
            "source_revisions": [source],
        }
