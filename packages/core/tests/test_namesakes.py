"""Documents' namesakes in the project graph: candidates of one identity until an editor
decides (core.project_graph.namesakes)."""

from core.project_graph.model import (
    GraphFragment,
    GraphScope,
    NodeObservation,
    Provenance,
    link,
)
from core.project_graph.namesakes import CANDIDATE_BASIS, IdentityDecision, pair
from core.project_graph.view import authorized


def entity(id, document, name, concept="team", scope=None, source_type="document"):
    return NodeObservation(
        id=id,
        kind="entity",
        label=name,
        provenance=(
            Provenance(
                kind="source", document_id=document, source_unit=document, analysis_version=1
            ),
        ),
        scope=scope or GraphScope(),
        source_type=source_type,
        properties={"source_concept": concept},
    )


def view(nodes, links=(), decisions=None, permits=lambda _: True):
    fragment = GraphFragment(
        project_id="p", unit="u", input_fingerprint="f", nodes=tuple(nodes), links=tuple(links)
    )
    return authorized([fragment], permits, project="p", decisions=decisions)


def identities(graph):
    return {
        (e.subject, e.object, e.judgment)
        for e in graph.links
        if e.kind == "entity_identity" and e.subject.startswith("e")
    }


def test_one_concept_and_name_in_two_documents_is_a_candidate_never_one_thing():
    nodes = [
        entity("e1", "memo", "라이브운영팀"),
        entity("e2", "plan", "라이브 운영팀"),  # spacing aside, the same name
        entity("e3", "plan", "라이브운영팀", concept="person"),  # another kind of thing
        entity("e4", "memo", "QA팀"),
    ]
    graph = view(nodes, decisions={})
    assert identities(graph) == {("e1", "e2", "candidate")}
    [candidate] = [e for e in graph.links if e.kind == "entity_identity"]
    assert candidate.basis == CANDIDATE_BASIS
    # A candidate is shown, not taken: each is still its own.
    assert graph.original_to_representative["e2"] == "e2"
    # Without decisions given (another reader of the view), none are looked for.
    assert identities(view(nodes)) == set()


def test_a_third_document_joins_the_group_and_a_namesake_tied_to_the_data_is_left_out():
    nodes = [
        entity("e1", "memo", "운영팀"),
        entity("e2", "plan", "운영팀"),
        entity("e3", "notes", "운영팀"),
        entity("e4", "report", "운영팀"),
        NodeObservation(
            id="db-team",
            kind="entity",
            label="운영팀",
            provenance=(Provenance(kind="database", knowledge_version=1, tables=("t",)),),
            source_type="database",
        ),
    ]
    tied = link("p", "e4", "db-team", "entity_identity", nodes[3].provenance, basis="key")
    graph = view(nodes, [tied], decisions={})
    # One candidate a thing is enough to show the group; e4 is the data's already.
    assert identities(graph) == {
        ("e1", "e2", "candidate"),
        ("e1", "e3", "candidate"),
        ("e4", "db-team", "confirmed"),
    }


def test_a_confirmed_pair_is_shown_as_one_and_a_distinct_one_stays_two():
    nodes = [
        entity("e1", "memo", "운영팀"),
        entity("e2", "plan", "운영팀"),
        entity("e3", "notes", "운영팀"),
    ]
    decisions = {
        pair("e1", "e2"): IdentityDecision("confirmed", "ENTITY_IDENTITY#a", 1),
        pair("e1", "e3"): IdentityDecision("distinct", "ENTITY_IDENTITY#b", 1),
    }
    graph = view(nodes, decisions=decisions)
    assert identities(graph) == {("e1", "e2", "confirmed"), ("e1", "e3", "distinct")}
    # Shown together on an editor's word, though their documents say no scope.
    assert graph.original_to_representative["e2"] == graph.original_to_representative["e1"]
    assert graph.original_to_representative["e3"] == "e3"
    confirmed = next(e for e in graph.links if e.judgment == "confirmed")
    assert confirmed.decision_id == "ENTITY_IDENTITY#a"


def test_documents_of_other_scopes_or_unreadable_ones_are_never_one_or_a_candidate():
    nodes = [
        entity("e1", "memo", "운영팀", scope=GraphScope(service="A")),
        entity("e2", "plan", "운영팀", scope=GraphScope(service="B")),
        entity("e3", "secret", "운영팀"),
    ]
    decisions = {pair("e1", "e2"): IdentityDecision("confirmed", "ENTITY_IDENTITY#a", 1)}
    graph = view(nodes, decisions=decisions, permits=lambda proof: proof.document_id != "secret")
    # Decided, but of two scopes: a visible link, never one node.
    assert identities(graph) == {("e1", "e2", "confirmed")}
    assert graph.original_to_representative["e2"] == "e2"
    # A document the reader may not read is no candidate of theirs, nor named to them.
    assert "e3" not in graph.nodes


def test_the_node_read_is_shown_every_namesake_not_only_the_groups_first():
    nodes = [entity(f"e{n}", f"doc{n}", "운영팀") for n in range(5)]
    fragment = GraphFragment(
        project_id="p", unit="u", input_fingerprint="f", nodes=tuple(nodes), links=()
    )
    graph = authorized([fragment], lambda _: True, project="p", decisions={}, focus="e3")
    assert {e.object if e.subject == "e3" else e.subject for e in graph.links} == {
        "e0",
        "e1",
        "e2",
        "e4",
    }
