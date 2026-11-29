"""Load a knowledge version's RDF, or a document's graph, into Neptune (graph VPC).

Neptune is a derived view: every graph can be rebuilt from the Turtle in S3. Each
version is a named graph of its own (`graph/ontology/v0012`, `graph/document/d/v0003`),
retained independently of delivery order. Loading a version never collects other
versions: cleanup belongs to an explicit retention operation.

Every graph's name is listed beside the project's records before the graph is written
(adapters/persistence/named_graphs.py): a project's graphs are found by name, never by
listing Neptune, which keeps no catalog and would read every project's quads to find
one's (past the query timeout on a large install, project erasure stopped there).
"""

import hashlib
import json
import logging
import os
import time
from collections.abc import Iterable
from typing import Any

from rdflib import Graph

from adapters.execution import logs
from adapters.persistence import graph
from adapters.persistence.artifacts import S3ArtifactStore
from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
from adapters.persistence.named_graphs import DynamoNamedGraphs
from application.knowledge.graph_artifacts import GraphManifest
from application.settings import get_settings
from core.documents.evidence import document_graph_name, graph_name

log = logging.getLogger(__name__)

CHUNK = 2000


logs.configure()


# A drop stops this long before the loader's own end, its remaining graphs said, and is
# called again (adapters/execution/project_deletion.py).
DROP_ROOM_S = 90
# A version's load tried this many times in one call, while this much time is left.
LOAD_ATTEMPTS = 3
RETRY_ROOM_S = 150


def load(endpoint: str, name: str, turtle: str) -> int:
    return load_document(endpoint, name, turtle)


def manifest_names(manifest: GraphManifest) -> tuple[dict[tuple[str, str], str], list[str]]:
    """A version's module graphs (by kind and digest) and the version graphs they make."""
    modules = {
        (kind, module.digest): graph_name(manifest.project_id, f"module/{kind}/{module.digest}")
        for kind, modules in manifest.graphs.items()
        for module in modules
    }
    versions = [
        graph_name(manifest.project_id, f"{kind}/v{manifest.version:04d}")
        for kind in manifest.graphs
    ]
    return modules, versions


def load_modules(
    endpoint: str,
    manifest: GraphManifest,
    artifacts: S3ArtifactStore,
    registry: DynamoNamedGraphs | None = None,
) -> dict[str, int]:
    names, destinations = manifest_names(manifest)
    if registry is not None:
        registry.add(manifest.project_id, [*names.values(), *destinations])
    # The modules loaded before, by the reader the project's erasure uses: 64 names a query
    # under the 20-second read timed out on a project of 79 documents (2026-11-29, two
    # versions left unloaded).
    loaded = present(endpoint, names.values())
    for kind, modules in manifest.graphs.items():
        for module in modules:
            name = names[kind, module.digest]
            if name in loaded:
                continue
            expected = f"projects/{manifest.project_id}/knowledge/graph-modules/{module.digest}.nt"
            if module.key != expected:
                raise ValueError("RDF module belongs to another project or content")
            body = artifacts.get_json(module.key)
            if hashlib.sha256(body.encode()).hexdigest() != module.digest:
                raise ValueError("RDF module checksum mismatch")
            # Check and insert in one transaction: simultaneous retries cannot create
            # extra blank nodes in an already loaded immutable module.
            update = (
                f"INSERT {{ GRAPH <{name}> {{ {body} }} }} WHERE {{ "
                f"FILTER NOT EXISTS {{ GRAPH <{name}> {{ ?s ?p ?o }} }} }}"
            )
            if len(update.encode()) > 32 * 1024**2:
                raise ValueError("RDF module exceeds the atomic publication limit")
            graph.update(endpoint, update)
            loaded.add(name)
    updates = []
    for kind, modules in manifest.graphs.items():
        destination = graph_name(manifest.project_id, f"{kind}/v{manifest.version:04d}")
        updates.append(f"CLEAR SILENT GRAPH <{destination}>")
        updates.extend(
            f"ADD GRAPH <{names[kind, module.digest]}> TO GRAPH <{destination}>"
            for module in modules
        )
    # Both version graphs become visible together; no reader sees a partly loaded version.
    graph.update(endpoint, "; ".join(updates))
    return {
        kind: sum(module.triples for module in modules) for kind, modules in manifest.graphs.items()
    }


def load_document(endpoint: str, name: str, turtle: str) -> int:
    """One mutation transaction replaces one version; earlier document versions stay intact."""
    parsed = Graph()
    parsed.parse(data=turtle, format="turtle")
    triples = parsed.serialize(format="nt")
    update = f"CLEAR SILENT GRAPH <{name}>; INSERT DATA {{ GRAPH <{name}> {{ {triples} }} }}"
    if len(update.encode()) > 32 * 1024**2:
        raise ValueError("Document graph exceeds the atomic publication size limit")
    graph.update(endpoint, update)
    return len(parsed)


def within(prefix: str, names: Iterable[str]) -> list[str]:
    """The named graph `prefix` and those under it (`prefix/...`): a document's own, not
    another's whose id begins alike."""
    under = prefix.rstrip("/") + "/"
    return [g for g in dict.fromkeys(names) if g == prefix or g.startswith(under)]


# Names looked up in one query: each read is of those graphs alone.
PRESENT_BATCH = 16


def present(endpoint: str, names: Iterable[str]) -> set[str]:
    """Which of `names` Neptune holds, each looked up by its own IRI (load_modules' query:
    a read of those graphs alone, never of all of Neptune). A FILTER EXISTS over the same
    VALUES found none on Neptune (2026-11-25, a live count of loaded graphs: 0)."""
    ordered = list(dict.fromkeys(names))
    found: set[str] = set()
    for start in range(0, len(ordered), PRESENT_BATCH):
        values = " ".join(f"<{name}>" for name in ordered[start : start + PRESENT_BATCH])
        found.update(
            row["g"]["value"]
            for row in graph.select(
                endpoint,
                f"SELECT DISTINCT ?g WHERE {{ VALUES ?g {{ {values} }} GRAPH ?g {{ ?s ?p ?o }} }}",
                timeout=120,
            )
        )
    return found


def scanned(endpoint: str, prefix: str) -> list[str]:
    """Every graph under `prefix`, found by reading all of Neptune: for an operator's
    cleanup of graphs no record names (scripts/ops/leftovers.py), never on a path a
    person waits on."""
    rows = graph.select(
        endpoint,
        f"SELECT DISTINCT ?g WHERE {{ GRAPH ?g {{ ?s ?p ?o }} "
        f'FILTER(STRSTARTS(STR(?g), "{prefix}")) }}',
        timeout=900,
    )
    return within(prefix, (row["g"]["value"] for row in rows))


def stored_names(
    project_id: str,
    documents: dict[str, int],
    repo: DynamoKnowledgeRepository,
    artifacts: S3ArtifactStore,
) -> list[str]:
    """The graphs the project's records say it may have: its knowledge versions' (and
    their modules'), and each document's versions up to its latest. Those loaded before
    the names were listed (named_graphs) are found this way."""
    names: list[str] = []
    for version in repo.list(project_id):
        names += [
            graph_name(project_id, f"{kind}/v{version.version:04d}")
            for kind in ("ontology", "mapping")
        ]
        if version.graph_manifest_key:
            try:
                manifest = GraphManifest.model_validate_json(
                    artifacts.get_json(version.graph_manifest_key)
                )
            except Exception:
                log.warning("graph.manifest_unread %s", json.dumps({"version": version.version}))
                continue
            modules, versions = manifest_names(manifest)
            names += [*modules.values(), *versions]
    for document, latest in documents.items():
        names += [graph_name(project_id, f"document/{document}")]
        names += [document_graph_name(project_id, document, n) for n in range(1, latest + 1)]
    return names


def drop(endpoint: str, names: Iterable[str], deadline: float) -> tuple[int, int]:
    """Drop those of `names` Neptune holds, one at a time, until `deadline` (monotonic):
    how many it dropped, and how many are left for the next call."""
    live = sorted(present(endpoint, names))
    dropped = 0
    for name in live:
        if time.monotonic() >= deadline:
            break
        graph.update(endpoint, f"DROP SILENT GRAPH <{name}>")
        dropped += 1
    return dropped, len(live) - dropped


def _deadline(context: Any) -> float:
    left = context.get_remaining_time_in_millis() / 1000 if context is not None else 600
    return time.monotonic() + max(0.0, left - DROP_ROOM_S)


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    endpoint = os.environ["KNORIA_GRAPH_ENDPOINT"]
    settings = get_settings()
    registry = DynamoNamedGraphs(settings.table_name)
    project_id = event["project_id"]
    if event.get("count"):
        # Read only: how many of the project's listed graphs Neptune holds (a deleted
        # project's sweep looks for a load that wrote after its erasure: its listing was
        # erased with its records, a late load lists its graph again).
        return {"graphs": len(present(endpoint, registry.names(project_id)))}
    repo = DynamoKnowledgeRepository(settings.table_name)
    artifacts = S3ArtifactStore(settings.artifact_bucket)
    if "drop" in event:
        # The project is deleted: every graph of it, its documents' too, by name: those
        # listed, and those its records say it may have. Within this call's time; what
        # is left is said, and the caller calls again.
        if event.get("scan"):
            names = scanned(endpoint, graph_name(project_id, ""))
        else:
            documents = event["drop"]
            versions = documents if isinstance(documents, dict) else dict.fromkeys(documents, 0)
            names = [
                *registry.names(project_id),
                *stored_names(project_id, versions, repo, artifacts),
            ]
        dropped, remaining = drop(endpoint, names, _deadline(context))
        return {"dropped": dropped, "remaining": remaining}
    if "document_id" in event:
        # Readers select the published document version. Keep earlier versions available
        # if a reanalysis fails or an old citation is inspected.
        document = event["document_id"]
        prefix = graph_name(project_id, f"document/{document}")
        if event.get("key") is None:
            # The document is deleted: its graphs, listed or up to the version it had.
            latest = int(event.get("version") or 0)
            names = within(
                prefix,
                [
                    *registry.names(project_id, prefix),
                    prefix,
                    *(document_graph_name(project_id, document, n) for n in range(1, latest + 1)),
                ],
            )
            dropped, remaining = drop(endpoint, names, _deadline(context))
            return {"dropped": dropped, "remaining": remaining}
        name = document_graph_name(project_id, document, int(event["version"]))
        turtle = S3ArtifactStore(settings.document_bucket).get_json(event["key"])
        registry.add(project_id, [name])
        triples = load_document(endpoint, name, turtle)
        return {"loaded": True, "graph": name, "triples": triples}
    version = repo.get(project_id, int(event["version"]))
    if version is None:
        # Released after it was claimed (its activation lost), or never written: there
        # is nothing to load, and the graph stays as it is.
        log.warning("graph.version_missing %s", json.dumps({"version": event["version"]}))
        return {"loaded": False, "skipped": "missing"}
    if version.status != "published":
        # A candidate is not what questions read: its graph is loaded when it is promoted,
        # and is not loaded until then.
        return {"loaded": False, "skipped": version.status}
    # A load is idempotent (modules inserted once, version graphs rebuilt): a slow read
    # is tried again here, within this call. Never raised: the analysis's publish waits
    # on this call (its LoadGraph state catches nothing) and its graph is a derived view;
    # recorded, a load left undone shows on the version (graph_error).
    error: Exception | None = None
    for attempt in range(LOAD_ATTEMPTS):
        try:
            counts = _load_version(endpoint, project_id, version, artifacts, registry)
        except Exception as failed:
            error = failed
            log.exception("handler failed attempt=%d", attempt + 1)
            last = attempt + 1 == LOAD_ATTEMPTS
            if last or time.monotonic() + RETRY_ROOM_S > _deadline(context) + DROP_ROOM_S:
                break
            time.sleep(2**attempt)
            continue
        loaded = {"graph_loaded": True, "graph_error": ""}
        repo.put_version(version.model_copy(update={**loaded, **_checked(project_id, version)}))
        return {"loaded": True, "triples": json.dumps(counts)}
    repo.put_version(version.model_copy(update={"graph_error": str(error)[:1000]}))
    return {"loaded": False, "error": str(error)[:500]}


def _checked(project_id: str, version: Any) -> dict[str, Any]:
    """The loaded version's graph checked against the quality shapes, with the documents'
    graphs linked to it (application.knowledge.graph_quality): its summary for the
    version's record. Nothing when the check fails: the load stands."""
    try:
        from adapters.persistence.document_store import DynamoDocumentRepository
        from adapters.persistence.repository import DynamoProjectRepository
        from application.knowledge.graph_quality import project_quality, summarized
        from application.knowledge.knowledge_store import load_snapshot
        from application.projects.repository import knowledge_languages

        settings = get_settings()
        started = time.monotonic()
        snapshot = load_snapshot(S3ArtifactStore(settings.artifact_bucket), version)
        found = project_quality(
            snapshot,
            list(knowledge_languages(DynamoProjectRepository(settings.table_name), project_id)),
            DynamoDocumentRepository(settings.table_name).list(project_id),
            S3ArtifactStore(settings.document_bucket).get_json,
        )
        summary = summarized(found)
        log.info(
            "graph.quality %s",
            json.dumps(
                {
                    "version": version.version,
                    "conforms": summary.conforms,
                    "findings": summary.findings,
                    "triples": summary.triples,
                    "seconds": round(time.monotonic() - started, 1),
                }
            ),
        )
        return {"graph_quality": summary}
    except Exception:
        log.exception("graph.quality_failed")
        return {}


def _load_version(
    endpoint: str,
    project_id: str,
    version: Any,
    artifacts: S3ArtifactStore,
    registry: DynamoNamedGraphs,
) -> dict[str, int]:
    if version.graph_manifest_key:
        manifest = GraphManifest.model_validate_json(artifacts.get_json(version.graph_manifest_key))
        if (manifest.project_id, manifest.version) != (project_id, version.version):
            raise ValueError("RDF manifest belongs to another version")
        return load_modules(endpoint, manifest, artifacts, registry)
    counts = {}
    for kind, key in (("ontology", version.ontology_key), ("mapping", version.mapping_key)):
        name = graph_name(project_id, f"{kind}/v{version.version:04d}")
        registry.add(project_id, [name])
        counts[kind] = load(endpoint, name, artifacts.get_json(key))
    return counts
