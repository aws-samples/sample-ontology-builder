"""A concept a person defined by a relation the data realizes (core.query.defined_near): the
rows near the target's, each relation a person realized between the definition's table and the
target's ("역세권 = 역 500m 이내이면서 이마트와 스타벅스가 함께 있는 곳"), counted as defined; a
relation the data does not realize, or cannot, refused with the part and why; a distance the
definition left unstated asked, never defaulted. Synthetic places."""

import sys
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from core.knowledge.edit import EditError, RelationRealize, RelationUnrealize, apply_change
from core.knowledge.model import (
    Concept,
    ConceptBinding,
    DefinitionCondition,
    DefinitionRelation,
    DefinitionStructure,
    GeoColumns,
    RelationParameter,
    RelationRealization,
    RelationType,
    TermKnowledge,
)
from core.query import defined_near
from core.query.defined_concepts import Refused, with_definitions
from core.query.defined_near import answered_metres
from core.query.plan import compile_plan
from core.query.spec import Clarification, Measure, Near, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _ran, column, loaded, snapshot, table

T = date(2026, 7, 31)
AT = datetime(2026, 7, 1, tzinfo=UTC)
GEO = GeoColumns(lat="lat", lng="lng")
PLACE = [column("lat", "double", "other"), column("lng", "double", "other")]
HOMES = table(
    "re.homes", [column("home_id", "string", "identifier"), *PLACE], role="dimension", geo=GEO
)
STATIONS = table(
    "re.stations",
    [column("station_id", "string", "identifier"), *PLACE],
    role="dimension",
    geo=GEO,
)
STORES = table(
    "re.stores",
    [column("store_id", "string", "identifier"), column("brand", "string", "code"), *PLACE],
    role="dimension",
    geo=GEO,
)
STATION = Concept(
    name="station",
    label="역",
    bindings=[ConceptBinding(table="re.stations", columns=["station_id"], identity=True)],
)
NEAR = RelationType(
    name="근처",
    label="근처",
    domain="",
    range="",
    parameter=RelationParameter(name="거리", unit="m"),
    realizations=[
        RelationRealization(domain_table="re.homes", range_table="re.stations"),
        RelationRealization(domain_table="re.homes", range_table="re.stores"),
    ],
)


def brand(value: str) -> DefinitionCondition:
    return DefinitionCondition(table="re.stores", column="brand", op="=", value=value)


def relation(target: str, kind="individual", value=500.0, op="<=", **extra) -> DefinitionRelation:
    return DefinitionRelation(
        relation="근처", target_kind=kind, target=target, value=value, op=op, **extra
    )


STATION_NEAR = relation("station", "concept")
EMART = relation("이마트", conditions=[brand("E")])
STARBUCKS = relation("스타벅스", conditions=[brand("S")])


def term(name: str, *relations: DefinitionRelation, table="re.homes") -> TermKnowledge:
    return TermKnowledge(
        term=name,
        meaning=name,
        structure=DefinitionStructure(table=table, relations=list(relations)),
        source="person",
        added_by="a",
        added_at=AT,
    )


GOOD = term("역세권", STATION_NEAR, EMART, STARBUCKS)


def known(*terms: TermKnowledge, relation_type=NEAR, tables=(HOMES, STATIONS, STORES)):
    found = snapshot(list(tables), relation_types=[relation_type], terms=list(terms or [GOOD]))
    return found.model_copy(update={"concepts": [STATION]})


def asked(name="역세권", out=False) -> QuerySpec:
    lists = {"excluded_terms" if out else "used_terms": [name]}
    return QuerySpec(
        answerable=True,
        measures=[Measure(table="re.homes", aggregation="count", label="집 수")],
        **lists,
    )


ROWS = {
    "re.homes": [
        ("h1", 37.5, 127.0),  # a station 333 m north, an 이마트 352 m east, a 스타벅스 111 m south
        ("h2", 37.6, 127.0),  # an 이마트 at the door, no station
        ("h3", None, 127.0),  # no place
    ],
    "re.stations": [("s1", 37.503, 127.0)],
    "re.stores": [("e1", "E", 37.5, 127.004), ("b1", "S", 37.499, 127.0), ("e2", "E", 37.6, 127.0)],
}


def counted(spec: QuerySpec, world=None, rows=ROWS, **options):
    world = world or known()
    held = with_definitions(world, spec, "역세권 집 수", T, **options)
    assert held.refused is None and held.asking is None, (held.refused, held.asking)
    compiled = compile_plan(world, held.spec, today_is=T, question="역세권 집 수")
    return _ran(loaded(world, rows), compiled.sql), held


def refused(*relations: DefinitionRelation, world=None, **extra) -> Refused | None:
    world = world or known(term("그 곳", *relations, **extra))
    return with_definitions(world, asked("그 곳"), "그 곳 수", T).refused


def test_a_concept_defined_by_realized_relations_counts_the_rows_near_each_together():
    rows, held = counted(asked())
    assert rows == [(1,)]
    assert [(n.target, [c.value for c in n.filters]) for n in held.spec.near] == [
        ("re.stations", []),
        ("re.stores", ["E"]),
        ("re.stores", ["S"]),
    ]
    assert all(n.defined == "역세권" and n.within_m == 500.0 for n in held.spec.near)
    said = [n for n in held.notes if n.code == "defined.near"]
    assert [n.text for n in said][:1] == [
        "'역세권'은(는) 정의대로 역에서 직선 거리 500m 이내 곳만 셌습니다."
    ]
    # Read again (a kept spec), it is placed again from the knowledge, once.
    again = with_definitions(known(), held.spec, "역세권 집 수", T).spec
    assert again.near == held.spec.near


def test_outside_of_a_concept_of_one_relation_is_the_rows_near_none():
    alone = term("역세권", STATION_NEAR)
    rows, held = counted(asked(out=True), known(alone))
    # h2 alone has a place and no station within 500 m (h3 has no place: neither).
    assert rows == [(1,)]
    assert [n.present for n in held.spec.near] == [False]
    assert [n.code for n in held.notes] == ["defined.excluded"]
    # Of several parts there is no one complement.
    refusal = with_definitions(known(), asked(out=True), "역세권 아닌 집 수", T).refused
    assert refusal == Refused("defined.no_complement", {"term": "역세권"})


def test_at_least_so_far_is_near_none_nearer_and_a_distance_in_km_is_in_metres():
    far = term("조용한 곳", relation("station", "concept", value=0.2, op=">="))
    km = RelationType(
        **{**NEAR.model_dump(), "parameter": RelationParameter(name="거리", unit="km")}
    )
    rows, held = counted(asked("조용한 곳"), known(far, relation_type=km))
    # h1's station is 333 m away: at least 200 m from it. h2 has none at all.
    assert rows == [(2,)]
    [n] = held.spec.near
    assert (n.within_m, n.present, n.inclusive) == (200.0, False, False)
    assert [x.code for x in held.notes] == ["defined.near_none"]


def test_a_defined_concept_target_is_its_table_and_conditions():
    emart = TermKnowledge(
        term="이마트 매장",
        meaning="이마트 매장",
        structure=DefinitionStructure(table="re.stores", conditions=[brand("E")]),
        source="person",
        added_by="a",
        added_at=AT,
    )
    near_emart = term("이마트 근처", relation("이마트 매장", "term"))
    rows, held = counted(asked("이마트 근처"), known(near_emart, emart))
    assert rows == [(2,)]
    assert [c.value for c in held.spec.near[0].filters] == ["E"]


def test_a_relation_the_data_does_not_realize_is_refused_with_the_part_and_why():
    words_only = RelationType(name="근처", label="근처", domain="", range="")
    assert refused(
        STATION_NEAR, world=known(term("그 곳", STATION_NEAR), relation_type=words_only)
    ) == (Refused("defined.undecidable", {"term": "그 곳", "parts": "station 근처 ≤500"}))
    station = DefinitionCondition(table="re.stations", column="station_id", op="=", value="s")
    unread = DefinitionCondition(table="re.stores", column="brand", op="??", value="E")
    cases = [
        (relation("이마트"), "이마트 근처 ≤500m (데이터 값에 묶이지 않음)"),
        (relation("market", "concept"), "market 근처 ≤500m (대상 테이블 없음)"),
        (relation("x", conditions=[brand("E"), station]), "x 근처 ≤500m (대상 테이블이 여럿)"),
        (relation("x", conditions=[unread]), "x 근처 ≤500m (brand ??: 모르는 비교)"),
        (
            relation("이마트", op="=", conditions=[brand("E")]),
            "이마트 근처 =500m (거리가 꼭 그만큼인 곳)",
        ),
        (relation("이마트", value=0, conditions=[brand("E")]), "이마트 근처 ≤0m (거리 없음)"),
    ]
    for r, part in cases:
        assert refused(r) == Refused("defined.undecidable", {"term": "그 곳", "parts": part}), part
    # Realized between other tables than the definition's.
    assert refused(EMART, table="re.stations").params["parts"] == (
        "이마트 근처 ≤500m (re.stations→re.stores 실현 없음)"
    )
    # A definition of no table relates no rows.
    assert refused(EMART, table=None).params["parts"] == "이마트 근처 ≤500m (정의의 테이블 없음)"


def test_a_relation_of_a_table_of_no_coordinates_unit_or_engine_it_cannot_measure_is_refused(
    monkeypatch,
):
    bare = STORES.model_copy(update={"geo": None})
    world = known(term("그 곳", EMART), tables=(HOMES, STATIONS, bare))
    assert refused(world=world).params["parts"] == "이마트 근처 ≤500m (좌표 없음: re.stores)"
    gone = known(term("그 곳", EMART), tables=(HOMES, STATIONS))
    assert refused(world=gone).params["parts"] == "이마트 근처 ≤500m (좌표 없음: re.stores)"
    minutes = RelationType(
        **{**NEAR.model_dump(), "parameter": RelationParameter(name="시간", unit="min")}
    )
    world = known(term("그 곳", EMART), relation_type=minutes)
    assert refused(world=world).params["parts"] == "이마트 근처 ≤500min (단위 min)"
    monkeypatch.setattr(defined_near, "engine_of", lambda table: "postgresql")
    assert refused(EMART).params["parts"] == "이마트 근처 ≤500m (postgresql에서는 거리를 재지 않음)"


def test_a_distance_left_unstated_is_asked_never_defaulted_and_the_answer_used():
    vague = term("역세권", relation("station", "concept", value=None, op=None))
    world = known(vague)
    held = with_definitions(world, asked(), "역세권 집 수", T)
    assert held.refused is None
    assert held.asking == Clarification(
        kind="value",
        term="역세권 · station 근처",
        question="'역세권' 정의의 'station 근처'은(는) 몇 m 이내인가요?",
        unit="m",
    )
    # A default on the relation is never applied unasked.
    defaulted = RelationType(
        **{**NEAR.model_dump(), "parameter": RelationParameter(name="거리", unit="m", default=300)}
    )
    assert with_definitions(known(vague, relation_type=defaulted), asked(), "q", T).asking
    # Answered in the conversation: that distance, said.
    answer = [{"term": "역세권 · station 근처", "meaning": "0.5km"}]
    rows, spec = counted(asked(), world, answered=answer)
    assert rows == [(1,)]
    assert [(n.within_m, n.answered) for n in spec.spec.near] == [(500.0, True)]
    assert "defined.near_answered" in [n.code for n in spec.notes]
    # A spec kept with the answered distance keeps it, read again with no answer.
    assert with_definitions(world, spec.spec, "역세권 집 수", T).spec.near == spec.spec.near
    # An answer saying no one distance is asked again.
    unclear = [{"term": "역세권 · station 근처", "meaning": "가까이"}]
    assert with_definitions(world, asked(), "q", T, answered=unclear).asking is not None


def test_an_answer_says_a_distance_by_one_number_and_its_unit():
    """In the unit asked (m) or by a unit symbol the knowledge measures in (METRES)."""
    assert [answered_metres(t) for t in ("500", "500m", "0.5 km", "500 M", "1 km 이내")] == [
        500.0,
        500.0,
        500.0,
        500.0,
        1000.0,
    ]
    assert [answered_metres(t) for t in ("", "가까이", "300에서 500", "0m")] == [None] * 4
    # A unit in a language's words is no symbol: not read, so asked again (no word list).
    assert [answered_metres(t) for t in ("300미터", "1킬로미터")] == [None, None]


def test_a_relation_on_a_figure_or_an_inner_query_is_refused():
    on_figure = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="re.homes", aggregation="count", label="집 수", used_terms=["역세권"])
        ],
    )
    refusal = with_definitions(known(), on_figure, "역세권 집 수", T).refused
    assert refusal.code == "defined.undecidable"
    assert refusal.params["parts"].endswith("(질문 전체에만 계산함)")


def test_a_near_placed_for_a_definition_gone_is_refused():
    kept = asked().model_copy(
        update={
            "near": [Near(table="re.homes", target="re.stations", within_m=500, defined="옛 정의")]
        }
    )
    assert with_definitions(known(), kept, "q", T).refused == Refused(
        "defined.undecidable", {"term": "옛 정의", "parts": "옛 정의"}
    )


def test_a_relation_is_realized_between_two_tables_of_coordinates_of_one_source():
    world = known().model_copy(
        update={"relation_types": [RelationType(name="근처", label="근처", domain="", range="")]}
    )
    found = RelationRealization(domain_table="re.homes", range_table="re.stores")
    realized = apply_change(world, RelationRealize(relation="근처", realization=found))
    assert realized.relation_types[0].realizations == [found]
    with pytest.raises(EditError, match="이미 있습니다"):
        apply_change(realized, RelationRealize(relation="근처", realization=found))
    with pytest.raises(EditError, match="없는 관계"):
        apply_change(world, RelationRealize(relation="거리", realization=found))

    def stores_with(**update):
        tables = [t.model_copy(update=update) if t.id == "re.stores" else t for t in world.tables]
        return world.model_copy(update={"tables": tables})

    bare = stores_with(geo=None)
    with pytest.raises(EditError, match="좌표"):
        apply_change(bare, RelationRealize(relation="근처", realization=found))
    apart = stores_with(source_id="s2")
    with pytest.raises(EditError, match="다른 소스"):
        apply_change(apart, RelationRealize(relation="근처", realization=found))
    gone = apply_change(
        realized,
        RelationUnrealize(relation="근처", domain_table="re.homes", range_table="re.stores"),
    )
    assert gone.relation_types[0].realizations == []
    with pytest.raises(EditError, match="실현이 없습니다"):
        apply_change(
            gone,
            RelationUnrealize(relation="근처", domain_table="re.homes", range_table="re.stores"),
        )


def test_a_definition_s_relation_conditions_are_kept_as_one_reading_and_of_the_catalog():
    from core.knowledge.edit import TermAdd
    from core.knowledge.model import Individual

    world = known(GOOD).model_copy(
        update={"terms": [], "individuals": [Individual(name="이마트"), Individual(name="x")]}
    )
    listed = relation(
        "이마트",
        conditions=[DefinitionCondition(table="re.stores", column="brand", op="IN", value=["E"])],
    )
    kept = apply_change(world, TermAdd(term=term("이마트 근처", listed)))
    [r] = kept.terms[0].structure.relations
    assert (r.conditions[0].op, r.conditions[0].value) == ("in", ["E"])
    unread = relation(
        "x", conditions=[DefinitionCondition(table="re.stores", column="brand", op="??", value="E")]
    )
    with pytest.raises(EditError, match="읽을 수 없습니다"):
        apply_change(world, TermAdd(term=term("그 곳", unread)))
    missing = relation(
        "x", conditions=[DefinitionCondition(table="re.stores", column="color", op="=", value="E")]
    )
    with pytest.raises(EditError):
        apply_change(world, TermAdd(term=term("그 곳", missing)))


def test_the_new_fields_are_written_only_when_set_so_older_releases_read_the_same():
    plain = RelationType(name="a", label="a", domain="", range="")
    assert "realizations" not in plain.model_dump(mode="json")
    assert "geo" not in STORES.model_copy(update={"geo": None}).model_dump(mode="json")
    assert STORES.model_dump(mode="json")["geo"] == {"lat": "lat", "lng": "lng"}
    assert "conditions" not in relation("x").model_dump(mode="json")


def test_a_person_kept_from_a_place_s_coordinates_or_its_target_s_conditions_reads_neither():
    from core.query.firewall import DataScope, visible

    world = known(GOOD, term("이마트 근처", EMART))
    no_brand = visible(world, DataScope(denied_columns=frozenset({"re.stores.brand"})))
    # A definition whose target's condition reads a column kept from them is hidden whole.
    assert {t.term for t in no_brand.terms} == set()
    no_place = visible(world, DataScope(denied_columns=frozenset({"re.stores.lat"})))
    assert next(t for t in no_place.tables if t.id == "re.stores").geo is None
    [near] = no_place.relation_types
    assert [(z.domain_table, z.range_table) for z in near.realizations] == [
        ("re.homes", "re.stations")
    ]
    # Counted for them, the realization they cannot read is none: refused, never guessed.
    alone = visible(
        known(term("역세권", STATION_NEAR)),
        DataScope(denied_columns=frozenset({"re.stations.lng"})),
    )
    refusal = with_definitions(alone, asked(), "역세권 집 수", T).refused
    assert refusal.params["parts"] == "station 근처 ≤500m (re.homes→re.stations 실현 없음)"


def test_the_answer_path_asks_the_distance_back_and_answers_with_the_one_answered():
    from test_query import FakeModel

    from core.analysis.athena import QueryResult
    from core.query.answer import answer

    vague = term("역세권", relation("station", "concept", value=None, op=None))
    spec = asked().model_dump(mode="json")
    ran: list[str] = []

    def run(_source: str, sql: str) -> QueryResult:
        ran.append(sql)
        return QueryResult(["m0"], [["1"]], 0)

    def ask(answered=None):
        return answer(
            "역세권 집 수", known(vague), client=FakeModel(spec), model_id="m", run_sql=run,
            today=T, answered=answered,
        )  # fmt: skip

    first = ask()
    assert first.status == "needs_clarification", first.message
    assert (first.clarification.kind, first.clarification.unit) == ("value", "m")
    assert first.clarification.term == "역세권 · station 근처" and not ran
    then = ask([{"term": "역세권 · station 근처", "meaning": "300m"}])
    assert then.status == "answered", then.message
    assert "<= 300.0E0" in ran[-1]
    assert "defined.near_answered" in [n.code for n in then.notes]
