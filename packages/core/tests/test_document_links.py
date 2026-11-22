"""What one document is connected to (core.project_graph.document_links), read off an
authorized graph: the data it names, and the documents naming the same data, things and
terms. Synthetic documents only."""

from core.project_graph.document_links import document_connections
from core.project_graph.model import GraphFragment, NodeObservation, Provenance, link
from core.project_graph.view import authorized


def source(document, segment=0, quote="q"):
    return Provenance(
        kind="source",
        document_id=document,
        source_unit=document,
        analysis_version=1,
        segment=segment,
        start=0,
        end=len(quote),
        quote=quote,
    )


DATA = Provenance(kind="database", knowledge_version=1, tables=("dw.accounts",))


def doc(id):
    return NodeObservation(
        id=f"doc:{id}", kind="document", label=f"{id}.pdf", origin_id=id, provenance=(source(id),)
    )


def entity(document, name, concept="team"):
    return NodeObservation(
        id=f"{document}:{name}",
        kind="entity",
        label=name,
        origin_id=name,
        provenance=(source(document, quote=name),),
        properties={"source_concept": concept},
    )


def statement(document, term, text):
    return NodeObservation(
        id=f"{document}:term:{term}",
        kind="statement",
        label=term,
        description=text,
        origin_id="s1",
        provenance=(source(document, quote=text),),
    )


def owned(document, *nodes):
    return [
        link("p", f"doc:{document}", n.id, "evidence_for", n.provenance, basis="b") for n in nodes
    ]


ROW = NodeObservation(
    id="row:123", kind="entity", label="계정 123456789", provenance=(DATA,), applied=True
)


def tied(node):
    return link("p", node.id, ROW.id, "entity_identity", (*node.provenance, DATA), basis="code")


def graph(decisions=None):
    a_account, b_account = (
        entity("a", "123456789", "account"),
        entity("b", "계정 123456789", "account"),
    )
    a_team, c_team = entity("a", "라이브운영팀"), entity("c", "라이브운영팀")
    a_term = statement("a", "활성 사용자", "최근 7일 안에 접속한 사용자")
    b_term = statement("b", "활성 사용자", "최근 30일 안에 결제한 사용자")
    c_term = statement("c", "활성 사용자", "최근  7일 안에 접속한 사용자")
    nodes = [doc("a"), doc("b"), doc("c"), ROW, a_account, b_account, a_team, c_team]
    nodes += [a_term, b_term, c_term]
    links = [
        *owned("a", a_account, a_team, a_term),
        *owned("b", b_account, b_term),
        *owned("c", c_team, c_term),
        tied(a_account),
        tied(b_account),
    ]
    fragments = [
        GraphFragment(
            project_id="p", unit="u", input_fingerprint="f", nodes=tuple(nodes), links=tuple(links)
        )
    ]
    return authorized(fragments, lambda proof: True, project="p", decisions=decisions or {})


def test_a_document_is_connected_by_its_data_its_namesakes_and_its_terms():
    found = document_connections(graph(), "doc:a", "a")
    # The data it names, with the words of it that were tied, and who else names it.
    [row] = found["data"]
    assert row["label"] == "계정 123456789" and row["documents"] == ["b"]
    assert row["via"][0]["own"]["label"] == "123456789"
    assert row["via"][0]["evidence"] == {"segment": 0, "quote": "123456789"}
    by = {d["document_id"]: d for d in found["documents"]}
    assert set(by) == {"b", "c"}
    # A term worded otherwise comes first: what a reader should look at.
    assert found["documents"][0]["document_id"] == "b" and by["b"]["differs"]
    assert [r["kind"] for r in by["b"]["reasons"]] == ["term", "shared_data"]
    assert by["b"]["reasons"][0]["wording"] == "different"
    # The same words (spacing aside), and a namesake left to a person to decide.
    assert not by["c"]["differs"]
    assert {r["kind"]: r.get("wording", r.get("judgment")) for r in by["c"]["reasons"]} == {
        "term": "same",
        "namesake": "candidate",
    }


def test_two_a_person_said_are_two_are_not_connected():
    from core.project_graph.namesakes import IdentityDecision, pair

    decided = {pair("a:라이브운영팀", "c:라이브운영팀"): IdentityDecision("distinct", "k")}
    found = document_connections(graph(decided), "doc:a", "a")
    reasons = next(d for d in found["documents"] if d["document_id"] == "c")["reasons"]
    assert [r["kind"] for r in reasons] == ["term"]


def test_another_document_is_never_its_own_connection_and_an_unknown_document_is_not_found():
    found = document_connections(graph(), "doc:b", "b")
    assert "b" not in {d["document_id"] for d in found["documents"]}
    import pytest

    with pytest.raises(LookupError):
        document_connections(graph(), "doc:z", "z")


def test_the_documents_about_a_table_are_those_tied_to_its_rows_and_those_defining_its_words():
    from core.project_graph.document_links import documents_about

    found = documents_about(
        graph(),
        {"table:accounts"},
        tables=frozenset({"dw.accounts"}),
        names=lambda word: word == "활성 사용자",
    )
    by = {d["document_id"]: [r["kind"] for r in d["reasons"]] for d in found}
    # Rows its words were tied to come before a term merely defined.
    assert by == {"a": ["row", "term"], "b": ["row", "term"], "c": ["term"]}
    assert [d["document_id"] for d in found][-1] == "c"
    row = next(r for r in found[0]["reasons"] if r["kind"] == "row")
    assert row["data"]["label"] == "계정 123456789"
    # No word to define, no rows of it: nothing.
    assert documents_about(graph(), {"table:other"}, tables=frozenset({"dw.other"})) == []


def test_the_datas_nodes_carry_its_words_in_the_projects_other_languages():
    from datetime import UTC, datetime

    from core.knowledge.model import Concept, KnowledgeSnapshot, TextForm
    from core.project_graph.document_links import forms
    from core.project_graph.projection import snapshot_projection

    ja = TextForm(label="顧客", description="取引する相手", basis="b", origin="generated")
    snapshot = KnowledgeSnapshot(
        project_id="p", version=1, created_at=datetime.now(UTC), analysis_runs=[], tables=[],
        joins=[], code_domains=[], metrics=[],
        concepts=[
            Concept(name="customer", label="고객", description="거래 상대", bindings=[],
                    i18n={"ja": ja})
        ],
    )  # fmt: skip
    [concept] = [n for n in snapshot_projection(snapshot).nodes if n.kind == "concept"]
    # Shown as the knowledge prepared it, as a document's node is (shown_properties).
    assert forms(concept) == {"ja": {"label": "顧客", "description": "取引する相手"}}


def test_every_pair_of_namesakes_is_connected_not_only_each_to_the_first():
    """The graph links each group of namesakes to one of it (namesake_links); a document
    naming the thing is connected to every other that does, the first or not, and the
    map holds each pair."""
    from core.project_graph.document_map import document_map

    teams = [entity(d, "라이브운영팀") for d in ("a", "b", "c")]
    fragments = [
        GraphFragment(
            project_id="p", unit="u", input_fingerprint="f",
            nodes=(*[doc(d) for d in ("a", "b", "c")], *teams),
            links=tuple(link for d, t in zip("abc", teams, strict=True) for link in owned(d, t)),
        )
    ]  # fmt: skip
    view = authorized(fragments, lambda proof: True, project="p", decisions={})
    for document, others in (("a", {"b", "c"}), ("b", {"a", "c"}), ("c", {"a", "b"})):
        found = document_connections(view, f"doc:{document}", document)
        assert {d["document_id"] for d in found["documents"]} == others, document
    links = {(e["a"], e["b"]): e["kinds"] for e in document_map(view)["links"]}
    assert links == {pair: {"namesake": 1} for pair in (("a", "b"), ("a", "c"), ("b", "c"))}
