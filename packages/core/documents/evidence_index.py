"""Exact-match evidence membership, published with one document graph's version.

Only a complete, intact receipt can prove that a graph has no requested term or
entity. Old records, unsupported receipts and oversized indexes remain unknown,
so readers keep their original graph queries. The receipt contains hashes rather
than source terms; a hash collision can only cause an unnecessary graph read.
"""

import hashlib
import json
import re
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

if TYPE_CHECKING:
    from rdflib import Graph

FORMAT: Literal["document-evidence-1"] = "document-evidence-1"
# Bound the extra metadata read with every document. A large graph remains fully
# searchable through the original path; never truncate a membership receipt.
MAX_BYTES = 16_384
_HASH = re.compile(r"[0-9a-f]{64}\Z")


def membership_key(kind: Literal["term", "entity", "item"], text: str) -> str:
    """Match exactly what SPARQL asks: no case folding or word normalization."""
    return hashlib.sha256((kind + "\0" + text).encode()).hexdigest()


class EvidenceMembership(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    format: Literal["document-evidence-1"] = FORMAT
    complete: Literal[True] = True
    project_id: str
    document_id: str
    analysis_version: int = Field(ge=1, strict=True)
    keys: tuple[str, ...]
    digest: str

    @model_validator(mode="after")
    def intact(self) -> EvidenceMembership:
        if (
            self.complete is not True
            or self.keys != tuple(sorted(set(self.keys)))
            or not all(_HASH.fullmatch(key) for key in self.keys)
            or self.digest != self.expected_digest()
            or len(self.model_dump_json().encode()) > MAX_BYTES
        ):
            raise ValueError("Incomplete document evidence membership")
        return self

    def expected_digest(self) -> str:
        payload = json.dumps(
            [
                self.format,
                self.complete,
                self.project_id,
                self.document_id,
                self.analysis_version,
                self.keys,
            ],
            ensure_ascii=False,
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode()).hexdigest()

    def may_contain(
        self, project: str, document: str, version: int | None, asked: set[str]
    ) -> bool:
        if (
            self.format != FORMAT
            or self.complete is not True
            or (self.project_id, self.document_id, self.analysis_version)
            != (project, document, version)
            or self.digest != self.expected_digest()
        ):
            return True
        return not asked.isdisjoint(self.keys)


def read_membership(value: Any) -> EvidenceMembership | None:
    """An invalid optional optimization must not make the document unreadable."""
    if value is None:
        return None
    try:
        # Revalidate model instances too: model_copy(update=...) can bypass validation.
        payload = value.model_dump() if isinstance(value, EvidenceMembership) else value
        if (
            not isinstance(payload, dict)
            or payload.get("complete") is not True
            or not EvidenceMembership.model_fields.keys() <= payload.keys()
        ):
            return None
        return EvidenceMembership.model_validate(payload)
    except ValueError, TypeError:
        return None


def graph_membership(
    graph: Graph, project: str, document: str, version: int
) -> EvidenceMembership | None:
    """Derive membership from the exact RDF graph sent to the graph loader.

    Publication may attach the result only after the loader confirms this version.
    The metadata must never be prepared from a partial extraction or concept counts.
    """
    from rdflib import Literal as RdfLiteral
    from rdflib.namespace import XSD

    from core.documents.rdf import document_node
    from core.knowledge.rdf import KN

    if set(graph.objects(document_node(project, document), KN.analysisVersion)) != {
        RdfLiteral(version, datatype=XSD.integer)
    }:
        return None
    keys = tuple(
        sorted(
            {
                *(membership_key("term", str(value)) for value in graph.objects(None, KN["term"])),
                *(membership_key("entity", str(value)) for value in graph.objects(None, KN.about)),
                *(membership_key("item", str(value)) for value in _evidence_targets(graph)),
            }
        )
    )
    receipt = EvidenceMembership.model_construct(
        project_id=project,
        document_id=document,
        analysis_version=version,
        keys=keys,
        digest="",
    )
    return read_membership(receipt.model_copy(update={"digest": receipt.expected_digest()}))


def _evidence_targets(graph: Graph) -> set[str]:
    """The knowledge items a statement of the graph may be read for: each linked entity's
    target, of a link taken, or `related` at RELATED_EVIDENCE or surer (evidence_sparql's
    third way), and only of an entity some statement is about."""
    from core.documents.evidence import RELATED_EVIDENCE
    from core.knowledge.rdf import KN

    about = set(graph.objects(None, KN.about))
    found: set[str] = set()
    for named, link in graph.subject_objects(KN.link):
        if named not in about:
            continue
        status = {str(v) for v in graph.objects(link, KN.status)}
        relation = {str(v) for v in graph.objects(link, KN.relation)}
        sure = [float(str(v)) for v in graph.objects(link, KN.confidence)]
        if "accepted" in status or (
            "related" in relation and any(c >= RELATED_EVIDENCE for c in sure)
        ):
            found.update(str(t) for t in graph.objects(link, KN.target))
    return found
