"""What the documents say about an answer: asked of the graph reader in the graph VPC."""

import logging
from collections.abc import Callable

from core.documents.evidence import EvidenceRead
from core.knowledge.model import KnowledgeSnapshot
from core.query.notes import Note, note
from core.query.spec import QuerySpec

log = logging.getLogger(__name__)

# (project, knowledge, the answer's spec) -> what the project's documents say about it,
# and whether some of them could not be read.
Evidence = Callable[[str, KnowledgeSnapshot, QuerySpec], EvidenceRead]


def with_evidence(read: Evidence | None) -> Evidence | None:
    """`read`, but an answer never fails for want of its evidence: a graph that cannot be
    read leaves the answer without it, and says so (partial_note)."""
    if read is None:
        return None

    def kept(project_id: str, snapshot: KnowledgeSnapshot, spec: QuerySpec) -> EvidenceRead:
        try:
            return read(project_id, snapshot, spec)
        except Exception:
            log.exception("document evidence for %s could not be read", project_id)
            return EvidenceRead(partial=True)

    return kept


def partial_note(read: EvidenceRead) -> list[Note]:
    """The note an answer carries when what the documents say of it was not all read."""
    return [note("documents.evidence_partial")] if read.partial else []
