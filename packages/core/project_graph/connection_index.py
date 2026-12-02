"""What connects a project's documents, kept small beside each unit's graph: its document
nodes, the nodes a document owns (its entities and statements), the data those are tied
to, and the links between them, provenance as the overview keeps it (no quotes).

The documents map (document_map) is read off these alone, every unit's at once from one
artifact a manifest gathers (`gathered`), authorized as any read is; and a document's
connections (document_links) find the units to read whole by the keys these hold (`keys`):
its things' names (namesakes), its terms, the data it is tied to. Without them every
unit is read whole for the map, and the search text of every batch for one document.
"""

import base64
import json
import zlib
from collections import defaultdict
from collections.abc import Iterable, Mapping
from typing import Any

from core.project_graph.document_links import OWNS, is_data
from core.project_graph.index import _proofs
from core.project_graph.model import GraphFragment, LinkObservation, NodeObservation
from core.project_graph.namesakes import names_of, namesake_of, term_of

# Kept inline beside a unit's head up to this (the rest an artifact of its own).
INLINE_BYTES = 48_000
# Of the documents sharing anything with one, those read whole for its connections.
MOST_RELATED = 120


def _compact(node: NodeObservation) -> NodeObservation:
    return node.model_copy(update={"provenance": _proofs(node.provenance)})


def _compact_link(edge: LinkObservation) -> LinkObservation:
    return edge.model_copy(
        update={
            "provenance": _proofs(edge.provenance),
            "supports": tuple(_proofs(group) for group in edge.supports),
        }
    )


def connection_fragments(
    fragments: Iterable[GraphFragment], owned: frozenset[str] = frozenset()
) -> list[dict[str, Any]]:
    """Of a unit's fragments, what connects its documents (module doc); of a fragment of
    links made apart from it (a relinking), those touching `owned`, its documents' nodes."""
    fragments = list(fragments)
    nodes = {n.id: n for f in fragments for n in f.nodes}
    documents = {id for id, n in nodes.items() if n.kind == "document"}
    own = set(owned) | {
        e.object for f in fragments for e in f.links if e.subject in documents and e.kind in OWNS
    }

    def kept(edge: LinkObservation) -> bool:
        if edge.subject in documents and edge.kind in OWNS:
            return True
        if edge.kind == "attribute" and edge.subject in own:
            # What joins one of its things to another document's (namesakes.joins): the
            # map read off these joins what the whole graph joins.
            return True
        for mine, theirs in ((edge.subject, edge.object), (edge.object, edge.subject)):
            if mine in own:
                other = nodes.get(theirs)
                # Outside the unit (a project table or concept) or the data's own thing.
                return other is None or theirs in own or theirs in documents or is_data(other)
        return False

    result = []
    for fragment in fragments:
        links = [e for e in fragment.links if kept(e)]
        ends = {x for e in links for x in (e.subject, e.object)}
        result.append(
            fragment.model_copy(
                update={
                    "nodes": tuple(
                        _compact(n)
                        for n in fragment.nodes
                        if n.id in documents or n.id in own or n.id in ends
                    ),
                    "links": tuple(_compact_link(e) for e in links),
                }
            ).model_dump(mode="json")
        )
    return result


def encode(value: Any) -> str:
    body = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    return "z1:" + base64.b64encode(zlib.compress(body)).decode()


def decode(body: str) -> Any:
    if not body.startswith("z1:"):
        return json.loads(body)
    stream = zlib.decompressobj()
    raw = stream.decompress(base64.b64decode(body[3:], validate=True), 256_000_000)
    if not stream.eof or stream.unused_data:
        raise ValueError("Invalid or oversized connection index")
    return json.loads(raw)


def owned_ids(fragments: Iterable[Mapping[str, Any]]) -> frozenset[str]:
    """The nodes a unit's documents own, of its connection fragments (as stored)."""
    fragments = list(fragments)
    documents = {n["id"] for f in fragments for n in f["nodes"] if n["kind"] == "document"}
    return frozenset(
        e["object"]
        for f in fragments
        for e in f["links"]
        if e["subject"] in documents and e["kind"] in OWNS
    )


def keys(unit: Mapping[str, Any]) -> set[tuple[str, ...]]:
    """What a unit's documents are found by from another's (document_links' reasons): the
    names of their things, their terms, and the data their nodes are tied to."""
    fragments = [GraphFragment.model_validate(f) for f in unit["fragments"]]
    if unit.get("links"):
        fragments.append(GraphFragment.model_validate(unit["links"]))
    nodes = {n.id: n for f in fragments for n in f.nodes}
    owned = owned_ids(unit["fragments"])
    found: set[tuple[str, ...]] = set()
    for id in owned:
        node = nodes.get(id)
        if node is None:
            continue
        if namesake_of(node) is not None:
            # Each of its names, of whatever kind: a namesake may be named by another name
            # or be of a kind folded into its (namesakes.joins).
            found |= {("namesake", name) for name in names_of(node)}
        if (term := term_of(node)) is not None:
            found.add(("term", term))
    for edge in (e for f in fragments for e in f.links):
        if edge.judgment == "distinct":
            continue
        for mine, theirs in ((edge.subject, edge.object), (edge.object, edge.subject)):
            other = nodes.get(theirs)
            if mine in owned and theirs not in owned and (other is None or is_data(other)):
                found.add(("data", theirs))
    return found


def related(units: Mapping[str, set[tuple[str, ...]]], unit: str) -> list[str]:
    """The units sharing any key with `unit`, those sharing more first (MOST_RELATED)."""
    mine = units.get(unit, set())
    by: dict[tuple[str, ...], list[str]] = defaultdict(list)
    for other, held in units.items():
        if other != unit:
            for key in held & mine:
                by[key].append(other)
    shared: dict[str, int] = defaultdict(int)
    for others in by.values():
        for other in others:
            shared[other] += 1
    return sorted(shared, key=lambda u: (-shared[u], u))[:MOST_RELATED]
