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
