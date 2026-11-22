"""The project's documents and the data they name, as one map: each document, the data
its words were tied to, and between two documents what connects them (the same data, a
namesake, a term defined in the same words or worded otherwise), in one pass over the
authorized view (core.project_graph.document_links reads one document's).
"""

from collections import defaultdict
from itertools import combinations
from typing import Any

from core.project_graph.document_links import OWNS, SHARED_KINDS, is_data, wording
from core.project_graph.namesakes import namesake_of, term_of
from core.project_graph.view import GraphView

# A map a person can read: the data named by the most documents, at most this many.
MOST_DATA = 200


def document_map(view: GraphView) -> dict[str, Any]:
    """Documents, the data they name, and their connections (module doc). Every node is
    one the view authorizes; a document is its stored id."""
    documents = {
        node.id: node for node in view.nodes.values() if node.kind == "document" and node.origin_id
    }
    owner: dict[str, str] = {}
    for edge in view.links:
        if edge.subject in documents and edge.kind in OWNS:
            owner.setdefault(edge.object, documents[edge.subject].origin_id)

    # The data each document's nodes are tied to.
    named: dict[str, set[str]] = defaultdict(set)
    for edge in view.links:
        if edge.judgment == "distinct":
            continue
        for mine, theirs in ((edge.subject, edge.object), (edge.object, edge.subject)):
            document = owner.get(mine)
            target = view.nodes.get(theirs)
            if document and target is not None and is_data(target) and theirs not in owner:
                named[theirs].add(document)
    kept = sorted(named, key=lambda id: (-len(named[id]), view.nodes[id].label))[:MOST_DATA]

    pairs: dict[tuple[str, str], dict[str, int]] = defaultdict(lambda: defaultdict(int))

    def connect(a: str, b: str, kind: str) -> None:
        if a != b:
            pairs[(a, b) if a < b else (b, a)][kind] += 1

    for data_id, by in named.items():
        if view.nodes[data_id].kind in SHARED_KINDS:
            for a, b in combinations(sorted(by), 2):
                connect(a, b, "shared_data")
    for edge in view.links:
        if edge.kind != "entity_identity" or edge.judgment == "distinct":
            continue
        a, b = owner.get(edge.subject), owner.get(edge.object)
        subject, other = view.nodes[edge.subject], view.nodes[edge.object]
        if a and b and namesake_of(subject) and namesake_of(other):
            connect(a, b, "namesake")
    terms: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for id, document in owner.items():
        node = view.nodes.get(id)
        if node is not None and (key := term_of(node)) is not None:
            terms[key].append((document, wording(node.description)))
    for said in terms.values():
        for (a, first), (b, second) in combinations(said, 2):
            connect(a, b, "term_same" if first == second else "term_different")

    differing = {d for pair, kinds in pairs.items() if kinds.get("term_different") for d in pair}
    return {
        "documents": [
            {
                "document_id": node.origin_id,
                "node": node.id,
                "name": node.label,
                "differs": node.origin_id in differing,
            }
            for node in sorted(documents.values(), key=lambda n: n.label)
        ],
        "data": [
            {
                "id": id,
                "kind": view.nodes[id].kind,
                "label": view.nodes[id].label,
                "documents": sorted(named[id]),
            }
            for id in kept
        ],
        "links": [
            {"a": a, "b": b, "kinds": dict(kinds), "differs": bool(kinds.get("term_different"))}
            for (a, b), kinds in sorted(pairs.items())
        ],
        "truncated": len(named) > MOST_DATA,
    }
