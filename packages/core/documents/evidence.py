"""What the documents say about an answer, read from the graph.

An answer names instances (the game its condition picked, by the same IRI the
documents' entities resolved to) and words (the metrics it computed, the terms it
used). The documents' graphs hold statements about those instances and definitions of
those words, each with its quote: across every document, they meet on the IRI. The
query is fixed; only the IRIs and words it asks about are filled in.
"""

import re
from typing import Any
from urllib.parse import unquote

from pydantic import BaseModel
from rdflib import Literal

from core.knowledge.concepts import entity_iri
from core.knowledge.model import KnowledgeSnapshot
from core.query.spec import QuerySpec

MOST = 8
# What is said about an answer's instances in other words: a few, after the rest.
ASIDE = 3
# An IRI we made: nothing in it that could close the <...> it is written in.
_IRI = re.compile(r"^urn:knoria:[^\s<>\"{}|\\^`]+$")


class DocumentEvidence(BaseModel):
    document_id: str
    document: str
    # definition | rule | metric | fact
    kind: str
    text: str
    quote: str
    segment: int
    # The word or the instance it is about, as the answer named it.
    about: str = ""


def graph_name(project_id: str, name: str) -> str:
    return f"urn:knoria:{project_id}:graph/{name}"


def document_graph_name(project_id: str, document_id: str, version: int) -> str:
    return graph_name(project_id, f"document/{document_id}/v{version:04d}")


def asked_about(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> tuple[list[str], list[str]]:
    """(instance IRIs, words) an answer is about: the values its conditions pick on a
    column that holds a concept's key, and the metrics and terms it used."""
    keyed = {
        (binding.table, binding.columns[0]): (concept.name, binding.identity_scope)
        for concept in snapshot.concepts
        if snapshot.identifier_format != "legacy" or concept.key_size == 1
        for binding in concept.bindings
        if binding.aligned and len(binding.columns) == 1
    }
    entities: list[str] = []
    for condition in spec.filters:
        binding = keyed.get((condition.table, condition.column))
        if binding is None or condition.op not in {"=", "in"}:
            continue
        concept, scope = binding
        values = condition.value if isinstance(condition.value, list) else [condition.value]
        entities += [
            entity_iri(snapshot.project_id, concept, [v], scope=scope) for v in values if v
        ]
    metrics = {m.id: m for m in snapshot.metrics}
    words: list[str] = []
    for measure in spec.measures:
        metric = metrics.get(measure.metric or "")
        words += [measure.label, *([metric.label, *metric.synonyms] if metric else [])]
    words += spec.used_terms
    unique = list(dict.fromkeys(w.strip() for w in words if w and w.strip()))
    return list(dict.fromkeys(entities)), unique


def evidence_sparql(graphs: list[str], entities: list[str], words: list[str]) -> str:
    """The statements of `graphs` about `entities` or defining `words`, with their quotes."""
    for iri in [*graphs, *entities]:
        if not _IRI.match(iri):
            raise ValueError(f"not an IRI of ours: {iri!r}")
    about = " ".join(f"<{e}>" for e in entities)
    terms = " ".join(Literal(w).n3() for w in words)
    ways = []
    if about:
        ways.append(
            f"{{ ?node kn:about ?entity . VALUES ?entity {{ {about} }} BIND(?entity AS ?of) }}"
        )
    if terms:
        ways.append(f"{{ ?node kn:term ?word . VALUES ?word {{ {terms} }} BIND(?word AS ?of) }}")
    if not ways or not graphs:
        return ""
    return f"""PREFIX kn: <urn:knoria:vocab#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
SELECT ?doc ?name ?kind ?text ?quote ?segment ?of ?label WHERE {{
  VALUES ?g {{ {" ".join(f"<{g}>" for g in graphs)} }}
  GRAPH ?g {{
    ?node a kn:Statement ; kn:kind ?kind ; rdfs:comment ?text ; kn:inDocument ?doc .
    {" UNION ".join(ways)}
    OPTIONAL {{ ?of rdfs:label ?label }}
    ?doc rdfs:label ?name .
    ?node kn:evidence ?at . ?at kn:quote ?quote ; kn:segment ?seg . ?seg kn:index ?segment .
  }}
}} LIMIT {MOST * 4}"""


def read_evidence(
    bindings: list[dict[str, Any]], words: list[str] | None = None
) -> list[DocumentEvidence]:
    """SPARQL JSON results as evidence, one per passage however many documents (or
    analyses of one) quote it. What defines the answer's words comes first, then what is
    said about its instances in those words, then a few other things said about them."""
    words = [w.lower() for w in words or [] if w.strip()]
    found: dict[tuple[str, str], tuple[int, DocumentEvidence]] = {}
    for row in bindings:
        value = {k: v["value"] for k, v in row.items()}
        key = (value["kind"], " ".join(value["quote"].split()))
        of = value.get("of", "")
        by_word = not of.startswith("urn:")
        text = value["text"].lower()
        rank = 0 if by_word else (1 if any(w in text for w in words) else 2)
        if key in found and found[key][0] <= rank:
            continue
        found[key] = (
            rank,
            DocumentEvidence(
                document_id=unquote(value["doc"].rsplit(":document/", 1)[-1]),
                document=value["name"],
                kind=value["kind"],
                text=value["text"],
                quote=value["quote"],
                segment=int(value["segment"]),
                about=value.get("label") or (of if by_word else ""),
            ),
        )
    order = {"definition": 0, "metric": 1, "rule": 2, "fact": 3}
    ranked = sorted(found.values(), key=lambda r: (r[0], order.get(r[1].kind, 9)))
    shown = [e for rank, e in ranked if rank < 2]
    shown += [e for rank, e in ranked if rank == 2][:ASIDE]
    return shown[:MOST]
