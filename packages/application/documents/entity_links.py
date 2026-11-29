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
from concurrent.futures import ThreadPoolExecutor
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
# The batches of one document judged at once (each its own model call).
JUDGED_AT_ONCE = 4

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
    parts = [unique[start : start + BATCH] for start in range(0, len(unique), BATCH)]

    def judged(part: list[Entity]) -> list[Link] | None:
        try:
            return judge(part, converse, model, language)
        except (LinksFailed, Exception) as error:
            log.warning(
                "document.links_unjudged document=%s error=%s",
                analysis.document_id,
                type(error).__name__,
            )
            return None

    # JUDGED_AT_ONCE batches at a time, kept in their order: one after another, a page of
    # 300 names took 2.7 minutes (2026-11-30).
    with ThreadPoolExecutor(JUDGED_AT_ONCE) as pool:
        for part, found in zip(parts, pool.map(judged, parts), strict=True):
            if found is None:
                unjudged += [e.ref for e in part]
            else:
                links += found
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


def instances_of(
    analysis: DocumentAnalysis,
    found: DocumentLinks,
    snapshot: KnowledgeSnapshot,
    run: Any,
) -> dict[str, tuple[str, str]]:
    """The rows of the data the document's entities are: an entity judged one of a
    concept's kind (`kind_of`, taken) is looked up in that concept's identity table by its
    own names, exactly (core.documents.lookup, as a publish looks up entities read as an
    instance), and the one row found is it. entity id -> (instance IRI, what matched); one
    whose names match several rows, or none, is none."""
    from core.documents.lookup import lookups, matches
    from core.documents.resolve import link, normalized, own_keys
    from core.knowledge.concepts import entity_iri

    concepts = {c.name for c in snapshot.concepts}
    kind = {
        link.entity: link.item
        for link in found.links
        if link.status == "accepted" and link.relation == "kind_of" and link.item in concepts
    }
    asked = [
        e.model_copy(update={"concept": kind[e.id]}) for e in analysis.entities if e.id in kind
    ]
    if not asked or run is None:
        return {}
    names: dict[str, Any] = {}
    for lookup in lookups(snapshot, asked):
        try:
            rows = matches(lookup, run(lookup))
        except Exception as error:
            log.warning(
                "document.instance_lookup_failed concept=%s error=%s",
                lookup.concept,
                type(error).__name__,
            )
            continue
        for word, keys in rows.items():
            for value, why in keys.items():
                iri = entity_iri(
                    snapshot.project_id, lookup.concept, [value], scope=lookup.identity_scope
                )
                names.setdefault(lookup.concept, {}).setdefault(normalized(word), set()).add(
                    (iri, why)
                )
    own = own_keys(snapshot)
    tied: dict[str, tuple[str, str]] = {}
    for entity in asked:
        said = link(entity, snapshot.project_id, names, analysis.document_id, own)
        if said.by == "key" and said.iri and not said.model_read:
            tied[entity.id] = (said.iri, said.reason)
    return tied
