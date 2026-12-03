"""What connects a unit's documents, kept small (core.project_graph.connection_index): the
documents map read off it alone is the map of the whole graph, and the units a document
shares a name, a term or the data with are found by its keys. The synthetic graph of
test_document_links."""

from test_document_links import ROW, doc, entity, owned, statement, tied

from core.project_graph.connection_index import (
    connection_fragments,
    decode,
    encode,
    keys,
    related,
)
from core.project_graph.document_map import document_map
from core.project_graph.model import GraphFragment, NodeObservation, link
from core.project_graph.view import authorized


def unit(document, *nodes, links=()):
    attribute = NodeObservation(
        id=f"{document}:attr", kind="attribute", label="속성", provenance=nodes[0].provenance
    )
    return [
        GraphFragment(
            project_id="p", unit=document, input_fingerprint="f",
            nodes=(doc(document), *nodes, attribute, ROW),
            links=(
                *owned(document, *nodes),
                # An entity's attribute: no connection of its document.
                link("p", nodes[0].id, attribute.id, "attribute", nodes[0].provenance, basis="b"),
                *links,
            ),
        )
    ]  # fmt: skip


def units():
    a_account = entity("a", "123456789", "account")
    a_team, a_term = entity("a", "라이브운영팀"), statement("a", "활성 사용자", "최근 7일 접속")
    b_account = entity("b", "계정 123456789", "account")
    b_term = statement("b", "활성 사용자", "최근 30일 결제")
    c_team, c_term = entity("c", "라이브운영팀"), statement("c", "활성 사용자", "최근  7일 접속")
    return {
        "a": unit("a", a_account, a_team, a_term, links=(tied(a_account),)),
        "b": unit("b", b_account, b_term, links=(tied(b_account),)),
        "c": unit("c", c_team, c_term),
        "d": unit("d", entity("d", "다른 팀")),
    }


def view(fragments):
    return authorized(fragments, lambda proof: True, project="p", decisions={})


def test_the_map_of_the_kept_connections_is_the_map_of_the_whole_graph():
    whole = [f for fragments in units().values() for f in fragments]
    kept = [
        GraphFragment.model_validate(f)
        for fragments in units().values()
        for f in decode(encode(connection_fragments(fragments)))
    ]
    assert document_map(view(kept)) == document_map(view(whole))
    # Its things' attributes are kept: they join namesakes (namesakes.joins).
    assert [n.id for f in kept for n in f.nodes if n.kind == "attribute"] == [
        f"{name}:attr" for name in "abcd"
    ]
    assert any(n.id == ROW.id for f in kept for n in f.nodes)


def test_the_map_of_the_kept_connections_joins_namesakes_by_their_attributes():
    """A store named by another name in one document and its code in both: joined by the
    code alone, as the whole graph joins it, so the map read off the kept connections
    shows the two documents connected."""
    import json

    from test_document_links import source

    def store(document, name, aliases=()):
        node = entity(document, name, "store")
        properties = {**node.properties, "source_proposed": False}
        if aliases:
            properties["aliases"] = json.dumps(list(aliases), ensure_ascii=False)
        return node.model_copy(update={"properties": properties})

    def coded(document, node):
        code = NodeObservation(
            id=f"{document}:code",
            kind="attribute",
            label="매장 코드",
            description="GN-01",
            properties={"value": "GN-01", "identifies": True},  # as the reading said
            provenance=(source(document),),
        )
        return [
            GraphFragment(
                project_id="p", unit=document, input_fingerprint="f",
                nodes=(doc(document), node, code),
                links=(
                    *owned(document, node),
                    link("p", node.id, code.id, "attribute", node.provenance, basis="b"),
                ),
            )
        ]  # fmt: skip

    whole = [*coded("a", store("a", "1호점", ["강남점"])), *coded("b", store("b", "강남점"))]
    kept = [
        GraphFragment.model_validate(f)
        for fragments in (whole[:1], whole[1:])
        for f in decode(encode(connection_fragments(fragments)))
    ]
    shown = document_map(view(kept))
    assert shown == document_map(view(whole))
    assert [(link["a"], link["b"], link["kinds"]) for link in shown["links"]] == [
        ("a", "b", {"namesake": 1})
    ]


def test_a_document_finds_the_units_sharing_a_name_a_term_or_the_data_by_their_keys():
    keyed = {
        name: keys({"fragments": connection_fragments(fragments), "links": None})
        for name, fragments in units().items()
    }
    # By its name, of whatever kind (a namesake joined may be of a kind folded into its).
    assert ("namesake", "라이브운영팀") in keyed["a"]
    assert ("term", "활성사용자") in keyed["b"]  # normalized
    assert ("data", ROW.id) in keyed["b"]
    # b shares the row and the term with a, c the team's name and the term; d nothing.
    assert related(keyed, "a") == ["b", "c"]
    assert related(keyed, "d") == []
