"""Shared graph projection, pinned exploration and current authorization.

Outputs are immutable artifacts. Heads identify a source publication, not a mutable
source-unit winner, so A -> B -> A can reuse A without depending on creation time.
"""

import json
import threading
from collections import Counter, OrderedDict
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import uuid4

from application.documents.document_store import load_analysis, load_segment
from application.documents.source_knowledge import usable_claim_documents
from application.knowledge.knowledge_store import load_snapshot
from application.knowledge.project_graph_mapping import validated
from application.knowledge.project_graph_store import GraphChanged
from application.projects.access import Role, reads_within, require
from application.projects.source_context_objects import load_revisions, material_key, missing
from core.knowledge.model import STORED, KnowledgeSnapshot
from core.knowledge.proposal_identity import fingerprint
from core.project_graph.connections import connections
from core.project_graph.index import (
    decode_overview,
    encode_overview,
    may_contain,
    membership,
    searchable,
)
from core.project_graph.model import CLASSIFICATION, FORMAT, LINKING, GraphBasis, GraphFragment
from core.project_graph.projection import document_unit, snapshot_projection, source_projection
from core.project_graph.structure import structured
from core.project_graph.view import authorized, neighbors, ranked, search
from core.query.firewall import EVERYTHING, visible
from core.source_context.model import Material
from core.source_context.project import located_context


def publication_unit(document):
    return f"{document_unit(document)}:{document.id}:v{document.analysis_version}"


class ProjectGraph:
    def __init__(
        self,
        *,
        repository: Any,
        source_store: Any,
        visible_documents: Any,
        artifacts: Any,
        knowledge: Any,
        records: Any,
        changes: Any,
        access: Any,
        capture: Any,
        context: Any = None,
    ) -> None:
        self.repository, self.source = repository, source_store
        self.documents, self.artifacts, self.knowledge = visible_documents, artifacts, knowledge
        self.records, self.changes, self.access = records, changes, access
        self.capture, self.context = capture, context
        self._cache = OrderedDict()
        self._links_cache = OrderedDict()
        self._lock = threading.RLock()

    def _load(self, key):
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
        content = self.artifacts.get_json(key)
        with self._lock:
            self._cache[key] = content
            while len(self._cache) > 256:
                self._cache.popitem(last=False)
        return content

    def _mappings(self, project, document):
        after, result, rows = "", [], []
        lineage = {document.id, *(document.source.previous_document_ids if document.source else [])}
        while True:
            page, following = self.records.page(project, "SOURCE_MAPPING#", 100, after)
            for row in page:
                if row.data["document_id"] not in lineage:
                    continue
                change = self.changes.get(project, row.data["change_id"]) if self.changes else None
                if change and change.status == "applied":
                    rows.append(row)
                    result.append({**row.data, "revision": row.revision})
            if following is None:
                return result, rows
            after = following

    def refresh(
        self,
        project: str,
        *,
        limit: int = 8,
        offset: int = 0,
        document_ids=None,
        published_input=None,
        batch="",
    ):
        """A bounded batch, callable by publication workers or an explicit index rebuild.

        This never queues document analysis, changes a snapshot or creates a review.
        """
        active = self.knowledge.active(project)
        snapshot = load_snapshot(self.artifacts, active) if active else None
        batch_size = min(max(limit, 1), 16)
        if batch:
            if len(batch) != 64 or any(c not in "0123456789abcdef" for c in batch):
                raise ValueError("Invalid projection batch")
            listed = json.loads(
                self._load(f"projects/{project}/project-graph/batches/{batch}.json")
            )
            if listed["project"] != project:
                raise ValueError("Projection batch belongs to another project")
            document_ids = listed["documents"][offset : offset + batch_size]
        documents = sorted(
            (
                d
                for d in usable_claim_documents(
                    self.records,
                    project,
                    (
                        self.documents.get_many(project, document_ids)
                        if document_ids is not None
                        else self.documents.list(project)
                    ),
                )
                if d.analysis_version is not None
            ),
            key=lambda d: (document_unit(d), d.id),
        )
        if not batch and document_ids is None:
            listed = {"project": project, "documents": [d.id for d in documents]}
            batch = fingerprint(listed)
            self.artifacts.put_json(
                f"projects/{project}/project-graph/batches/{batch}.json",
                json.dumps(listed, ensure_ascii=False),
            )
            total = len(documents)
            selected = documents[offset : offset + batch_size]
            consumed = len(selected)
        elif batch:
            total = len(listed["documents"])
            selected = documents
            consumed = len(document_ids)
        else:
            total = len(documents)
            selected = documents[offset : offset + batch_size]
            consumed = len(selected)
        revisions = load_revisions(self.artifacts, snapshot) if snapshot else []
        bindings = [b for r in revisions for b in located_context(snapshot, r.context).bindings]
        materials = {ref.document_id: ref for r in revisions for ref in r.context.materials}
        if self.context:
            for draft in self.context.list(project):
                for ref in draft.material_refs:
                    materials.setdefault(ref.document_id, ref)
        completed, reused = 0, 0
        compiled = []
        imports = {}
        for document in selected:
            self.source.prepare_claims(document)
            if self.source.blocked(document):
                continue
            source_type = "document"
            if document.source:
                import_id = document.source.import_id
                if import_id not in imports:
                    imports[import_id] = self.source.collections.get_import(project, import_id)
                imported = imports[import_id]
                if imported and imported.origin == "web":
                    source_type = "web"
            mappings, rows = self._mappings(project, document)
            guards = self.capture(document, active, rows)
            identity = fingerprint(
                [
                    FORMAT,
                    CLASSIFICATION,
                    LINKING,
                    source_type,
                    document.model_dump(
                        mode="json",
                        include={
                            "id",
                            "project_id",
                            "sha256",
                            "analysis_version",
                            "content_version",
                            "source",
                        },
                    ),
                    active.version if active else None,
                    [(row.key, row.revision) for row in rows],
                ]
            )
            unit = publication_unit(document)
            kept = self.repository.get(project, unit)
            if kept and kept.input == identity:
                reused += 1
                continue
            ticket = self.repository.claim(project, unit, identity, uuid4().hex, guards)
            if published_input and published_input[0].id == document.id:
                _, analysis, segments = published_input
            else:
                analysis = load_analysis(
                    self.source.files, project, document.id, document.analysis_version
                )
                segments = [
                    load_segment(
                        self.source.files, project, document.id, i, document.content_version
                    )
                    for i in range(document.segments)
                ]
            declared = []
            ref = materials.get(document.id)
            if ref and ref.analysis_version == document.analysis_version:
                try:
                    declared.append(
                        Material.model_validate_json(
                            self.source.files.get_json(material_key(project, ref)),
                        )
                    )
                except Exception as error:
                    if not missing(error):
                        raise
            graph = structured(
                source_projection(document, analysis, segments, source_type=source_type),
                segments,
                tuple(declared),
            )
            fragments = [graph]
            if snapshot:
                fragments.append(
                    connections(
                        graph,
                        snapshot,
                        analysis,
                        bindings=bindings,
                        reviewed_mappings=validated(
                            self.source.files, project, document, graph, mappings
                        ),
                    )
                )
            body = json.dumps(
                {
                    "project": project,
                    "unit": document_unit(document),
                    "document": document.id,
                    "analysis_version": document.analysis_version,
                    "knowledge_version": active.version if active else None,
                    "fragments": [f.model_dump(mode="json") for f in fragments],
                },
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            key = f"projects/{project}/project-graph/fragments/{fingerprint(body)}.json"
            self.artifacts.put_json(key, body)
            summary = encode_overview(fragments)
            summary_ref = ""
            if len(summary.encode()) > 64_000:
                summary_ref = (
                    f"projects/{project}/project-graph/overviews/{fingerprint(summary)}.json"
                )
                self.artifacts.put_json(summary_ref, summary)
                summary = ""
            compiled.append(
                {
                    "ticket": ticket,
                    "artifact": key,
                    "metadata": {
                        "document_id": document.id,
                        "knowledge_version": active.version if active else None,
                        "overview": summary,
                        "overview_ref": summary_ref,
                        "lookup": membership(
                            {
                                *(n.id for f in fragments for n in f.nodes),
                                *(
                                    endpoint
                                    for f in fragments
                                    for e in f.links
                                    for endpoint in (e.subject, e.object)
                                ),
                            }
                        ),
                    },
                    "search": {
                        "project": project,
                        "document": document.id,
                        "knowledge_version": active.version if active else None,
                        "fragments": searchable(fragments),
                    },
                }
            )
            completed += 1
        if compiled:
            search_body = json.dumps(
                {item["ticket"].unit: item["search"] for item in compiled},
                ensure_ascii=False,
                separators=(",", ":"),
            )
            search_ref = f"projects/{project}/project-graph/search/{fingerprint(search_body)}.json"
            self.artifacts.put_json(search_ref, search_body)
            for item in compiled:
                self.repository.publish(
                    item["ticket"],
                    item["artifact"],
                    **item["metadata"],
                    search_ref=search_ref,
                )
        return {
            "completed": completed,
            "reused": reused,
            "total": total,
            "next": offset + consumed if offset + consumed < total else None,
            "batch": batch,
            "model_calls": 0,
            "analysis_jobs": 0,
        }

    def manifest(
        self, project: str, documents, permission: str, heads=None
    ) -> tuple[GraphBasis, dict]:
        active = self.knowledge.active(project)
        snapshot_ref = ""
        if active:
            snapshot_body = load_snapshot(self.artifacts, active).model_dump_json()
            snapshot_ref = (
                f"projects/{project}/project-graph/snapshots/{fingerprint(snapshot_body)}.json"
            )
            with self._lock:
                cached = snapshot_ref in self._cache
            if not cached:
                self.artifacts.put_json(snapshot_ref, snapshot_body)
                with self._lock:
                    self._cache[snapshot_ref] = snapshot_body
        # Store only selected publication heads. Old artifacts remain addressable by
        # a pinned manifest; current deletion/permissions are checked on every read.
        documents = {publication_unit(d): d for d in documents if d.analysis_version is not None}
        heads = [
            h
            for h in (heads if heads is not None else self.repository.heads(project))
            if h.unit in documents
        ]
        entries = [
            {
                "unit": h.unit,
                "artifact": h.artifact,
                "input": h.input,
                "document": documents[h.unit].id,
                "analysis_version": documents[h.unit].analysis_version,
                "overview": h.overview,
                "overview_ref": h.overview_ref,
                "lookup": h.lookup,
                "search_ref": h.search_ref,
                "knowledge_version": h.knowledge_version,
            }
            for h in heads
        ]
        body = {
            "project": project,
            "permission": permission,
            "knowledge_version": active.version if active else None,
            "snapshot_ref": snapshot_ref,
            "entries": entries,
            "expected_documents": len(documents),
        }
        revision = fingerprint(body)
        key = self._manifest_key(project, revision)
        self.artifacts.put_json(key, json.dumps(body, ensure_ascii=False, sort_keys=True))
        return GraphBasis(
            project_id=project,
            knowledge_version=body["knowledge_version"],
            manifest=revision,
            linking_revision=fingerprint(entries),
        ), body

    @staticmethod
    def _manifest_key(project, revision):
        if len(revision) != 64 or any(c not in "0123456789abcdef" for c in revision):
            raise ValueError("Invalid graph manifest")
        return f"projects/{project}/project-graph/manifests/{revision}.json"

    @staticmethod
    def _permission(user, scope, grants):
        return fingerprint(
            [
                user,
                None if scope.tables is None else sorted(scope.tables),
                sorted(scope.denied_columns),
                sorted(scope.no_star),
                sorted(key for key, grant in grants.items() if user in grant.readers),
            ]
        )

    def _protection(self, project):
        values = []
        for prefix in ("SOURCE_BLOCK#", "SOURCE_UNIT_BLOCK#", "SOURCE_MAPPING#"):
            after = ""
            while True:
                rows, following = self.records.page(project, prefix, 100, after)
                values.extend((row.key, row.revision) for row in rows)
                if following is None:
                    break
                after = following
        return fingerprint(values)

    def _relinked(self, project, entry, snapshot, snapshot_ref, document, bindings, mappings):
        key = fingerprint([LINKING, entry["artifact"], snapshot_ref, mappings])
        with self._lock:
            if key in self._links_cache:
                self._links_cache.move_to_end(key)
                return self._links_cache[key]
        full = json.loads(self._load(entry["artifact"]))
        source = next(
            GraphFragment.model_validate(value)
            for value in full["fragments"]
            if not value["unit"].startswith("links:")
        )
        version = (
            next(n for n in source.nodes if n.kind == "document").provenance[0].analysis_version
        )
        analysis = load_analysis(self.source.files, project, document.id, version)
        linked = connections(
            source,
            snapshot,
            analysis,
            bindings=bindings,
            reviewed_mappings=validated(self.source.files, project, document, source, mappings),
        )
        with self._lock:
            self._links_cache[key] = linked
            while len(self._links_cache) > 32:
                self._links_cache.popitem(last=False)
        return linked

    def read(
        self,
        project,
        user,
        *,
        manifest="",
        query="",
        kind="",
        node="",
        offset=0,
        limit=60,
        scope=None,
        origin="",
        perspective="business",
        _attempt=0,
    ):
        require(self.access.projects, project, user, Role.VIEWER)
        epoch = self.knowledge.source_revision(project)
        protection = self._protection(project)
        heads = self.repository.heads(project)
        head_ids = [
            h.document_id or (h.unit.rsplit(":", 2)[1] if h.unit.count(":") >= 2 else "")
            for h in heads
        ]
        current_documents = (
            self.documents.list(
                project,
                candidates=self.source.documents.get_many(project, [id for id in head_ids if id]),
            )
            if heads
            else self.documents.list(project)
        )
        actual_scope = self.access.projects.scope_of(project, user)
        scope = scope if scope is not None else actual_scope
        requested_scope = scope
        grants = self.access.grants(project)
        authorization = self._permission(user, actual_scope, grants)
        permission = fingerprint([authorization, self._permission(user, scope, {})])
        if manifest:
            body = json.loads(self._load(self._manifest_key(project, manifest)))
            if body["project"] != project:
                raise LookupError("Graph not found")
            if body.get("permission") != permission:
                raise GraphChanged("Graph cursor belongs to a different authorization scope")
            basis = GraphBasis(
                project_id=project,
                knowledge_version=body["knowledge_version"],
                manifest=manifest,
                linking_revision=fingerprint(body["entries"]),
            )
        else:
            basis, body = self.manifest(
                project,
                [
                    d
                    for d in usable_claim_documents(self.records, project, current_documents)
                    if self.access.allows(project, user, d, grants)
                ],
                permission,
                heads,
            )
        current_units = {document_unit(d) for d in current_documents}
        current_ids = {d.id for d in current_documents}
        # Replaced publications remain readable through their fixed manifest while
        # the source unit still exists. Explicit deletion of the old original wins.
        historical = self.source.documents.get_many(
            project,
            [e["document"] for e in body["entries"]],
        )
        imports = {}

        def available(document):
            if document_unit(document) not in current_units:
                return False
            if document.id in current_ids or not document.source:
                return True
            imported = document.source.import_id
            if imported not in imports:
                imports[imported] = self.source.collections.get_import(project, imported)
            value = imports[imported]
            # Current selection outranks creation history. A cancelled/failed
            # replacement that is not selected cannot survive via a pinned view.
            return value is not None and value.phase == "review"

        current = {
            d.id: d
            for d in usable_claim_documents(
                self.records,
                project,
                historical,
            )
            if available(d)
        }
        allowed_documents = {
            id for id, d in current.items() if self.access.allows(project, user, d, grants)
        }
        units = {id: document_unit(document) for id, document in current.items()}
        snapshot = None
        context_bindings = {}
        source_mappings = {}
        if basis.knowledge_version is not None:
            if not body.get("snapshot_ref"):
                raise GraphChanged("This graph needs an immutable snapshot reference")
            snapshot = KnowledgeSnapshot.model_validate_json(
                self._load(body["snapshot_ref"]), context=STORED
            )
            if snapshot.project_id != project or snapshot.version != basis.knowledge_version:
                raise ValueError("Graph snapshot does not match its manifest")
            for revision in load_revisions(self.artifacts, snapshot):
                for binding in located_context(snapshot, revision.context).bindings:
                    context_bindings.setdefault(binding.claim.citation.document_id, []).append(
                        binding
                    )
            after = ""
            lineage = {}
            for document in current.values():
                for id in {
                    document.id,
                    *(document.source.previous_document_ids if document.source else []),
                }:
                    lineage.setdefault(id, []).append(document.id)
            while True:
                rows, following = self.records.page(project, "SOURCE_MAPPING#", 100, after)
                for row in rows:
                    document_ids = lineage.get(row.data["document_id"], [])
                    if not document_ids:
                        continue
                    change = (
                        self.changes.get(project, row.data["change_id"]) if self.changes else None
                    )
                    if change and change.status == "applied":
                        for document_id in document_ids:
                            source_mappings.setdefault(document_id, []).append(
                                {**row.data, "revision": row.revision}
                            )
                if following is None:
                    break
                after = following
        fragments = []
        if body["entries"]:
            selected_entries = [e for e in body["entries"] if e["document"] in allowed_documents]
            if node:
                selected_entries = [
                    e
                    for e in selected_entries
                    if (
                        e.get("knowledge_version") != basis.knowledge_version
                        or e["document"] in context_bindings
                        or may_contain(e.get("lookup", ""), node)
                    )
                ]
            search_cache = {}
            if (query or kind) and not node:
                refs = sorted(
                    {e.get("search_ref") for e in selected_entries if e.get("search_ref")}
                )
                if refs:
                    with ThreadPoolExecutor(max_workers=min(8, len(refs))) as pool:
                        search_cache = dict(
                            zip(
                                refs,
                                pool.map(lambda ref: json.loads(self._load(ref)), refs),
                                strict=True,
                            )
                        )

            def content(entry):
                if node:
                    return json.loads(self._load(entry["artifact"]))
                if query or kind:
                    indexed = search_cache.get(entry.get("search_ref", ""), {}).get(entry["unit"])
                    if indexed:
                        return indexed
                elif entry.get("overview") or entry.get("overview_ref"):
                    return {
                        "project": project,
                        "document": entry["document"],
                        "knowledge_version": entry.get("knowledge_version"),
                        "fragments": decode_overview(
                            entry.get("overview") or self._load(entry["overview_ref"])
                        ),
                    }
                return json.loads(self._load(entry["artifact"]))

            with ThreadPoolExecutor(max_workers=min(8, max(1, len(selected_entries)))) as pool:
                outputs = list(pool.map(content, selected_entries))
            for entry, output in zip(selected_entries, outputs, strict=True):
                if output["project"] != project:
                    raise ValueError("Projection belongs to another project")
                if output["document"] not in allowed_documents:
                    continue
                source_values = [
                    value for value in output["fragments"] if not value["unit"].startswith("links:")
                ]
                if snapshot is None and query and not node:
                    # All permissions are checked before matching source text. Avoid
                    # constructing every entity/attribute merely to return a page of matches.
                    words = query.casefold().split()
                    narrowed = []
                    for value in source_values:
                        eligible = [
                            item
                            for item in value["nodes"]
                            if all(
                                p["kind"] == "source"
                                and p["document_id"] in allowed_documents
                                and p["analysis_version"]
                                <= (current[p["document_id"]].analysis_version or 0)
                                and p["source_unit"] == units[p["document_id"]]
                                for p in item["provenance"]
                            )
                            and (
                                scope == EVERYTHING
                                or (
                                    not item["properties"].get("requires_whole_data")
                                    and (
                                        item["kind"] == "document"
                                        or item["classification_version"] == CLASSIFICATION
                                    )
                                )
                            )
                        ]
                        matching = [
                            item
                            for item in eligible
                            if item["kind"] == "document"
                            or (
                                (not kind or kind == "all" or item["kind"] == kind)
                                and all(
                                    word in f"{item['label']} {item['description']}".casefold()
                                    for word in words
                                )
                            )
                        ]
                        ids = {item["id"] for item in matching}
                        narrowed.append(
                            {
                                **value,
                                "nodes": matching,
                                "links": [
                                    e
                                    for e in value["links"]
                                    if e["subject"] in ids and e["object"] in ids
                                ],
                            }
                        )
                    source_values = narrowed
                source_fragments = [GraphFragment.model_validate(value) for value in source_values]
                links = [
                    value for value in output["fragments"] if value["unit"].startswith("links:")
                ]
                fragments.extend(source_fragments)
                if snapshot is not None:
                    document = current[output["document"]]
                    mappings = source_mappings.get(document.id, [])
                    bindings = context_bindings.get(document.id, [])
                    if bindings or mappings or any(value["links"] for value in links):
                        fragments.append(
                            self._relinked(
                                project,
                                entry,
                                snapshot,
                                body["snapshot_ref"],
                                document,
                                bindings,
                                mappings,
                            )
                        )
        if basis.knowledge_version is not None:
            version = self.knowledge.get(project, basis.knowledge_version)
            if version is None:
                raise LookupError("Graph knowledge version is no longer available")
            scope = scope.translated(snapshot.table_aliases)
            permitted_snapshot = visible(snapshot, scope)
            allowed_tables = {t.id for t in permitted_snapshot.tables}
            # Preserve dependencies of the original concept's label. Generating
            # from a scope-trimmed concept would incorrectly relabel mixed facts as
            # if they had always depended only on the remaining permitted table.
            projected = snapshot_projection(snapshot)
            if scope != EVERYTHING:
                permitted = snapshot_projection(permitted_snapshot)
                permitted_ids = {n.id for n in permitted.nodes}
                permitted_links = {e.id for e in permitted.links}
                sanitized = []
                for item in projected.nodes:
                    if item.id not in permitted_ids:
                        continue
                    updates = {"description": ""}
                    if item.kind == "table":
                        updates["label"] = item.properties["table"]
                    elif item.kind == "column":
                        updates["label"] = item.properties["name"]
                    item = item.model_copy(update=updates)
                    sanitized.append(item)
                projected = projected.model_copy(
                    update={
                        "nodes": tuple(sanitized),
                        "links": tuple(e for e in projected.links if e.id in permitted_links),
                    }
                )
            fragments.append(projected)
        else:
            allowed_tables = set()

        def permits(proof):
            if proof.kind == "source":
                doc = current.get(proof.document_id)
                return (
                    proof.document_id in allowed_documents
                    and doc is not None
                    and proof.source_unit == units[proof.document_id]
                    and proof.analysis_version <= (doc.analysis_version or 0)
                )
            if proof.knowledge_version != basis.knowledge_version:
                return False
            if not proof.tables:
                return scope == EVERYTHING
            if not set(proof.tables) <= allowed_tables:
                return False
            return reads_within(
                scope,
                proof.tables,
                [
                    column.split(".", 1)[1]
                    if column.startswith("table_")
                    else column.rsplit(".", 1)[-1]
                    for column in proof.columns
                ],
            )

        if origin:
            fragments = [
                fragment.model_copy(
                    update={"nodes": tuple(n for n in fragment.nodes if n.source_type == origin)}
                )
                for fragment in fragments
            ]
        if scope != EVERYTHING:
            fragments = [
                fragment.model_copy(
                    update={
                        "nodes": tuple(
                            n
                            for n in fragment.nodes
                            if not n.properties.get("requires_whole_data")
                            and (
                                n.kind == "document"
                                or n.classification_version == CLASSIFICATION
                                or not any(p.kind == "source" for p in n.provenance)
                            )
                        ),
                        "links": tuple(e for e in fragment.links if not e.requires_whole_data),
                    }
                )
                for fragment in fragments
            ]
        view = authorized(fragments, permits, project=project)
        starts = (
            {"table", "declared_table", "code_set"}
            if perspective == "data"
            else {"api_service", "api_operation"}
            if perspective == "api"
            else None
        )
        ranking = ranked(view, starts=starts)
        if node:
            ids, edges = neighbors(view, node)
        elif query or kind:
            ids = search(
                view, query, kinds=frozenset({kind}) if kind and kind != "all" else frozenset()
            )
            edges = list(view.links)
        else:
            ids, edges = [r["id"] for r in ranking], list(view.links)
        total = len(ids)
        selected = ids[max(0, offset) : max(0, offset) + min(max(limit, 1), 100)]
        selected_ids = set(selected)
        context_ids = sorted(
            {
                endpoint
                for edge in edges
                if edge.judgment == "confirmed"
                and (edge.subject in selected_ids or edge.object in selected_ids)
                for endpoint in (edge.subject, edge.object)
                if endpoint not in selected_ids
                and view.nodes[endpoint].kind in {"document", "table"}
            }
        )[:100]
        related_tables = {
            id for id in [*selected_ids, *context_ids] if view.nodes[id].kind == "table"
        }
        context_ids = list(
            dict.fromkeys(
                [
                    *context_ids,
                    *(
                        edge.subject
                        for edge in view.links
                        if edge.judgment == "confirmed"
                        and edge.kind == "explains"
                        and edge.object in related_tables
                        and view.nodes[edge.subject].kind == "document"
                        and edge.subject not in selected_ids
                    ),
                ]
            )
        )[:100]
        shown_ids = selected_ids | set(context_ids)
        result = {
            "basis": {**basis.model_dump(mode="json"), "graph_revision": basis.revision},
            "filters": {"origin": origin, "perspective": perspective, "kind": kind, "query": query},
            "nodes": [view.nodes[id].model_dump(mode="json") for id in selected],
            "context": [view.nodes[id].model_dump(mode="json") for id in context_ids],
            "identity_conflicts": [id for id in view.conflicted_identities if id in shown_ids],
            "links": [
                e.model_dump(mode="json", exclude={"supports"})
                for e in view.links
                if e.subject in shown_ids and e.object in shown_ids
            ],
            "counts": dict(Counter(n.kind for n in view.nodes.values())),
            "ranking": [r for r in ranking if r["id"] in selected_ids],
            "total": total,
            "next": offset + len(selected) if offset + len(selected) < total else None,
            "representatives": {
                id: list(members)
                for id, members in view.representatives.items()
                if id in selected_ids and len(members) > 1
            },
        }
        # Node summaries carry evidence locators, not unbounded source text. Detail
        # reads return the exact pinned evidence and undergo this same current gate.
        if not node:
            for item in [*result["nodes"], *result["context"]]:
                item["provenance"] = self._brief_provenance(item["provenance"])
            # The map needs endpoints and relation types. Exact proofs, scopes and
            # decision history are read when opening a node, from this same manifest.
            result["links"] = [
                {key: edge[key] for key in ("id", "subject", "object", "kind", "label", "judgment")}
                for edge in result["links"]
            ]
        require(self.access.projects, project, user, Role.VIEWER)
        latest_permission = self._permission(
            user,
            self.access.projects.scope_of(project, user),
            self.access.grants(project),
        )
        if latest_permission != authorization:
            raise GraphChanged("Graph access changed while reading")
        if epoch != self.knowledge.source_revision(project) or protection != self._protection(
            project
        ):
            if _attempt >= 2:
                raise GraphChanged("Source availability changed while reading")
            return self.read(
                project,
                user,
                manifest=basis.manifest,
                query=query,
                kind=kind,
                node=node,
                offset=offset,
                limit=limit,
                origin=origin,
                perspective=perspective,
                scope=requested_scope,
                _attempt=_attempt + 1,
            )
        return result

    @staticmethod
    def _brief_provenance(proofs):
        keys = {
            "kind",
            "document_id",
            "source_unit",
            "analysis_version",
            "content_version",
            "knowledge_version",
            "content_hash",
        }
        distinct = {}
        for proof in proofs:
            item = {key: value for key, value in proof.items() if key in keys}
            distinct[json.dumps(item, sort_keys=True)] = item
        return list(distinct.values())
