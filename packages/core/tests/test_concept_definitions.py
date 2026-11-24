"""A concept a person defines in words (core.knowledge.concept_definitions): its name split
from the sentence, the sentence read onto the catalog, what a question applies of it, and
what it is a kind of; kept as a term whose refers are made from its structure."""

from datetime import UTC, datetime

import pytest

from core.knowledge.concept_definitions import draft, refers_of
from core.knowledge.definition_structure import (
    DefinedCondition,
    NamedDefinition,
    RelatedRows,
    StructuredDefinition,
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
            name="역세권", mapped=False, unmapped=["500m에 소비상권"], undefined=["소비상권"]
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
            unmapped=["프리미엄 영화 중"],
        )

    found = draft(known, "성인 프리미엄 영화는 프리미엄 영화 중 R 등급인 영화", structure)
    assert found.name == "성인 프리미엄 영화"
    # Its own condition, and the other definition by name: a part only naming it said so.
    assert found.structure.uses == ["프리미엄 영화"]
    assert found.structure.unmapped == []
    assert [c.column for c in found.structure.conditions] == ["rating"]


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
            name="Adult premium films", mapped=False, table="db.film", unmapped=["premium films"]
        ),
    )
    assert found.name == "Adult premium films"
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
            unmapped=["좋은 상권", "상권", "역세권이면서", "소비상권을 가진다"],
            # Bare names, the model's; one already defined, and its own name, are not asked.
            undefined=["역세권", "소비상권", "프리미엄 영화", "좋은 상권", "역세권"],
        )

    found = draft(known, "좋은 상권은 역세권이면서 소비상권을 가진다", structure)
    assert found.undefined == ["역세권", "소비상권"]
    # Its own name is no part left unsaid of it.
    assert found.structure.unmapped == ["역세권이면서", "소비상권을 가진다"]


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
