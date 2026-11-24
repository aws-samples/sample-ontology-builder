"""A concept a person defines in words (core.knowledge.concept_definitions): its name split
from the sentence, the sentence read onto the catalog, what a question applies of it, and
what it is a kind of; kept as a term whose refers are made from its structure."""

from datetime import UTC, datetime

import pytest

from core.knowledge.concept_definitions import draft, refers_of
from core.knowledge.definition_structure import (
    DefinedCondition,
    DefinedRelates,
    DefinedWord,
    NamedDefinition,
    RelatedRows,
    StructuredDefinition,
    Vague,
)
from core.knowledge.edit import EditError, TermAdd, apply_changes
from core.knowledge.model import (
    ColumnKnowledge,
    Concept,
    ConceptBinding,
    DefinitionCondition,
    DefinitionStructure,
    KnowledgeSnapshot,
    TableKnowledge,
    TermKnowledge,
    TermRef,
)

AT = datetime(2026, 11, 24, tzinfo=UTC)
FILM = TableKnowledge(
    id="db.film", source_id="s", database="db", name="film", label="영화",
    columns=[
        ColumnKnowledge(name="film_id", type="int", label="영화 ID", role="identifier"),
        ColumnKnowledge(name="rental_rate", type="double", label="대여 요금"),
        ColumnKnowledge(name="rating", type="string", label="관람 등급", values=["G", "PG", "R"]),
    ],
)  # fmt: skip
RENTAL = TableKnowledge(
    id="db.rental", source_id="s", database="db", name="rental", label="대여",
    columns=[
        ColumnKnowledge(name="rental_id", type="int", label="대여 ID", role="identifier"),
        ColumnKnowledge(name="film_id", type="int", label="영화 ID"),
        ColumnKnowledge(name="rental_date", type="timestamp", label="대여 일시", role="time"),
    ],
)  # fmt: skip
SNAPSHOT = KnowledgeSnapshot(
    project_id="p", version=1, created_at=AT, analysis_runs=[], tables=[FILM, RENTAL],
    joins=[], code_domains=[], metrics=[],
    concepts=[
        Concept(
            name="film", label="영화", identifiers=["db.film.film_id"],
            bindings=[ConceptBinding(table="db.film", columns=["film_id"], identity=True)],
        )
    ],
)  # fmt: skip


def test_the_name_is_the_model_s_reading_of_the_sentence_or_the_person_s():
    """Read from the sentence's meaning (structured output), never cut from its letters: an
    adjective before the noun ("좋은 상권") is the name's, a word the person gave holds."""
    asked = []

    def structure(snapshot, tables, word, meaning):
        asked.append(word)
        return NamedDefinition(mapped=False, unmapped=["역세권", "소비상권"], name="좋은 상권")

    found = draft(SNAPSHOT, "좋은 상권은 역세권이면서 소비상권을 가진 곳이다", structure)
    assert found.name == "좋은 상권" and asked == [""]
    again = draft(SNAPSHOT, "좋은 상권은 역세권인 곳", structure, name="핵심 상권")
    assert again.name == "핵심 상권" and asked[-1] == "핵심 상권"
    # A reading of no name (or none of its own shape): the person writes it.
    plain = draft(SNAPSHOT, "대여료가 4.99인 영화", lambda *a: StructuredDefinition(mapped=True))
    assert plain.name == ""


def test_a_sentence_is_drafted_as_a_kind_of_its_table_s_concept_with_what_a_question_applies():
    asked = []

    def structure(snapshot, tables, word, meaning):
        asked.append((tables, word, meaning))
        return StructuredDefinition(
            mapped=True,
            table="db.film",
            aggregation="count",
            conditions=[
                DefinedCondition(table="db.film", column="rental_rate", op="=", value="4.99"),
                DefinedCondition(table="db.film", column="rating", op="in", value=["PG", "R"]),
                DefinedCondition(table="db.film", column="rental_rate", op=">", value="0"),
            ],
            related_rows=[
                RelatedRows(table="db.rental", within_days=90, time_column="rental_date")
            ],
        )

    found = draft(SNAPSHOT, "프리미엄 영화는 대여료가 4.99이고 PG나 R 등급인 영화다", structure)
    [(tables, word, _)] = asked
    assert word == "" and "db.film" in tables
    assert found.parent is not None and (found.parent.kind, found.parent.id) == ("concept", "film")
    # `=` and `in` are applied, as a term's values; `>` and the rows required are kept.
    assert found.refers == [
        TermRef(table="db.film", column="rental_rate", values=["4.99"]),
        TermRef(table="db.film", column="rating", values=["PG", "R"]),
    ]
    assert len(found.structure.conditions) == 3 and found.structure.related_rows
    assert found.mapped


def test_what_no_column_says_is_kept_in_the_person_s_words():
    def structure(snapshot, tables, word, meaning):
        return StructuredDefinition(mapped=False, unmapped=["소비상권이 있는"], table="db.film")

    found = draft(SNAPSHOT, "역세권 영화는 소비상권이 있는 영화", structure)
    assert found.structure.unmapped == ["소비상권이 있는"] and not found.mapped
    # A small catalog is read whole, whatever its words rank.
    asked = []
    draft(SNAPSHOT, "역세권은 500m에 소비상권이 있는 곳", lambda *a: asked.append(a[1]))
    assert asked == [["db.film", "db.rental"]]
    # No table to read it against: asked all the same (its name, the concepts it is made of),
    # of no catalog; a model recording nothing keeps the sentence as words.
    empty = SNAPSHOT.model_copy(update={"tables": [], "concepts": []})
    asked.clear()

    def named(snapshot, tables, word, meaning):
        asked.append(tables)
        return NamedDefinition(
            name="역세권",
            mapped=False,
            unmapped=["500m에 소비상권"],
            words=[DefinedWord(word="소비상권", kind="concept")],
        )

    nowhere = draft(empty, "역세권은 500m에 소비상권이 있는 곳", named)
    assert asked == [[]] and nowhere.name == "역세권" and nowhere.undefined == ["소비상권"]
    silent = draft(empty, "역세권은 500m에 소비상권이 있는 곳", lambda *a: None)
    assert silent.structure.unmapped == ["역세권은 500m에 소비상권이 있는 곳"]
    assert silent.name == "" and silent.refers == []


def test_a_defined_term_is_kept_with_refers_made_from_its_structure_and_its_columns_checked():
    structure = DefinitionStructure(
        table="db.film",
        conditions=[
            DefinitionCondition(table="db.film", column="rental_rate", op="=", value="4.99")
        ],
    )
    sent = TermKnowledge(
        term="프리미엄 영화", meaning="대여료가 4.99인 영화", structure=structure,
        # Whatever it was sent with, its refers are its structure's.
        refers=[TermRef(table="db.film", column="rating", values=["G"])],
        source="person", added_by="alice", added_at=AT,
    )  # fmt: skip
    [kept] = apply_changes(SNAPSHOT, [TermAdd(term=sent)]).terms
    assert kept.refers == refers_of(structure)
    assert kept.refers == [TermRef(table="db.film", column="rental_rate", values=["4.99"])]
    wrong = structure.model_copy(
        update={
            "conditions": [DefinitionCondition(table="db.film", column="price", op="=", value="1")]
        }
    )
    with pytest.raises(EditError):
        apply_changes(SNAPSHOT, [TermAdd(term=sent.model_copy(update={"structure": wrong}))])


def test_rows_that_must_not_exist_are_kept_as_absent_and_key_apart_from_those_that_must():
    from core.knowledge.definition_structure import described, structure_key

    def reading(absent):
        return StructuredDefinition(
            mapped=True,
            table="db.film",
            related_rows=[
                RelatedRows(
                    table="db.rental", within_days=90, time_column="rental_date", absent=absent
                )
            ],
        )

    found = draft(SNAPSHOT, "휴면 영화는 최근 90일 동안 대여가 없는 영화", lambda *a: reading(True))
    [kept] = found.structure.related_rows
    assert kept.absent and kept.within_days == 90 and found.refers == []
    assert "db.rental의 행이 없음" in described(SNAPSHOT, reading(True))
    assert structure_key(reading(True)) != structure_key(reading(False))
    # One that must exist keys as it did before absent was read (stored keys hold).
    assert "absent" not in structure_key(reading(False))


def _defined(term, *conditions, uses=()):
    return TermKnowledge(
        term=term, meaning=term, source="person", added_by="alice", added_at=AT,
        structure=DefinitionStructure(
            table="db.film",
            conditions=[DefinitionCondition(table="db.film", column=c, op=o, value=v)
                        for c, o, v in conditions],
            uses=list(uses),
        ),
    )  # fmt: skip


def test_a_definition_naming_another_refers_to_it_never_copying_it():
    premium = _defined("프리미엄 영화", ("rental_rate", "=", "4.99"))
    known = SNAPSHOT.model_copy(update={"terms": [premium]})

    def structure(snapshot, tables, word, meaning):
        return NamedDefinition(
            name="성인 프리미엄 영화",
            mapped=False,
            table="db.film",
            conditions=[DefinedCondition(table="db.film", column="rating", op="=", value="R")],
            words=[DefinedWord(word="프리미엄 영화", kind="concept")],
        )

    found = draft(known, "성인 프리미엄 영화는 프리미엄 영화 중 R 등급인 영화", structure)
    assert found.name == "성인 프리미엄 영화"
    # Its own condition, and the other definition by the word the model read as it.
    assert found.structure.uses == ["프리미엄 영화"]
    assert found.structure.unmapped == []
    assert [c.column for c in found.structure.conditions] == ["rating"]
    # Review F03: a concept said in the negative is no part made of it, whatever the
    # sentence names; the words are kept, whole, as the model left them.
    negated = draft(
        known,
        "일반 영화는 프리미엄 영화가 아닌 영화",
        lambda *a: NamedDefinition(
            name="일반 영화", mapped=False, table="db.film", unmapped=["프리미엄 영화가 아닌"]
        ),
    )
    assert negated.structure.uses == []
    assert negated.structure.unmapped == ["프리미엄 영화가 아닌"]


def test_a_definition_refers_only_to_concepts_defined_and_never_back_to_itself():
    premium = _defined("프리미엄 영화", ("rental_rate", "=", "4.99"))
    adult = _defined("성인 프리미엄 영화", ("rating", "=", "R"), uses=["프리미엄 영화"])
    kept = apply_changes(SNAPSHOT.model_copy(update={"terms": [premium]}), [TermAdd(term=adult)])
    assert {t.term for t in kept.terms} == {"프리미엄 영화", "성인 프리미엄 영화"}
    with pytest.raises(EditError):
        apply_changes(SNAPSHOT, [TermAdd(term=adult)])  # 프리미엄 영화 is no concept defined
    # Redefined to be made of the one made of it: refused.
    looped = _defined("프리미엄 영화", ("rental_rate", "=", "4.99"), uses=["성인 프리미엄 영화"])
    with pytest.raises(EditError):
        apply_changes(kept, [TermAdd(term=looped)])


def test_a_definition_is_named_by_its_words_in_the_sentence_s_language_too():
    from core.knowledge.model import TextForm

    premium = _defined("프리미엄 영화", ("rental_rate", "=", "4.99")).model_copy(
        update={"i18n": {"en": TextForm(label="Premium film", origin="generated", basis="b")}}
    )
    known = SNAPSHOT.model_copy(update={"terms": [premium]})
    found = draft(
        known,
        "Adult premium films are premium films rated R",
        lambda *a: NamedDefinition(
            name="Adult premium films",
            mapped=False,
            table="db.film",
            words=[DefinedWord(word="premium film", kind="concept")],
        ),
    )
    assert found.name == "Adult premium films"
    # The word read as a concept, linked by its name in the sentence's language.
    assert found.structure.uses == ["프리미엄 영화"] and found.structure.unmapped == []


def test_a_sentence_in_another_language_is_read_against_the_concept_it_names_in_it():
    from core.knowledge.model import TextForm

    many = [
        FILM,
        RENTAL,
        *(
            TableKnowledge(id=f"db.t{i}", source_id="s", database="db", name=f"t{i}", columns=[])
            for i in range(12)
        ),
    ]
    film = SNAPSHOT.concepts[0].model_copy(
        update={"i18n": {"ja": TextForm(label="映画", origin="generated", basis="b")}}
    )
    known = SNAPSHOT.model_copy(update={"tables": many, "concepts": [film]})
    asked = []
    draft(known, "長編映画とは上映時間が120分以上の映画", lambda *a: asked.append(a[1]))
    assert asked and "db.film" in asked[0]


def test_the_concepts_it_is_defined_by_that_nothing_says_are_named_to_define_in_turn():
    premium = TermKnowledge(
        term="프리미엄 영화", meaning="대여료가 4.99인 영화", source="person", added_by="a",
        added_at=AT,
    )  # fmt: skip
    known = SNAPSHOT.model_copy(update={"terms": [premium]})

    def structure(snapshot, tables, word, meaning):
        return NamedDefinition(
            name="좋은 상권",
            mapped=False,
            unmapped=["좋은 상권", "상권"],
            # Bare names, the model's; one already defined, and its own name, are not asked.
            words=[
                DefinedWord(word=w, kind="concept")
                for w in ("역세권", "소비상권", "프리미엄 영화", "좋은 상권", "역세권")
            ],
        )

    found = draft(known, "좋은 상권은 역세권이면서 소비상권을 가진다", structure)
    assert found.undefined == ["역세권", "소비상권"]
    # Its own name is no part left unsaid of it; those to define are, until defined.
    assert found.structure.unmapped == ["역세권", "소비상권"]


def test_a_concept_defined_from_within_another_applies_before_it_in_one_change():
    station = TermKnowledge(
        term="역세권", meaning="역세권은 역에서 500m 안",
        structure=DefinitionStructure(unmapped=["역에서 500m 안"]),
        source="person", added_by="a", added_at=AT,
    )  # fmt: skip
    good = TermKnowledge(
        term="좋은 상권", meaning="좋은 상권은 역세권이면서 소비상권을 가진다",
        structure=DefinitionStructure(unmapped=["소비상권을 가진다"], uses=["역세권"]),
        source="person", added_by="a", added_at=AT,
    )  # fmt: skip
    kept = apply_changes(SNAPSHOT, [TermAdd(term=station), TermAdd(term=good)])
    assert [t.term for t in kept.terms] == ["역세권", "좋은 상권"]
    # The other way round, the one it is made of is not there yet: refused, with its name.
    with pytest.raises(EditError, match="역세권"):
        apply_changes(SNAPSHOT, [TermAdd(term=good), TermAdd(term=station)])


def test_a_sentence_naming_nothing_of_a_large_catalog_is_read_against_its_concepts_tables():
    many = [
        FILM,
        RENTAL,
        *(
            TableKnowledge(id=f"db.t{i}", source_id="s", database="db", name=f"t{i}", columns=[])
            for i in range(12)
        ),
    ]
    known = SNAPSHOT.model_copy(update={"tables": many})
    asked = []
    draft(known, "좋은 상권은 역세권이고 그리고 소비상권을 가져", lambda *a: asked.append(a[1]))
    assert asked == [["db.film"]]


def test_each_word_is_the_item_the_knowledge_holds_exactly_else_offered_by_search_else_new():
    from core.knowledge.model import Individual, RelationParameter, RelationType

    known = SNAPSHOT.model_copy(
        update={
            "individuals": [Individual(name="스타벅스", synonyms=["Starbucks", "스벅"])],
            "relation_types": [
                RelationType(
                    name="근처", label="근처", domain="", range="",
                    parameter=RelationParameter(name="거리", unit="m", default=500),
                ),
                RelationType(name="소유", label="소유", domain="film", range="film"),
            ],
        }
    )  # fmt: skip

    def reading(*a):
        return NamedDefinition(
            name="좋은 상권",
            mapped=False,
            # The words themselves written twice: said once, by the words.
            unmapped=["스벅", "근처"],
            words=[
                DefinedWord(word="스벅", kind="individual"),
                DefinedWord(
                    word="근처", kind="relation", vague=Vague(asks="근처는 몇 m?", unit="m")
                ),
                DefinedWord(word="이마트", kind="individual"),
                DefinedWord(word="옆", kind="relation"),
            ],
            relates=[
                DefinedRelates(relation="근처", to="스벅"),
                DefinedRelates(relation="옆", to="이마트", value=50, unit="m"),
            ],
        )

    searched = []

    def search(text, kinds):
        searched.append((text, tuple(kinds)))
        # A relation the search finds by meaning: offered, never taken.
        return [("relation", "근처")] if text == "옆" else []

    found = draft(known, "좋은 상권은 스벅 근처이고 이마트 옆 50m", reading, search=search)
    words = {w.word: w for w in found.vocabulary}
    # Its other word, said exactly: linked, no search.
    assert words["스벅"].match.id == "스타벅스" and ("스벅", ("individual",)) not in searched
    # A relation held, its default offered as the value left unstated.
    assert words["근처"].match.id == "근처" and words["근처"].default == 500
    assert words["근처"].vague.asks == "근처는 몇 m?" and words["근처"].unit == "m"
    # Not held: searched among its kinds, a hit offered, nothing linked.
    assert words["이마트"].match is None and words["이마트"].candidates == []
    assert words["옆"].match is None and [c.id for c in words["옆"].candidates] == ["근처"]
    # Its unit, as the sentence states its value with one.
    assert words["옆"].unit == "m"
    # The relations, to the items (or the new words), with the value said or the default.
    assert [(r.relation, r.target_kind, r.target, r.value) for r in found.structure.relations] == [
        ("근처", "individual", "스타벅스", 500),
        ("옆", "individual", "이마트", 50),
    ]
    # Said by them, no longer left unsaid.
    assert found.structure.unmapped == [] and found.undefined == []


def test_a_definition_s_relations_are_to_items_the_knowledge_holds():
    from core.knowledge.edit import IndividualAdd, IndividualRemove, RelationTypeAdd
    from core.knowledge.model import DefinitionRelation, Individual, RelationType

    near = RelationType(name="근처", label="근처", domain="", range="")
    good = TermKnowledge(
        term="좋은 상권", meaning="스타벅스 근처",
        structure=DefinitionStructure(
            relations=[
                DefinitionRelation(
                    relation="근처", target_kind="individual", target="스타벅스", value=300
                )
            ]
        ),
        source="person", added_by="a", added_at=AT,
    )  # fmt: skip
    kept = apply_changes(
        SNAPSHOT,
        [
            RelationTypeAdd(relation=near),
            IndividualAdd(individual=Individual(name="스타벅스")),
            TermAdd(term=good),
        ],
    )
    assert [t.structure.relations[0].value for t in kept.terms] == [300]
    # Neither may go while a definition names it; nor be named before it is there.
    with pytest.raises(EditError, match="좋은 상권"):
        apply_changes(kept, [IndividualRemove(name="스타벅스")])
    with pytest.raises(EditError, match="근처"):
        apply_changes(SNAPSHOT, [TermAdd(term=good)])


def test_a_relation_relating_nothing_is_no_relation_of_it():
    def reading(*a):
        return NamedDefinition(
            name="역세권",
            mapped=False,
            unmapped=["역으로부터 500m 내"],
            # A particle the model read as a relation, relating nothing.
            words=[
                DefinedWord(word="으로부터", kind="relation"),
                DefinedWord(word="역", kind="individual"),
            ],
        )

    found = draft(SNAPSHOT, "역세권은 역으로부터 500m 내", reading)
    assert [w.word for w in found.vocabulary] == ["역"]


def test_a_value_said_in_another_unit_is_kept_in_the_relation_s_own():
    from core.knowledge.concept_definitions import in_unit
    from core.knowledge.model import RelationParameter, RelationType

    known = SNAPSHOT.model_copy(
        update={
            "relation_types": [
                RelationType(
                    name="거리", label="거리", domain="", range="",
                    parameter=RelationParameter(name="value", unit="m", default=500),
                )
            ]
        }
    )  # fmt: skip

    def reading(*a):
        return NamedDefinition(
            name="외곽 매장",
            mapped=False,
            words=[
                DefinedWord(word="거리", kind="relation"),
                DefinedWord(word="역", kind="individual"),
            ],
            relates=[
                DefinedRelates(relation="거리", to="역", value=2, unit="km", bound="at_least")
            ],
        )

    [far] = draft(known, "외곽 매장은 역에서 2km 이상 떨어진 매장", reading).structure.relations
    assert (far.value, far.op) == (2000, ">=")
    assert in_unit(90, "min", "h") == 1.5 and in_unit(3, "week", "day") == 21
    # Of different things, or no fixed size (a month), or not a code: as said.
    assert in_unit(5, "km", "day") == 5 and in_unit(2, "month", "day") == 2
    assert in_unit(5, "other", "m") == 5


def test_a_unit_the_model_spells_is_one_of_the_codes_else_other():
    # The model's own spelling is no unit the engine reads: kept, as other.
    assert DefinedRelates(relation="거리", to="역", value=2, unit="킬로").unit == "other"
    assert DefinedRelates(relation="거리", to="역", value=2, unit="km").unit == "km"
    assert Vague(asks="근처는?", unit="미터").unit == "other"


def test_a_concept_it_is_made_of_that_nothing_defines_yet_stays_a_part_unsaid():
    found = draft(
        SNAPSHOT,
        "좋은 상권은 역세권이면서 소비상권",
        lambda *a: NamedDefinition(
            name="좋은 상권",
            mapped=False,
            words=[
                DefinedWord(word="역세권", kind="concept"),
                DefinedWord(word="소비상권", kind="concept"),
            ],
        ),
    )
    # To define next, and never left out of the definition kept meanwhile: saved as it is,
    # it is not counted wider than it says (defined_concepts refuses it until defined).
    assert found.undefined == ["역세권", "소비상권"]
    assert found.structure.unmapped == ["역세권", "소비상권"] and not found.mapped


def test_a_word_of_its_name_that_is_its_definition_is_kept_unsaid_and_so_is_one_not_explained():
    # Review E12: "popular" is the whole definition of "popular film": left out, every film.
    found = draft(
        SNAPSHOT,
        "A popular film is a film that is popular",
        lambda *a: NamedDefinition(
            name="popular film", mapped=False, table="db.film", unmapped=["popular"]
        ),
    )
    assert found.structure.unmapped == ["popular"]
    # Its name, or what it is, is still none ("film" of "popular film").
    named = draft(
        SNAPSHOT,
        "A popular film is a film",
        lambda *a: NamedDefinition(
            name="popular film", mapped=False, table="db.film", unmapped=["film", "popular film"]
        ),
    )
    assert named.structure.unmapped == ["A popular film is a film"]
    # Not all said, and nothing named as unsaid: the sentence is.
    silent = draft(
        SNAPSHOT,
        "인기 영화는 사람들이 좋아하는 영화",
        lambda *a: NamedDefinition(name="인기 영화", mapped=False, table="db.film"),
    )
    assert silent.structure.unmapped == ["인기 영화는 사람들이 좋아하는 영화"]
