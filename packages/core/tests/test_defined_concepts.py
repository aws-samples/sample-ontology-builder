"""A concept a person defined in words, counted as defined (core.query.defined_concepts): added
beside the question's own conditions, never replacing one, within it or outside of it, its rows
required present or absent in its days, the concepts it is made of followed to the end; one the
data cannot decide refused, never counted by the rest; compiled and run as any spec."""

import sys
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from core.knowledge.model import (
    DefinitionCondition,
    DefinitionRelated,
    DefinitionStructure,
    TermKnowledge,
)
from core.query.defined_concepts import Refused, named, with_definitions
from core.query.held import HeldDefinition
from core.query.plan import compile_plan
from core.query.plan.held import placed
from core.query.spec import Condition, Derived, Dimension, Measure, Period, QuerySpec
from core.query.spec_attempt import PeriodReading, read_meaning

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


def counted(spec: QuerySpec, question: str, known=KNOWN, rows=ROWS):
    held = with_definitions(known, spec, question, T)
    assert held.refused is None, held.refused
    compiled = compile_plan(known, held.spec, today_is=T, question=question)
    got = [tuple(_plain(v) for v in r) for r in _ran(loaded(known, rows), compiled.sql)]
    return got, held.spec, [n.code for n in held.notes]


def asked(**fields) -> QuerySpec:
    return QuerySpec(answerable=True, measures=[FILMS_COUNTED], **fields)


def length_at_least(value: str, defined: str | None = None) -> Condition:
    return Condition(table="x.films", column="length", op=">=", value=value, defined=defined)


def test_a_concept_the_spec_lists_is_counted_as_defined_and_one_only_its_words_say_is_held():
    rows, held, notes = counted(asked(used_terms=["장편 영화"]), "장편 영화는 몇 편?")
    assert rows == [(3,)]
    assert held.filters == [length_at_least("120", "장편 영화")]
    assert notes == ["defined.conditions"]
    # Only the words naming it: no use of it read from them (review N01-N03), and the
    # question kept off the paths that read no definition (answer._held reads `named`).
    plain = asked()
    assert with_definitions(KNOWN, plain, "장편 영화 수", T).spec == plain
    assert named(KNOWN, plain, "장편 영화 수") == ["장편 영화"]


def test_the_question_s_own_condition_narrows_the_concept_and_is_never_replaced():
    # "장편 영화 중 150분 이상": 120 or more and 150 or more, f4 alone (review F02).
    rows, held, _ = counted(
        asked(used_terms=["장편 영화"], filters=[length_at_least("150")]),
        "장편 영화 중 150분 이상인 영화 수",
    )
    assert rows == [(1,)]
    assert held.filters == [length_at_least("150"), length_at_least("120", "장편 영화")]
    # One the definition implies is kept too: the question's, whatever the definition becomes.
    _, held, _ = counted(asked(used_terms=["장편 영화"], filters=[length_at_least("100")]), "장편")
    assert held.filters == [length_at_least("100"), length_at_least("120", "장편 영화")]


def test_a_concept_made_of_another_is_both_and_the_narrower_part_is_kept():
    longer = term(
        "매우 긴 장편 영화",
        DefinitionStructure(
            table="x.films", conditions=[cond("length", ">=", "150")], uses=["장편 영화"]
        ),
    )
    known = KNOWN.model_copy(update={"terms": [*KNOWN.terms, longer]})
    # The parent's 120 does not take the child's 150 away (review F02): f4.
    rows, held, _ = counted(asked(used_terms=["매우 긴 장편 영화"]), "매우 긴 장편", known)
    assert rows == [(1,)]
    assert held.filters == [
        length_at_least("150", "매우 긴 장편 영화"),
        length_at_least("120", "매우 긴 장편 영화"),
    ]
    # R and 4.99: f1, f4; the shorter name inside the longer is one of what it is made of.
    rows, _, _ = counted(asked(used_terms=["성인 프리미엄 영화"]), "성인 프리미엄 영화는 몇 편이야")
    assert rows == [(2,)]


def test_outside_of_a_concept_is_its_complement_a_row_of_no_value_among_them():
    with_unknown = {**ROWS, "x.films": [*ROWS["x.films"], ("f5", 100, None, "G")]}
    # Listed: f2 (0.99) and f5 (no rate) are no premium film.
    rows, held, notes = counted(
        asked(excluded_terms=["프리미엄 영화"]), "프리미엄 영화를 제외한 영화 수", rows=with_unknown
    )
    unpremium = Condition(
        table="x.films", column="rate", op="!=", value="4.99", defined="프리미엄 영화"
    )
    assert rows == [(2,)]
    assert held.filters == [unpremium]
    assert notes == ["defined.excluded"]
    # Recorded as the spec's own: read again, the same.
    held = with_definitions(KNOWN, asked(excluded_terms=["프리미엄 영화"]), "제외", T).spec
    assert held.excluded_terms == ["프리미엄 영화"]
    # Named only, beside the model's own "≠ 4.99": no use of it read from the words; the
    # question's own condition counts it (review F03, R01, N02).
    own = asked(filters=[Condition(table="x.films", column="rate", op="!=", value="4.99")])
    assert with_definitions(KNOWN, own, "프리미엄 영화를 제외한 영화 수", T).spec == own
    # Listed outside of a name no concept goes by that holds one's letters: which to leave
    # out is not known (N04); a plain term's own name, the model's conditions (M03).
    unknown = with_definitions(KNOWN, asked(excluded_terms=["프리미엄"]), "프리미엄 빼고", T)
    assert unknown.refused == Refused("defined.unknown", {"term": "프리미엄"})
    test_accounts = asked(excluded_terms=["테스트 계정"])
    assert with_definitions(KNOWN, test_accounts, "테스트 계정 빼고", T).refused is None
    # Outside of rows required: the other way round.
    rows, _, _ = counted(asked(excluded_terms=["휴면 영화"]), "휴면 영화가 아닌 영화 수")
    assert rows == [(2,)]
    # Outside of two parts at once, or of a bound (its rows of no value would be lost): refused.
    for concept in ("성인 프리미엄 영화", "장편 영화"):
        held = with_definitions(KNOWN, asked(excluded_terms=[concept]), f"{concept} 아닌", T)
        assert held.refused == Refused("defined.no_complement", {"term": concept})


def test_one_figure_s_concept_stays_on_it_and_a_listed_one_is_counted_within_its_breakdown():
    two = QuerySpec(
        answerable=True,
        measures=[
            FILMS_COUNTED.model_copy(update={"label": "장편", "used_terms": ["장편 영화"]}),
            FILMS_COUNTED,
        ],
    )
    rows, held, _ = counted(two, "장편 영화 수와 전체 영화 수")
    assert rows == [(3, 4)]
    assert held.filters == [] and held.measures[1].filters == []
    # Within it, by its own column (review F10): one group of 4.99.
    by_rate = asked(
        used_terms=["프리미엄 영화"],
        dimensions=[Dimension(table="x.films", column="rate", label="대여 요금")],
    )
    rows, _, _ = counted(by_rate, "프리미엄 영화의 대여 요금별 영화 수")
    assert rows == [(4.99, 3)]
    # Named only and broken down by its column: the question compares it with the rest.
    compared = by_rate.model_copy(update={"used_terms": []})
    held = with_definitions(KNOWN, compared, "프리미엄 영화와 나머지를 요금별로 비교", T)
    # Named, not listed: counted as the spec says, and said (review M02).
    assert (held.spec, held.refused) == (compared, None)
    assert [n.code for n in held.notes] == ["defined.unlisted"]


def test_a_documents_rate_is_counted_within_the_concept_its_reference_says():
    adult = Condition(table="x.films", column="rating", op="=", value="R")
    rate = HeldDefinition(
        id="doc:aaaaaaaa",
        term="성인 등급 비율",
        kind="measures",
        table="x.films",
        measures=[
            FILMS_COUNTED.model_copy(update={"filters": [adult]}),
            FILMS_COUNTED,
            Measure(derive=Derived(op="ratio", of=0, other=1), label="비율"),
        ],
        words="R 등급 영화 / 전체 영화",
        whole=True,
    )
    for said, share in (
        ({}, 2 / 4),
        ({"used_terms": ["장편 영화"]}, 2 / 3),
        ({"excluded_terms": ["프리미엄 영화"]}, 0 / 1),
    ):
        reference = Measure(definition=rate.id, label="비율", **said)
        spec = QuerySpec(answerable=True, measures=[reference])
        rows, kept, _ = counted(placed(spec, {rate.id: rate}).spec, "성인 등급 비율")
        assert [r[0] for r in rows] == [pytest.approx(share)]
        # Placed again from what is kept, the concept's conditions once.
        again = placed(kept, {rate.id: rate}).spec
        assert counted(again, "성인 등급 비율")[1] == kept


def test_rows_required_absent_are_read_in_the_definition_s_days_up_to_the_question_s_end():
    rows, held, notes = counted(asked(used_terms=["휴면 영화"]), "휴면 영화 수")
    # No rental 07-02..07-31: f2 (May), f4 (06-30 23:00). f3's at 07-02 00:00 is in.
    assert rows == [(2,)]
    [kept] = held.rows_in
    assert (kept.present, kept.within, kept.subject) == (False, "ever", "x.films")
    assert [(c.op, c.value) for c in kept.filters] == [(">=", "2026-07-02"), ("<", "2026-08-01")]
    assert notes == ["defined.no_rows"]
    # An answer reads it so: with no period of its own, up to the day it is asked.
    asking = PeriodReading(asked(used_terms=["휴면 영화"]), ())
    assert read_meaning(KNOWN, asking, T, "휴면 영화 수").reading.spec.rows_in == [kept]
    june = asked(
        used_terms=["휴면 영화"],
        period=Period(start=date(2026, 6, 1), end=date(2026, 6, 30), quote="2026년 6월"),
    )
    held = with_definitions(KNOWN, june, "2026년 6월 휴면 영화", T).spec
    assert [c.value for c in held.rows_in[0].filters] == ["2026-06-01", "2026-07-01"]


def test_a_definition_the_data_cannot_decide_is_refused_never_counted_by_the_rest():
    from core.knowledge.model import DefinitionRelation

    def refused(structure: DefinitionStructure, *others: TermKnowledge):
        known = KNOWN.model_copy(update={"terms": [term("그 영화", structure), *others]})
        return with_definitions(known, asked(used_terms=["그 영화"]), "그 영화 수", T).refused

    words = refused(
        DefinitionStructure(
            table="x.films", conditions=[cond("rate", "=", "4.99")], unmapped=["역에서 500m 안"]
        )
    )
    assert (words.code, words.params["parts"]) == ("defined.undecidable", "역에서 500m 안")
    near = refused(
        DefinitionStructure(
            table="x.films",
            relations=[
                DefinitionRelation(
                    relation="근처", target_kind="individual", target="강남역", value=300, op="<="
                )
            ],
        )
    )
    assert near.params["parts"] == "강남역 근처 ≤300"
    # Rows of a table no column dates; a concept it is made of no definition says (review F09).
    undated = refused(
        DefinitionStructure(
            table="x.films", related_rows=[DefinitionRelated(table="x.films", within_days=7)]
        )
    )
    assert undated.params["parts"] == "films 7일"
    gone = refused(DefinitionStructure(table="x.films", uses=["사라진 개념"]))
    assert gone.params["parts"] == "사라진 개념"


def test_a_spec_of_none_is_as_it_was_and_one_held_already_is_not_changed():
    plain = asked()
    assert with_definitions(KNOWN, plain, "영화 수", T) == with_definitions(KNOWN, plain, "", T)
    assert with_definitions(KNOWN, plain, "영화 수", T).spec == plain
    for question, spec in [
        ("휴면 영화 수", asked()),
        ("장편 영화 중 150분 이상", asked(filters=[length_at_least("150")])),
        ("프리미엄 영화를 제외한 영화 수", asked(excluded_terms=["프리미엄 영화"])),
    ]:
        once = with_definitions(KNOWN, spec, question, T).spec
        assert with_definitions(KNOWN, once, question, T).spec == once


def test_a_spec_kept_is_held_to_the_definition_as_it_is_now():
    once = with_definitions(KNOWN, asked(used_terms=["프리미엄 영화"]), "프리미엄 영화 수", T).spec
    assert once.used_terms == ["프리미엄 영화"]
    cheaper = term(
        "프리미엄 영화",
        DefinitionStructure(table="x.films", conditions=[cond("rate", "=", "0.99")]),
    )
    changed = KNOWN.model_copy(
        update={"terms": [cheaper if t.term == "프리미엄 영화" else t for t in KNOWN.terms]}
    )
    rows, held, _ = counted(once, "프리미엄 영화 수", changed)
    # The 4.99 placed before is taken out, 0.99 placed: f2 alone.
    assert rows == [(1,)]
    assert [c.value for c in held.filters] == ["0.99"]
    # A definition placed before and gone since: refused, never counted wider unsaid.
    gone = KNOWN.model_copy(
        update={
            "terms": [
                t for t in KNOWN.terms if t.term not in ("프리미엄 영화", "성인 프리미엄 영화")
            ]
        }
    )
    refused = with_definitions(gone, once, "프리미엄 영화 수", T).refused
    assert refused == Refused(
        "defined.undecidable", {"term": "프리미엄 영화", "parts": "프리미엄 영화"}
    )


def test_a_change_to_a_definition_reaches_the_questions_and_the_concepts_made_of_it():
    from core.knowledge.impact import Asked, reached, reread

    cheaper = term(
        "프리미엄 영화",
        DefinitionStructure(table="x.films", conditions=[cond("rate", "=", "0.99")]),
    )
    after = KNOWN.model_copy(
        update={"terms": [cheaper if t.term == "프리미엄 영화" else t for t in KNOWN.terms]}
    )
    kept = with_definitions(KNOWN, asked(used_terms=["프리미엄 영화"]), "프리미엄 영화 수", T).spec
    [read] = reread(KNOWN, after, [Asked("q1", "프리미엄 영화 수", kept, confirmed=True)])
    # Review F05: the same spec, read on each, is held to each one's definition.
    assert read.how == "changes"
    assert "4.99" in read.before_sql and "0.99" in read.after_sql
    found = {(r.kind, r.id, r.how) for r in reached(KNOWN, after)}
    assert ("term", "프리미엄 영화", "changed") in found
    assert ("term", "성인 프리미엄 영화", "depends") in found


def test_a_definition_reading_what_a_person_may_not_see_is_not_shown_to_them():
    from core.knowledge.definitions_owl import definitions_graph
    from core.query.firewall import DataScope, visible

    def shown(scope: DataScope) -> list[str]:
        return [t.term for t in visible(KNOWN, scope).terms]

    # Review F01: no table seen, no definition (its tables, columns and values) seen.
    assert shown(DataScope(tables=frozenset())) == []
    # A column of its conditions kept from them: it, and every concept made of it, hidden.
    no_rate = DataScope(denied_columns=frozenset({"x.films.rate"}))
    assert shown(no_rate) == ["장편 영화", "휴면 영화"]
    # Rows of a table kept from them.
    assert shown(DataScope(tables=frozenset({"x.films"}))) == [
        "장편 영화",
        "프리미엄 영화",
        "성인 프리미엄 영화",
    ]
    exported = definitions_graph(visible(KNOWN, no_rate)).serialize(format="turtle")
    assert "4.99" not in exported and "rate" not in exported


def test_what_the_spec_says_is_the_question_s_intent_and_its_conditions_are_all_kept():
    # Review R01, on the four films and one of 2.99.
    more = {**ROWS, "x.films": [*ROWS["x.films"], ("f5", 100, 2.99, "G")]}

    def rate(op: str, value: str) -> Condition:
        return Condition(table="x.films", column="rate", op=op, value=value)

    # Within it and under 3, or at 0.99: none, by the definition: counted, an empty set, and
    # said; never the rest, never refused as undecidable (an answer of 0 is an answer).
    for wanted in (rate("<", "3"), rate("=", "0.99")):
        rows, held, notes = counted(
            asked(used_terms=["프리미엄 영화"], filters=[wanted]), "프리미엄 영화 중", rows=more
        )
        assert rows == [(0,)] and "defined.empty" in notes
        assert wanted in held.filters
        # The definition's value stays in what is compiled (the answer's reviewer reads it).
        assert any("4.99" in str(c.value) and c.defined for c in held.filters)
    # One figure of two empty by the definition: that one 0, the other counted.
    two = QuerySpec(
        answerable=True,
        measures=[
            FILMS_COUNTED.model_copy(
                update={"used_terms": ["프리미엄 영화"], "filters": [rate("=", "0.99")]}
            ),
            FILMS_COUNTED.model_copy(update={"label": "전체"}),
        ],
    )
    rows, _, _ = counted(two, "대여료 0.99인 프리미엄 영화 수와 전체 영화 수", rows=more)
    assert rows == [(0, 5)]
    # Outside of it and at 0.99: f2 alone, the 2.99 one not.
    rows, held, _ = counted(
        asked(excluded_terms=["프리미엄 영화"], filters=[rate("=", "0.99")]),
        "프리미엄 영화를 빼고 대여료 0.99",
        rows=more,
    )
    assert rows == [(1,)]
    assert rate("=", "0.99") in held.filters
    # 4.990 is 4.99 on a column of numbers: within it, three.
    rows, _, _ = counted(
        asked(used_terms=["프리미엄 영화"], filters=[rate("=", "4.990")]),
        "프리미엄 영화 중 대여료 4.990",
        rows=more,
    )
    assert rows == [(3,)]


def test_a_concept_of_one_figure_of_the_inner_query_is_placed_on_it():
    from core.query.spec import InnerQuery

    def spec(names):
        return QuerySpec(
            answerable=True,
            over=InnerQuery(
                measures=[
                    FILMS_COUNTED.model_copy(update={"label": "프리미엄", "used_terms": names}),
                    FILMS_COUNTED.model_copy(update={"label": "전체"}),
                ],
                dimensions=[Dimension(table="x.films", column="rating", label="등급")],
            ),
            measures=[
                Measure(table="over", column="m0", aggregation="sum", label="프리미엄 합"),
                Measure(table="over", column="m1", aggregation="sum", label="전체 합"),
            ],
        )

    # Review R02: named in the question, or said only on the inner figure, (3, 4).
    for question in (
        "등급별 프리미엄 영화 수와 전체 영화 수를 더하면",
        "등급별로 고급 쪽과 전체를 더하면",
    ):
        rows, held, _ = counted(spec(["프리미엄 영화"]), question)
        assert rows == [(3, 4)], question
        assert held.over.measures[1].filters == []
    # And such a question goes to no later path (answer._held reads the same uses).
    assert named(KNOWN, spec(["프리미엄 영화"]), "등급별로 고급 쪽과 전체를 더하면") == [
        "프리미엄 영화"
    ]


def test_a_definition_reading_a_hidden_one_is_hidden_with_the_refers_it_is_kept_with():
    from core.knowledge.concept_definitions import refers_of
    from core.knowledge.model import DefinitionRelation
    from core.query.firewall import DataScope, visible

    near = term(
        "프리미엄 근처 영화",
        DefinitionStructure(
            table="x.films",
            relations=[
                DefinitionRelation(relation="근처", target_kind="term", target="프리미엄 영화")
            ],
        ),
    )
    kept = KNOWN.model_copy(
        update={
            "terms": [
                t.model_copy(update={"refers": refers_of(t.structure)})
                for t in [*KNOWN.terms, near]
            ]
        }
    )
    # Review R04: 프리미엄 영화 hidden by its refers first; those reading it, hidden too,
    # through what it is made of and through a relation to it.
    seen = [
        t.term for t in visible(kept, DataScope(denied_columns=frozenset({"x.films.rate"}))).terms
    ]
    assert seen == ["장편 영화", "휴면 영화"]


def test_a_concept_the_data_cannot_decide_asked_back_as_unknown_is_said_undecidable():
    from core.knowledge.model import DefinitionRelation
    from core.query.spec import Clarification

    near = term(
        "역 근처 영화관",
        DefinitionStructure(
            relations=[
                DefinitionRelation(
                    relation="근처", target_kind="individual", target="강남역", value=300, op="<="
                )
            ]
        ),
    )
    known = KNOWN.model_copy(update={"terms": [*KNOWN.terms, near]})
    # Live 11-25: the model asked what it means; the person said it, the data cannot decide it.
    asked = QuerySpec(
        answerable=False,
        clarify=Clarification(kind="term", term="역 근처 영화관", question="무엇인가요?"),
    )
    held = with_definitions(known, asked, "역 근처 영화관은 몇 개야?", T)
    assert held.refused == Refused(
        "defined.undecidable", {"term": "역 근처 영화관", "parts": "강남역 근처 ≤300"}
    )
    # A word asked back that no definition is: asked as it was.
    other = asked.model_copy(
        update={"clarify": Clarification(kind="term", term="인기작", question="?")}
    )
    assert with_definitions(known, other, "인기작", T).refused is None


def test_a_concept_is_listed_by_any_name_it_goes_by_and_held_wherever_its_letters_are():
    import unicodedata

    # Review E01, N04: listed by a synonym, written with an ending or without its space.
    for name in ("premium film", "premium films", "프리미엄영화", "프리미엄 영화들"):
        rows, _, _ = counted(asked(excluded_terms=[name]), "films other than premium ones")
        assert rows == [(1,)], name
    two = QuerySpec(
        answerable=True,
        measures=[
            FILMS_COUNTED.model_copy(update={"used_terms": ["premium film"]}),
            FILMS_COUNTED.model_copy(update={"label": "전체"}),
        ],
    )
    assert counted(two, "number of premium ones and of all films")[0] == [(3, 4)]
    # Held off the later paths wherever its letters are, spaces and Unicode form aside, in
    # a language with no spaces between words too (review N01, N02).
    for question in (
        "프리미엄영화 수",
        unicodedata.normalize("NFD", "프리미엄 영화 수"),
        "今月のプレミアム映画は何本?",
        "프리미엄 영화관 등급별 수",
    ):
        assert "프리미엄 영화" in named(KNOWN, None, question) or question.startswith("今"), (
            question
        )
    ja = KNOWN.model_copy(
        update={
            "terms": [
                t.model_copy(update={"synonyms": ["プレミアム映画"]})
                if t.term == "프리미엄 영화"
                else t
                for t in KNOWN.terms
            ]
        }
    )
    assert "프리미엄 영화" in named(ja, None, "今月のプレミアム映画は何本?")


def test_reading_the_words_of_many_terms_is_quick():
    import time

    from core.knowledge.model import TermKnowledge as Term

    many = KNOWN.model_copy(
        update={
            "terms": [
                *KNOWN.terms,
                *(
                    Term(
                        term=f"용어 {i}", meaning="",
                        synonyms=[f"동의어 {i}-{j}" for j in range(6)],
                        source="person", added_by="a", added_at=AT,
                    )
                    for i in range(1000)
                ),
            ]
        }
    )  # fmt: skip
    # Review N10: a regex per name per question was ~230 ms on 1,000 terms.
    started = time.perf_counter()
    named(many, None, "장편 영화 수")
    assert time.perf_counter() - started < 0.05


def test_a_funnel_using_a_defined_concept_is_refused_never_counted_without_it():
    from core.query.spec import Funnel, Step

    funnel = QuerySpec(
        answerable=True,
        used_terms=["프리미엄 영화"],
        funnel=Funnel(
            table="x.rentals",
            subject="film_id",
            time="rented_at",
            steps=[Step(label="첫 대여"), Step(label="다시 대여")],
        ),
    )
    # Review E03.
    held = with_definitions(KNOWN, funnel, "프리미엄 영화의 첫 대여 → 재대여 퍼널", T)
    assert held.refused == Refused("defined.funnel", {"term": "프리미엄 영화"})


def test_a_named_thing_of_a_hidden_concept_is_said_of_none_and_a_relation_to_one_hidden():
    from core.knowledge.model import Concept, ConceptBinding, DefinitionRelation, Individual
    from core.query.firewall import DataScope, visible

    store = Concept(
        name="store",
        label="매장",
        bindings=[ConceptBinding(table="x.rentals", columns=["rental_id"])],
    )
    near = term(
        "매장 근처 영화",
        DefinitionStructure(
            table="x.films",
            relations=[DefinitionRelation(relation="근처", target_kind="concept", target="store")],
        ),
    )
    known = KNOWN.model_copy(
        update={
            "concepts": [store],
            "terms": [*KNOWN.terms, near],
            "individuals": [
                Individual(name="봄날카페", kind_of="프리미엄 영화"),
                Individual(name="강남점", kind_of="store"),
            ],
        }
    )
    # Review E10: rate and rentals kept from them; 프리미엄 영화 and store hidden.
    seen = visible(
        known,
        DataScope(tables=frozenset({"x.films"}), denied_columns=frozenset({"x.films.rate"})),
    )
    assert [(i.name, i.kind_of) for i in seen.individuals] == [("봄날카페", None), ("강남점", None)]
    assert "매장 근처 영화" not in [t.term for t in seen.terms]


def test_a_figure_of_its_own_value_beside_a_concept_of_the_whole_question_is_counted_empty():
    rate = Condition(table="x.films", column="rate", op="=", value="0.99")
    spec = QuerySpec(
        answerable=True,
        used_terms=["프리미엄 영화"],
        measures=[
            FILMS_COUNTED.model_copy(update={"label": "0.99", "filters": [rate]}),
            FILMS_COUNTED.model_copy(update={"label": "프리미엄"}),
        ],
    )
    # Review E11: refused as two values at once before; now (0, 3).
    rows, held, _ = counted(spec, "프리미엄 영화 중 대여료 0.99인 수와 프리미엄 영화 수")
    assert rows == [(0, 3)]
    # Held on the whole question, its value said as the range of it (no two values at once).
    [whole] = held.filters
    assert (whole.op, whole.value, whole.defined) == ("between", ["4.99", "4.99"], "프리미엄 영화")


@pytest.mark.parametrize("via", [[], ["x.rentals->x.films"]], ids=["left out", "named"])
def test_another_value_by_the_relation_to_a_concept_s_rows_is_counted_empty_too(via):
    # The rentals of 프리미엄 films, and of them those of 0.99: named, the relation the plan
    # follows anyway made it two values of one column at once, an internal error (2026-12-26).
    rate = Condition(table="x.films", column="rate", op="=", value="0.99", via=via)
    rentals = Measure(table="x.rentals", aggregation="count", label="대여 수")
    cheap = rentals.model_copy(update={"label": "0.99", "filters": [rate]})
    for figures, whole, counts in (([cheap, rentals], [], (0, 3)), ([rentals], [rate], (0,))):
        spec = QuerySpec(
            answerable=True, used_terms=["프리미엄 영화"], measures=figures, filters=whole
        )
        rows, _, notes = counted(spec, "프리미엄 영화의 대여 수와 그중 대여료 0.99인 것")
        assert rows == [counts] and "defined.empty" in notes


def test_a_listed_name_another_term_goes_by_is_that_term_and_an_unlisted_one_is_said():
    from core.knowledge.model import TermKnowledge as Term

    vip = term("VIP", DefinitionStructure(table="x.films", conditions=[cond("rating", "=", "R")]))
    grade = Term(term="VIP 등급", meaning="등급", source="person", added_by="a", added_at=AT)
    known = KNOWN.model_copy(update={"terms": [*KNOWN.terms, vip, grade]})
    by_rating = asked(
        used_terms=["VIP 등급"],
        dimensions=[Dimension(table="x.films", column="rating", label="등급")],
    )
    # Review M01: "VIP 등급" is the plain term, never VIP plus three letters.
    held = with_definitions(known, by_rating, "VIP 등급별 영화 수", T)
    assert held.spec.filters == [] and held.refused is None
    # An ending that is a particle or a plural, the concept; a digit after it, another name.
    assert with_definitions(known, asked(used_terms=["VIP들"]), "VIP들", T).spec.filters
    top = term(
        "Top 10", DefinitionStructure(table="x.films", conditions=[cond("length", ">=", "1")])
    )
    tops = KNOWN.model_copy(update={"terms": [*KNOWN.terms, top]})
    assert with_definitions(tops, asked(used_terms=["Top 100"]), "Top 100", T).spec.filters == []
    # Review M02: named and listed nowhere, said; M05: "PU" is no part of "purchased".
    pu = term("PU", DefinitionStructure(table="x.films", conditions=[cond("rating", "=", "R")]))
    with_pu = KNOWN.model_copy(update={"terms": [*KNOWN.terms, pu]})
    said = with_definitions(with_pu, asked(), "PU 수", T)
    assert [n.code for n in said.notes] == ["defined.unlisted"]
    assert named(with_pu, None, "films purchased lately") == []
    assert named(with_pu, None, "How many PUs?") == ["PU"]


def test_two_definitions_of_one_column_at_two_values_leave_the_figure_empty():
    # Review M07: the whole question 프리미엄 (4.99), one figure 저가 (0.99).
    cheap = term(
        "저가 영화", DefinitionStructure(table="x.films", conditions=[cond("rate", "=", "0.99")])
    )
    known = KNOWN.model_copy(update={"terms": [*KNOWN.terms, cheap]})
    spec = QuerySpec(
        answerable=True,
        used_terms=["프리미엄 영화"],
        measures=[
            FILMS_COUNTED.model_copy(update={"label": "저가", "used_terms": ["저가 영화"]}),
            FILMS_COUNTED.model_copy(update={"label": "프리미엄"}),
        ],
    )
    rows, _, notes = counted(spec, "프리미엄 중 저가 영화 수와 프리미엄 수", known)
    assert rows == [(0, 3)] and "defined.empty" in notes
