"""Small overview projections and bounded membership filters for immutable full graphs."""

import base64
import hashlib
import json
import zlib

from core.project_graph.model import GraphFragment

OVERVIEW = frozenset({"concept", "table", "declared_table", "code_set", "api_service", "document"})


def _proofs(proofs):
    unique = {}
    for proof in proofs:
        value = proof.model_copy(update={"quote": "", "segment": None, "start": None, "end": None})
        unique[value.model_dump_json()] = value
    return tuple(unique.values())


def overview(fragments: list[GraphFragment]) -> list[dict]:
    ids = {node.id for f in fragments for node in f.nodes if node.kind in OVERVIEW}
    # External endpoints (project concepts/tables) are supplied by the SQL snapshot.
    all_ids = {node.id for f in fragments for node in f.nodes}
    result = []
    for fragment in fragments:
        nodes = tuple(
            node.model_copy(update={"provenance": _proofs(node.provenance)})
            for node in fragment.nodes
            if node.id in ids
        )
        links = tuple(
            edge.model_copy(
                update={
                    "provenance": _proofs(edge.provenance),
                    "supports": tuple(_proofs(group) for group in edge.supports),
                }
            )
            for edge in fragment.links
            if (edge.subject in ids or edge.subject not in all_ids)
            and (edge.object in ids or edge.object not in all_ids)
        )
        result.append(
            fragment.model_copy(update={"nodes": nodes, "links": links}).model_dump(mode="json")
        )
    return result


def searchable(fragments: list[GraphFragment]) -> list[dict]:
    """All graph text and access dependencies, with original quotes kept in full artifacts."""
    return [
        fragment.model_copy(
            update={
                "nodes": tuple(
                    n.model_copy(update={"provenance": _proofs(n.provenance)})
                    for n in fragment.nodes
                ),
                "links": tuple(
                    e.model_copy(
                        update={
                            "provenance": _proofs(e.provenance),
                            "supports": tuple(_proofs(group) for group in e.supports),
                        }
                    )
                    for e in fragment.links
                ),
            }
        ).model_dump(mode="json")
        for fragment in fragments
    ]


# What a query read knows of a search artifact before opening it (search_index). A new
# shape is a new name: an older index is never read as this one.
# -2: a node's words in other languages are searched (searched).
SEARCH_INDEX = "search-index-2"


def query_words(query: str) -> list[str]:
    """A query's words, each once: a node is found by any of them (view.search ranks)."""
    return list(dict.fromkeys(query.casefold().split()))


def words_of(label: str, description: str, search_text: str = "") -> str:
    """The text a query's words are found in, as search and the index both read it."""
    return f"{label} {description} {search_text}".casefold()


def searched(properties: dict) -> str:
    """A node's searched words besides its label and description: its names
    (`search_text`) and its words in other languages (`label@`, `description@`)."""
    return " ".join(
        [
            properties.get("search_text", ""),
            *(v for k, v in properties.items() if k.startswith(("label@", "description@"))),
        ]
    )


def search_index(body: dict[str, dict]) -> dict[str, dict]:
    """For each unit of a search artifact (its body: unit -> content): the unit's content
    with its document nodes alone and no links (`skeleton`, what a query read takes of a
    unit none of whose nodes it finds: the documents stay context for what it does find),
    and every other source node's kind and words (`nodes`). Links fragments are not
    source nodes (a read takes those from the manifest's links)."""
    result = {}
    for unit, content in body.items():
        fragments = content["fragments"]
        result[unit] = {
            "skeleton": {
                **content,
                "fragments": [
                    {**f, "nodes": [n for n in f["nodes"] if n["kind"] == "document"], "links": []}
                    for f in fragments
                ],
            },
            "nodes": [
                [
                    n["kind"],
                    words_of(n["label"], n["description"], searched(n["properties"])),
                ]
                for f in fragments
                if not f["unit"].startswith("links:")
                for n in f["nodes"]
                if n["kind"] != "document"
            ],
        }
    return result


def finds_any(unit: dict, words: list[str], kind: str = "") -> bool:
    """Whether a unit's index holds a node of `kind` ("" or "all": any) with any of the
    words (none given: any node of the kind)."""
    return any(
        (not kind or kind == "all" or found == kind)
        and (not words or any(word in text for word in words))
        for found, text in unit["nodes"]
    )


# Kept in a query read's units beside what it finds: documents are its context, and
# structures what its finds are ranked by (view.ranked's STRUCTURES).
QUERY_KEEPS = frozenset({"document", "table", "declared_table", "api_service"})


def found_in(fragment: dict, words: list[str], kind: str = "") -> dict:
    """A source fragment as a query read takes it: the nodes the query finds (finds_any's
    rule), its documents and structures, and the links whose ends are kept or outside the
    fragment (a project table's): what a page of matches shows and ranks by, without
    building every entity and attribute of the unit."""
    nodes = [
        n
        for n in fragment["nodes"]
        if n["kind"] in QUERY_KEEPS
        or (
            (not kind or kind == "all" or n["kind"] == kind)
            and any(
                word in words_of(n["label"], n["description"], searched(n["properties"]))
                for word in words
            )
        )
    ]
    kept = {n["id"] for n in nodes}
    dropped = {n["id"] for n in fragment["nodes"]} - kept
    return {
        **fragment,
        "nodes": nodes,
        "links": [
            e
            for e in fragment["links"]
            if e["subject"] not in dropped and e["object"] not in dropped
        ],
    }


def membership(ids) -> str:
    ids = list(ids)
    size = min(65536, max(2048, ((len(ids) * 16 + 7) // 8) * 8))
    bits = bytearray(size // 8)
    for id in ids:
        digest = hashlib.sha256(id.encode()).digest()
        for start in (0, 4, 8):
            bit = int.from_bytes(digest[start : start + 4]) % size
            bits[bit // 8] |= 1 << (bit % 8)
    return base64.b64encode(bits).decode()


def may_contain(encoded: str, id: str) -> bool:
    if not encoded:
        return True
    bits = base64.b64decode(encoded, validate=True)
    if not bits or len(bits) > 8192:
        raise ValueError("Invalid graph membership filter")
    digest = hashlib.sha256(id.encode()).digest()
    return all(
        bits[(bit := int.from_bytes(digest[start : start + 4]) % (len(bits) * 8)) // 8]
        & (1 << (bit % 8))
        for start in (0, 4, 8)
    )


def encode_overview(fragments: list[GraphFragment]) -> str:
    body = json.dumps(overview(fragments), ensure_ascii=False, separators=(",", ":")).encode()
    return "z1:" + base64.b64encode(zlib.compress(body)).decode()


def decode_overview(body: str) -> list[dict]:
    if not body.startswith("z1:"):
        return json.loads(body)
    stream = zlib.decompressobj()
    raw = stream.decompress(base64.b64decode(body[3:], validate=True), 32_000_000)
    if not stream.eof or stream.unused_data:
        raise ValueError("Invalid or oversized graph overview")
    return json.loads(raw)
