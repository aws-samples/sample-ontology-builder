"""A published document's entities linked to the knowledge (core.documents.links): each
one's nearest knowledge items found by the knowledge index, judged in batches, kept beside
its analysis and written into its graph.

The candidates are what the knowledge index finds for the entity's names (words and
meaning, KnowledgeSearch.lookup) among the items a link may name; an entity none is found
for is not put to the model. The same name taken for the same kind of thing is judged once
a run. A batch the model does not answer leaves its entities unjudged (said on the record,
judged again by the next run), never the document unpublished.
"""

import logging
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

from application.documents.document_store import JsonFiles, document_prefix
from application.projects.source_context_objects import missing
from core.documents.links import (
    BATCH,
    CANDIDATES,
    Candidate,
    DocumentLinks,
    Entity,
    Kind,
    Link,
    LinksFailed,
    judge,
)
from core.documents.model import DocumentAnalysis
from core.knowledge.model import KnowledgeSnapshot

log = logging.getLogger(__name__)

KINDS: tuple[Kind, ...] = ("concept", "term", "table", "column", "metric")
# The words of the document an entity is judged with, and the most entities one document
# puts to the model (a long table of fields is its first ones).
CONTEXT_CHARS = 300
MOST_ENTITIES = 400

# The knowledge items `text` finds of `kinds`, best first: (kind, id).
Lookup = Callable[[KnowledgeSnapshot, str, Sequence[str]], list[tuple[str, str]]]
# (kind, id) -> (names, text) of a knowledge item (knowledge_search.records).
Described = dict[tuple[str, str], tuple[Sequence[str], str]]


def links_key(project_id: str, document_id: str, version: int) -> str:
    return f"{document_prefix(project_id, document_id)}/analysis/v{version:04d}.links.json"


def load_links(files: JsonFiles, project_id: str, document_id: str, version: int):
    """The links kept for a document version; None when it has none (yet)."""
    try:
        return DocumentLinks.model_validate_json(
            files.get_json(links_key(project_id, document_id, version))
        )
    except Exception as error:
        if missing(error):
            return None
        raise


def entities_of(
    analysis: DocumentAnalysis,
    document_name: str,
    snapshot: KnowledgeSnapshot,
    lookup: Lookup,
    described: Described,
) -> list[Entity]:
    """The analysis's entities as the judge reads them, each with its candidates."""
    found: list[Entity] = []
    for e in analysis.entities[:MOST_ENTITIES]:
        hits = lookup(snapshot, " / ".join([e.name, *e.aliases[:3]]), KINDS)
        candidates = [
            Candidate(kind=kind, id=item, names=list(names[:4]), text=text[:300])  # type: ignore[arg-type]
            for kind, item in hits[: CANDIDATES * 2]
            if (kind, item) in described
            for names, text in [described[(kind, item)]]
        ][:CANDIDATES]
        if not candidates:
            continue
        quote = e.mentions[0].quote if e.mentions else ""
        found.append(
            Entity(
                ref=e.id,
                name=e.name,
                aliases=e.aliases[:3],
                taken_for=e.concept,
                context=f"{document_name}: {quote}"[:CONTEXT_CHARS],
                candidates=candidates,
            )
        )
    return found


def link_analysis(
    analysis: DocumentAnalysis,
    document_name: str,
    snapshot: KnowledgeSnapshot,
    lookup: Lookup,
    described: Described,
    converse: Any,
    model: str,
    language: str = "ko",
) -> DocumentLinks:
    """The analysis's links to `snapshot`: its entities judged a batch at a time, an entity
    of the same name and kind as one judged before taking that one's links."""
    entities = entities_of(analysis, document_name, snapshot, lookup, described)
    first: dict[tuple[str, str], str] = {}
    unique: list[Entity] = []
    copies: dict[str, str] = {}
    for e in entities:
        same = (e.name.casefold().strip(), e.taken_for)
        if same in first:
            copies[e.ref] = first[same]
        else:
            first[same] = e.ref
            unique.append(e)
    links: list[Link] = []
    unjudged: list[str] = []
    for start in range(0, len(unique), BATCH):
        part = unique[start : start + BATCH]
        try:
            links += judge(part, converse, model, language)
        except (LinksFailed, Exception) as error:
            log.warning(
                "document.links_unjudged document=%s error=%s",
                analysis.document_id,
                type(error).__name__,
            )
            unjudged += [e.ref for e in part]
    by_ref: dict[str, list[Link]] = {}
    for link in links:
        by_ref.setdefault(link.entity, []).append(link)
    for copy, original in copies.items():
        links += [link.model_copy(update={"entity": copy}) for link in by_ref.get(original, [])]
        if original in unjudged:
            unjudged.append(copy)
    return DocumentLinks(
        project_id=analysis.project_id,
        document_id=analysis.document_id,
        analysis_version=analysis.version,
        knowledge_version=snapshot.version,
        model=model,
        created_at=datetime.now(UTC),
        links=links,
        unjudged=unjudged,
    )
