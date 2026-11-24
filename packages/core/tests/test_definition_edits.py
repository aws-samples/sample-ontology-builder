"""Edits of the concepts people defined (core.knowledge.edit, references): a relation named
before its ends are published as any; a concept another is made of kept while it is; a
definition's sentence and refers changed only by defining it again."""

import sys
from pathlib import Path

import pytest

from core.knowledge.edit import (
    EditError,
    RelationTypeAdd,
    TermRemove,
    TermUpdate,
    apply_changes,
)
from core.knowledge.model import RelationType
from core.knowledge.rdf import ontology_graph
from core.knowledge.references import KnowledgeIntegrityError, validate_references

sys.path.insert(0, str(Path(__file__).parent))
from test_defined_concepts import ADULT_PREMIUM, KNOWN, PREMIUM


def test_a_relation_of_ends_not_said_is_published_and_asserts_no_end():
    near = RelationType(name="near", label="근처", domain="", range="")
    # Review F06: added in the draft, then refused at publication.
    added = apply_changes(KNOWN, [RelationTypeAdd(relation=near)])
    assert validate_references(added) is not None
    from rdflib.namespace import RDFS

    from core.knowledge.rdf import relation_type_property

    g = ontology_graph(added)
    prop = relation_type_property(added.project_id, "near")
    assert not list(g.objects(prop, RDFS.domain)) and not list(g.objects(prop, RDFS.range))


def test_a_concept_another_is_made_of_is_not_removed_while_it_is():
    # Review F09: removed, the concept made of it counted wider, unsaid.
    with pytest.raises(EditError, match="성인 프리미엄 영화"):
        apply_changes(KNOWN, [TermRemove(term=PREMIUM.term)])
    # The one made of it first, then it.
    kept = apply_changes(
        KNOWN, [TermRemove(term=ADULT_PREMIUM.term), TermRemove(term=PREMIUM.term)]
    )
    assert PREMIUM.term not in {t.term for t in kept.terms}
    # A snapshot holding one made of a concept gone is not published.
    broken = KNOWN.model_copy(update={"terms": [t for t in KNOWN.terms if t.term != PREMIUM.term]})
    with pytest.raises(KnowledgeIntegrityError, match="프리미엄 영화"):
        validate_references(broken)


def test_a_definition_s_sentence_and_refers_change_only_by_defining_it_again():
    # Review F11: the structure says 4.99, the refers 0.99: two paths, two definitions.
    with pytest.raises(EditError, match="다시 정의"):
        apply_changes(KNOWN, [TermUpdate(term=PREMIUM.term, meaning="대여료가 0.99인 영화")])
    with pytest.raises(EditError, match="다시 정의"):
        apply_changes(KNOWN, [TermUpdate(term=PREMIUM.term, refers=[])])
    # Its other words are its own to change.
    kept = apply_changes(KNOWN, [TermUpdate(term=PREMIUM.term, synonyms=["고급 영화"])])
    assert next(t for t in kept.terms if t.term == PREMIUM.term).synonyms == ["고급 영화"]


def test_a_concept_a_relation_is_to_is_not_removed_while_it_is():
    from test_defined_concepts import term

    from core.knowledge.model import DefinitionRelation, DefinitionStructure

    near = term(
        "프리미엄 근처 영화",
        DefinitionStructure(
            table="x.films",
            relations=[
                DefinitionRelation(relation="근처", target_kind="term", target=PREMIUM.term)
            ],
        ),
    )
    known = KNOWN.model_copy(
        update={"terms": [t for t in KNOWN.terms if t.term != ADULT_PREMIUM.term] + [near]}
    )
    # Review R06: refused at the edit, and a snapshot so broken is not published.
    with pytest.raises(EditError, match="프리미엄 근처 영화"):
        apply_changes(known, [TermRemove(term=PREMIUM.term)])
    broken = known.model_copy(update={"terms": [t for t in known.terms if t.term != PREMIUM.term]})
    with pytest.raises(KnowledgeIntegrityError, match="프리미엄 영화"):
        validate_references(broken)


def test_a_kind_the_definitions_say_it_is_not_is_refused_and_one_they_cannot_tell_is_kept():
    from test_defined_concepts import LONG, cond, term

    from core.knowledge.edit import TermAdd
    from core.knowledge.model import DefinitionStructure

    # Review R03: 0 or more is no kind of 120 or more (a kind confirmed before it changed).
    wide = term(
        "아무 영화",
        DefinitionStructure(
            table="x.films", conditions=[cond("length", ">=", "0")], broader=[LONG.term]
        ),
    )
    with pytest.raises(EditError, match="한 종류가 아닙니다"):
        apply_changes(KNOWN, [TermAdd(term=wide)])
    narrow = wide.model_copy(
        update={
            "structure": wide.structure.model_copy(
                update={"conditions": [cond("length", ">=", "150")]}
            )
        }
    )
    assert apply_changes(KNOWN, [TermAdd(term=narrow)]).terms[-1].structure.broader == [LONG.term]
    # A wider one of words no column says: the person's word, not the engine's to refuse.
    liked = term("인기 영화", DefinitionStructure(table="x.films", unmapped=["평점이 높은"]))
    known = apply_changes(KNOWN, [TermAdd(term=liked)])
    said = wide.model_copy(
        update={"structure": wide.structure.model_copy(update={"broader": ["인기 영화"]})}
    )
    assert apply_changes(known, [TermAdd(term=said)]).terms[-1].structure.broader == ["인기 영화"]


@pytest.mark.parametrize(
    ("op", "value"),
    [("~", "1"), (">=", []), ("between", ["1"]), ("in", [])],
)
def test_a_condition_the_query_cannot_read_is_refused_when_kept(op, value):
    from test_defined_concepts import term

    from core.knowledge.edit import TermAdd
    from core.knowledge.model import DefinitionCondition, DefinitionStructure

    # Review E06: kept, it crashed inference (IndexError) or the query (ValidationError).
    odd = term(
        "이상한 영화",
        DefinitionStructure(
            table="x.films",
            conditions=[DefinitionCondition(table="x.films", column="length", op=op, value=value)],
        ),
    )
    with pytest.raises(EditError, match="정의를 읽을 수 없습니다"):
        apply_changes(KNOWN, [TermAdd(term=odd)])


@pytest.mark.parametrize("days", [0, -5, 10**9])
def test_days_of_rows_out_of_range_are_refused(days):
    from test_defined_concepts import term

    from core.knowledge.edit import TermAdd
    from core.knowledge.model import DefinitionRelated, DefinitionStructure

    odd = term(
        "기간 이상",
        DefinitionStructure(
            table="x.films",
            related_rows=[
                DefinitionRelated(table="x.rentals", within_days=days, time_column="rented_at")
            ],
        ),
    )
    with pytest.raises(EditError, match="정의를 읽을 수 없습니다"):
        apply_changes(KNOWN, [TermAdd(term=odd)])


def test_a_text_column_s_bounds_compare_as_text_never_as_numbers():
    from test_defined_concepts import term

    from core.knowledge.concept_inference import inferred
    from core.knowledge.edit import TermAdd
    from core.knowledge.model import DefinitionCondition, DefinitionStructure

    def on_rating(name, *bounds):
        return term(
            name,
            DefinitionStructure(
                table="x.films",
                conditions=[
                    DefinitionCondition(table="x.films", column="rating", op=o, value=v)
                    for o, v in bounds
                ],
            ),
        )

    # Review E08: "15" is at least "100" and at most "20" as text: no contradiction.
    kept = apply_changes(KNOWN, [TermAdd(term=on_rating("코드 범위", (">=", "100"), ("<=", "20")))])
    assert kept.terms[-1].term == "코드 범위"
    # Nor a kind of each other read by number order ("2" is at least "10" as text, not "5"... ).
    a, b = on_rating("A", (">=", "10")), on_rating("B", (">=", "5"))
    found = inferred(KNOWN.model_copy(update={"terms": [a, b]}))
    assert not any(i.kind == "kind_of" for i in found)


def test_a_definition_defined_again_is_refused_where_those_resting_on_it_no_longer_hold():
    from test_defined_concepts import cond, term

    from core.knowledge.edit import TermAdd
    from core.knowledge.model import DefinitionStructure

    def at_least(name, value, **more):
        return term(
            name,
            DefinitionStructure(table="x.films", conditions=[cond("length", ">=", value)], **more),
        )

    known = apply_changes(
        KNOWN,
        [
            TermAdd(term=at_least("좋은 영화", "100")),
            TermAdd(term=at_least("최고 영화", "140", broader=["좋은 영화"])),
        ],
    )
    # Review E05: 최고 (140 or more) said a kind of 좋은, which would now be 200 or more.
    with pytest.raises(EditError, match="최고 영화: 정의가 좋은 영화의 한 종류가 아닙니다"):
        apply_changes(known, [TermAdd(term=at_least("좋은 영화", "200"))])
    # One made of it, left no thing: 150 or more within less than 100.
    made = apply_changes(
        KNOWN,
        [
            TermAdd(term=at_least("좋은 영화", "100")),
            TermAdd(term=at_least("긴 좋은 영화", "150", uses=["좋은 영화"])),
        ],
    )
    below = term(
        "좋은 영화",
        DefinitionStructure(table="x.films", conditions=[cond("length", "<", "100")]),
    )
    with pytest.raises(EditError, match="긴 좋은 영화: 정의가 서로 맞지 않습니다"):
        apply_changes(made, [TermAdd(term=below)])
    # Defined again so they still hold: kept.
    assert apply_changes(made, [TermAdd(term=at_least("좋은 영화", "90"))])


def test_only_a_definition_its_refers_say_whole_is_a_default_filter():
    from test_defined_concepts import cond, term

    from core.knowledge.edit import TermAdd
    from core.knowledge.model import DefinitionStructure

    both = term(
        "프리미엄 장편",
        DefinitionStructure(
            table="x.films", conditions=[cond("rate", "=", "4.99"), cond("length", ">=", "120")]
        ),
    )
    # Kept as an edit keeps them, with the refers made of their structures.
    known = apply_changes(KNOWN, [TermAdd(term=PREMIUM), TermAdd(term=both)])
    # Review E04: read by its refers, the 120 would be lost (3 films, not 2).
    for name in ("프리미엄 장편", "성인 프리미엄 영화"):
        with pytest.raises(EditError, match="기본 조건으로 쓸 수 없습니다"):
            apply_changes(known, [TermUpdate(term=name, default_filter=True)])
    kept = apply_changes(known, [TermUpdate(term="프리미엄 영화", default_filter=True)])
    assert next(t for t in kept.terms if t.term == "프리미엄 영화").default_filter


def test_a_concept_a_definition_is_related_to_is_kept_while_it_is_and_merged_with_it():
    from test_defined_concepts import term

    from core.knowledge.edit import ConceptMerge, ConceptRemove, TermAdd
    from core.knowledge.model import Concept, DefinitionRelation, DefinitionStructure, RelationType

    known = KNOWN.model_copy(
        update={
            "concepts": [Concept(name="store", label="매장"), Concept(name="shop", label="상점")],
            "relation_types": [RelationType(name="근처", label="근처", domain="", range="")],
        }
    )
    near = term(
        "매장 근처 영화",
        DefinitionStructure(
            table="x.films",
            relations=[
                DefinitionRelation(
                    relation="근처", target_kind="concept", target="store", value=300, op="<="
                )
            ],
        ),
    )
    known = apply_changes(known, [TermAdd(term=near)])
    # Review E09: removed, accepted by the edit and refused at publication; now refused here.
    with pytest.raises(EditError, match="매장 근처 영화"):
        apply_changes(known, [ConceptRemove(concept="store")])
    # Merged: the relation is to the one kept, and it publishes.
    merged = apply_changes(known, [ConceptMerge(concept="store", into="shop")])
    [relation] = next(t for t in merged.terms if t.term == "매장 근처 영화").structure.relations
    assert relation.target == "shop"
    assert validate_references(merged) is not None


def test_a_condition_said_in_another_form_is_kept_as_one_reading_of_it():
    from test_defined_concepts import term

    from core.knowledge.edit import TermAdd
    from core.knowledge.model import DefinitionCondition, DefinitionStructure

    # Review N05: "IN" and "= [a, b]" are "in"; a list of one, one value.
    said = term(
        "두 요금",
        DefinitionStructure(
            table="x.films",
            conditions=[
                DefinitionCondition(table="x.films", column="rate", op="=", value=["4.99", "0.99"]),
                DefinitionCondition(table="x.films", column="rating", op="IN", value=["R"]),
                DefinitionCondition(table="x.films", column="length", op=">=", value=["100"]),
            ],
        ),
    )
    [kept] = [t for t in apply_changes(KNOWN, [TermAdd(term=said)]).terms if t.term == "두 요금"]
    assert [(c.op, c.value) for c in kept.structure.conditions] == [
        ("in", ["4.99", "0.99"]),
        ("in", ["R"]),
        (">=", "100"),
    ]


def test_a_defined_concept_others_rest_on_is_not_made_a_word_of_no_definition():
    from core.knowledge.edit import TermAdd
    from core.knowledge.model import TermKnowledge

    # Review N11: 성인 프리미엄 영화 is made of 프리미엄 영화.
    plain = TermKnowledge(
        term=PREMIUM.term, meaning="비싼 영화", source="person", added_by="a",
        added_at=PREMIUM.added_at,
    )  # fmt: skip
    with pytest.raises(EditError, match="성인 프리미엄 영화"):
        apply_changes(KNOWN, [TermAdd(term=plain)])


def test_a_concept_a_named_thing_is_one_of_is_not_made_a_word_of_no_definition():
    from core.knowledge.edit import TermAdd
    from core.knowledge.model import Individual, TermKnowledge

    # Review M09: removing it is refused; replacing it by a plain word is too.
    known = KNOWN.model_copy(
        update={"individuals": [Individual(name="봄날카페", kind_of="장편 영화")]}
    )
    plain = TermKnowledge(
        term="장편 영화", meaning="긴 영화", source="person", added_by="a",
        added_at=PREMIUM.added_at,
    )  # fmt: skip
    with pytest.raises(EditError, match="봄날카페"):
        apply_changes(known, [TermAdd(term=plain)])
