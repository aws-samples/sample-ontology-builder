"""Load a knowledge version's RDF, or a document's graph, into Neptune (graph VPC).

Neptune is a derived view: every graph can be rebuilt from the version's Turtle in
S3. Each graph is replaced whole (drop, then insert in chunks) inside its own
named graph per project, so versions never mix.
"""

import json
import os
import urllib.parse
import urllib.request
from typing import Any

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from rdflib import Graph

from knoria_api.artifacts import S3ArtifactStore
from knoria_api.knowledge_store import DynamoKnowledgeRepository
from knoria_api.settings import get_settings

CHUNK = 2000


def _update(endpoint: str, sparql: str) -> None:
    url = f"https://{endpoint}:8182/sparql"
    body = urllib.parse.urlencode({"update": sparql}).encode()
    request = AWSRequest(
        method="POST",
        url=url,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    session = boto3.Session()
    SigV4Auth(session.get_credentials(), "neptune-db", session.region_name).add_auth(request)
    prepared = urllib.request.Request(url, data=body, headers=dict(request.headers), method="POST")
    with urllib.request.urlopen(prepared, timeout=120) as response:
        response.read()


def graph_iri(project_id: str, name: str) -> str:
    return f"urn:knoria:{project_id}:graph/{name}"


def load(endpoint: str, graph: str, turtle: str) -> int:
    parsed = Graph()
    parsed.parse(data=turtle, format="turtle")
    _update(endpoint, f"DROP SILENT GRAPH <{graph}>")
    lines = parsed.serialize(format="nt").splitlines()
    for start in range(0, len(lines), CHUNK):
        chunk = "\n".join(lines[start : start + CHUNK])
        _update(endpoint, f"INSERT DATA {{ GRAPH <{graph}> {{ {chunk} }} }}")
    return len(lines)


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    settings = get_settings()
    endpoint = os.environ["KNORIA_GRAPH_ENDPOINT"]
    repo = DynamoKnowledgeRepository(settings.table_name)
    artifacts = S3ArtifactStore(settings.artifact_bucket)
    project_id = event["project_id"]
    if "drop" in event:
        # The project is deleted: every graph of it, its documents' too.
        names = ["ontology", "mapping", *(f"document/{d}" for d in event["drop"])]
        for name in names:
            _update(endpoint, f"DROP SILENT GRAPH <{graph_iri(project_id, name)}>")
        return {"dropped": len(names)}
    if "document_id" in event:
        # A document's own graph: replaced by its latest analysis, dropped with it.
        graph = graph_iri(project_id, f"document/{event['document_id']}")
        if event.get("key") is None:
            _update(endpoint, f"DROP SILENT GRAPH <{graph}>")
            return {"dropped": graph}
        turtle = S3ArtifactStore(settings.document_bucket).get_json(event["key"])
        return {"loaded": True, "triples": load(endpoint, graph, turtle)}
    version = next(v for v in repo.list(project_id) if v.version == event["version"])
    counts = {}
    try:
        for name, key in (("ontology", version.ontology_key), ("mapping", version.mapping_key)):
            counts[name] = load(endpoint, graph_iri(project_id, name), artifacts.get_json(key))
        repo.put_version(version.model_copy(update={"graph_loaded": True, "graph_error": ""}))
    except Exception as error:
        repo.put_version(version.model_copy(update={"graph_error": str(error)[:1000]}))
        return {"loaded": False, "error": str(error)[:500]}
    return {"loaded": True, "triples": json.dumps(counts)}
