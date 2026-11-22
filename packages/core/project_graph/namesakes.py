"""Things of one kind named alike in different documents: shown as candidates of one
identity, never taken as one until a person says so.

A document's entity is its own (core.documents.resolve: only a key, a code or a term ties
it beyond its document). Two documents naming a team or a person the same way may mean
the same one, or not: the reader of the graph is shown the pair as a candidate, and an
editor's decision makes it confirmed (one thing, shown together) or distinct (two). The
candidates are found among the nodes a reader may see, as the graph is read: nothing is
stored but the decisions.
"""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Literal

from core.documents.resolve import normalized
from core.project_graph.model import GraphScope, LinkObservation, NodeObservation, link

# What a candidate is found by, and what a person's decision on one is recorded as.
CANDIDATE_BASIS = "same-concept-and-name"
DECISION_BASIS = "person-decision"
SOURCE_TYPES = frozenset({"document", "web"})


@dataclass(frozen=True)
class IdentityDecision:
    """An editor's word on two nodes: one thing (confirmed) or two (distinct)."""

    judgment: Literal["confirmed", "distinct"]
    key: str
    revision: int = 0


def pair(a: str, b: str) -> frozenset[str]:
    return frozenset((a, b))


def _documents(node: NodeObservation) -> frozenset[str]:
    return frozenset(p.document_id for p in node.provenance if p.kind == "source")


def namesake_of(node: NodeObservation) -> tuple[str, str] | None:
    """What a document's entity is matched by: its concept and its name, normalized."""
    concept = str(node.properties.get("source_concept") or "")
    name = normalized(node.label)
    if node.kind != "entity" or node.source_type not in SOURCE_TYPES or not concept or not name:
        return None
    return concept, name


def term_of(node: NodeObservation) -> str | None:
    """The word a document's statement says what it means, normalized: None for a
    statement of no term (its label is its text's start) or a finding."""
    if (
        node.kind != "statement"
        or node.source_type not in SOURCE_TYPES
        or node.origin_id.startswith("finding:")
        or not node.description
        or node.label == node.description[:120]
    ):
        return None
    return normalized(node.label) or None


def candidate_pairs(
    nodes: Mapping[str, NodeObservation], links: Iterable[LinkObservation]
) -> list[tuple[NodeObservation, NodeObservation]]:
    """Every undecided pair of namesakes among `nodes`, of different documents. The graph
    links each group to one of it (namesake_links: a view of the group, not of each
    pair); a document's connections and the documents map are of every pair, so they
    read the pairs here. A pair a person decided is the graph's edge of it."""
    decided = {
        pair(e.subject, e.object)
        for e in links
        if e.kind == "entity_identity" and e.basis == DECISION_BASIS
    }
    tied = {
        endpoint
        for e in links
        if e.kind == "entity_identity"
        and e.judgment == "confirmed"
        and e.basis not in {DECISION_BASIS, CANDIDATE_BASIS}
        for endpoint in (e.subject, e.object)
    }
    groups: dict[tuple[str, str], list[NodeObservation]] = defaultdict(list)
    for node in nodes.values():
        key = namesake_of(node)
        if key and node.id not in tied and _documents(node):
            groups[key].append(node)
    found = []
    for members in groups.values():
        members.sort(key=lambda n: n.id)
        for i, a in enumerate(members):
            for b in members[i + 1 :]:
                if not _documents(a) & _documents(b) and pair(a.id, b.id) not in decided:
                    found.append((a, b))
    return found


def namesake_links(
    project: str,
    nodes: Mapping[str, NodeObservation],
    links: tuple[LinkObservation, ...],
    decisions: Mapping[frozenset[str], IdentityDecision],
    focus: str = "",
) -> list[LinkObservation]:
    """The candidates among `nodes` (each pair of documents' entities of one concept and
    one name, neither tied to the data's identity), and the decisions on them. A decided
    pair is its decision, not a candidate; a decision whose nodes are no longer namesakes
    (a document read again names it otherwise) is left out. Undecided, each of a group is
    linked to one of it: the node read (`focus`), so it is shown every namesake, else the
    group's first."""
    tied = {
        endpoint
        for e in links
        if e.kind == "entity_identity" and e.judgment == "confirmed"
        for endpoint in (e.subject, e.object)
    }
    groups: dict[tuple[str, str], list[NodeObservation]] = defaultdict(list)
    for node in nodes.values():
        key = namesake_of(node)
        if key and node.id not in tied and _documents(node):
            groups[key].append(node)
    found: list[LinkObservation] = []
    for members in groups.values():
        # The centre first: the node read, if it is of this group.
        members.sort(key=lambda n: (n.id != focus, n.id))
        for i, a in enumerate(members):
            for b in members[i + 1 :]:
                if _documents(a) & _documents(b):
                    continue  # one document's own two: merged within it, if one
                decided = decisions.get(pair(a.id, b.id))
                # Undecided, one candidate per thing (to the centre) is enough to show the
                # group; every decided pair is shown as decided.
                if decided is None and i != 0:
                    continue
                scope = a.scope if a.scope == b.scope else GraphScope()
                edge = link(
                    project,
                    a.id,
                    b.id,
                    "entity_identity",
                    (*a.provenance, *b.provenance),
                    basis=DECISION_BASIS if decided else CANDIDATE_BASIS,
                    scope=scope,
                    judgment=decided.judgment if decided else "candidate",
                )
                if decided:
                    edge = edge.model_copy(
                        update={"decision_id": decided.key, "decision_revision": decided.revision}
                    )
                found.append(edge)
    return found
