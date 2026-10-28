from datetime import UTC, datetime

import pytest

from core.documents.model import (
    Attribute,
    Document,
    DocumentAnalysis,
    DocumentEntity,
    DocumentStatement,
    Evidence,
    Segment,
)
from core.project_graph.model import (
    GraphFragment,
    GraphScope,
    NodeObservation,
    Provenance,
    graph_id,
    link,
)
from core.project_graph.projection import source_projection
from core.project_graph.view import authorized, neighbors, ranked, search


def source(document="guide", **changes):
    return Provenance(
        kind="source",
        document_id=document,
        source_unit=document,
        analysis_version=1,
        **changes,
    )


def node(id, *, proof=None, scope=None, kind="concept", **changes):
    return NodeObservation(
        id=id,
        kind=kind,
        label=id,
        provenance=proof or (source(),),
        scope=scope or GraphScope(),
        **changes,
    )


def fragment(nodes, links=(), project="p"):
    return GraphFragment(
        project_id=project,
        unit="guide",
        input_fingerprint="fixed",
        nodes=tuple(nodes),
        links=tuple(links),
    )


def test_permission_filter_precedes_labels_rank_counts_and_search():
    public = node("customer", description="Public source description")
    private = public.model_copy(
        update={
            "label": "Secret customer table with 991 rows",
            "applied": True,
            "provenance": (
                Provenance(
                    kind="database",
                    knowledge_version=1,
                    tables=("secret",),
                ),
            ),
        }
    )
    hidden = node("secret-table", kind="table", proof=private.provenance)
    mixed = node("mixed", proof=(*public.provenance, *private.provenance))
    edge = link("p", public.id, hidden.id, "stored_in", private.provenance, basis="test")
    view = authorized(
        [fragment([public]), fragment([private, hidden, mixed], [edge])],
        lambda p: p.kind == "source",
        project="p",
    )
    assert list(view.nodes) == ["customer"]
    assert view.nodes["customer"].label == "customer"
    assert search(view, "secret") == []
    assert neighbors(view, "customer") == (["customer"], [])
    assert ranked(view)[0]["structure_score"] == 0
    assert "secret" not in repr(view)


def test_independent_support_is_retained_without_exposing_a_denied_support_group():
    public = (source(),)
    private = (Provenance(kind="database", knowledge_version=1, tables=("secret",)),)
    edge = link("p", "a", "b", "explains", private, basis="independent").model_copy(
        update={"supports": (private, public)}
    )
    view = authorized(
        [fragment([node("a"), node("b")], [edge])],
        lambda p: p.kind == "source",
        project="p",
    )
    assert len(view.links) == 1
    assert view.links[0].provenance == public
    assert view.links[0].supports == (public,)
    assert "secret" not in repr(view)


def test_identity_is_typed_scoped_reversible_and_respects_distinct_decisions():
    scope = GraphScope(namespace="service", product="one")
    nodes = [node(id, scope=scope) for id in ("a", "b", "c")]
    proof = (source(),)
    ab = link("p", "a", "b", "concept_correspondence", proof, basis="review", scope=scope)
    bc = link("p", "b", "c", "concept_correspondence", proof, basis="review", scope=scope)
    ac = link(
        "p",
        "a",
        "c",
        "concept_correspondence",
        proof,
        basis="review",
        scope=scope,
        judgment="distinct",
    )
    view = authorized([fragment(nodes, [ab, bc, ac])], lambda _: True, project="p")
    assert view.representatives == {"a": ("a",), "b": ("b",), "c": ("c",)}
    assert view.conflicted_identities == ("a", "b", "c")
    restored = authorized(
        [fragment(nodes, [ab.model_copy(update={"active": False}), bc, ac])],
        lambda _: True,
        project="p",
    )
    assert restored.representatives == {"a": ("a",), "b": ("b", "c")}
    assert set(restored.nodes) == {"a", "b", "c"}
    for changed in [
        ab.model_copy(update={"judgment": "candidate"}),
        ab.model_copy(update={"kind": "explains"}),
        ab.model_copy(update={"scope": GraphScope()}),
    ]:
        isolated = authorized([fragment(nodes, [changed])], lambda _: True, project="p")
        assert len(isolated.representatives) == 3
    wrong_kind = [nodes[0], nodes[1].model_copy(update={"kind": "entity"})]
    assert (
        len(authorized([fragment(wrong_kind, [ab])], lambda _: True, project="p").representatives)
        == 2
    )


def test_cross_project_fragments_fail_and_literals_have_distinct_ids():
    with pytest.raises(ValueError, match="another project"):
        authorized([fragment([node("a")], project="other")], lambda _: True, project="p")
    assert (
        len(
            {
                graph_id("p", "code_value", [scope, literal])
                for scope in ("column-a", "column-b")
                for literal in ("_", "ACTIVE", "active", " Active ")
            }
        )
        == 8
    )
    assert graph_id("p", "concept", "customer") != graph_id("other", "concept", "customer")


def test_initial_selection_is_stable_bounded_fair_and_does_not_require_db_or_approval():
    originals = [
        node(f"a{i:03}", group="family-a", proof=(source(f"copy{i}"),)) for i in range(1000)
    ] + [node("b", group="family-b")]
    view = authorized([fragment(originals)], lambda _: True, project="p")
    order = [item["id"] for item in ranked(view)]
    assert len(order) == 60
    assert order[:2] == ["a000", "b"]
    assert all(row["family_score"] == 0 for row in ranked(view))
    assert all([item["id"] for item in ranked(view)] == order for _ in range(10))
    assert search(view, "a999") == ["a999"]
    assert len(view.nodes) == 1001


def test_source_projection_restores_type_attribute_and_statement_target_without_model_calls():
    text = "A customer has a normal _ status."
    evidence = Evidence(segment=0, start=0, end=len(text), quote=text)
    document = Document(
        id="guide",
        project_id="p",
        name="Guide",
        media_type="text/plain",
        uploaded_by="owner",
        uploaded_at=datetime.now(UTC),
        analysis_version=1,
    )
    analysis = DocumentAnalysis(
        project_id="p",
        document_id="guide",
        version=1,
        created_at=datetime.now(UTC),
        model="stored",
        prompt_version="stored",
        entities=[
            DocumentEntity(
                id="e1",
                name="Customer",
                concept="customer",
                mentions=[evidence],
                attributes=[Attribute(name="status", value="_", evidence=evidence)],
            )
        ],
        statements=[
            DocumentStatement(
                id="s1",
                kind="fact",
                text=text,
                entities=["e1"],
                evidence=evidence,
            )
        ],
    )
    graph = source_projection(document, analysis, [Segment(index=0, kind="section", text=text)])
    assert graph.model_calls == 0
    assert {"instance_of", "attribute", "about", "evidence_for"} <= {e.kind for e in graph.links}
    assert next(n for n in graph.nodes if n.kind == "attribute").properties["value"] == "_"
    assert all(n.provenance for n in graph.nodes)
    assert not any(n.applied for n in graph.nodes)
    again = source_projection(document, analysis, [Segment(index=0, kind="section", text=text)])
    assert graph == again


def named(id, label, description="", *, kind="concept"):
    return node(id, kind=kind).model_copy(update={"label": label, "description": description})


def test_a_query_of_several_words_finds_what_any_names_and_ranks_more_of_them_first():
    nodes = [
        named("one", "SFDC", "case records"),
        named("two", "security issue", "SFDC cases with a security issue"),
        named("label", "Critical exposure", "none"),
        named("text", "Exposure", "a critical one"),
        named("none", "unrelated"),
    ]
    view = authorized([fragment(nodes)], lambda _: True, project="p")
    # More of the words first; among as many, those whose label has more of them.
    assert search(view, "SFDC security issue") == ["two", "one"]
    assert search(view, "critical exposure") == ["label", "text"]
    assert search(view, "SFDC 케이스 보안 이슈 Critical 노출") == ["label", "one", "text", "two"]
    assert search(view, "absent words") == []


def test_a_query_read_takes_what_it_finds_its_documents_and_structures_and_their_links():
    from core.project_graph.index import finds_any, found_in, search_index

    doc = named("doc", "Guide", kind="document")
    table = named("tbl", "orders", kind="declared_table")
    hit = named("hit", "refund rule")
    miss = named("miss", "shipping")
    links = [
        link("p", "doc", "hit", "explains", (source(),), basis="test"),
        link("p", "miss", "hit", "about", (source(),), basis="test"),
        link("p", "hit", "external-table", "stored_in", (source(),), basis="test"),
    ]
    value = fragment([doc, table, hit, miss], links).model_dump(mode="json")
    kept = found_in(value, ["refund"])
    assert [n["id"] for n in kept["nodes"]] == ["doc", "tbl", "hit"]
    # A link to a node it left out goes; one to a node outside the unit stays.
    assert sorted((e["subject"], e["object"]) for e in kept["links"]) == [
        ("doc", "hit"),
        ("hit", "external-table"),
    ]
    index = search_index({"u": {"project": "p", "document": "guide", "fragments": [value]}})["u"]
    assert finds_any(index, ["refund"]) and not finds_any(index, ["absent"])
    assert finds_any(index, [], "declared_table") and not finds_any(index, [], "api_service")
    assert [n["id"] for f in index["skeleton"]["fragments"] for n in f["nodes"]] == ["doc"]
