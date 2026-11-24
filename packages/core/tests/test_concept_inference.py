"""What the defined concepts say of one another (core.knowledge.concept_inference): a kind of
which, the same, or no thing at all; read from their structures, followed through the concepts
they are made of; a contradiction refused when it is kept."""

from datetime import UTC, datetime

import pytest

from core.knowledge.concept_inference import Inference, inferred
from core.knowledge.edit import EditError, TermAdd, apply_changes
from core.knowledge.model import (
    ColumnKnowledge,
    DefinitionCondition,
    DefinitionRelated,
    DefinitionRelation,
    DefinitionStructure,
    KnowledgeSnapshot,
    TableKnowledge,
    TermKnowledge,
)

AT = datetime(2026, 11, 24, tzinfo=UTC)
FILM = TableKnowledge(
    id="db.film", source_id="s", database="db", name="film",
    columns=[
        ColumnKnowledge(name="length", type="int"),
        ColumnKnowledge(name="rate", type="double"),
        ColumnKnowledge(name="rating", type="string"),
    ],
)  # fmt: skip
RENTAL = TableKnowledge(
    id="db.rental", source_id="s", database="db", name="rental",
    columns=[ColumnKnowledge(name="rented", type="timestamp", role="time")],
)  # fmt: skip


def c(column: str, op: str, value) -> DefinitionCondition:
    return DefinitionCondition(table="db.film", column=column, op=op, value=value)


def term(name: str, **structure) -> TermKnowledge:
    return TermKnowledge(
        term=name, meaning=name, structure=DefinitionStructure(table="db.film", **structure),
        source="person", added_by="a", added_at=AT,
    )  # fmt: skip


def snapshot(*terms: TermKnowledge) -> KnowledgeSnapshot:
    return KnowledgeSnapshot(
        project_id="p", version=1, created_at=AT, analysis_runs=[], tables=[FILM, RENTAL],
        joins=[], code_domains=[], concepts=[], metrics=[], terms=list(terms),
    )  # fmt: skip


LONG = term("장편 영화", conditions=[c("length", ">=", "120")])
EPIC = term("대작", conditions=[c("length", ">=", "150")])
PREMIUM = term("프리미엄 영화", conditions=[c("rate", "=", "4.99")])
ADULT = term("성인 등급 영화", conditions=[c("rating", "in", ["R", "NC-17"])])
ADULT_PREMIUM = term("성인 프리미엄", conditions=[c("rating", "=", "R")], uses=["프리미엄 영화"])


def test_a_narrower_condition_is_a_kind_of_the_wider_and_a_composition_of_each_part():
    found = set(inferred(snapshot(LONG, EPIC, PREMIUM, ADULT, ADULT_PREMIUM)))
    # 150 or more is 120 or more; R is one of R, NC-17.
    assert Inference("kind_of", "대작", "장편 영화") in found
    assert Inference("kind_of", "성인 프리미엄", "성인 등급 영화") in found
    # What it is made of is said already: never offered again.
    assert Inference("kind_of", "성인 프리미엄", "프리미엄 영화") not in found
    # Unrelated ones say nothing of each other.
    assert not any({i.term, i.other} == {"장편 영화", "프리미엄 영화"} for i in found)


def test_two_names_defined_alike_are_the_same_and_a_value_set_implies_a_range():
    feature = term("장시간 영화", conditions=[c("length", ">", "119")])
    whole = term("정수 장편", conditions=[c("length", "in", ["120", "130"])])
    found = set(inferred(snapshot(LONG, term("긴 영화", conditions=[c("length", ">=", "120")]))))
    assert Inference("same", "긴 영화", "장편 영화") in found
    # Values all in the range: a kind of it. A wider bound is no kind of the narrower; the
    # narrower is one of it (120 or more is more than 119, not the other way round).
    assert Inference("kind_of", "정수 장편", "장편 영화") in set(inferred(snapshot(LONG, whole)))
    wider = set(inferred(snapshot(LONG, feature)))
    assert Inference("kind_of", "장편 영화", "장시간 영화") in wider
    assert Inference("kind_of", "장시간 영화", "장편 영화") not in wider


def test_rows_required_imply_a_wider_window_and_rows_barred_a_narrower_one():
    def rows(days, absent):
        return [
            DefinitionRelated(
                table="db.rental", within_days=days, time_column="rented", absent=absent
            )
        ]

    found = set(
        inferred(
            snapshot(
                term("단골", related_rows=rows(30, False)),
                term("활동", related_rows=rows(90, False)),
                term("휴면", related_rows=rows(90, True)),
                term("깊은 휴면", related_rows=rows(180, True)),
            )
        )
    )
    assert Inference("kind_of", "단골", "활동") in found
    assert Inference("kind_of", "깊은 휴면", "휴면") in found
    assert Inference("kind_of", "휴면", "깊은 휴면") not in found


def test_a_relation_within_a_distance_is_a_kind_of_one_within_a_wider_and_bounds_may_clash():
    def far(value, op):
        return [
            DefinitionRelation(
                relation="거리", target_kind="individual", target="역", value=value, op=op
            )
        ]

    found = set(
        inferred(
            snapshot(
                term("역 300m", relations=far(300, "<=")),
                term("역 500m", relations=far(500, "<=")),
                term("역에서 먼", relations=far(1000, ">=")),
            )
        )
    )
    assert Inference("kind_of", "역 300m", "역 500m") in found
    assert Inference("kind_of", "역 500m", "역 300m") not in found
    assert not any("역에서 먼" in (i.term, i.other) and i.kind == "kind_of" for i in found)
    # Within 100m and at least 200m of one thing: no thing is.
    clash = term("모순", relations=[*far(100, "<="), *far(200, ">=")])
    [said] = inferred(snapshot(clash))
    assert said.kind == "contradiction" and said.why == ("relation|역 거리",)


def test_a_relation_implies_the_same_relation_with_no_value_said():
    def near(value):
        return [
            DefinitionRelation(
                relation="근처", target_kind="individual", target="스타벅스", value=value
            )
        ]

    found = set(
        inferred(
            snapshot(term("스벅 300", relations=near(300)), term("스벅 근처", relations=near(None)))
        )
    )
    assert Inference("kind_of", "스벅 300", "스벅 근처") in found


def test_a_definition_no_thing_can_be_is_said_and_refused_when_kept():
    never = term("없는 영화", conditions=[c("length", ">=", "120"), c("length", "<", "100")])
    [said] = inferred(snapshot(never))
    assert said.kind == "contradiction" and said.why == ("range|length",)
    with pytest.raises(EditError, match="서로 맞지 않습니다"):
        apply_changes(snapshot(), [TermAdd(term=never)])
    # Through what it is made of: R and PG at once.
    pg = term("가족 영화", conditions=[c("rating", "=", "PG")], uses=["성인 프리미엄"])
    with pytest.raises(EditError, match="rating"):
        apply_changes(snapshot(PREMIUM, ADULT_PREMIUM), [TermAdd(term=pg)])


def test_a_draft_is_read_against_the_concepts_kept_and_a_confirmed_kind_is_said_no_more():
    found = inferred(snapshot(LONG), among=[EPIC])
    assert found == [Inference("kind_of", "대작", "장편 영화")]
    confirmed = EPIC.model_copy(
        update={"structure": EPIC.structure.model_copy(update={"broader": ["장편 영화"]})}
    )
    assert inferred(snapshot(LONG), among=[confirmed]) == []
    kept = apply_changes(snapshot(LONG), [TermAdd(term=confirmed)])
    assert kept.terms[-1].structure.broader == ["장편 영화"]


def test_a_kept_form_is_read_as_one_reading_and_no_cycle_is_offered():
    # Review M06: "!= [PG, G]" is "not in"; the two say the same.
    a = term("A", conditions=[c("rating", "!=", ["PG", "G"])])
    b = term("B", conditions=[c("rating", "not in", ["PG", "G"])])
    assert Inference("same", "A", "B") in set(inferred(snapshot(a, b)))
    # Review M04: a kind of one made of it would be a cycle: never offered.
    base = term("기본", conditions=[c("rating", "=", "R")])
    made = term("파생", conditions=[], uses=["기본"])
    assert not any(
        i.kind == "kind_of" and (i.term, i.other) == ("기본", "파생")
        for i in inferred(snapshot(base, made))
    )
