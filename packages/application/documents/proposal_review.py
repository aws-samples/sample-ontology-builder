"""Document review units and their exact, scoped premises, shared by both intake paths."""

from collections.abc import Iterable
from typing import Any

from core.documents.model import Document, DocumentAnalysis
from core.knowledge.edit import Change, ConceptAdd, RelationTypeAdd, TermAdd, TermUpdate
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.proposal_identity import (
    NORMALIZATION,
    definition,
    fingerprint,
    prose,
    source_family,
    word,
)


def scope_of(origin: str) -> str:
    if origin.startswith("document:"):
        return origin.split("#", 1)[0]
    if origin.startswith("collection:"):
        return ":".join(origin.split(":")[:2])
    return ""


def meaning(change: Change) -> dict[str, Any]:
    if isinstance(change, TermAdd):
        return {
            "kind": "term",
            **definition(
                "term",
                change.term.model_dump(
                    exclude={"source", "added_by", "added_at", "i18n"},
                ),
            ),
        }
    if isinstance(change, TermUpdate):
        return {
            "kind": "term",
            "term": word(change.term),
            "meaning": prose(change.meaning or ""),
            **change.model_dump(exclude={"kind", "term", "meaning"}, exclude_none=True),
        }
    if isinstance(change, ConceptAdd):
        return {
            "kind": "concept",
            **definition("concept", change.model_dump(exclude={"kind", "source"})),
        }
    if isinstance(change, RelationTypeAdd):
        return {
            "kind": "relation",
            **definition(
                "relation",
                change.relation.model_dump(
                    exclude={"source", "i18n"},
                ),
            ),
        }
    return change.model_dump(mode="json")


def review_key(
    project: str,
    scope: str,
    changes: Iterable[Change],
    sources: str,
    snapshot: KnowledgeSnapshot | None,
) -> str:
    definitions = [meaning(change) for change in changes]
    terms = {word(t.term): t for t in snapshot.terms} if snapshot else {}
    concepts = {c.name: c for c in snapshot.concepts} if snapshot else {}
    relations = {r.name: r for r in snapshot.relation_types} if snapshot else {}
    premises = {}
    for value in definitions:
        if value["kind"] == "term":
            name = value["term"]
            term = terms.get(name)
            premises[f"term:{name}"] = (
                definition(
                    "term",
                    term.model_dump(
                        exclude={"source", "added_by", "added_at", "i18n"},
                    ),
                )
                if term
                else None
            )
            premises[f"aliases:{name}"] = [
                definition("term", t.model_dump(exclude={"source", "added_by", "added_at", "i18n"}))
                for t in terms.values()
                if name in {word(t.term), *(word(s) for s in t.synonyms)}
            ]
        elif value["kind"] == "concept":
            concept = concepts.get(value["name"])
            premises[f"concept:{value['name']}"] = (
                concept.model_dump(
                    exclude={"i18n", "problems", "bindings"},
                )
                if concept
                else None
            )
        elif value["kind"] == "relation":
            relation = relations.get(value["name"])
            premises[f"relation:{value['name']}"] = (
                relation.model_dump(exclude={"i18n"}) if relation else None
            )
            for end in (value["domain"], value["range"]):
                concept = concepts.get(end)
                premises[f"concept:{end}"] = (
                    concept.model_dump(
                        exclude={"i18n", "problems", "bindings"},
                    )
                    if concept
                    else None
                )
    # A removed definition is not confused with one that never existed. This also
    # invalidates the old lookup when a same-named definition was changed and removed.
    names = {value.get("term", value.get("name")) for value in definitions}
    related_edits = []
    for edit in snapshot.edits if snapshot else []:
        target = edit.get("term", edit.get("concept", edit.get("name")))
        if isinstance(target, dict):
            target = target.get("term")
        if isinstance(target, str) and (target in names or word(target) in names):
            related_edits.append(edit)
    return fingerprint(
        [NORMALIZATION, project, scope, definitions, sources, premises, related_edits]
    )


def document_source(document: Document, analysis: DocumentAnalysis) -> str:
    original = document.file_version or document.sha256 or f"unfixed-analysis:{analysis.version}"
    return fingerprint([document.id, original, analysis.model, analysis.prompt_version])


def option_sources(sources: list[dict[str, Any]]) -> str:
    return fingerprint(
        sorted(
            {
                fingerprint(
                    [
                        source.get("original_family") or f"document:{source['document_id']}",
                        source.get("fingerprint") or f"analysis:{source.get('analysis_version')}",
                    ]
                )
                for source in sources
            }
        )
    )


def units(chosen: list[tuple[Change, list[str], str]]) -> list[list[tuple[Change, list[str], str]]]:
    """One definition per unit; a relation takes the new concepts it requires.

    A shared prerequisite is repeated identically in each independent unit. This keeps
    relations independently reviewable without joining hundreds through one concept.
    """
    concepts = {}
    ambiguous = set()
    for entry in chosen:
        change = entry[0]
        if not isinstance(change, ConceptAdd):
            continue
        if change.name in concepts and meaning(concepts[change.name][0]) != meaning(change):
            ambiguous.add(change.name)
        else:
            concepts[change.name] = entry
    for name in ambiguous:
        concepts.pop(name, None)
    used = {
        end
        for c, _, _ in chosen
        if isinstance(c, RelationTypeAdd)
        for end in (c.relation.domain, c.relation.range)
        if end in concepts
    }
    result = []
    for entry in chosen:
        change = entry[0]
        if isinstance(change, ConceptAdd) and change.name in used:
            continue
        prerequisites = []
        if isinstance(change, RelationTypeAdd):
            prerequisites = [
                concepts[name]
                for name in dict.fromkeys((change.relation.domain, change.relation.range))
                if name in concepts
            ]
        result.append([*prerequisites, entry])
    return result


def change_for(
    kind: str,
    value: dict[str, Any],
    snapshot: KnowledgeSnapshot | None,
    origin: str,
    author: str,
    at: Any,
    refs: list[str],
) -> tuple[Change | None, str]:
    """Classify before listing, using the same rules as proposal creation."""
    if kind == "concept":
        current = (
            next((c for c in snapshot.concepts if c.name == value["name"]), None)
            if snapshot
            else None
        )
        if current:
            return None, "applied" if prose(current.description) == prose(
                value.get("description", "")
            ) else "blocked"
        return ConceptAdd(
            name=value["name"],
            label=value["label"],
            description=value.get("description", ""),
            synonyms=value.get("synonyms", []),
            source=origin,
        ), "new"
    if kind == "relation":
        from core.knowledge.model import RelationType

        current = (
            next((r for r in snapshot.relation_types if r.name == value["name"]), None)
            if snapshot
            else None
        )
        relation = RelationType(
            name=value["name"],
            label=value["label"],
            domain=value["domain"],
            range=value["range"],
            description=value.get("description", ""),
            source=origin,
        )
        if current:
            same = (
                current.domain == relation.domain
                and current.range == relation.range
                and prose(current.description) == prose(relation.description)
            )
            return None, "applied" if same else "blocked"
        return RelationTypeAdd(relation=relation), "new"
    if kind == "term":
        from core.knowledge.model import TermKnowledge

        name, text = value["term"], value["meaning"]
        current = (
            next((t for t in snapshot.terms if word(t.term) == word(name)), None)
            if snapshot
            else None
        )
        if current and prose(current.meaning) == prose(text):
            return None, "applied"
        if current:
            return TermUpdate(term=current.term, meaning=text), "new"
        aliases = (
            [t for t in snapshot.terms if word(name) in {word(s) for s in t.synonyms}]
            if snapshot
            else []
        )
        if len(aliases) == 1 and prose(aliases[0].meaning) == prose(text):
            return None, "applied"
        return TermAdd(
            term=TermKnowledge(
                term=name,
                meaning=text,
                source=refs[0] if refs else origin,
                added_by=author,
                added_at=at,
            )
        ), "new"
    return None, "blocked"


def unit_sources(unit: list[tuple[Change, list[str], str]]) -> str:
    return fingerprint(sorted(set(source for _, _, source in unit)))


def source_from_document(document: Document) -> dict[str, str]:
    return {
        "document_id": document.id,
        "original_family": source_family(document.sha256),
        "fingerprint": document.source.fingerprint
        if document.source
        else document.file_version or "",
    }
