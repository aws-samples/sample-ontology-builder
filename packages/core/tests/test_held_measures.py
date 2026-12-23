"""A calculation over many rows a document defines (a maximum, a total, a rate of two), held
as the measures it is (core.query.held, kind measures) and referred to where a measure
stands: its own number in that place, the figures it is computed of after every measure, so
no place the question's spec names moves; taken out again whole, and compiled as the same
measures written by hand are. Synthetic tables."""

import pytest
from pydantic import ValidationError
from test_query_semantics import column, compiled, join, run, snapshot, table

from core.query.held import HeldDefinition, over_many_rows, reference, with_references
from core.query.plan import PlanRefusal, ResolveError
from core.query.plan.held import HeldRefused, collapsed, placed, referenced, tagged, unplaced
from core.query.spec import QuerySpec

MACHINES = table(
    "plant.machines",
    [
        column("machine_id", "string", "identifier"),
        column("line", "string", "code", values=["L1", "L2"]),
    ],
)
RUNS = table(
    "plant.runs",
    [
        column("run_id", "string", "identifier"),
        column("machine_id", "string", "identifier"),
        column("hours", "double", "measure"),
    ],
)
POWER = table(
    "plant.power",
    [
        column("reading_id", "string", "identifier"),
        column("machine_id", "string", "identifier"),
        column("kwh", "double", "measure"),
    ],
)
SHOT = snapshot(
    [MACHINES, RUNS, POWER],
    [
        join("plant.runs", "plant.machines", ("machine_id", "machine_id")),
        join("plant.power", "plant.machines", ("machine_id", "machine_id")),
    ],
)
ROWS = {
    "plant.machines": [("m1", "L1"), ("m2", "L1"), ("m3", "L2")],
    "plant.runs": [
        ("r1", "m1", 10.0),
        ("r2", "m1", 40.0),
        ("r3", "m2", 20.0),
        ("r4", "m3", 50.0),
    ],
    "plant.power": [("p1", "m1", 60.0), ("p2", "m1", 20.0), ("p3", "m2", 50.0), ("p4", "m3", 5.0)],
}

MOST_HOURS = {"aggregation": "max", "table": "plant.runs", "column": "hours", "label": "TOH"}
ENERGY = {"aggregation": "sum", "table": "plant.power", "column": "kwh", "label": "energy"}
TOH = HeldDefinition(
    id="doc:aaaaaaaa",
    term="Total Operating Hours (TOH)",
    kind="measures",
    table="plant.runs",
    measures=[MOST_HOURS],
    words="TOH = max(hours)",
    whole=True,
)
EER = HeldDefinition(
    id="doc:bbbbbbbb",
    term="Energy Efficiency Ratio (EER)",
    kind="measures",
    table="plant.power",
    measures=[ENERGY, MOST_HOURS, {"derive": {"op": "ratio", "of": 0, "other": 1}, "label": "EER"}],
    words="EER = sum(kwh) / TOH",
    whole=True,
)
HELD = {d.id: d for d in (TOH, EER)}


def told(d: HeldDefinition, label: str, **shown) -> dict:
    return {"definition": d.id, "label": label, **shown}


def by_machine(*measures: dict, **extra) -> QuerySpec:
    return QuerySpec.model_validate(
        {
            "answerable": True,
            "measures": list(measures),
            "dimensions": [{"table": "plant.machines", "column": "machine_id", "label": "machine"}],
            **extra,
        }
    )


RUN_COUNT = {"aggregation": "count", "table": "plant.runs", "label": "runs"}


def test_a_reference_is_the_definitions_number_in_its_place_and_its_figures_after_every_measure():
    spec = by_machine(told(EER, "효율", decimals=2), RUN_COUNT, top={"n": 1, "measure": 0})
    found = placed(spec, HELD)
    assert not (found.unknown or found.misplaced or found.notes)
    number, runs, energy, hours = found.spec.measures
    assert (number.label, number.decimals, number.held) == ("효율", 2, EER.tag())
    assert (number.derive.op, number.derive.of, number.derive.other) == ("ratio", 2, 3)
    assert runs == spec.measures[1]
    assert [m.held for m in (energy, hours)] == [f"{EER.tag()}#0", f"{EER.tag()}#1"]
    assert (energy.aggregation, energy.column) == ("sum", "kwh")
    assert (hours.aggregation, hours.column) == ("max", "hours")
    # Ranked by the measure the question's spec named, whatever was added after it.
    assert run(SHOT, found.spec, ROWS) == [("m2", 2.5, 1, 50.0, 20.0)]


def test_what_it_computes_is_what_the_same_measures_written_by_hand_compute():
    by_hand = by_machine(
        {"derive": {"op": "ratio", "of": 1, "other": 2}, "label": "x"}, ENERGY, MOST_HOURS
    )
    found = placed(by_machine(told(EER, "x")), HELD).spec
    assert compiled(SHOT, found).sql == compiled(SHOT, by_hand).sql
    assert sorted(run(SHOT, found, ROWS)) == [
        ("m1", 2.0, 80.0, 40.0),
        ("m2", 2.5, 50.0, 20.0),
        ("m3", 0.1, 5.0, 50.0),
    ]


def test_a_figure_the_spec_computes_already_is_that_one_never_a_second():
    # The hours the question asks as TOH are the ones EER divides by, whichever comes first.
    for measures, places in (
        ((told(TOH, "hours"), told(EER, "eer")), (2, 0)),
        ((MOST_HOURS | {"label": "hours"}, told(EER, "eer")), (2, 0)),
    ):
        spec = placed(by_machine(*measures), HELD).spec
        assert len(spec.measures) == 3
        assert (spec.measures[1].derive.of, spec.measures[1].derive.other) == places
        assert spec.measures[0].label == "hours"
    # One written before its own number is expanded is still counted once.
    spec = placed(by_machine(told(EER, "eer"), told(TOH, "hours")), HELD).spec
    assert len({(m.table, m.column) for m in spec.measures if m.aggregation == "sum"}) == 1
    # Another condition is another figure.
    narrower = MOST_HOURS | {
        "label": "hours",
        "filters": [{"table": "plant.runs", "column": "hours", "op": "<", "value": "40"}],
    }
    assert len(placed(by_machine(narrower, told(EER, "eer")), HELD).spec.measures) == 4


def test_one_of_an_inner_query_is_placed_there():
    spec = QuerySpec.model_validate(
        {
            "answerable": True,
            "over": {
                "measures": [told(TOH, "hours")],
                "dimensions": [
                    {"table": "plant.machines", "column": "machine_id", "label": "machine"},
                    {"table": "plant.machines", "column": "line", "label": "line"},
                ],
            },
            "measures": [
                {"aggregation": "avg", "table": "over", "column": "m0", "label": "mean hours"}
            ],
            "dimensions": [{"table": "over", "column": "d1", "label": "line"}],
        }
    )
    assert referenced(spec) == [TOH.id] and unplaced(spec) == ["over.measures[0]"]
    found = placed(spec, HELD).spec
    assert found.over.measures[0].held == TOH.tag()
    assert sorted(run(SHOT, found, ROWS)) == [("L1", 30.0), ("L2", 50.0)]
    assert collapsed(found) == spec


UNKNOWN = {"when_missing": "unknown"}


def test_a_rule_for_missing_values_said_beside_a_reference_is_asked_of_its_number():
    spec = by_machine(told(TOH, "hours", **UNKNOWN), RUN_COUNT)
    found = placed(spec, HELD).spec
    assert [(m.held, m.when_missing) for m in found.measures] == [
        (TOH.tag(), "unknown"),
        (None, None),
    ]
    rows = {**ROWS, "plant.runs": [*ROWS["plant.runs"], ("r5", "m3", None)]}
    counted = [("m1", 40.0, 2), ("m2", 20.0, 1), ("m3", None, 2)]
    assert sorted(run(SHOT, found, rows)) == counted
    usual = placed(by_machine(told(TOH, "hours"), RUN_COUNT), HELD).spec
    assert sorted(run(SHOT, usual, rows))[-1] == ("m3", 50.0, 2)
    # Taken out and placed again, it is still said.
    assert collapsed(found) == spec and placed(found, HELD).spec == found
    # The hours another definition divides by are not asked it: a figure of their own.
    both = placed(by_machine(told(TOH, "hours", **UNKNOWN), told(EER, "eer")), HELD).spec
    assert [(m.column, m.when_missing) for m in both.measures if m.column] == [
        ("hours", "unknown"),
        ("kwh", None),
        ("hours", None),
    ]


def test_a_rule_for_missing_values_beside_a_number_made_of_others_is_never_left_out():
    asked = by_machine(RUN_COUNT, told(EER, "eer", **UNKNOWN))
    found = placed(asked, HELD).spec
    assert collapsed(found) == asked
    with pytest.raises(PlanRefusal) as refused:
        compiled(SHOT, found)
    # Not told of the ratio's fields, to be written again without it (derive.fields).
    assert refused.value.code == "plan.unplanned"
    assert refused.value.params == {"field": "measures[1].when_missing"}
    # A ratio the question itself makes is.
    by_hand = by_machine(
        ENERGY,
        MOST_HOURS,
        {"derive": {"op": "ratio", "of": 0, "other": 1}, "label": "x", **UNKNOWN},
    )
    with pytest.raises(ResolveError) as told_of:
        compiled(SHOT, by_hand)
    assert told_of.value.code == "derive.fields"


def test_a_placed_spec_is_taken_out_again_to_what_was_written():
    spec = by_machine(told(EER, "효율", decimals=2), RUN_COUNT)
    found = placed(spec, HELD).spec
    assert tagged(found) == [EER.tag()] and referenced(found) == [EER.id]
    assert collapsed(found) == spec
    # Placed again from what was kept, it is the same one.
    assert placed(found, HELD).spec == found
    # A measure added after the figures: nothing is taken out, no place moves.
    grown = found.model_copy(update={"measures": [*found.measures, found.measures[1]]})
    assert collapsed(grown) == grown


def test_a_definition_corrected_since_is_computed_as_it_is_now():
    kept = placed(by_machine(told(TOH, "hours")), HELD).spec
    now = TOH.model_copy(
        update={"measures": [TOH.measures[0].model_copy(update={"aggregation": "min"})]}
    )
    found = placed(kept, {TOH.id: now})
    assert found.spec.measures[0].aggregation == "min"
    assert found.spec.measures[0].held == now.tag() != TOH.tag()
    assert [n.code for n in found.notes] == ["held.changed"]
    # Gone while others are held: refused. A replayed spec, none held: compiled as stored.
    with pytest.raises(HeldRefused) as refused:
        placed(kept, {EER.id: EER})
    assert refused.value.code == "held.gone"
    replayed = placed(kept, {}).spec
    assert replayed == kept and compiled(SHOT, replayed).sql == compiled(SHOT, kept).sql


def test_an_id_no_calculation_holds_and_one_in_anothers_place_are_sent_back():
    found = placed(by_machine({"definition": "doc:nothing", "label": "x"}), HELD)
    assert found.unknown == ("doc:nothing",)
    said = found.repair(HELD)
    assert TOH.id in said and "측정값(measures)의 자리" in said
    # A calculation over many rows where a row's figure stands.
    inside = {
        "aggregation": "avg",
        "table": "plant.runs",
        "label": "x",
        "expression": {"definition": TOH.id},
    }
    assert placed(by_machine(inside), HELD).misplaced == (TOH.id,)
    # Never compiled as it was written.
    with pytest.raises(ResolveError) as refused:
        compiled(SHOT, by_machine(told(TOH, "hours")))
    assert refused.value.code == "definition.unplaced"


def test_the_writer_is_told_where_it_stands_only_while_one_is_shown():
    assert reference(TOH) == {
        "definition": TOH.id,
        "reads": "measures",
        "table": "plant.runs",
    }
    assert over_many_rows(HELD.values()) and not over_many_rows([])
    plain, told_of = QuerySpec.model_json_schema(), QuerySpec.model_json_schema()
    assert "definition" not in plain["$defs"]["Measure"]["properties"]
    with_references(plain)
    assert "definition" not in plain["$defs"]["Measure"]["properties"]
    with_references(told_of, measures=True)
    assert "definition" in told_of["$defs"]["Measure"]["properties"]
    # A kind holds its own field alone, stored as before where it is another's.
    with pytest.raises(ValidationError):
        HeldDefinition.model_validate(TOH.model_dump(mode="json") | {"measures": []})
    figure = {
        "id": "doc:cccccccc",
        "term": "x",
        "kind": "figure",
        "table": "plant.runs",
        "figure": {"column": {"table": "plant.runs", "column": "hours"}},
        "words": "x = hours",
        "whole": True,
    }
    assert "measures" not in HeldDefinition.model_validate(figure).model_dump(mode="json")
