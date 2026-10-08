"""What the documents say about an answer: asked of the graph reader in the graph VPC."""

import logging
from collections.abc import Callable

from core.documents.evidence import (
    DocumentEvidence,
)
from core.knowledge.model import KnowledgeSnapshot
from core.query.spec import QuerySpec

log = logging.getLogger(__name__)

# (project, knowledge, the answer's spec) -> what the project's documents say about it.
Evidence = Callable[[str, KnowledgeSnapshot, QuerySpec], list[DocumentEvidence]]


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
