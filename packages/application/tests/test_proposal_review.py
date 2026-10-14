from datetime import UTC, datetime

import pytest

from application.documents.proposal_review import change_for, review_key, units
from core.knowledge.edit import ConceptAdd, RelationTypeAdd, TermAdd, apply_changes
from core.knowledge.model import KnowledgeSnapshot, RelationType, TermKnowledge


def snapshot():
    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )


def concept(name):
    return ConceptAdd(
        name=name, label=name, description=f"{name} definition", source="collection:c:i"
    )


def relation(name, domain, range):
    return RelationTypeAdd(
        relation=RelationType(
            name=name,
            label=name,
            domain=domain,
            range=range,
            source="collection:c:i",
        )
    )


def test_relationships_keep_prerequisites_across_the_old_batch_boundary_without_one_giant_group():
    choices = [(concept(f"other_{i}"), [], "s") for i in range(40)]
    choices += [
        (relation("owns", "person", "product"), ["r1"], "s"),
        (relation("works_for", "person", "organization"), ["r2"], "s"),
        (concept("person"), ["p"], "s"),
        (concept("organization"), ["o"], "s"),
        (concept("product"), ["t"], "s"),
    ]
    groups = units(choices)
    assert len(groups) == 42
    relations = [group for group in groups if isinstance(group[-1][0], RelationTypeAdd)]
    assert [len(group) for group in relations] == [3, 3]
    current = snapshot()
    for group in relations:
        current = apply_changes(current, [change for change, _, _ in group])
    assert {c.name for c in current.concepts} == {"person", "product", "organization"}
    assert len(current.relation_types) == 2


def test_only_an_unambiguous_approved_synonym_is_already_known():
    term = TermKnowledge(
        term="Profile",
        meaning="7일  로그인",
        synonyms=["계정"],
        source="manual",
        added_by="u",
        added_at=datetime.now(UTC),
    )
    base = snapshot().model_copy(update={"terms": [term]})
    assert (
        change_for(
            "term", {"term": "profile", "meaning": "7일 로그인"}, base, "", "u", term.added_at, []
        )[1]
        == "applied"
    )
    assert (
        change_for(
            "term", {"term": "계정", "meaning": "7일 로그인"}, base, "", "u", term.added_at, []
        )[1]
        == "applied"
    )
    base = base.model_copy(
        update={"terms": [term, term.model_copy(update={"term": "Other", "meaning": "다른 정의"})]}
    )
    assert (
        change_for(
            "term", {"term": "계정", "meaning": "7일 로그인"}, base, "", "u", term.added_at, []
        )[1]
        == "new"
    )


@pytest.mark.parametrize("template", ["코드 “{}”인 사용자", "value b'{}'", "value r'{}'"])
def test_literal_spacing_difference_is_a_new_definition_even_when_the_term_is_already_known(
    template,
):
    base = snapshot()
    term = TermKnowledge(
        term="Code",
        meaning=template.format("A  B"),
        source="document:a",
        added_by="u",
        added_at=base.created_at,
    )
    base = base.model_copy(update={"terms": [term]})
    change, state = change_for(
        "term",
        {"term": "Code", "meaning": template.format("A B")},
        base,
        "document:b",
        "u",
        base.created_at,
        [],
    )
    assert state == "new" and change is not None


def test_memory_key_tracks_relevant_premises_and_scope_not_whole_knowledge_version():
    base = snapshot()
    term = TermKnowledge(
        term="Profile",
        meaning="7일 로그인",
        source="document:d",
        added_by="u",
        added_at=base.created_at,
    )
    change = TermAdd(term=term)
    key = review_key("p", "document:d", [change], "original", base)
    unrelated = base.model_copy(
        update={"version": 2, "terms": [term.model_copy(update={"term": "Other"})]}
    )
    assert review_key("p", "document:d", [change], "original", unrelated) == key
    assert review_key("p", "document:another", [change], "original", base) != key
    assert review_key("q", "document:d", [change], "original", base) != key
    assert review_key("p", "document:d", [change], "new-source", base) != key
    aliased = unrelated.model_copy(
        update={"terms": [unrelated.terms[0].model_copy(update={"synonyms": ["Profile"]})]}
    )
    assert review_key("p", "document:d", [change], "original", aliased) != key
