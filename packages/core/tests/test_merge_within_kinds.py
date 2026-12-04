"""One thing a document names under the ontology's kind in one batch and under a kind it
proposes in another is one thing of the ontology's kind (merge_within)."""

from core.documents.extract import Validated
from core.documents.model import ClassProposal, DocumentEntity, Evidence, RelationProposal
from core.documents.resolve import merge_within

SAID = [Evidence(segment=0, quote="x", start=0, end=1)]


def thing(id_: str, name: str, concept: str, *, proposed: bool = False, aliases=()):
    return DocumentEntity(
        id=id_,
        name=name,
        aliases=list(aliases),
        concept=concept,
        proposed_concept=proposed,
        mentions=SAID,
    )


def kind(name: str) -> ClassProposal:
    return ClassProposal(name=name, label=name, evidence=SAID)


def batch(entities, classes=(), relations=()) -> Validated:
    return Validated(
        entities=list(entities),
        class_proposals=list(classes),
        relation_proposals=list(relations),
    )


def test_a_proposed_kind_for_things_the_ontology_has_a_kind_of_is_folded_into_it():
    merged = merge_within(
        [
            batch(
                [thing("e1", "강남점", "store", aliases=["1호점"]), thing("e2", "판교점", "store")]
            ),
            batch(
                [
                    thing("e3", "강남점", "branch", proposed=True, aliases=["본점"]),
                    thing("e4", "판교점", "branch", proposed=True),
                ],
                classes=[kind("branch")],
                relations=[
                    RelationProposal(
                        name="runs", label="운영", domain="team", range="branch", evidence=SAID
                    )
                ],
            ),
        ]
    )
    assert [(e.name, e.concept, e.proposed_concept) for e in merged.entities] == [
        ("강남점", "store", False),
        ("판교점", "store", False),
    ]
    assert set(merged.entities[0].aliases) == {"1호점", "본점"}
    assert merged.class_proposals == []
    assert merged.relation_proposals[0].range == "store"


def test_two_proposed_kinds_of_one_thing_are_the_first():
    merged = merge_within(
        [
            batch(
                [thing("e1", "2026 년 10 월 운영 회의", "event", proposed=True)], [kind("event")]
            ),
            batch(
                [thing("e2", "2026년 10월 운영 회의", "meeting", proposed=True)], [kind("meeting")]
            ),
        ]
    )
    assert [(e.concept, e.proposed_concept) for e in merged.entities] == [("event", True)]
    assert [c.name for c in merged.class_proposals] == ["event"]


def test_a_proposed_kind_with_a_thing_of_its_own_stays_a_kind():
    merged = merge_within(
        [
            batch([thing("e1", "강남점", "store")]),
            batch(
                [
                    thing("e2", "강남점", "branch", proposed=True),
                    thing("e3", "분당점", "branch", proposed=True),
                ],
                [kind("branch")],
            ),
        ]
    )
    assert sorted((e.name, e.concept) for e in merged.entities) == [
        ("강남점", "branch"),
        ("강남점", "store"),
        ("분당점", "branch"),
    ]
    assert [c.name for c in merged.class_proposals] == ["branch"]


def test_two_kinds_the_ontology_has_are_never_folded():
    merged = merge_within(
        [batch([thing("e1", "Family", "genre")]), batch([thing("e2", "Family", "team")])]
    )
    assert sorted(e.concept for e in merged.entities) == ["genre", "team"]


def said(id_, text, quote, *, segment=0, origin="native", kind="definition", term="강남점"):
    from core.documents.model import DocumentStatement

    return DocumentStatement(
        id=id_,
        kind=kind,
        term=term,
        text=text,
        evidence=Evidence(segment=segment, quote=quote, start=0, end=len(quote), origin=origin),
    )


def statements(*items):
    return merge_within([Validated(statements=[item]) for item in items]).statements


def test_one_quote_read_from_the_text_and_its_page_is_one_saying_however_worded():
    kept = statements(
        said("s1", "강남점은 1호점(store_id 1)이다.", "강남점 = 1호점(store_id 1)", segment=9),
        said(
            "s2",
            "강남점은 1호점이며 store_id는 1이다.",
            "강남점 = 1 호점 (store_id 1)",
            segment=4,
            origin="rendered",
        ),
    )
    assert [s.id for s in kept] == ["s1"]


def test_one_quote_read_twice_in_one_place_is_one_saying():
    kept = statements(
        said("s1", "주요 장르는 Action, Comedy, Drama, Family이다.", "주요 장르 = Action, Comedy"),
        said("s2", "주요 장르는 네 장르로 정의된다.", "주요 장르 = Action, Comedy"),
    )
    assert [s.id for s in kept] == ["s1"]


def test_a_document_saying_one_thing_in_two_places_keeps_both():
    kept = statements(
        said("s1", "강남점은 1호점이다.", "강남점 = 1호점(store_id 1)", segment=2),
        said("s2", "강남점은 1호점이다.", "강남점 = 1호점(store_id 1)", segment=5),
    )
    assert [s.id for s in kept] == ["s1", "s2"]


def test_a_fragment_of_a_quote_is_not_the_saying():
    kept = statements(
        said("s1", "강남점은 본점이다.", "강남점", segment=1),
        said("s2", "강남점은 1호점(store_id 1)이다.", "강남점 = 1호점(store_id 1)", segment=1),
    )
    assert [s.id for s in kept] == ["s1", "s2"]


def test_a_saying_and_its_turn_around_read_from_the_text_and_its_page_stay_two():
    """Two readings of one Office slide (its text and its rendered page), alike letter by
    letter: one saying, unless their readings say one turns it around (StatementShape)."""
    from core.documents.model import StatementShape

    def read(id_, text, negated, origin):
        return said(id_, text, f"{id_} 원문", segment=1, origin=origin).model_copy(
            update={"shape": StatementShape(negated=negated)}
        )

    text = "강남점 매출은 반품 금액과 취소 금액을 모두 포함하여 계산한다."
    page = "강남점 매출은 반품 금액과 취소 금액을 모두 포함하여 계산 한다."
    kept = statements(read("s1", text, False, "native"), read("s2", page, False, "rendered"))
    assert [s.id for s in kept] == ["s1"]
    turned = read("s2", page, True, "rendered")
    kept = statements(read("s1", text, False, "native"), turned)
    assert [s.id for s in kept] == ["s1", "s2"]
