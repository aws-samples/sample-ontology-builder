"""Documents' namesakes joined as one thing by what their documents say beyond the name,
never by the name alone (core.project_graph.namesakes.joins)."""

import json

from core.project_graph.model import (
    GraphFragment,
    GraphScope,
    NodeObservation,
    Provenance,
    link,
)
from core.project_graph.namesakes import (
    JOINED_BY_ATTRIBUTE,
    JOINED_BY_IDENTIFIER,
    JOINED_BY_ITEM,
    IdentityDecision,
    candidate_pairs,
    joined_pairs,
    pair,
)
from core.project_graph.view import authorized


def store(id, document, name="강남점", *, concept="store", proposed=False, aliases=(), scope=None):
    properties = {"source_concept": concept, "source_proposed": proposed}
    if aliases:
        properties["aliases"] = json.dumps(list(aliases), ensure_ascii=False)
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
        properties=properties,
    )


def attribute(owner, name, value):
    """An attribute node of `owner` and its link, as source_projection writes them."""
    node = NodeObservation(
        id=f"{owner.id}:{name}:{value}",
        kind="attribute",
        label=name,
        description=value,
        provenance=owner.provenance,
        properties={"value": value},
    )
    edge = link("p", owner.id, node.id, "attribute", owner.provenance, basis="declared-attribute")
    return node, edge


def view(entities, attributes=(), links=(), decisions=None):
    fragment = GraphFragment(
        project_id="p",
        unit="u",
        input_fingerprint="f",
        nodes=(*entities, *(node for node, _ in attributes)),
        links=(*(edge for _, edge in attributes), *links),
    )
    return authorized([fragment], lambda _: True, project="p", decisions=decisions or {})


def identities(graph):
    return {
        (e.subject, e.object, e.judgment)
        for e in graph.links
        if e.kind == "entity_identity" and e.subject.startswith("e")
    }


def one(graph, a, b):
    return graph.original_to_representative[a] == graph.original_to_representative[b]


def coded(*owners, code="GN-01"):
    """Each owner's identifying attribute (its store code), the same in all."""
    return [attribute(owner, "매장 코드", code) for owner in owners]


def test_two_documents_naming_a_store_by_one_code_are_one_store():
    a, b = store("e1", "memo"), store("e2", "plan")
    graph = view([a, b], coded(a, b))
    [edge] = [e for e in graph.links if e.kind == "entity_identity"]
    assert (edge.judgment, edge.basis) == ("confirmed", JOINED_BY_IDENTIFIER)
    # Joined by a link and shown as one; neither node is rewritten.
    assert one(graph, "e1", "e2")
    assert {"e1", "e2"} <= set(graph.nodes)
    # Two attributes alike, of no identifying name, are evidence too.
    said = [
        attribute(a, "주소", "서울 강남구 1"),
        attribute(b, "주소", "서울 강남구 1"),
        attribute(a, "전화", "02-1"),
        attribute(b, "전화", "02-1"),
    ]
    [edge] = [e for e in view([a, b], said).links if e.kind == "entity_identity"]
    assert (edge.judgment, edge.basis) == ("confirmed", JOINED_BY_ATTRIBUTE)


def test_one_ordinary_attribute_alike_never_joins_two_people_of_one_name():
    """Two documents naming 김민수, each a 대리: two people, maybe; never one by that."""
    a = store("e1", "memo", "김민수", concept="person")
    b = store("e2", "plan", "김민수", concept="person")
    graph = view([a, b], [attribute(a, "직급", "대리"), attribute(b, "직급", "대리")])
    assert identities(graph) == {("e1", "e2", "candidate")}
    assert not one(graph, "e1", "e2")


def test_a_value_people_of_other_names_hold_alike_is_no_evidence():
    """직급 대리 and 부서 영업팀 are said of 이영희 too: they tell no one apart."""
    a = store("e1", "memo", "김민수", concept="person")
    b = store("e2", "plan", "김민수", concept="person")
    c = store("e3", "notes", "이영희", concept="person")
    said = [
        attribute(n, name, value)
        for n in (a, b, c)
        for name, value in (("직급", "대리"), ("부서", "영업팀"))
    ]
    graph = view([a, b, c], said)
    assert not any(judgment == "confirmed" for *_, judgment in identities(graph))
    # An identifying one held alike by the two, and by no one else, joins them.
    joined = view([a, b, c], [*said, *coded(a, b, code="kms@example.com")])
    assert one(joined, "e1", "e2") and not one(joined, "e1", "e3")


def test_an_attribute_said_otherwise_keeps_namesakes_apart_however_much_else_agrees():
    a, b = store("e1", "memo"), store("e2", "plan")
    graph = view(
        [a, b],
        [*coded(a, b), attribute(a, "개점일", "2020-01-01"), attribute(b, "개점일", "2021-05-01")],
    )
    assert identities(graph) == {("e1", "e2", "candidate")}
    assert not one(graph, "e1", "e2")


def test_the_name_alone_never_joins_two():
    a, b = store("e1", "memo"), store("e2", "plan")
    assert identities(view([a, b])) == {("e1", "e2", "candidate")}
    # Attributes of other names say nothing either way.
    graph = view([a, b], [attribute(a, "주소", "강남구"), attribute(b, "전화", "02-1")])
    assert identities(graph) == {("e1", "e2", "candidate")}
    assert not one(graph, "e1", "e2")


def test_both_judged_the_same_knowledge_item_are_one_and_kinds_of_it_are_not():
    a, b = store("e1", "memo"), store("e2", "plan")
    concept = NodeObservation(
        id="concept-store",
        kind="concept",
        label="store",
        provenance=(Provenance(kind="project", knowledge_version=1),),
        source_type="database",
    )

    def judged(owner, relation):
        return link(
            "p",
            owner.id,
            concept.id,
            "concept_correspondence",
            owner.provenance,
            basis=f"judged-{relation}:0.92:documents-links-1",
        )

    graph = view([a, b, concept], links=[judged(a, "same"), judged(b, "same")])
    [edge] = [e for e in graph.links if e.kind == "entity_identity"]
    assert (edge.judgment, edge.basis) == ("confirmed", JOINED_BY_ITEM)
    assert one(graph, "e1", "e2")
    # Each one of the item's kind is no evidence they are the same one.
    kinds = view([a, b, concept], links=[judged(a, "kind_of"), judged(b, "kind_of")])
    assert identities(kinds) == {("e1", "e2", "candidate")}


def test_a_kind_one_document_proposed_folds_into_the_kind_the_other_names():
    known = store("e1", "memo")
    proposed = store("e2", "plan", concept="branch", proposed=True)
    graph = view([known, proposed], coded(known, proposed))
    assert identities(graph) == {("e1", "e2", "confirmed")}
    assert one(graph, "e1", "e2")
    # Two kinds the ontology has are never one: a genre and a team of one name.
    genre = store("e3", "memo", "Family", concept="genre")
    team = store("e4", "plan", "Family", concept="team")
    assert identities(view([genre, team], coded(genre, team))) == set()
    # Nor two kinds proposed apart, nor a node of a graph made before that says neither.
    branch = store("e5", "memo", concept="branch", proposed=True)
    shop = store("e6", "plan", concept="shop", proposed=True)
    old = NodeObservation.model_validate(
        {
            **store("e7", "notes", concept="outlet").model_dump(),
            "properties": {"source_concept": "outlet"},
        }
    )
    nodes = [branch, shop, old]
    assert identities(view(nodes, coded(*nodes))) == set()


def test_another_name_of_one_is_the_name_of_the_other():
    a = store("e1", "memo", "1호점", aliases=["강남점"])
    b = store("e2", "plan", "강남점")
    graph = view([a, b], coded(a, b))
    assert identities(graph) == {("e1", "e2", "confirmed")}
    # By another name, with nothing said alike, they are no candidate (as before).
    assert identities(view([a, b])) == set()


def test_a_person_undoes_a_join_and_a_joined_pair_is_no_candidate():
    a, b, c = store("e1", "memo"), store("e2", "plan"), store("e3", "notes")
    said = coded(a, b)
    graph = view([a, b, c], said)
    assert ("e1", "e2", "confirmed") in identities(graph)
    # The third, of which nothing is said, stays a candidate of each.
    assert {(x.id, y.id) for x, y in candidate_pairs(graph.nodes, graph.links)} == {
        ("e1", "e3"),
        ("e2", "e3"),
    }
    decided = {pair("e1", "e2"): IdentityDecision("distinct", "ENTITY_IDENTITY#a", 1)}
    undone = view([a, b, c], said, decisions=decided)
    assert ("e1", "e2", "distinct") in identities(undone)
    assert not one(undone, "e1", "e2")


def test_a_group_joined_through_a_third_whose_ends_disagree_is_joined_nowhere():
    a, b, c = store("e1", "memo"), store("e2", "plan"), store("e3", "notes")
    said = [
        *coded(a, b),
        attribute(b, "사업자 번호", "123"),
        attribute(c, "사업자 번호", "123"),
        attribute(a, "개점일", "2020"),
        attribute(c, "개점일", "2021"),
    ]
    graph = view([a, b, c], said)
    assert not any(judgment == "confirmed" for *_, judgment in identities(graph))
    assert not one(graph, "e1", "e2") and not one(graph, "e2", "e3")


def test_a_group_of_k_namesakes_joined_is_k_minus_one_links_to_its_representative():
    nodes = [store(f"e{n}", f"doc{n}") for n in range(5)]
    graph = view(nodes, coded(*nodes))
    joined = [e for e in graph.links if e.kind == "entity_identity"]
    assert len(joined) == 4  # not 5 * 4 / 2
    assert {(e.subject, e.object, e.judgment) for e in joined} == {
        ("e0", f"e{n}", "confirmed") for n in range(1, 5)
    }
    assert len(set(graph.original_to_representative[n.id] for n in nodes)) == 1
    # Every pair of it is one to a reader of each pair, and none a candidate.
    assert candidate_pairs(graph.nodes, graph.links) == []
    assert len(joined_pairs(graph.links)) == 10


def test_a_documents_entity_carries_its_other_names_and_whether_its_kind_is_proposed():
    from datetime import UTC, datetime

    from core.documents.model import Document, DocumentAnalysis, DocumentEntity, Evidence, Segment
    from core.project_graph.namesakes import names_of
    from core.project_graph.projection import source_projection

    text = "1호점(강남점)은 본점이다."
    now = datetime.now(UTC)
    document = Document(
        id="memo",
        project_id="p",
        name="Memo",
        media_type="text/plain",
        uploaded_by="u",
        uploaded_at=now,
        status="analyzed",
        analysis_version=1,
        content_version=1,
        segments=1,
    )
    mention = Evidence(segment=0, start=0, end=3, quote="1호점")
    analysis = DocumentAnalysis(
        project_id="p",
        document_id="memo",
        version=1,
        content_version=1,
        created_at=now,
        model="m",
        prompt_version="v",
        entities=[
            DocumentEntity(
                id="e1",
                name="1호점",
                aliases=["강남점"],
                concept="branch",
                proposed_concept=True,
                mentions=[mention],
            )
        ],
    )
    graph = source_projection(document, analysis, [Segment(index=0, kind="section", text=text)])
    [node] = [n for n in graph.nodes if n.kind == "entity"]
    assert names_of(node) == {"1호점", "강남점"}
    assert node.properties["source_proposed"] is True
    # Found by its other names too.
    assert "강남점" in str(node.properties["search_text"])


def test_namesakes_of_two_scopes_are_not_joined():
    a = store("e1", "memo", scope=GraphScope(service="A"))
    b = store("e2", "plan", scope=GraphScope(service="B"))
    graph = view([a, b], coded(a, b))
    assert identities(graph) == {("e1", "e2", "candidate")}
