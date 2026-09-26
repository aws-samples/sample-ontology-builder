"""What the documents say about an answer: asked of the graph reader in the graph VPC."""

import logging
from collections.abc import Callable

from knoria_api import lambdas
from knoria_api.document_store import DocumentRepository
from knoria_core.documents.evidence import (
    DocumentEvidence,
    asked_about,
    document_graph_name,
    read_evidence,
)
from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query.spec import QuerySpec

log = logging.getLogger(__name__)

# (project, knowledge, the answer's spec) -> what the project's documents say about it.
Evidence = Callable[[str, KnowledgeSnapshot, QuerySpec], list[DocumentEvidence]]


def graph_evidence(function_name: str, documents: DocumentRepository) -> Evidence:
    def read(
        project_id: str, snapshot: KnowledgeSnapshot, spec: QuerySpec
    ) -> list[DocumentEvidence]:
        entities, words = asked_about(snapshot, spec)
        graphs = [
            document_graph_name(project_id, d.id, d.analysis_version)
            for d in documents.list(project_id)
            if d.analysis_version is not None
        ]
        if not graphs or not (entities or words):
            return []
        body = lambdas.call(
            function_name,
            {"project_id": project_id, "graphs": graphs, "entities": entities, "words": words},
            read_timeout=30,
        )
        return read_evidence(body["bindings"], words)

    return read


def with_evidence(read: Evidence | None) -> Evidence | None:
    """`read`, but an answer never fails for want of its evidence: a graph that cannot be
    read leaves the answer without it."""
    if read is None:
        return None

    def kept(
        project_id: str, snapshot: KnowledgeSnapshot, spec: QuerySpec
    ) -> list[DocumentEvidence]:
        try:
            return read(project_id, snapshot, spec)
        except Exception:
            log.exception("document evidence for %s could not be read", project_id)
            return []

    return kept
