"""Authorization first, then reversible representation, deterministic rank and search."""

from collections import defaultdict, deque
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass

from core.project_graph.index import query_words, searched, words_of
from core.project_graph.model import (
    RANKING,
    GraphFragment,
    GraphScope,
    LinkObservation,
    NodeObservation,
    Provenance,
)
from core.project_graph.namesakes import (
    DECISION_BASIS,
    JOINED_BASES,
    IdentityDecision,
    namesake_links,
)

STARTS = frozenset({"concept", "declared_table", "table", "api_service", "code_set"})
STRUCTURES = frozenset({"table", "declared_table", "api_service"})
IDENTITY_KINDS = {
    "concept_correspondence": "concept",
    "entity_identity": "entity",
}


@dataclass(frozen=True)
class GraphView:
    nodes: dict[str, NodeObservation]
    links: tuple[LinkObservation, ...]
    # Keys and members are *authorized original IDs*, never an alias for a hidden node.
    representatives: dict[str, tuple[str, ...]]
    original_to_representative: dict[str, str]
    ranking_policy_version: str = RANKING
    conflicted_identities: tuple[str, ...] = ()


def authorized(
    fragments: Iterable[GraphFragment],
    permits: Callable[[Provenance], bool],
    *,
    project: str,
    decisions: Mapping[frozenset[str], IdentityDecision] | None = None,
    focus: str = "",
) -> GraphView:
    """One readable observation is enough; mixed observations require all dependencies.

    Authorization is supplied from current repositories even for an old manifest.
    This function has no permissive defaults and never returns hidden counts/IDs.
    """
    observations: dict[str, list[NodeObservation]] = defaultdict(list)
    relations: list[LinkObservation] = []
    for fragment in fragments:
        if fragment.project_id != project:
            raise ValueError("Graph fragment belongs to another project")
        for node in fragment.nodes:
            if all(permits(p) for p in node.provenance):
                observations[node.id].append(node)
        for edge in fragment.links:
            groups = tuple(
                group
                for group in (edge.supports or (edge.provenance,))
                if group and all(permits(p) for p in group)
            )
            if groups:
                proof = {p.model_dump_json(): p for group in groups for p in group}
                relations.append(
                    edge.model_copy(
                        update={
                            "provenance": tuple(proof.values()),
                            "supports": groups if edge.supports else (),
                        }
                    )
                )
    nodes = {}
    for id, choices in observations.items():
        # Deterministic authorized label selection; an unreadable preferred label
        # cannot influence this ordering or leak through another description.
        nodes[id] = min(
            choices,
            key=lambda n: (
                not n.applied,
                not n.reviewed,
                n.kind,
                n.label,
                n.description,
                n.model_dump_json(),
            ),
        )
    links = tuple(
        sorted(
            (e for e in relations if e.active and e.subject in nodes and e.object in nodes),
            key=lambda e: (e.id, e.decision_revision),
        )
    )
    if decisions is not None:
        # Documents' namesakes among what may be read: candidates, or as decided.
        links = tuple(
            sorted(
                (*links, *namesake_links(project, nodes, links, decisions, focus)),
                key=lambda e: (e.id, e.decision_revision),
            )
        )
    # Never infer identity from an explanation, type relation or candidate.
    parents = {id: id for id in nodes}

    def root(id):
        while parents[id] != id:
            parents[id] = parents[parents[id]]
            id = parents[id]
        return id

    distinct = {
        frozenset((e.subject, e.object))
        for e in links
        if e.judgment == "distinct" and e.kind in IDENTITY_KINDS
    }
    members = {id: {id} for id in nodes}
    for edge in links:
        required_kind = IDENTITY_KINDS.get(edge.kind)
        if not required_kind or edge.judgment != "confirmed":
            continue
        a, b = nodes[edge.subject], nodes[edge.object]
        if a.kind != required_kind or b.kind != required_kind or a.scope != b.scope:
            continue
        # Empty scope does not demonstrate shared identity scope. Explicit
        # correspondence still remains a visible link, but is not a physical merge.
        # A person's decision on two of one scope is that demonstration (namesakes), and
        # so is what two documents say alike of two namesakes of one scope (their join).
        decided = (edge.basis == DECISION_BASIS and bool(edge.decision_id)) or (
            edge.basis in JOINED_BASES
        )
        if not decided and (edge.scope == GraphScope() or edge.scope != a.scope):
            continue
        left, right = root(a.id), root(b.id)
        if left == right:
            continue
        parent, child = sorted((left, right))
        parents[child] = parent
        members[parent] |= members.pop(child)
    conflicts = set()
    for pair in distinct:
        left, right = tuple(pair) if len(pair) == 2 else (next(iter(pair)),) * 2
        if root(left) == root(right):
            conflicts.add(root(left))
    # Conflicting identity evidence cannot be resolved by edge/hash iteration order.
    originals = {id: id if root(id) in conflicts else root(id) for id in nodes}
    grouped: dict[str, list[str]] = defaultdict(list)
    for id, representative in originals.items():
        grouped[representative].append(id)
    return GraphView(
        nodes,
        links,
        {key: tuple(sorted(ids)) for key, ids in grouped.items()},
        originals,
        conflicted_identities=tuple(sorted(id for id in nodes if root(id) in conflicts)),
    )


def ranked(view: GraphView, limit: int = 60, *, starts: set[str] | None = None) -> list[dict]:
    """Round-robin independent source groups; copies do not get additional turns."""
    adjacent: dict[str, set[str]] = defaultdict(set)
    used: set[str] = set()
    structure_parent = {id: id for id, node in view.nodes.items() if node.kind in STRUCTURES}

    def structure_root(id):
        while structure_parent[id] != id:
            id = structure_parent[id]
        return id

    for edge in view.links:
        if edge.judgment != "confirmed":
            continue
        a, b = (
            view.original_to_representative[edge.subject],
            view.original_to_representative[edge.object],
        )
        adjacent[a].add(b)
        adjacent[b].add(a)
        if edge.kind == "computes":
            used.add(b)
        if (
            edge.kind == "structure_correspondence"
            and a in structure_parent
            and b in structure_parent
        ):
            parent, child = sorted((structure_root(a), structure_root(b)))
            structure_parent[child] = parent
    groups: dict[str, list[dict]] = defaultdict(list)
    if starts is None:
        starts = {"concept"} if any(n.kind == "concept" for n in view.nodes.values()) else STARTS
    for id, original_ids in view.representatives.items():
        candidates = [view.nodes[n] for n in original_ids]
        node = min(candidates, key=lambda n: (not n.applied, not n.reviewed, n.id))
        if node.kind not in starts:
            continue
        families = {
            p.family for n in candidates for p in n.provenance if p.family and p.family_verified
        }
        structures = {
            structure_root(target) for target in adjacent[id] if target in structure_parent
        }
        structure_score, family_score = min(len(structures), 5), min(len(families), 5)
        row = {
            "id": id,
            "score": structure_score + family_score,
            "structure_score": structure_score,
            "family_score": family_score,
            "used_by_metric": id in used,
            "reviewed": any(n.reviewed for n in candidates),
        }
        # Unknown independence shares one bucket instead of rewarding every copy.
        group = node.group or (min(families) if families else "unverified-family")
        groups[group].append(row)
    queues = [
        deque(
            sorted(
                rows,
                key=lambda n: (-n["score"], not n["used_by_metric"], not n["reviewed"], n["id"]),
            )
        )
        for _, rows in sorted(groups.items())
    ]
    result = []
    while queues and len(result) < min(max(limit, 0), 60):
        remaining = []
        for queue in queues:
            if len(result) >= min(max(limit, 0), 60):
                break
            result.append(queue.popleft())
            if queue:
                remaining.append(queue)
        queues = remaining
    return result


def search(view: GraphView, query: str, *, kinds: frozenset[str] = frozenset()) -> list[str]:
    """The nodes with any of the query's words, those with more of them first, then those
    whose label has more, then by label: a query of several words finds what one of them
    names (else five words, one of them a node, find nothing)."""
    words = query_words(query)
    scored = []
    for n in view.nodes.values():
        if kinds and n.kind not in kinds:
            continue
        text = words_of(n.label, n.description, searched(n.properties))
        found = [word for word in words if word in text]
        if words and not found:
            continue
        label = n.label.casefold()
        scored.append((-len(found), -sum(word in label for word in found), label, n.id))
    return [id for *_, id in sorted(scored)]


def neighbors(view: GraphView, node: str) -> tuple[list[str], list[LinkObservation]]:
    if node not in view.nodes:
        raise LookupError("Graph node not found")
    originals = set(view.representatives[view.original_to_representative[node]])
    edges = [e for e in view.links if e.subject in originals or e.object in originals]
    return sorted(
        {endpoint for e in edges for endpoint in (e.subject, e.object)} | originals
    ), edges
