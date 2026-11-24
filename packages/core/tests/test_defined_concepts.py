"""A concept a person defined in words, counted as defined (core.query.defined_concepts): placed
where the spec counts its rows, the model's own conditions on its columns replaced, its rows
required present or absent in its days, the concepts it is made of followed, and what it could
not place said; compiled and run as any spec."""

import sys
from datetime import UTC, date, datetime
from pathlib import Path

from core.knowledge.model import (
    DefinitionCondition,
    DefinitionRelated,
    DefinitionStructure,
    TermKnowledge,
)
from core.query.defined_concepts import used, with_definitions
from core.query.plan import compile_plan
from core.query.spec import Condition, Dimension, Measure, Period, QuerySpec, RowsIn

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _plain, _ran, column, join, loaded, snapshot, table

T = date(2026, 7, 31)
AT = datetime(2026, 7, 1, tzinfo=UTC)
FILMS = table(
    "x.films",
    [
        column("film_id", "string", "identifier"),
        column("length", "int", "measure", label="상영 시간"),
        column("rate", "double", "measure", label="대여 요금"),
        column("rating", "string", "code", label="관람 등급"),
    ],
    role="dimension",
    key_columns=["film_id"],
    key_verified=True,
)
RENTALS = table(
    "x.rentals",
    [
        column("rental_id", "string", "identifier"),
        column("film_id", "string", "identifier"),
        column("rented_at", "timestamp", "time"),
    ],
    newest_date="2026-07-31",
)


def term(name: str, structure: DefinitionStructure, **extra) -> TermKnowledge:
    return TermKnowledge(
        term=name, meaning=name, structure=structure, source="person", added_by="a", added_at=AT,
        **extra,
    )  # fmt: skip


def cond(column_: str, op: str, value) -> DefinitionCondition:
    return DefinitionCondition(table="x.films", column=column_, op=op, value=value)


LONG = term(
    "장편 영화", DefinitionStructure(table="x.films", conditions=[cond("length", ">=", "120")])
)
PREMIUM = term(
    "프리미엄 영화",
    DefinitionStructure(table="x.films", conditions=[cond("rate", "=", "4.99")]),
    synonyms=["premium film"],
)
ADULT_PREMIUM = term(
    "성인 프리미엄 영화",
    DefinitionStructure(
        table="x.films", conditions=[cond("rating", "=", "R")], uses=["프리미엄 영화"]
    ),
)
IDLE = term(
    "휴면 영화",
    DefinitionStructure(
        table="x.films",
        related_rows=[
            DefinitionRelated(
                table="x.rentals", within_days=30, time_column="rented_at", absent=True
            )
        ],
    ),
)
KNOWN = snapshot(
    [FILMS, RENTALS],
    [join("x.rentals", "x.films", ("film_id", "film_id"))],
    terms=[LONG, PREMIUM, ADULT_PREMIUM, IDLE],
)
ROWS = {
    "x.films": [
        ("f1", 130, 4.99, "R"),
        ("f2", 120, 0.99, "G"),
        ("f3", 90, 4.99, "PG"),
        ("f4", 150, 4.99, "R"),
    ],
    "x.rentals": [
        ("r1", "f1", datetime(2026, 7, 20, 10)),
        ("r2", "f2", datetime(2026, 5, 1, 10)),
        ("r3", "f3", datetime(2026, 7, 2, 0)),
        ("r4", "f4", datetime(2026, 6, 30, 23)),
    ],
}
FILMS_COUNTED = Measure(table="x.films", aggregation="count", label="영화 수")


def counted(spec: QuerySpec, question: str):
    held, notes = with_definitions(KNOWN, spec, question, T)
    compiled = compile_plan(KNOWN, held, today_is=T, question=question)
    rows = [tuple(_plain(v) for v in r) for r in _ran(loaded(KNOWN, ROWS), compiled.sql)]
    return rows, held, [n.code for n in notes]


def test_a_condition_is_the_definition_s_whatever_the_model_read():
    # The model read "120분 이상" as more than 120: the definition says at least.
    guessed = QuerySpec(
        answerable=True,
        measures=[FILMS_COUNTED],
        filters=[Condition(table="x.films", column="length", op=">", value="120")],
        used_terms=["장편 영화"],
    )
    rows, held, notes = counted(guessed, "장편 영화는 몇 편?")
    assert rows == [(3,)]
    assert held.filters == [Condition(table="x.films", column="length", op=">=", value="120")]
    assert notes == ["defined.conditions"]
    # The model naming none of it: the question's words do.
    rows, _, _ = counted(QuerySpec(answerable=True, measures=[FILMS_COUNTED]), "장편 영화 수")
    assert rows == [(3,)]


def test_a_concept_made_of_another_is_held_to_both_and_named_in_any_of_its_words():
    rows, held, _ = counted(
        QuerySpec(answerable=True, measures=[FILMS_COUNTED]), "성인 프리미엄 영화는 몇 편이야"
    )
    # R and 4.99: f1, f4. The shorter name inside the longer is not a concept of its own here,
    # but is one of what it is made of.
    assert rows == [(2,)]
    assert [t.term for t in used(KNOWN, held, "성인 프리미엄 영화")] == [
        "성인 프리미엄 영화",
        "프리미엄 영화",
    ]
    rows, _, _ = counted(
        QuerySpec(answerable=True, measures=[FILMS_COUNTED]), "How many premium films?"
    )
    assert rows == [(3,)]


def test_rows_required_absent_are_read_in_the_definition_s_days_up_to_the_question_s_end():
    spec = QuerySpec(
        answerable=True,
        measures=[FILMS_COUNTED],
        # The model's guess of the same requirement, replaced.
        rows_in=[RowsIn(table="x.rentals", present=False)],
        used_terms=["휴면 영화"],
    )
    rows, held, notes = counted(spec, "휴면 영화 수")
    # No rental 07-02..07-31: f2 (May), f4 (06-30 23:00). f3's at 07-02 00:00 is in.
    assert rows == [(2,)]
    [kept] = held.rows_in
    assert (kept.present, kept.within, kept.subject) == (False, "ever", "x.films")
    assert [(c.op, c.value) for c in kept.filters] == [(">=", "2026-07-02"), ("<", "2026-08-01")]
    assert notes == ["defined.no_rows"]
    # Of a question's period, its days end where the period does.
    june = spec.model_copy(
        update={"period": Period(start=date(2026, 6, 1), end=date(2026, 6, 30), quote="2026년 6월")}
    )
    held, _ = with_definitions(KNOWN, june, "2026년 6월 휴면 영화", T)
    assert [c.value for c in held.rows_in[0].filters] == ["2026-06-01", "2026-07-01"]


def test_a_breakdown_by_its_column_places_nothing_and_one_figure_s_concept_stays_on_it():
    by_rate = QuerySpec(
        answerable=True,
        measures=[FILMS_COUNTED],
        dimensions=[Dimension(table="x.films", column="rate", label="대여 요금")],
    )
    assert with_definitions(KNOWN, by_rate, "프리미엄 영화와 나머지 비교", T) == (by_rate, [])
    # One figure of two the model held to it: replaced there, the other left whole.
    two = QuerySpec(
        answerable=True,
        measures=[
            FILMS_COUNTED.model_copy(
                update={
                    "label": "장편",
                    "filters": [Condition(table="x.films", column="length", op=">", value="119")],
                }
            ),
            FILMS_COUNTED,
        ],
    )
    held, _ = with_definitions(KNOWN, two, "장편 영화 수와 전체 영화 수", T)
    assert held.filters == [] and held.measures[1].filters == []
    assert held.measures[0].filters == [
        Condition(table="x.films", column="length", op=">=", value="120")
    ]


def test_what_it_cannot_place_is_said_and_a_spec_of_none_is_as_it_was():
    near = term(
        "역세권 영화",
        DefinitionStructure(
            table="x.films",
            conditions=[cond("rate", "=", "4.99")],
            related_rows=[DefinitionRelated(table="x.films", within_days=7)],
            unmapped=["역에서 500m 안"],
        ),
    )
    known = KNOWN.model_copy(update={"terms": [near]})
    held, notes = with_definitions(
        known, QuerySpec(answerable=True, measures=[FILMS_COUNTED]), "역세권 영화", T
    )
    # No time column on films: the days are not placed, and said; the words no column says, said.
    assert [n.code for n in notes] == ["defined.conditions", "defined.undated", "defined.unplaced"]
    assert held.rows_in == [] and len(held.filters) == 1
    plain = QuerySpec(answerable=True, measures=[FILMS_COUNTED])
    assert with_definitions(KNOWN, plain, "영화 수", T) == (plain, [])
    # Placed again, the same spec: a stored spec read once more is not changed.
    once, _ = with_definitions(KNOWN, plain, "휴면 영화 수", T)
    assert with_definitions(KNOWN, once, "휴면 영화 수", T)[0] == once


def test_a_relation_of_a_definition_is_said_as_not_in_the_data_with_its_value():
    from core.knowledge.model import DefinitionRelation, RelationParameter, RelationType

    near = term(
        "역 근처 영화",
        DefinitionStructure(
            table="x.films",
            conditions=[cond("rate", "=", "4.99")],
            relations=[
                DefinitionRelation(
                    relation="근처", target_kind="individual", target="강남역", value=300, op="<="
                )
            ],
        ),
    )
    known = KNOWN.model_copy(
        update={
            "terms": [near],
            "relation_types": [
                RelationType(
                    name="근처", label="근처", domain="", range="",
                    parameter=RelationParameter(name="거리", unit="m"),
                )
            ],
        }
    )  # fmt: skip
    held, notes = with_definitions(
        known, QuerySpec(answerable=True, measures=[FILMS_COUNTED]), "역 근처 영화 수", T
    )
    # The condition the data says is counted; the relation is said, never dropped silently.
    assert len(held.filters) == 1
    [unsaid] = [n for n in notes if n.code == "defined.unplaced"]
    assert unsaid.params["parts"] == "강남역 근처 ≤300m"
