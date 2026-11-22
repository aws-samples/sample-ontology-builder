"""What one document is connected to, read off the authorized project graph: the data it
names (the rows, tables and definitions its words were tied to), and the other documents
that name the same data, the same things or the same terms.

Nothing here is inferred. A tie to the data is one the graph already holds (a key, a code
or a term matched: core.project_graph.connections); a namesake is the graph's candidate or
a person's decision on it (core.project_graph.namesakes); a term is the same word a
statement of each document says what it means, its wording compared as written (the same,
or worded otherwise: whether that is a different meaning is the reader's to judge).
"""

from collections import defaultdict
from typing import Any

from core.documents.resolve import normalized
from core.project_graph.model import LinkObservation, NodeObservation
from core.project_graph.namesakes import namesake_of, term_of
from core.project_graph.view import GraphView

# The links from a document to what is its own in the graph.
OWNS = frozenset({"evidence_for", "explains"})
# The data side of a tie: what the database or the project's knowledge holds.
DATA_KINDS = frozenset(
    {"entity", "table", "column", "code_set", "code_value", "metric", "concept", "api_service"}
)
# Ties whose other end is followed to the documents that share it: the data's own things,
# not a concept every document explains.
SHARED_KINDS = DATA_KINDS - {"concept"}


def _documents(node: NodeObservation) -> frozenset[str]:
    return frozenset(p.document_id for p in node.provenance if p.kind == "source")


def is_data(node: NodeObservation) -> bool:
    return node.kind in DATA_KINDS and not _documents(node)


def own_nodes(view: GraphView, document_node: str) -> set[str]:
    """The document's own nodes: those its document node explains or is evidence for."""
    return {e.object for e in view.links if e.subject == document_node and e.kind in OWNS}


def _brief(node: NodeObservation) -> dict[str, Any]:
    return {"id": node.id, "kind": node.kind, "label": node.label}


def _quote(node: NodeObservation, document_id: str) -> dict[str, Any] | None:
    proof = next(
        (p for p in node.provenance if p.kind == "source" and p.document_id == document_id),
        None,
    )
    if proof is None or proof.segment is None:
        return None
    return {"segment": proof.segment, "quote": proof.quote[:300]}


def _other(edge: LinkObservation, ids: set[str]) -> tuple[str, str] | None:
    if edge.subject in ids and edge.object not in ids:
        return edge.subject, edge.object
    if edge.object in ids and edge.subject not in ids:
        return edge.object, edge.subject
    return None


def wording(text: str) -> str:
    return " ".join(normalized(text).split())


def document_connections(view: GraphView, document_node: str, document_id: str) -> dict:
    """The data `document_id` names and the documents connected to it (module doc). Every
    node is one the view authorizes; the documents' ids are their stored ones."""
    if document_node not in view.nodes:
        raise LookupError("Graph node not found")
    own = own_nodes(view, document_node)
    documents = {
        node.origin_id: node
        for node in view.nodes.values()
        if node.kind == "document" and node.origin_id and node.origin_id != document_id
    }

    def of_document(node: NodeObservation) -> str | None:
        found = sorted(_documents(node) - {document_id})
        return found[0] if found and not (_documents(node) & {document_id}) else None

    # The data this document's nodes are tied to, and how.
    data: dict[str, dict[str, Any]] = {}
    ties: dict[str, list[tuple[str, LinkObservation]]] = defaultdict(list)
    for edge in view.links:
        pair = _other(edge, own)
        if pair is None:
            continue
        mine, theirs = pair
        target = view.nodes[theirs]
        if theirs == document_node or not is_data(target) or edge.judgment == "distinct":
            continue
        ties[theirs].append((mine, edge))
    # Who else is tied to each of them: other documents' nodes.
    shared = {id for id in ties if view.nodes[id].kind in SHARED_KINDS}
    sharers: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for edge in view.links:
        if edge.judgment == "distinct":
            continue
        for data_id, end in ((edge.subject, edge.object), (edge.object, edge.subject)):
            if data_id not in shared:
                continue
            other = of_document(view.nodes[end])
            if other in documents:
                sharers[data_id][other].add(end)
    for data_id, found in sorted(ties.items(), key=lambda item: view.nodes[item[0]].label):
        target = view.nodes[data_id]
        data[data_id] = {
            **_brief(target),
            "description": target.description[:300],
            "via": [
                {
                    "own": _brief(view.nodes[mine]),
                    "relation": edge.kind,
                    "judgment": edge.judgment,
                    "basis": edge.basis,
                    "evidence": _quote(view.nodes[mine], document_id),
                }
                for mine, edge in sorted(
                    found, key=lambda item: (view.nodes[item[0]].label, item[1].id)
                )
            ],
            "documents": sorted(sharers.get(data_id, {})),
        }

    reasons: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for data_id, by_document in sharers.items():
        for other, nodes in by_document.items():
            reasons[other].append(
                {
                    "kind": "shared_data",
                    "data": _brief(view.nodes[data_id]),
                    "other": [_brief(view.nodes[id]) for id in sorted(nodes)],
                }
            )
    # Namesakes: the graph's candidates of one identity, and those a person said are one
    # (said two, they are not connected).
    for edge in view.links:
        if edge.kind != "entity_identity" or edge.judgment == "distinct":
            continue
        pair = _other(edge, own)
        if pair is None:
            continue
        mine, theirs = view.nodes[pair[0]], view.nodes[pair[1]]
        other = of_document(theirs)
        if other not in documents or namesake_of(mine) is None:
            continue
        reasons[other].append(
            {
                "kind": "namesake",
                "own": _brief(mine),
                "other": [_brief(theirs)],
                "judgment": edge.judgment,
            }
        )
    # Terms: a statement of each says what the same word means.
    terms: dict[str, list[NodeObservation]] = defaultdict(list)
    for id in own:
        if (key := term_of(view.nodes[id])) is not None:
            terms[key].append(view.nodes[id])
    for node in view.nodes.values():
        key = term_of(node)
        other = of_document(node)
        if key is None or key not in terms or other not in documents:
            continue
        for mine in terms[key]:
            same = wording(mine.description) == wording(node.description)
            reasons[other].append(
                {
                    "kind": "term",
                    "own": {**_brief(mine), "text": mine.description[:600]},
                    "other": [{**_brief(node), "text": node.description[:600]}],
                    "wording": "same" if same else "different",
                }
            )
    order = {"term": 0, "namesake": 1, "shared_data": 2}
    connected = [
        {
            "document_id": other,
            "name": documents[other].label,
            "node": documents[other].id,
            # A term worded otherwise: what a reader should look at first.
            "differs": any(r.get("wording") == "different" for r in found),
            "reasons": sorted(
                found, key=lambda r: (r.get("wording") != "different", order[r["kind"]])
            ),
        }
        for other, found in reasons.items()
    ]
    connected.sort(key=lambda d: (not d["differs"], -len(d["reasons"]), d["name"]))
    return {
        "document": {"id": document_id, "node": document_node},
        "data": list(data.values()),
        "documents": connected,
    }
