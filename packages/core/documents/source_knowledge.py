"""Grounded document knowledge, independent of the SQL execution snapshot.

IDs remain within a document unless an existing explicit key/code/term mapping is
recorded. A known relation type never certifies the truth of a particular claim.
"""

from typing import Any, Literal

from pydantic import BaseModel, Field

from core.documents.model import Document, DocumentAnalysis, Evidence, Segment
from core.knowledge.model import TextForm
from core.knowledge.proposal_identity import fingerprint, source_family

PAGE_SIZE = 40


class SourceNode(BaseModel):
    id: str
    kind: Literal["concept", "entity", "statement"]
    label: str
    description: str = ""
    concept: str = ""
    canonical_iri: str = ""
    mapping_basis: str = ""
    evidence: list[Evidence] = Field(default_factory=list)
    origin_id: str = ""
    # Its label and description in the project's other languages, as prepared with the
    # analysis (core.documents.texts). Display only: no part of its identity or the
    # knowledge's fingerprint. Additive: a release before reads the node without it.
    i18n: dict[str, TextForm] = Field(default_factory=dict, exclude_if=lambda value: not value)


class SourceEdge(BaseModel):
    id: str
    subject: str
    predicate: str
    label: str
    object: str
    evidence: list[Evidence] = Field(default_factory=list)
    origin_id: str = ""
    # This is a source assertion, including when its relation type is canonical.
    basis: Literal["source"] = "source"
    i18n: dict[str, TextForm] = Field(default_factory=dict, exclude_if=lambda value: not value)


class SourceKnowledge(BaseModel):
    schema_version: int = 1
    project_id: str
    document_id: str
    analysis_version: int
    content_version: int | None
    source_version: str
    original_family: str
    name: str
    scope: dict[str, str]
    nodes: list[SourceNode]
    edges: list[SourceEdge]
    issues: list[str]
    fingerprint: str
    coverage: dict[str, Any] = Field(default_factory=dict)


def node_id(document_id: str, kind: str, identity: object) -> str:
    return f"source:{document_id}:{kind}:{fingerprint(identity)[:24]}"


def build(
    document: Document, analysis: DocumentAnalysis, segments: list[Segment]
) -> SourceKnowledge:
    if (document.project_id, document.id) != (analysis.project_id, analysis.document_id):
        raise ValueError("Source knowledge belongs to another document")
    texts = {segment.index: segment.text for segment in segments}
    issues = list(analysis.rejected)

    def grounded(evidence: list[Evidence], origin: str) -> list[Evidence]:
        valid = [
            entry
            for entry in evidence
            if entry.quote
            and 0 <= entry.start < entry.end <= len(texts.get(entry.segment, ""))
            and texts[entry.segment][entry.start : entry.end] == entry.quote
        ]
        if not valid:
            issues.append(f"source.evidence_unavailable:{origin}")
        return valid

    nodes: dict[str, SourceNode] = {}
    entities: dict[str, str] = {}
    concepts: dict[str, str] = {}
    for concept in analysis.class_proposals:
        evidence = grounded(concept.evidence, f"concept:{concept.name}")
        if not evidence:
            continue
        id = node_id(f"{document.project_id}:{document.id}", "concept", concept.name)
        concepts[concept.name] = id
        nodes[id] = SourceNode(
            id=id,
            kind="concept",
            label=concept.label,
            description=concept.description,
            concept=concept.name,
            evidence=evidence,
            origin_id=concept.name,
            i18n=concept.i18n,
        )
    for entity in analysis.entities:
        evidence = grounded(entity.mentions, f"entity:{entity.id}")
        if not evidence:
            continue
        id = node_id(
            f"{document.project_id}:{document.id}", "entity", [entity.concept, entity.name]
        )
        entities[entity.id] = id
        mapped = (
            entity.link.by in {"key", "code", "term"}
            and not entity.link.model_read
            and (entity.link.iri or "").startswith(f"urn:knoria:{document.project_id}:")
        )
        nodes[id] = SourceNode(
            id=id,
            kind="entity",
            label=entity.name,
            concept=entity.concept,
            canonical_iri=(entity.link.iri or "") if mapped else "",
            mapping_basis=entity.link.reason if mapped else "",
            evidence=evidence,
            origin_id=entity.id,
            i18n=_entity_forms(analysis, entity.id),
        )
        if entity.concept not in concepts:
            concept_id = node_id(f"{document.project_id}:{document.id}", "concept", entity.concept)
            concepts[entity.concept] = concept_id
            nodes[concept_id] = SourceNode(
                id=concept_id,
                kind="concept",
                label=entity.concept,
                concept=entity.concept,
                evidence=evidence,
                origin_id=entity.concept,
            )
    for statement in analysis.statements:
        evidence = grounded([statement.evidence], f"statement:{statement.id}")
        if evidence:
            id = node_id(
                f"{document.project_id}:{document.id}",
                "statement",
                [statement.kind, statement.term, statement.text],
            )
            nodes[id] = SourceNode(
                id=id,
                kind="statement",
                label=statement.term or statement.text[:120],
                description=statement.text,
                evidence=evidence,
                origin_id=statement.id,
                i18n={
                    lang: form.model_copy(update={"label": form.label or form.description[:120]})
                    for lang, form in statement.i18n.items()
                },
            )
    for index, finding in enumerate(analysis.overview.findings if analysis.overview else []):
        if any(node.description == finding.text for node in nodes.values()):
            continue
        evidence = grounded(finding.evidence, f"finding:{index}")
        if evidence:
            id = node_id(f"{document.project_id}:{document.id}", "finding", finding.text)
            nodes[id] = SourceNode(
                id=id,
                kind="statement",
                label=finding.text[:120],
                description=finding.text,
                evidence=evidence,
                origin_id=f"finding:{index}",
            )
    edges = []
    for relation in analysis.relations:
        evidence = grounded([relation.evidence], f"relation:{relation.id}")
        if not evidence or relation.subject not in entities or relation.object not in entities:
            issues.append(f"source.reference_unavailable:relation:{relation.id}")
            continue
        subject, target = entities[relation.subject], entities[relation.object]
        edges.append(
            SourceEdge(
                id=node_id(
                    f"{document.project_id}:{document.id}",
                    "relation",
                    [subject, relation.predicate, target],
                ),
                subject=subject,
                object=target,
                predicate=relation.predicate,
                label=relation.label or relation.predicate,
                evidence=evidence,
                origin_id=relation.id,
            )
        )
    for relation in analysis.relation_proposals:
        evidence = grounded(relation.evidence, f"relation_type:{relation.name}")
        if not evidence or relation.domain not in concepts or relation.range not in concepts:
            issues.append(f"source.reference_unavailable:relation_type:{relation.name}")
            continue
        edges.append(
            SourceEdge(
                id=node_id(f"{document.project_id}:{document.id}", "relation_type", relation.name),
                subject=concepts[relation.domain],
                object=concepts[relation.range],
                predicate=relation.name,
                label=relation.label,
                evidence=evidence,
                origin_id=relation.name,
                i18n=relation.i18n,
            )
        )
    unique_edges = {}
    for edge in edges:
        previous = unique_edges.get(edge.id)
        if previous is not None:
            evidence = {
                entry.model_dump_json(): entry for entry in [*previous.evidence, *edge.evidence]
            }
            edge = edge.model_copy(update={"evidence": list(evidence.values())})
        unique_edges[edge.id] = edge
    edges = list(unique_edges.values())
    source = document.source
    scope = {
        **(source.metadata if source else {}),
        "document_id": document.id,
        **({"collection_id": source.collection_id, "path": source.path} if source else {}),
    }
    # Content-level identity, not the wall clock or analysis sequence number.
    identity = fingerprint(
        [
            document.project_id,
            document.id,
            document.sha256,
            scope,
            [node.model_dump(mode="json", exclude={"i18n"}) for node in nodes.values()],
            [edge.model_dump(mode="json", exclude={"i18n"}) for edge in edges],
        ]
    )
    return SourceKnowledge(
        project_id=document.project_id,
        document_id=document.id,
        analysis_version=analysis.version,
        content_version=analysis.content_version,
        source_version=document.file_version or document.sha256 or f"analysis:{analysis.version}",
        original_family=source_family(document.sha256),
        name=source.title or document.name if source else document.name,
        scope=scope,
        nodes=list(nodes.values()),
        edges=edges,
        issues=list(dict.fromkeys(issues)),
        fingerprint=identity,
        coverage={
            "state": analysis.quality.state if analysis.quality else "unverified",
            "segments_total": document.segments,
            "grounded_segments": sorted(
                {e.segment for node in nodes.values() for e in node.evidence}
            ),
            "failed_batches": len(document.failed_batches),
        },
    )


def _entity_forms(analysis: DocumentAnalysis, entity_id: str) -> dict[str, TextForm]:
    """A named thing's name in the project's other languages (core.documents.texts:
    `entity/<id>/name`), as label forms: shown beside its name as the document wrote it."""
    forms = analysis.document_texts.get(f"entity/{entity_id}/name", {})
    return {
        lang: form.model_copy(update={"label": form.description or form.label, "description": ""})
        for lang, form in forms.items()
        if (form.description or form.label)
    }
