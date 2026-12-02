"""Things of one kind named alike in different documents: shown as candidates of one
identity, taken as one when the two documents say the same of it beyond its name, or when
a person says so.

A document's entity is its own (core.documents.resolve: only a key, a code or a term ties
it beyond its document). Two documents naming a team or a person the same way may mean
the same one, or not: the reader of the graph is shown the pair as a candidate, and an
editor's decision makes it confirmed (one thing, shown together) or distinct (two).

The name alone never joins two. A pair of namesakes (a name or another name of each the
same; of one concept, or one of a kind the ontology has and the other of a kind its
document proposed, folded into it as one document's kinds fold:
resolve._one_concept_per_name) is joined without a person (JOINED_BASES) when what each
document says of it agrees: both are judged the same knowledge item (a taken `same` link,
core.documents.links); or an attribute that identifies a thing of its kind (an id, an
e-mail, a code: `identifying`) holds the same values in both, or two attributes do; and
no attribute of one name holds other values in the two. A value things of other names
hold alike (직급 대리 of many people) is no evidence. A join is a link of the graph, never
a rewritten IRI: each member of a joined group is linked to its representative, and a
person's decision (distinct) undoes it. A group joined through a third whose two ends
say otherwise is joined nowhere.

Candidates and joins are found among the nodes a reader may see, as the graph is read:
nothing is stored but the decisions.
"""

import json
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from itertools import combinations
from typing import Literal

from core.documents.resolve import normalized
from core.project_graph.model import (
    GraphScope,
    LinkObservation,
    NodeObservation,
    Provenance,
    link,
)

# What a candidate is found by, and what a person's decision on one is recorded as.
CANDIDATE_BASIS = "same-concept-and-name"
DECISION_BASIS = "person-decision"
# A pair joined without a person, by what its documents say beyond the name (module doc):
# both judged the same knowledge item, an identifying attribute, or two attributes alike.
JOINED_BY_ITEM = "same-name-and-knowledge-item"
JOINED_BY_IDENTIFIER = "same-name-and-identifier"
JOINED_BY_ATTRIBUTE = "same-name-and-attributes"
JOINED_BASES = frozenset({JOINED_BY_ITEM, JOINED_BY_IDENTIFIER, JOINED_BY_ATTRIBUTE})
# Every basis of a link between documents' namesakes: none of them ties one to the data.
NAMESAKE_BASES = frozenset({CANDIDATE_BASIS, DECISION_BASIS, *JOINED_BASES})
# A judged link saying a document's entity is the knowledge item itself
# (core.project_graph.connections._judged).
SAME_ITEM = "judged-same:"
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


def names_of(node: NodeObservation) -> frozenset[str]:
    """A document's entity's names, normalized: its label and the other names its document
    calls it by (`aliases`, projection.source_projection; none on a graph made before)."""
    try:
        aliases = json.loads(str(node.properties.get("aliases") or "[]"))
    except ValueError:
        aliases = []
    said = [node.label, *(a for a in aliases if isinstance(a, str))]
    return frozenset(name for name in (normalized(n) for n in said) if name)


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


def _tied(links: Iterable[LinkObservation]) -> set[str]:
    """The nodes tied to the data's identity (a key, a code or a term matched:
    connections), which are no namesake of anything."""
    return {
        endpoint
        for e in links
        if e.kind == "entity_identity"
        and e.judgment == "confirmed"
        and e.basis not in NAMESAKE_BASES
        for endpoint in (e.subject, e.object)
    }


def _eligible(nodes: Mapping[str, NodeObservation], tied: set[str]) -> list[NodeObservation]:
    return [n for n in nodes.values() if namesake_of(n) and n.id not in tied and _documents(n)]


def _kinds_alike(a: NodeObservation, b: NodeObservation) -> bool:
    """One concept; or one of a kind the ontology has and the other of a kind its document
    proposed (`source_proposed`), the proposed folded into the known as within a document.
    Two kinds the ontology has are never one ("Family" a genre and a team), nor two kinds
    proposed apart, nor a node of a graph made before that says neither."""
    if a.properties.get("source_concept") == b.properties.get("source_concept"):
        return True
    proposed = {n.properties.get("source_proposed") for n in (a, b)}
    return proposed == {True, False}


def _alike_pairs(
    entities: list[NodeObservation],
) -> dict[frozenset[str], tuple[NodeObservation, NodeObservation]]:
    """Every pair of namesakes of different documents: a name in common (or another name),
    of alike kinds (_kinds_alike). Each as (first, second) by id."""
    named: dict[str, list[NodeObservation]] = defaultdict(list)
    for node in entities:
        for name in names_of(node):
            named[name].append(node)
    found: dict[frozenset[str], tuple[NodeObservation, NodeObservation]] = {}
    for members in named.values():
        for a, b in combinations(sorted(members, key=lambda n: n.id), 2):
            key = pair(a.id, b.id)
            if (
                a.id != b.id
                and key not in found
                and not _documents(a) & _documents(b)
                and _kinds_alike(a, b)
            ):
                found[key] = (a, b)
    return found


# An attribute naming what tells one thing of its kind from another (its id, e-mail, code,
# number): words of its name, as written (core.documents attributes are named in the
# document's words).
_IDENTIFYING_WORDS = frozenset({"id", "email", "mail", "code", "no", "number", "key", "uuid"})
_IDENTIFYING_PARTS = ("아이디", "이메일", "메일주소", "코드", "번호", "사번", "식별")


def identifying(name: str) -> bool:
    """Whether an attribute's name says it identifies one thing of its kind."""
    words = [w for w in re.split(r"[^0-9a-z]+", name.casefold()) if w]
    return bool(_IDENTIFYING_WORDS & set(words)) or any(p in name for p in _IDENTIFYING_PARTS)


@dataclass
class _Said:
    """What a document says of its entity beyond its name: the knowledge items it is
    judged to be (each with its link's provenance), and its attributes, by name, as the
    values it holds (normalized), with their provenance; the names that identify."""

    items: dict[str, tuple[Provenance, ...]] = field(default_factory=dict)
    attributes: dict[str, set[str]] = field(default_factory=dict)
    proofs: dict[str, tuple[Provenance, ...]] = field(default_factory=dict)
    identifying: set[str] = field(default_factory=set)


def _said(
    nodes: Mapping[str, NodeObservation], links: Iterable[LinkObservation]
) -> dict[str, _Said]:
    said: dict[str, _Said] = defaultdict(_Said)
    for edge in links:
        if (
            edge.kind == "concept_correspondence"
            and edge.judgment == "confirmed"
            and edge.basis.startswith(SAME_ITEM)
        ):
            said[edge.subject].items[edge.object] = edge.provenance
        elif edge.kind == "attribute":
            attribute = nodes.get(edge.object)
            if attribute is None or attribute.kind != "attribute":
                continue
            name = normalized(attribute.label)
            value = normalized(str(attribute.properties.get("value") or attribute.description))
            if name and value:
                of = said[edge.subject]
                of.attributes.setdefault(name, set()).add(value)
                of.proofs[name] = (*of.proofs.get(name, ()), *attribute.provenance)
                if identifying(attribute.label):
                    of.identifying.add(name)
    return said


def _common(
    entities: list[NodeObservation], said: Mapping[str, _Said]
) -> set[tuple[str, frozenset[str]]]:
    """The attributes (a name and its values) things of no name in common hold alike: a
    value many things share (직급 대리), no evidence of which one a thing is."""
    holders: dict[tuple[str, frozenset[str]], list[frozenset[str]]] = defaultdict(list)
    for node in entities:
        of = said.get(node.id)
        for name, values in (of.attributes if of else {}).items():
            holders[(name, frozenset(values))].append(names_of(node))
    return {
        key
        for key, names in holders.items()
        if len(names) > 1 and not frozenset.intersection(*names)
    }


def _contradicts(a: _Said, b: _Said) -> bool:
    """An attribute of one name holding other values in the two."""
    return any(
        a.attributes[n] != b.attributes[n] for n in a.attributes.keys() & b.attributes.keys()
    )


def _joined(
    a: _Said, b: _Said, common: set[tuple[str, frozenset[str]]]
) -> tuple[str, tuple[Provenance, ...]] | None:
    """Why two namesakes are one (their basis, and the provenance of what agrees), or None:
    the same knowledge item; or an identifying attribute agreeing, or two attributes; and
    none contradicting. An attribute things of other names hold alike agrees nothing."""
    if _contradicts(a, b):
        return None
    if items := sorted(a.items.keys() & b.items.keys()):
        return JOINED_BY_ITEM, tuple(p for i in items for p in (*a.items[i], *b.items[i]))
    agreed = sorted(
        n
        for n in a.attributes.keys() & b.attributes.keys()
        if (n, frozenset(a.attributes[n])) not in common
    )
    proof = tuple(p for n in agreed for p in (*a.proofs[n], *b.proofs[n]))
    if any(n in a.identifying or n in b.identifying for n in agreed):
        return JOINED_BY_IDENTIFIER, proof
    if len(agreed) >= 2:
        return JOINED_BY_ATTRIBUTE, proof
    return None


def _components(pairs: Iterable[frozenset[str]]) -> dict[str, str]:
    """Each node of `pairs` -> its group's representative (the least id)."""
    parents: dict[str, str] = {}

    def root(id: str) -> str:
        while parents.setdefault(id, id) != id:
            id = parents[id]
        return id

    for key in pairs:
        a, b = sorted(key)
        x, y = root(a), root(b)
        if x != y:
            parents[max(x, y)] = min(x, y)
    return {id: root(id) for id in parents}


Joined = dict[str, tuple[str, str, tuple[Provenance, ...]]]


def joins(
    nodes: Mapping[str, NodeObservation],
    links: Iterable[LinkObservation],
    entities: list[NodeObservation] | None = None,
    decisions: Mapping[frozenset[str], IdentityDecision] | None = None,
) -> Joined:
    """The namesakes among `nodes` joined by what their documents say (module doc), of one
    scope, a group at a time: each member but its representative (the least id) -> (the
    representative, the basis, the provenance of what agrees). A pair a person decided is
    their decision, never a join; a group holding two whose documents contradict each
    other, or a pair a person said are two, is joined nowhere."""
    links = tuple(links)
    decisions = decisions or {}
    if entities is None:
        entities = _eligible(nodes, _tied(links))
    said = _said(nodes, links)
    common = _common(entities, said)
    none = _Said()
    found = {
        key: why
        for key, (a, b) in _alike_pairs(entities).items()
        if a.scope == b.scope
        and key not in decisions
        and (why := _joined(said.get(a.id, none), said.get(b.id, none), common)) is not None
    }
    roots = _components(found)
    groups: dict[str, list[str]] = defaultdict(list)
    for id, root in roots.items():
        groups[root].append(id)
    distinct = {key for key, d in decisions.items() if d.judgment == "distinct"}
    result: Joined = {}
    for root, members in groups.items():
        if any(
            _contradicts(said.get(a, none), said.get(b, none)) or pair(a, b) in distinct
            for a, b in combinations(members, 2)
        ):
            continue
        for member in members:
            if member == root:
                continue
            # Its own pair with the representative's, else the pairs it was joined by.
            touching = [why for key, why in found.items() if member in key]
            direct = found.get(pair(root, member))
            basis = (direct or touching[0])[0]
            proof = tuple(dict.fromkeys(p for _, ps in touching for p in ps))
            result[member] = (root, basis, proof)
    return result


def joined_pairs(links: Iterable[LinkObservation]) -> set[frozenset[str]]:
    """Every pair of one group the graph's links join (each member is linked to its
    group's representative alone): what a reader of every pair (the documents map, a
    document's connections) reads as one."""
    roots = _components(
        pair(e.subject, e.object)
        for e in links
        if e.kind == "entity_identity" and e.basis in JOINED_BASES and e.judgment == "confirmed"
    )
    groups: dict[str, list[str]] = defaultdict(list)
    for id, root in roots.items():
        groups[root].append(id)
    return {pair(a, b) for members in groups.values() for a, b in combinations(members, 2)}


def candidate_pairs(
    nodes: Mapping[str, NodeObservation], links: Iterable[LinkObservation]
) -> list[tuple[NodeObservation, NodeObservation]]:
    """Every undecided pair of namesakes among `nodes`, of different documents. The graph
    links each group to one of it (namesake_links: a view of the group, not of each
    pair); a document's connections and the documents map are of every pair, so they
    read the pairs here. A pair a person decided, or joined, is the graph's edge of it."""
    links = tuple(links)
    decided = {
        pair(e.subject, e.object)
        for e in links
        if e.kind == "entity_identity" and e.basis == DECISION_BASIS
    } | joined_pairs(links)
    groups: dict[tuple[str, str], list[NodeObservation]] = defaultdict(list)
    for node in _eligible(nodes, _tied(links)):
        groups[namesake_of(node)].append(node)  # type: ignore[index]
    found = []
    for members in groups.values():
        members.sort(key=lambda n: n.id)
        for i, a in enumerate(members):
            for b in members[i + 1 :]:
                if not _documents(a) & _documents(b) and pair(a.id, b.id) not in decided:
                    found.append((a, b))
    return found


def _edge(
    project: str,
    a: NodeObservation,
    b: NodeObservation,
    decided: IdentityDecision | None,
    joined: tuple[str, tuple[Provenance, ...]] | None = None,
) -> LinkObservation:
    """The link of two namesakes: a person's decision, else their join, else a candidate."""
    scope = a.scope if a.scope == b.scope else GraphScope()
    proof = (*a.provenance, *b.provenance)
    if decided is not None:
        basis, judgment = DECISION_BASIS, decided.judgment
    elif joined is not None:
        basis, judgment = joined[0], "confirmed"
        proof = tuple(dict.fromkeys((*proof, *joined[1])))
    else:
        basis, judgment = CANDIDATE_BASIS, "candidate"
    edge = link(
        project,
        a.id,
        b.id,
        "entity_identity",
        proof,
        basis=basis,
        scope=scope,
        judgment=judgment,  # type: ignore[arg-type]
    )
    if decided is not None:
        edge = edge.model_copy(
            update={"decision_id": decided.key, "decision_revision": decided.revision}
        )
    return edge


def namesake_links(
    project: str,
    nodes: Mapping[str, NodeObservation],
    links: tuple[LinkObservation, ...],
    decisions: Mapping[frozenset[str], IdentityDecision],
    focus: str = "",
) -> list[LinkObservation]:
    """The candidates among `nodes` (each pair of documents' entities of one concept and
    one name, neither tied to the data's identity), the groups joined by what their
    documents say (joins: each member linked to its representative), and the decisions on
    them. A decided pair is its decision, two of one joined group are one, not a
    candidate; a decision whose nodes are no longer namesakes (a document read again
    names it otherwise) is left out. Undecided and not joined, each of a group is linked
    to one of it: the node read (`focus`), so it is shown every namesake, else the
    group's first. Namesakes by another name or a folded kind are shown only joined or
    decided."""
    entities = _eligible(nodes, _tied(links))
    joined = joins(nodes, links, entities, decisions)
    group = {member: root for member, (root, _, _) in joined.items()}
    group |= {root: root for root, _, _ in joined.values()}
    groups: dict[tuple[str, str], list[NodeObservation]] = defaultdict(list)
    for node in entities:
        groups[namesake_of(node)].append(node)  # type: ignore[index]
    found: list[LinkObservation] = []
    shown: set[frozenset[str]] = set()
    for members in groups.values():
        # The centre first: the node read, if it is of this group.
        members.sort(key=lambda n: (n.id != focus, n.id))
        for i, a in enumerate(members):
            for b in members[i + 1 :]:
                if _documents(a) & _documents(b):
                    continue  # one document's own two: merged within it, if one
                key = pair(a.id, b.id)
                decided = decisions.get(key)
                if decided is None and (
                    i != 0 or (a.id in group and group.get(b.id) == group[a.id])
                ):
                    # Undecided, one candidate per thing (to the centre) is enough to
                    # show the group; two of one joined group are one, no candidate.
                    continue
                shown.add(key)
                found.append(_edge(project, a, b, decided))
    for key, (a, b) in _alike_pairs(entities).items():
        if key not in shown and (decided := decisions.get(key)) is not None:
            found.append(_edge(project, a, b, decided))
    for member, (root, basis, proof) in sorted(joined.items()):
        found.append(_edge(project, nodes[root], nodes[member], None, (basis, proof)))
    return found
