"""The same content at two URLs: exact duplicates by the hash of their normalised body,
near duplicates by the overlap of their word shingles.

The body is the Markdown without its title line, links reduced to their words, case and
spacing folded. Near duplicates: 5-word shingles, a bottom-k sketch of each page (its k
smallest shingle hashes) to find candidate pairs without comparing every pair, then the
exact Jaccard similarity of the candidates' shingle sets, kept at or above `threshold`."""

import hashlib
import heapq
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass

SHINGLE_WORDS = 5
SKETCH = 64
NEAR = 0.9
# A body of fewer shingles is too short to call near anything.
MIN_SHINGLES = 20
# A block (the lines between two blank lines) on at least this share of a site's pages,
# and on at least REPEATED_PAGES of them, is the site's, not a page's: a feedback
# question, a cookie notice, a footer the content's markup left in (repeated_blocks).
REPEATED_SHARE = 0.5
REPEATED_PAGES = 3

_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_ANCHOR = re.compile(r"\s*\{#[^}]*\}")


def body_of(markdown: str) -> str:
    lines = markdown.split("\n")
    if lines and re.match(r"#\s", lines[0]):
        lines = lines[1:]
    text = _ANCHOR.sub("", _LINK.sub(r"\1", "\n".join(lines)))
    return " ".join(text.lower().split())


def body_hash(markdown: str) -> str:
    return hashlib.sha256(body_of(markdown).encode()).hexdigest()


def _shingles(body: str) -> set[int]:
    words = body.split()
    return {
        int.from_bytes(
            hashlib.blake2b(" ".join(words[i : i + SHINGLE_WORDS]).encode(), digest_size=8).digest()
        )
        for i in range(max(0, len(words) - SHINGLE_WORDS + 1))
    }


def _blocks(markdown: str) -> list[str]:
    return [b.strip() for b in re.split(r"\n\s*\n", markdown) if b.strip()]


def _block_key(block: str) -> str:
    return " ".join(block.split())


def repeated_blocks(pages: dict[str, str]) -> set[str]:
    """The blocks a site repeats on most of its pages (REPEATED_SHARE, REPEATED_PAGES),
    by their words, spacing aside: measured across the pages, never by what their words
    or their markup's names say. A heading is the page's structure and never one."""
    counts: Counter[str] = Counter()
    for markdown in pages.values():
        counts.update({_block_key(b) for b in _blocks(markdown) if not b.startswith("#")})
    least = max(REPEATED_PAGES, math.ceil(len(pages) * REPEATED_SHARE))
    return {block for block, n in counts.items() if n >= least}


def without_blocks(markdown: str, blocks: set[str]) -> str:
    """`markdown` without the blocks of `blocks` (repeated_blocks)."""
    if not blocks:
        return markdown
    kept = [b for b in _blocks(markdown) if _block_key(b) not in blocks]
    return "\n\n".join(kept)


@dataclass(frozen=True)
class Near:
    a: str
    b: str
    similarity: float


def exact_groups(bodies: dict[str, str]) -> list[list[str]]:
    """Keys whose markdown bodies hash alike, two or more to a group, each group sorted."""
    by_hash: dict[str, list[str]] = defaultdict(list)
    for key, markdown in bodies.items():
        body = body_of(markdown)
        if body:
            by_hash[hashlib.sha256(body.encode()).hexdigest()].append(key)
    return sorted(sorted(keys) for keys in by_hash.values() if len(keys) > 1)


def near_pairs(bodies: dict[str, str], threshold: float = NEAR) -> list[Near]:
    """Pairs of keys whose bodies are near alike (not exactly: those are exact_groups')."""
    shingles: dict[str, set[int]] = {}
    sketches: dict[str, list[int]] = {}
    seen_bodies: set[str] = set()
    for key, markdown in sorted(bodies.items()):
        body = body_of(markdown)
        if body in seen_bodies:
            continue
        seen_bodies.add(body)
        found = _shingles(body)
        if len(found) < MIN_SHINGLES:
            continue
        shingles[key] = found
        sketches[key] = heapq.nsmallest(SKETCH, found)
    postings: dict[int, list[str]] = defaultdict(list)
    for key, sketch in sketches.items():
        for value in sketch:
            postings[value].append(key)
    shared: Counter[tuple[str, str]] = Counter()
    for keys in postings.values():
        if len(keys) > 1:
            for i, a in enumerate(keys):
                for b in keys[i + 1 :]:
                    shared[(a, b)] += 1
    pairs = []
    least = max(1, int(SKETCH * threshold * 0.5))
    for (a, b), count in shared.items():
        if count < min(least, len(sketches[a]), len(sketches[b])):
            continue
        sa, sb = shingles[a], shingles[b]
        similarity = len(sa & sb) / len(sa | sb)
        if similarity >= threshold:
            pairs.append(Near(a, b, round(similarity, 3)))
    return sorted(pairs, key=lambda p: (-p.similarity, p.a, p.b))


def clusters(pairs: list[Near]) -> list[list[str]]:
    """The pairs joined into groups (each sorted)."""
    parent: dict[str, str] = {}

    def root(key: str) -> str:
        while parent.setdefault(key, key) != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    for pair in pairs:
        parent[root(pair.a)] = root(pair.b)
    groups: dict[str, list[str]] = defaultdict(list)
    for key in parent:
        groups[root(key)].append(key)
    return sorted(sorted(g) for g in groups.values() if len(g) > 1)
