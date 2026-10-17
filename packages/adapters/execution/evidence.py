"""What the documents say about an answer, asked of the graph reader Lambda: the Evidence
of application.questions.evidence."""

from collections.abc import Callable

from adapters.execution import lambdas
from application.documents.document_store import DocumentRepository
from application.questions.evidence import Evidence
from core.documents.evidence import (
    DocumentEvidence,
    asked_about,
    document_graph_name,
    read_evidence,
)
from core.documents.model import Document
from core.knowledge.model import KnowledgeSnapshot
from core.query.spec import QuerySpec


def graph_evidence(
    function_name: str,
    documents: DocumentRepository,
    claims: Callable[[str, list[Document]], list[Document]] | None = None,
) -> Evidence:
    def read(
        project_id: str, snapshot: KnowledgeSnapshot, spec: QuerySpec
    ) -> list[DocumentEvidence]:
        entities, words = asked_about(snapshot, spec)
        available = documents.list(project_id)
        if claims:
            available = claims(project_id, available)
        graphs = [
            document_graph_name(project_id, d.id, d.analysis_version)
            for d in available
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
