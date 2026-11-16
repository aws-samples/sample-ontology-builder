"""Reciprocal rank fusion: one order from several retrievers' orders.

BM25 scores and cosine distances are of different scales and are never added; only each
retriever's rank of a key is (Cormack, Clarke and Büttcher, 2009: score = Σ 1 / (k + rank)).
A key one retriever pinned (an approved alias matched exactly) stays ahead of every fused
one: an exact name is stronger evidence than any similarity.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

# The constant of the original paper and of OpenSearch's score-ranker default.
RANK_CONSTANT = 60


@dataclass(frozen=True)
class Fused:
    key: str
    score: float
    # Each retriever's 1-based rank of the key; a retriever that did not find it is absent.
    ranks: Mapping[str, int] = field(default_factory=dict)
    pinned: bool = False


def fuse(
    ranked: Mapping[str, Sequence[str]],
    *,
    pinned: Iterable[str] = (),
    rank_constant: int = RANK_CONSTANT,
) -> list[Fused]:
    """Every key of `ranked` (retriever -> keys, best first) in one order: the pinned ones
    first in their own order, then by fused score; ties by the key."""
    if rank_constant < 1:
        raise ValueError("The rank constant is positive")
    ranks: dict[str, dict[str, int]] = {}
    for retriever, keys in ranked.items():
        for at, key in enumerate(dict.fromkeys(keys), start=1):
            ranks.setdefault(key, {})[retriever] = at
    pins = list(dict.fromkeys(pinned))
    scored = {
        key: sum(1 / (rank_constant + at) for at in found.values()) for key, found in ranks.items()
    }
    first = [Fused(k, scored.get(k, 0.0), ranks.get(k, {}), True) for k in pins]
    rest = sorted((k for k in scored if k not in set(pins)), key=lambda k: (-scored[k], k))
    return first + [Fused(k, scored[k], ranks[k]) for k in rest]


def by_kind(fused: Sequence[Fused], kind_of: Mapping[str, str], quota: int) -> list[Fused]:
    """At most `quota` keys of each kind, in fused order: a kind with many strong hits
    (code values, say) does not push every metric or term out."""
    if quota < 1:
        raise ValueError("A quota is positive")
    taken: dict[str, int] = {}
    kept = []
    for item in fused:
        kind = kind_of.get(item.key, "")
        if taken.get(kind, 0) < quota or item.pinned:
            kept.append(item)
            taken[kind] = taken.get(kind, 0) + 1
    return kept
