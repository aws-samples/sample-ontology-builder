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

from application.documents.document_store import load_analysis, load_header_roles, load_segment
from application.documents.entity_links import load_links
from application.documents.source_knowledge import usable_claim_documents
from application.knowledge.knowledge_store import load_snapshot
from application.knowledge.project_graph_mapping import validated
from application.knowledge.project_graph_store import GraphChanged
from application.knowledge.views import view_of
from application.projects.access import Role, reads_within, require
from application.projects.source_context_objects import load_revisions, material_key, missing
from core.documents.resolve import normalized
from core.knowledge.model import STORED, KnowledgeSnapshot
from core.knowledge.proposal_identity import fingerprint
from core.project_graph.connection_index import INLINE_BYTES as CONNECTIONS_INLINE
from core.project_graph.connection_index import connection_fragments, owned_ids, related
from core.project_graph.connection_index import decode as decode_connections
from core.project_graph.connection_index import encode as encode_connections
from core.project_graph.connection_index import keys as connection_keys
from core.project_graph.connections import JUDGED, connections
from core.project_graph.document_links import (
    document_connections,
    documents_about,
    is_data,
    own_nodes,
)
from core.project_graph.document_map import document_map
from core.project_graph.index import (
    SEARCH_INDEX,
    decode_overview,
    encode_overview,
    finds_any,
    found_in,
    may_contain,
    membership,
    query_words,
    search_index,
    searchable,
)
from core.project_graph.model import (
    CLASSIFICATION,
    FORMAT,
    LINKING,
    GraphBasis,
    GraphFragment,
    NodeObservation,
    graph_id,
)
from core.project_graph.namesakes import (
    NAMESAKE_BASES,
    IdentityDecision,
    names_of,
    namesake_of,
    pair,
    term_of,
)
from core.project_graph.projection import document_unit, snapshot_projection, source_projection
from core.project_graph.structure import structured
from core.project_graph.view import authorized, neighbors, ranked, search
from core.query.firewall import EVERYTHING
from core.query.row_scope import rows_stored
from core.source_context.model import Material
from core.source_context.project import located_context

# Editors' decisions on documents' namesakes, one record a pair (identity_decisions).
IDENTITY_PREFIX = "ENTITY_IDENTITY#"


def publication_unit(document: Any) -> str:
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
        # Told when a refresh publishes (the runtime wires the live readers' notice).
        self.on_published = None
        self._cache = OrderedDict()
        self._links_cache = OrderedDict()
        self._snapshots = OrderedDict()
        self._projections = OrderedDict()
        self._snapshot_models = OrderedDict()
        self._gathered = OrderedDict()
        # Parsed search indexes by search artifact: small (a node's kind and words), and
        # every query read needs all of them, so they are kept apart from the artifacts'.
        self._search_indexes = OrderedDict()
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

    def _put_once(self, key, body):
        try:
            current = self._load(key)
        except Exception as error:
            if not missing(error):
                raise
            self.artifacts.put_json(key, body)
        else:
            if current != body:
                raise ValueError("Immutable graph content changed")
        with self._lock:
            self._cache[key] = body
            while len(self._cache) > 256:
                self._cache.popitem(last=False)

    @staticmethod
    def _snapshot_key(active):
        """A published knowledge version's key (for the cache) and its locator's path."""
        key = (
            active.project_id,
            active.version,
            active.snapshot_key,
            fingerprint(active.model_dump(mode="json")),
        )
        locator = (
            f"projects/{active.project_id}/project-graph/manifests/snapshots/"
            f"{fingerprint(key)}.json"
        )
        return key, locator

    def _snapshot(self, active):
        key, locator = self._snapshot_key(active)
        with self._lock:
            if key in self._snapshots:
                return self._snapshots[key]
        try:
            saved = json.loads(self._load(locator))
            ref = saved["ref"]
            expected_prefix = f"projects/{active.project_id}/project-graph/snapshots/"
            if not isinstance(ref, str) or not ref.startswith(expected_prefix):
                raise ValueError("Snapshot locator belongs to another project")
            snapshot = KnowledgeSnapshot.model_validate_json(
                self._checked_artifact(ref), context=STORED
            )
            if snapshot.project_id != active.project_id or snapshot.version != active.version:
                raise ValueError("Snapshot locator points to another publication")
        except Exception as error:
            if not missing(error):
                raise
            snapshot = load_snapshot(self.artifacts, active)
            body = snapshot.model_dump_json()
            ref = f"projects/{active.project_id}/project-graph/snapshots/{fingerprint(body)}.json"
            self._put_once(ref, body)
            self._put_once(locator, json.dumps({"ref": ref}))
        with self._lock:
            self._snapshots[key] = (snapshot, ref)
            self._snapshot_models[ref] = snapshot
            while len(self._snapshots) > 8:
                self._snapshots.popitem(last=False)
            while len(self._snapshot_models) > 8:
                self._snapshot_models.popitem(last=False)
        return snapshot, ref

    def _snapshot_reference(self, active):
        key, locator = self._snapshot_key(active)
        with self._lock:
            if key in self._snapshots:
                return self._snapshots[key][1]
        try:
            ref = json.loads(self._load(locator))["ref"]
            prefix = f"projects/{active.project_id}/project-graph/snapshots/"
            if not isinstance(ref, str) or not ref.startswith(prefix):
                raise ValueError("Snapshot locator belongs to another project")
            return ref
        except Exception as error:
            if not missing(error):
                raise
            return self._snapshot(active)[1]

    def _checked_artifact(self, ref):
        body = self._load(ref)
        if fingerprint(body) != ref.rsplit("/", 1)[-1].removesuffix(".json"):
            raise ValueError("Graph artifact fingerprint differs")
        return body

    @staticmethod
    def _search_index_key(project, search_ref):
        prefix = f"projects/{project}/project-graph/search/"
        if not search_ref.startswith(prefix):
            raise ValueError("Search artifact belongs to another project")
        name = search_ref.removeprefix(prefix)
        return f"projects/{project}/project-graph/{SEARCH_INDEX}/{name}"

    def _put_search_index(self, project, search_ref, body):
        """The index of a search artifact (index.search_index), written beside it: named by
        the artifact it indexes, which names its bytes, so writing it again writes the same."""
        index = {"source": search_ref, "units": search_index(body)}
        self.artifacts.put_json(
            self._search_index_key(project, search_ref),
            json.dumps(index, ensure_ascii=False, separators=(",", ":")),
        )
        return index["units"]

    def _search_index(self, project, search_ref):
        with self._lock:
            if search_ref in self._search_indexes:
                self._search_indexes.move_to_end(search_ref)
                return self._search_indexes[search_ref]
        try:
            saved = json.loads(self.artifacts.get_json(self._search_index_key(project, search_ref)))
            if saved.get("source") != search_ref:
                raise ValueError("Search index belongs to another artifact")
            units = saved["units"]
        except Exception as error:
            if not missing(error):
                raise
            # Published before indexes were written: indexed once, from the artifact.
            units = self._put_search_index(
                project, search_ref, json.loads(self._checked_artifact(search_ref))
            )
        with self._lock:
            self._search_indexes[search_ref] = units
            while len(self._search_indexes) > 4096:
                self._search_indexes.popitem(last=False)
        return units

    def _applied_mappings(self, project):
        """Every reviewed source mapping whose change is applied, with that change: read
        once, each change once."""
        after, found, changes = "", [], {}
        while True:
            rows, following = self.records.page(project, "SOURCE_MAPPING#", 100, after)
            for row in rows:
                id = row.data["change_id"]
                if id not in changes:
                    changes[id] = self.changes.get(project, id) if self.changes else None
                change = changes[id]
                if change and change.status == "applied":
                    found.append((row, change))
            if following is None:
                return found
            after = following

    def _current_mappings(self, project):
        return {
            row.key: {
                **row.data,
                "revision": row.revision,
                "applied_version": change.applied_version,
            }
            for row, change in self._applied_mappings(project)
        }

    def identity_decisions(self, project):
        """Editors' decisions on documents' namesakes (core.project_graph.namesakes)."""
        after, decided = "", {}
        while True:
            rows, following = self.records.page(project, IDENTITY_PREFIX, 100, after)
            for row in rows:
                a, b = row.data["nodes"]
                decided[pair(a, b)] = IdentityDecision(row.data["judgment"], row.key, row.revision)
            if following is None:
                return decided
            after = following

    def decide_identity(self, project, user, subject, other, judgment, at):
        """An editor's word on two namesakes the editor is shown as a candidate (or decided
        before): one thing, two, or undecided again ("open")."""
        require(self.access.projects, project, user, Role.EDITOR)
        if subject == other:
            raise ValueError("Two different nodes are decided on")
        shown = self.read(project, user, node=subject, limit=100)
        if not any(
            e["kind"] == "entity_identity"
            # A pair joined by what its documents say is undone by a person's word too.
            and e.get("basis") in NAMESAKE_BASES
            and {e["subject"], e["object"]} == {subject, other}
            for e in shown["links"]
        ):
            raise LookupError("These two are not namesakes shown to this reader")
        nodes = sorted((subject, other))
        key = IDENTITY_PREFIX + fingerprint(nodes)[:32]
        kept = self.records.get(project, key)
        expected = {key: kept.revision if kept else None}
        if judgment == "open":
            if kept is not None:
                self.records.transact(project, expected, {}, {key})
            return None
        decision = {"nodes": nodes, "judgment": judgment, "by": user, "at": at.isoformat()}
        if kept is None or kept.data != decision:
            self.records.transact(project, expected, {key: decision})
        return decision

    def _namesakes(self, project, nodes, outputs, others, content, *, terms=False, words=()):
        """Every unit of `others` (readable manifest entries not read yet) holding an entity
        named by a name of one of `nodes` that is a document's entity (core.
        project_graph.namesakes), and with `terms` a statement of the term of one that is a
        document's statement: each as its search content cut to those, their attributes and
        its documents (one search artifact holds a refresh batch's units), or, a unit
        without one, as its whole artifact. None is left out for being many. `words`
        (normalized) are what
        other terms sought begin with: a metric's names (name_stems), any statement of a
        term holding one of them kept, for its reader to say which name it."""
        ids = set(nodes)
        focus = [
            NodeObservation.model_validate(item)
            for output in outputs
            for value in output["fragments"]
            for item in value["nodes"]
            if item["id"] in ids
        ]
        # Its names and other names, of any kind: the namesakes joined by what their
        # documents say may be named by another name or of a kind folded into its.
        names = {name for node in focus if namesake_of(node) for name in names_of(node)}
        worded = {key for node in focus if (key := term_of(node))} if terms else set()
        stems = set(words)
        if not names and not worded and not stems:
            return []
        refs = sorted({e["search_ref"] for e in others if e.get("search_ref")})
        indexes = {ref: self._search_index(project, ref) for ref in refs}

        def indexed(entry):
            return indexes.get(entry.get("search_ref", ""), {}).get(entry["unit"])

        def named(entry):
            unit = indexed(entry)
            if unit is None:
                return True  # no index to tell by: read whole, and matched below
            for kind, text in unit["nodes"]:
                if kind not in {"entity", "statement"}:
                    continue
                said = normalized(text)
                if any(word in said for word in (names if kind == "entity" else worded | stems)):
                    return True
            return False

        found = [e for e in others if named(e)]
        bodies = {
            ref: json.loads(self._load(ref))
            for ref in sorted({e["search_ref"] for e in found if indexed(e) is not None})
        }

        def alike(item):
            node = NodeObservation.model_validate(item)
            term = term_of(node)
            return (
                (namesake_of(node) is not None and bool(names_of(node) & names))
                or (term is not None and term in worded)
                or (term is not None and any(stem in term for stem in stems))
            )

        def cut(value):
            nodes = [
                n
                for n in value["nodes"]
                if n["kind"] == "document" or (n["kind"] in {"entity", "statement"} and alike(n))
            ]
            kept = {n["id"] for n in nodes}
            # The links tying one to the data's identity: what keeps it from being a
            # candidate; and its attributes: what joins it to a namesake (namesakes.joins).
            links = [
                e
                for e in value["links"]
                if (
                    e["kind"] == "entity_identity" and (e["subject"] in kept or e["object"] in kept)
                )
                or (e["kind"] == "attribute" and e["subject"] in kept)
            ]
            said = {e["object"] for e in links if e["kind"] == "attribute"}
            nodes += [n for n in value["nodes"] if n["kind"] == "attribute" and n["id"] in said]
            return {**value, "nodes": nodes, "links": links}

        result = []
        for entry in found:
            searched = bodies.get(entry.get("search_ref", ""), {}).get(entry["unit"])
            output = searched if searched is not None else content(entry)
            result.append(
                (entry, {**output, "fragments": [cut(value) for value in output["fragments"]]})
            )
        return result

    @staticmethod
    def _mappings(applied, document):
        """Of the applied mappings (_applied_mappings), those of the document's lineage."""
        lineage = {document.id, *(document.source.previous_document_ids if document.source else [])}
        rows = [row for row, _ in applied if row.data["document_id"] in lineage]
        return [{**row.data, "revision": row.revision} for row in rows], rows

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
        applied = self._applied_mappings(project)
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
            mappings, rows = self._mappings(applied, document)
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
                            # Its words' languages (ready, preparing): a fragment made before
                            # its forms were written is made again once they are (a language
                            # added is translated after the knowledge's versions publish).
                            "texts",
                        },
                    ),
                    active.version if active else None,
                    [(row.key, row.revision) for row in rows],
                ]
            )
            unit = publication_unit(document)
            kept = self.repository.get(project, unit)
            # One published before its connections were kept is published again (once).
            if kept and kept.input == identity and (kept.connections or kept.connections_ref):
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
                load_header_roles(
                    self.source.files, project, document.id, document.analysis_version
                ),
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
                        judged=load_links(
                            self.source.files, project, document.id, analysis.version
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
            connected = encode_connections(connection_fragments(fragments))
            connected_ref = ""
            if len(connected) > CONNECTIONS_INLINE:
                connected_ref = (
                    f"projects/{project}/project-graph/connections/{fingerprint(connected)}.json"
                )
                self.artifacts.put_json(connected_ref, connected)
                connected = ""
            compiled.append(
                {
                    "ticket": ticket,
                    "artifact": key,
                    "metadata": {
                        "connections": connected,
                        "connections_ref": connected_ref,
                        "document_id": document.id,
                        "knowledge_version": active.version if active else None,
                        "link_concepts": tuple(
                            sorted({entity.concept for entity in analysis.entities})
                        ),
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
            self._put_search_index(
                project, search_ref, {item["ticket"].unit: item["search"] for item in compiled}
            )
            for item in compiled:
                self.repository.publish(
                    item["ticket"],
                    item["artifact"],
                    **item["metadata"],
                    search_ref=search_ref,
                )
        if compiled and self.on_published:
            # Once a refresh: its readers read the graph again once, not once a document.
            self.on_published(project)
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
        snapshot = None
        if active:
            snapshot_ref = self._snapshot_reference(active)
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
                "link_concepts": h.link_concepts,
            }
            for h in heads
        ]
        mappings = self._current_mappings(project)
        mappings = {
            key: value
            for key, value in mappings.items()
            if active and (value.get("applied_version") or active.version) <= active.version
        }
        inputs = fingerprint(
            [
                CLASSIFICATION,
                LINKING,
                # A manifest gathers its units' connections (connection_index) since -1.
                "connections-1",
                project,
                permission,
                snapshot_ref,
                entries,
                mappings,
            ]
        )
        index = f"projects/{project}/project-graph/manifests/inputs/{inputs}.json"
        try:
            saved = json.loads(self._load(index))
            body = json.loads(self._load(self._manifest_key(project, saved["manifest"])))
            if fingerprint(body) != saved["manifest"]:
                raise ValueError("Graph manifest fingerprint differs")
            return GraphBasis(
                project_id=project,
                knowledge_version=body["knowledge_version"],
                manifest=saved["manifest"],
                linking_revision=fingerprint(body["entries"]),
            ), body
        except Exception as error:
            if not missing(error):
                raise
        bindings = {}
        relinked = {}
        if active:
            snapshot, snapshot_ref = self._snapshot(active)
        if snapshot:
            for revision in load_revisions(self.artifacts, snapshot):
                for binding in located_context(snapshot, revision.context).bindings:
                    bindings.setdefault(binding.claim.citation.document_id, []).append(binding)
            for entry in entries:
                document = documents[entry["unit"]]
                lineage = {
                    document.id,
                    *(document.source.previous_document_ids if document.source else []),
                }
                selected_mappings = [m for m in mappings.values() if m["document_id"] in lineage]
                if (
                    entry["link_concepts"] is not None
                    and not set(entry["link_concepts"]) & {c.name for c in snapshot.concepts}
                    and not bindings.get(document.id)
                    and not selected_mappings
                ):
                    continue
                linked = self._relinked(
                    project,
                    entry,
                    snapshot,
                    snapshot_ref,
                    document,
                    bindings.get(document.id, []),
                    selected_mappings,
                )
                relinked[entry["unit"]] = linked
                encoded = linked.model_dump_json()
                ref = (
                    f"projects/{project}/project-graph/manifests/links/{fingerprint(encoded)}.json"
                )
                self._put_once(ref, encoded)
                entry["links_ref"] = ref
                entry["link_lookup"] = membership(
                    {
                        *(n.id for n in linked.nodes),
                        *(endpoint for e in linked.links for endpoint in (e.subject, e.object)),
                    }
                )
        body = {
            "project": project,
            "permission": permission,
            "knowledge_version": active.version if active else None,
            "snapshot_ref": snapshot_ref,
            "entries": entries,
            "expected_documents": len(documents),
            "mappings": mappings,
            "connections_ref": self._gather_connections(project, heads, entries, relinked),
        }
        revision = fingerprint(body)
        key = self._manifest_key(project, revision)
        # Manifest names hash the object; immutable subordinate artifacts hash their bytes.
        self._put_once(key, json.dumps(body, ensure_ascii=False, sort_keys=True))
        self._put_once(index, json.dumps({"manifest": revision}))
        return GraphBasis(
            project_id=project,
            knowledge_version=body["knowledge_version"],
            manifest=revision,
            linking_revision=fingerprint(entries),
        ), body

    def _gather_connections(self, project, heads, entries, relinked):
        """One artifact of every entry's connections (connection_index), with what its
        relinking tied it to: what the documents map reads instead of every unit, and a
        document's connections find their units by. A unit whose head kept none is listed
        `missing` (read whole, as before)."""
        by_unit = {h.unit: h for h in heads}
        units, missing_units = {}, []
        for entry in entries:
            head = by_unit.get(entry["unit"])
            said = head and (
                head.connections or (head.connections_ref and self._load(head.connections_ref))
            )
            if not said:
                missing_units.append(entry["unit"])
                continue
            fragments = decode_connections(said)
            linked = relinked.get(entry["unit"])
            units[entry["unit"]] = {
                "document": entry["document"],
                "fragments": fragments,
                "links": connection_fragments([linked], owned_ids(fragments))[0]
                if linked is not None
                else None,
            }
        encoded = encode_connections({"units": units, "missing": missing_units})
        ref = f"projects/{project}/project-graph/manifests/connections/{fingerprint(encoded)}.json"
        self._put_once(ref, encoded)
        return ref

    def _connections(self, ref, *, keyed=False):
        """A manifest's gathered connections, kept a while; with `keyed`, each unit's keys
        too (connection_index.keys: a document's connections find their units by them;
        the map needs none)."""
        with self._lock:
            found = self._gathered.get(ref)
            if found is not None:
                self._gathered.move_to_end(ref)
        if found is None:
            found = [decode_connections(self._load(ref)), None]
        if keyed and found[1] is None:
            found[1] = {unit: connection_keys(u) for unit, u in found[0]["units"].items()}
        with self._lock:
            self._gathered[ref] = found
            while len(self._gathered) > 4:
                self._gathered.popitem(last=False)
        return found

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
                *([rows_stored(scope.rows)] if scope.rows else []),
                sorted(key for key, grant in grants.items() if user in grant.readers),
                *scope.documents_read(),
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
        return fingerprint([values, self._current_mappings(project)])

    def _read_is_current(self, project, user, authorization, epoch, protection):
        require(self.access.projects, project, user, Role.VIEWER)
        scope = self.access.projects.scope_of(project, user)
        current = self._permission(
            user, scope, {} if scope == EVERYTHING else self.access.grants(project)
        )
        if current != authorization:
            raise GraphChanged("Graph access changed while reading")
        return epoch == self.knowledge.source_revision(project) and protection == self._protection(
            project
        )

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
            judged=load_links(self.source.files, project, document.id, version),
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
        _around=(),
        _terms=False,
        _words=(),
        _whole=False,
        _cache_as="",
        _shape=None,
        _compact=False,
        _units=(),
    ):
        """The graph's overview, a query's page, or one node with its neighbours (`node`).
        Privately, `_around` reads the units holding any of several nodes (with their
        namesakes, and with `_terms` the other documents' statements of their terms),
        `_whole` reads every unit (document_map: with `_compact`, of each its connections
        alone, connection_index), `_units` those units whole, and `_shape` makes the result from
        the authorized view (document_connections); `_cache_as` names a whole read's shaped
        result, kept as the overview is, by everything it was read under."""
        require(self.access.projects, project, user, Role.VIEWER)
        around = tuple(_around) or ((node,) if node else ())
        epoch = self.knowledge.source_revision(project)
        protection = self._protection(project)
        heads = self.repository.heads(project)
        head_ids = [
            h.document_id or (h.unit.rsplit(":", 2)[1] if h.unit.count(":") >= 2 else "")
            for h in heads
        ]
        raw_documents = (
            {
                d.id: d
                for d in self.source.documents.get_many(project, [id for id in head_ids if id])
            }
            if heads
            else {}
        )
        current_documents = (
            self.documents.list(
                project,
                candidates=list(raw_documents.values()),
            )
            if heads
            else self.documents.list(project)
        )
        actual_scope = self.access.projects.scope_of(project, user)
        scope = scope if scope is not None else actual_scope
        requested_scope = scope
        grants = {} if actual_scope == EVERYTHING else self.access.grants(project)
        document_policy = self.access.policy(
            project, user, scope=actual_scope, member=True, grants=grants
        )
        authorization = self._permission(user, actual_scope, grants)
        permission = fingerprint([authorization, self._permission(user, scope, {})])
        if manifest:
            body = json.loads(self._load(self._manifest_key(project, manifest)))
            if fingerprint(body) != manifest:
                raise ValueError("Graph manifest fingerprint differs")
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
                    if document_policy.allows(d)
                ],
                permission,
                heads,
            )
        current_units = {document_unit(d) for d in current_documents}
        current_ids = {d.id for d in current_documents}
        # Replaced publications remain readable through their fixed manifest while
        # the source unit still exists. Explicit deletion of the old original wins.
        requested_documents = list(dict.fromkeys(e["document"] for e in body["entries"]))
        missing_documents = [id for id in requested_documents if id not in raw_documents]
        if missing_documents:
            raw_documents.update(
                {d.id: d for d in self.source.documents.get_many(project, missing_documents)}
            )
        historical = [raw_documents[id] for id in requested_documents if id in raw_documents]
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
        allowed_documents = {id for id, d in current.items() if document_policy.allows(d)}
        units = {id: document_unit(document) for id, document in current.items()}

        def finish(result):
            if not self._read_is_current(project, user, authorization, epoch, protection):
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
                    _around=_around,
                    _terms=_terms,
                    _words=_words,
                    _whole=_whole,
                    _cache_as=_cache_as,
                    _shape=_shape,
                    _compact=_compact,
                    _units=_units,
                )
            return result

        # Cache the unchanged overview, never an unbounded collection of search text.
        # Current authorization and source availability are still checked above and below.
        view_key = ""
        decisions = self.identity_decisions(project)
        if not query and not kind and not around and not _units and (not _whole or _cache_as):
            view_key = fingerprint(
                [
                    # -2: a scoped reader's nodes keep no withheld words in search_text.
                    # -3: namesakes joined by what their documents say (namesakes.joins).
                    f"{_cache_as}-3" if _whole else "overview-3",
                    sorted((d.key, d.revision, d.judgment) for d in decisions.values()),
                    basis.model_dump(mode="json"),
                    permission,
                    epoch,
                    protection,
                    origin,
                    perspective,
                    offset,
                    limit,
                    sorted(
                        (id, current[id].analysis_version, units[id]) for id in allowed_documents
                    ),
                ]
            )
            view_index = f"projects/{project}/project-graph/manifests/views/inputs/{view_key}.json"
            try:
                saved = json.loads(self._load(view_index))
                ref = saved["ref"]
                if not ref.startswith(f"projects/{project}/project-graph/manifests/views/"):
                    raise ValueError("Overview cache belongs to another project")
                cached = json.loads(self._checked_artifact(ref))
                if cached["key"] != view_key:
                    raise ValueError("Overview cache belongs to different read conditions")
                return finish(cached["result"])
            except Exception as error:
                if not missing(error):
                    raise
        snapshot = None
        live_mappings = self._current_mappings(project)
        valid_decisions = {
            mapping["change_id"]
            for key, mapping in body.get("mappings", {}).items()
            if live_mappings.get(key) == mapping
        }
        if basis.knowledge_version is not None:
            if not body.get("snapshot_ref"):
                raise GraphChanged("This graph needs an immutable snapshot reference")
            with self._lock:
                snapshot = self._snapshot_models.get(body["snapshot_ref"])
            if snapshot is None:
                snapshot = KnowledgeSnapshot.model_validate_json(
                    self._checked_artifact(body["snapshot_ref"]), context=STORED
                )
                with self._lock:
                    self._snapshot_models[body["snapshot_ref"]] = snapshot
                    while len(self._snapshot_models) > 8:
                        self._snapshot_models.popitem(last=False)
            if snapshot.project_id != project or snapshot.version != basis.knowledge_version:
                raise ValueError("Graph snapshot does not match its manifest")
        fragments = []
        # Of each unit its connections alone, gathered by the manifest (none before them).
        gathered = (
            self._connections(body["connections_ref"])[0]["units"]
            if _compact and body.get("connections_ref")
            else {}
        )
        if body["entries"]:
            selected_entries = [e for e in body["entries"] if e["document"] in allowed_documents]
            readable_entries = selected_entries
            if _units:
                selected_entries = [e for e in selected_entries if e["unit"] in set(_units)]
            if around:
                selected_entries = [
                    e
                    for e in selected_entries
                    if any(
                        may_contain(e.get("lookup", ""), id)
                        or (e.get("link_lookup") and may_contain(e["link_lookup"], id))
                        for id in around
                    )
                ]
            search_cache = {}
            # A query reads in full only the units whose index finds a node of it; of the
            # others, their documents alone (index.search_index): what it finds and its
            # context are the same, without opening every unit's search text.
            skeletons = {}
            if (query or kind) and not around:
                refs = sorted(
                    {e.get("search_ref") for e in selected_entries if e.get("search_ref")}
                )
                if refs:
                    with ThreadPoolExecutor(max_workers=min(8, len(refs))) as pool:
                        indexes = dict(
                            zip(
                                refs,
                                pool.map(lambda ref: self._search_index(project, ref), refs),
                                strict=True,
                            )
                        )
                    words = query_words(query)
                    for e in selected_entries:
                        unit = indexes.get(e.get("search_ref", ""), {}).get(e["unit"])
                        if unit is not None and not finds_any(unit, words, kind):
                            skeletons[e["search_ref"], e["unit"]] = unit["skeleton"]
                    refs = sorted(
                        {
                            e["search_ref"]
                            for e in selected_entries
                            if e.get("search_ref") and (e["search_ref"], e["unit"]) not in skeletons
                        }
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
                if entry["unit"] in gathered:
                    return {
                        "project": project,
                        "document": entry["document"],
                        "knowledge_version": entry.get("knowledge_version"),
                        "fragments": gathered[entry["unit"]]["fragments"],
                    }
                if around or _whole or _units:
                    return json.loads(self._load(entry["artifact"]))
                if query or kind:
                    skeleton = skeletons.get((entry.get("search_ref", ""), entry["unit"]))
                    if skeleton is not None:
                        return skeleton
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
            if around:
                # A document's entity is read with every namesake of it in the other
                # documents the reader may read (core.project_graph.namesakes).
                taken = {e["unit"] for e in selected_entries}
                unread = [e for e in readable_entries if e["unit"] not in taken]
                for entry, output in self._namesakes(
                    project, around, outputs, unread, content, terms=_terms, words=_words
                ):
                    selected_entries.append(entry)
                    outputs.append(output)
            for entry, output in zip(selected_entries, outputs, strict=True):
                if output["project"] != project:
                    raise ValueError("Projection belongs to another project")
                if output["document"] not in allowed_documents:
                    continue
                source_values = [
                    value for value in output["fragments"] if not value["unit"].startswith("links:")
                ]
                if snapshot is None and query and not around:
                    # All permissions are checked before matching source text.
                    source_values = [
                        {
                            **value,
                            "nodes": [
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
                            ],
                        }
                        for value in source_values
                    ]
                if query and not around:
                    # Avoid constructing every entity/attribute merely to return a page of
                    # matches: the authorization below sees fewer nodes, never more.
                    words = query_words(query)
                    source_values = [found_in(value, words, kind) for value in source_values]
                source_fragments = [GraphFragment.model_validate(value) for value in source_values]
                fragments.extend(source_fragments)
                if entry["unit"] in gathered:
                    # Its relinking's ties, gathered with its connections.
                    said = gathered[entry["unit"]]["links"]
                    linked = GraphFragment.model_validate(said) if said else None
                elif entry.get("links_ref"):
                    linked = GraphFragment.model_validate_json(
                        self._checked_artifact(entry["links_ref"])
                    )
                else:
                    linked = None
                if linked is not None:
                    fragments.append(
                        linked.model_copy(
                            update={
                                "links": tuple(
                                    e
                                    for e in linked.links
                                    if not e.decision_id or e.decision_id in valid_decisions
                                ),
                            }
                        )
                    )
        if basis.knowledge_version is not None:
            version = self.knowledge.get(project, basis.knowledge_version)
            if version is None:
                raise LookupError("Graph knowledge version is no longer available")
            scope = scope.translated(snapshot.table_aliases)
            permitted_snapshot = view_of(self.artifacts, snapshot, scope)
            allowed_tables = {t.id for t in permitted_snapshot.tables}
            # Preserve dependencies of the original concept's label. Generating
            # from a scope-trimmed concept would incorrectly relabel mixed facts as
            # if they had always depended only on the remaining permitted table.
            projection_key = (body["snapshot_ref"], self._permission(user, scope, {}))
            with self._lock:
                projected = self._projections.get(projection_key)
            if projected is None:
                projected = snapshot_projection(snapshot)
            if scope != EVERYTHING:
                permitted = snapshot_projection(permitted_snapshot)
                permitted_nodes = {n.id: n for n in permitted.nodes}
                # And a relation is called what theirs calls it.
                permitted_links = {e.id: e.label for e in permitted.links}
                sanitized = []
                for item in projected.nodes:
                    if item.id not in permitted_nodes:
                        continue
                    # Its words are those of their view: a kind of thing a document they
                    # may not read introduced is called there by its own name alone.
                    theirs = permitted_nodes[item.id]
                    # A reader kept to part of the data is shown names, not descriptions:
                    # in any language, and a table's or column's its raw name alone.
                    hidden = ("description@",) + (
                        ("label@",) if item.kind in {"table", "column"} else ()
                    )
                    updates = {
                        "label": theirs.label,
                        "description": "",
                        "properties": {
                            k: v for k, v in theirs.properties.items() if not k.startswith(hidden)
                        },
                    }
                    if item.kind == "table":
                        updates["label"] = item.properties["table"]
                    elif item.kind == "column":
                        updates["label"] = item.properties["name"]
                    if item.kind in {"table", "column"}:
                        # Found by that name alone, not by its synonyms.
                        updates["properties"]["search_text"] = " ".join(
                            filter(None, (item.origin_id, updates["label"]))
                        )
                    item = item.model_copy(update=updates)
                    sanitized.append(item)
                projected = projected.model_copy(
                    update={
                        "nodes": tuple(sanitized),
                        "links": tuple(
                            e.model_copy(update={"label": permitted_links[e.id]})
                            for e in projected.links
                            if e.id in permitted_links
                        ),
                    }
                )
            fragments.append(projected)
            with self._lock:
                self._projections[projection_key] = projected
                while len(self._projections) > 16:
                    self._projections.popitem(last=False)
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
            if scope.rows:
                # Kept to some rows: which rows a proof read its tables do not say.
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
                        # Why a judge linked them is in the words of all it read of the
                        # knowledge, whoever's they are (core.documents.links).
                        "links": tuple(
                            e.model_copy(update={"label": ""}) if e.basis.startswith(JUDGED) else e
                            for e in fragment.links
                            if not e.requires_whole_data
                        ),
                    }
                )
                for fragment in fragments
            ]
        view = authorized(fragments, permits, project=project, decisions=decisions, focus=node)
        if _shape is not None:
            shaped = _shape(basis, view)
            if view_key:
                self._keep_view(project, view_key, view_index, shaped)
            return finish(shaped)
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
        if node:
            shown_ids.add(node)
            if node not in selected_ids and node not in context_ids:
                context_ids.append(node)
        result = {
            "basis": {**basis.model_dump(mode="json"), "graph_revision": basis.revision},
            "filters": {"origin": origin, "perspective": perspective, "kind": kind, "query": query},
            "nodes": [view.nodes[id].model_dump(mode="json") for id in selected],
            "context": [view.nodes[id].model_dump(mode="json") for id in context_ids],
            **({"focus": view.nodes[node].model_dump(mode="json")} if node else {}),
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
        if view_key:
            self._keep_view(project, view_key, view_index, result)
        return finish(result)

    def _keep_view(self, project, view_key, view_index, result):
        """A read's result kept by the conditions it was read under (view_key)."""
        encoded = json.dumps(
            {"key": view_key, "result": result}, ensure_ascii=False, sort_keys=True
        )
        ref = f"projects/{project}/project-graph/manifests/views/{fingerprint(encoded)}.json"
        self._put_once(ref, encoded)
        self._put_once(view_index, json.dumps({"ref": ref}))

    def document_connections(self, project, user, document_id):
        """What a document is connected to (core.project_graph.document_links): read as the
        graph is, the reader's access applied, in two reads of one manifest. The first finds
        the document's own nodes and the data they are tied to; the second reads the units
        holding those (the other documents tied to the same data), the namesakes of its
        entities and the other documents' statements of its terms."""
        [document] = self.source.documents.get_many(project, [document_id]) or [None]
        if document is None:
            raise LookupError("Document not found")
        node = graph_id(project, "document", document_unit(document))

        def first(basis, view):
            if node not in view.nodes:
                return basis, (), ()
            own = own_nodes(view, node)
            ties = {
                end
                for e in view.links
                for start, end in ((e.subject, e.object), (e.object, e.subject))
                if start in own and end in view.nodes and is_data(view.nodes[end])
            }
            return basis, tuple(sorted(own)), tuple(sorted(ties))

        basis, own, ties = self.read(project, user, _around=(node,), _shape=first)
        if not own:
            return {
                "basis": basis.model_dump(mode="json"),
                "document": {"id": document_id, "node": node},
                "data": [],
                "documents": [],
            }
        shape = lambda basis, view: {  # noqa: E731
            "basis": basis.model_dump(mode="json"),
            **document_connections(view, node, document_id),
        }
        units = self._related_units(project, basis.manifest, document_id)
        if units is not None:
            # The units sharing a name, a term or the data with it (connection_index),
            # read whole: never a search of every batch for its namesakes and terms.
            return self.read(project, user, manifest=basis.manifest, _units=units, _shape=shape)
        return self.read(
            project,
            user,
            manifest=basis.manifest,
            _around=(node, *own, *ties),
            _terms=True,
            _shape=lambda basis, view: {
                "basis": basis.model_dump(mode="json"),
                **document_connections(view, node, document_id),
            },
        )

    def _related_units(self, project, manifest, document_id):
        """The document's unit and those sharing a key with it (connection_index.related),
        of the manifest's gathered connections; None when it has none, or lacks a unit (a
        head published before they were kept): then they are found as before."""
        body = json.loads(self._load(self._manifest_key(project, manifest)))
        if not body.get("connections_ref"):
            return None
        gathered, keyed = self._connections(body["connections_ref"], keyed=True)
        if gathered["missing"]:
            return None
        mine = [u for u, held in gathered["units"].items() if held["document"] == document_id]
        if not mine:
            return None
        return (*mine, *(u for unit in mine for u in related(keyed, unit)))

    def data_connections(self, project, user, node, *, tables=(), stems=(), names=None):
        """The documents about one of the data's nodes (a table or a metric: core.
        project_graph.document_links.documents_about), read as the graph is, the reader's
        access applied, in two reads of one manifest: the node with what it holds (a
        table's columns and concepts, a metric's table and columns), then the units holding
        any of those, a row of one of `tables`' concepts, or a statement of a term `names`
        says names it (found by its `stems`: name_stems)."""

        def first(basis, view):
            if node not in view.nodes:
                raise LookupError("Graph node not found")
            near = {
                end
                for e in view.links
                if e.kind in {"contains", "stored_in", "uses", "computes"}
                for start, end in ((e.subject, e.object), (e.object, e.subject))
                if start == node and end in view.nodes and is_data(view.nodes[end])
            }
            return basis, tuple(sorted(near))

        basis, near = self.read(project, user, _around=(node,), _shape=first)
        around = {node, *near}
        return self.read(
            project,
            user,
            manifest=basis.manifest,
            _around=tuple(sorted(around)),
            _words=tuple(normalized(stem) for stem in stems),
            _shape=lambda basis, view: {
                "basis": basis.model_dump(mode="json"),
                "node": node,
                "documents": documents_about(view, around, tables=frozenset(tables), names=names),
            },
        )

    def document_map(self, project, user):
        """The project's documents and the data they name, as one map (core.project_graph.
        document_map), read as the graph is, the reader's access applied: every unit it
        may read, of each its connections alone (connection_index), gathered in one
        artifact; a unit published before they were kept, whole."""
        return self.read(
            project,
            user,
            _whole=True,
            _compact=True,
            _cache_as="document-map",
            _shape=lambda basis, view: {
                "basis": basis.model_dump(mode="json"),
                **document_map(view),
            },
        )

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
