"""Load a knowledge version's RDF, or a document's graph, into Neptune (graph VPC).

Neptune is a derived view: every graph can be rebuilt from the Turtle in S3. Each
version is a named graph of its own (`graph/ontology/v0012`, `graph/document/d/v0003`),
retained independently of delivery order. Loading a version never collects other
versions: cleanup belongs to an explicit retention operation.
"""

import hashlib
import json
import logging
import os
from typing import Any

from rdflib import Graph

from adapters.execution import logs
from adapters.persistence import graph
from adapters.persistence.artifacts import S3ArtifactStore
from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
from application.knowledge.graph_artifacts import GraphManifest
from application.settings import get_settings
from core.documents.evidence import document_graph_name, graph_name

log = logging.getLogger(__name__)

CHUNK = 2000


logs.configure()


def load(endpoint: str, name: str, turtle: str) -> int:
    return load_document(endpoint, name, turtle)


def load_modules(
    endpoint: str, manifest: GraphManifest, artifacts: S3ArtifactStore
) -> dict[str, int]:
    names = {
        (kind, module.digest): graph_name(manifest.project_id, f"module/{kind}/{module.digest}")
        for kind, modules in manifest.graphs.items()
        for module in modules
    }
    present = set()
    for start in range(0, len(names), 64):
        selected = list(names.values())[start : start + 64]
        values = " ".join(f"<{name}>" for name in selected)
        present.update(
            row["g"]["value"]
            for row in graph.select(
                endpoint,
                f"SELECT DISTINCT ?g WHERE {{ VALUES ?g {{ {values} }} GRAPH ?g {{ ?s ?p ?o }} }}",
            )
        )
    for kind, modules in manifest.graphs.items():
        for module in modules:
            name = names[kind, module.digest]
            if name in present:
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
            present.add(name)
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


def graphs_of(endpoint: str, prefix: str) -> list[str]:
    """The named graph `prefix` and those under it (`prefix/...`): a document's own, not
    another's whose id begins alike."""
    under = prefix.rstrip("/") + "/"
    rows = graph.select(
        endpoint,
        f"SELECT DISTINCT ?g WHERE {{ GRAPH ?g {{ ?s ?p ?o }} "
        f'FILTER(STRSTARTS(STR(?g), "{prefix}")) }}',
        timeout=120,
    )
    found = [row["g"]["value"] for row in rows]
    return [g for g in found if g == prefix or g.startswith(under)]


def drop_others(endpoint: str, prefix: str, kept: set[str]) -> list[str]:
    """Drop the graphs under `prefix` but `kept`: the versions a new one replaced."""
    dropped = [g for g in graphs_of(endpoint, prefix) if g not in kept]
    for name in dropped:
        graph.update(endpoint, f"DROP SILENT GRAPH <{name}>")
    return dropped


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    endpoint = os.environ["KNORIA_GRAPH_ENDPOINT"]
    if event.get("count"):
        # Read only: how many named graphs the project has (a deleted project's sweep
        # looks for a load that wrote after its erasure).
        return {"graphs": len(graphs_of(endpoint, graph_name(event["project_id"], "")))}
    settings = get_settings()
    repo = DynamoKnowledgeRepository(settings.table_name)
    artifacts = S3ArtifactStore(settings.artifact_bucket)
    project_id = event["project_id"]
    if "drop" in event:
        # The project is deleted: every graph of it, its documents' too.
        dropped = drop_others(endpoint, graph_name(project_id, ""), set())
        return {"dropped": len(dropped)}
    if "document_id" in event:
        # Readers select the published document version. Keep earlier versions available
        # if a reanalysis fails or an old citation is inspected.
        document = event["document_id"]
        prefix = graph_name(project_id, f"document/{document}")
        if event.get("key") is None:
            return {"dropped": drop_others(endpoint, prefix, set())}
        name = document_graph_name(project_id, document, int(event["version"]))
        turtle = S3ArtifactStore(settings.document_bucket).get_json(event["key"])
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
    counts = {}
    try:
        if version.graph_manifest_key:
            manifest = GraphManifest.model_validate_json(
                artifacts.get_json(version.graph_manifest_key)
            )
            if (manifest.project_id, manifest.version) != (project_id, version.version):
                raise ValueError("RDF manifest belongs to another version")
            counts = load_modules(endpoint, manifest, artifacts)
        else:
            for kind, key in (("ontology", version.ontology_key), ("mapping", version.mapping_key)):
                name = graph_name(project_id, f"{kind}/v{version.version:04d}")
                counts[kind] = load(endpoint, name, artifacts.get_json(key))
        repo.put_version(version.model_copy(update={"graph_loaded": True, "graph_error": ""}))
    except Exception as error:
        log.exception("handler failed")
        repo.put_version(version.model_copy(update={"graph_error": str(error)[:1000]}))
        return {"loaded": False, "error": str(error)[:500]}
    return {"loaded": True, "triples": json.dumps(counts)}
