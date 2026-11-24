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
