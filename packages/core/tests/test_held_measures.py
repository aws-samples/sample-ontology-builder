"""A calculation over many rows a document defines (a maximum, a total, a rate of two), held
as the measures it is (core.query.held, kind measures) and referred to where a measure
stands: its own number in that place, the figures it is computed of after every measure, so
no place the question's spec names moves; taken out again whole, and compiled as the same
measures written by hand are. Synthetic tables."""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError
from test_query_semantics import column, compiled, join, run, snapshot, table

from core.knowledge.model import TermKnowledge
from core.query.held import HeldDefinition, over_many_rows, reference, with_references
from core.query.plan import PlanRefusal, ResolveError
from core.query.plan.errors import Unsupported
from core.query.plan.held import (
    _ROWS,
    Altered,
    HeldRefused,
    collapsed,
    placed,
    referenced,
    tagged,
    unplaced,
)
from core.query.restated_rows import rows_read
from core.query.spec import Condition, Measure, Overall, QuerySpec, Window
from core.query.spec_attempt import read_held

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
EER_RATIO = {"op": "ratio", "of": 0, "other": 1}
EER = HeldDefinition(
    id="doc:bbbbbbbb",
    term="Energy Efficiency Ratio (EER)",
    kind="measures",
    table="plant.power",
    measures=[ENERGY, MOST_HOURS, {"derive": EER_RATIO, "label": "EER"}],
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


# A score of three figures and two numbers: hours each at 10, energy each at 0.5, over the runs.
SCORE = HeldDefinition(
    id="doc:cccccccc",
    term="Load Score",
    kind="measures",
    table="plant.runs",
    measures=[
        MOST_HOURS,
        ENERGY,
        {"aggregation": "count", "table": "plant.runs", "label": "runs"},
        {
            "label": "Load Score",
            "derive": {
                "op": "formula",
                "of": 0,
                "formula": {
                    "op": "/",
                    "left": {
                        "op": "+",
                        "left": {"op": "*", "left": {"measure": 0}, "right": {"number": 10}},
                        "right": {"op": "*", "left": {"measure": 1}, "right": {"number": 0.5}},
                    },
                    "right": {"measure": 2},
                },
            },
        },
    ],
    words="Load Score = (TOH * 10 + energy * 0.5) / runs",
    whole=True,
)


def test_a_formula_of_figures_reads_them_where_they_are_placed():
    """Its figures stand after every measure of the question, one of them the count the
    question asks itself: the formula reads each where it is."""
    held = {**HELD, SCORE.id: SCORE}
    spec = by_machine(told(SCORE, "점수", decimals=1), RUN_COUNT, top={"n": 2, "measure": 0})
    found = placed(spec, held).spec
    score, runs, hours, energy = found.measures
    assert (score.derive.of, score.derive.reads(), score.held) == (2, (2, 3, 1), SCORE.tag())
    assert (runs.label, hours.column, energy.column) == ("runs", "hours", "kwh")
    # m1: (40 * 10 + 80 * 0.5) / 2; m2: (20 * 10 + 50 * 0.5) / 1; m3: (50 * 10 + 5 * 0.5) / 1.
    assert run(SHOT, found, ROWS) == [("m3", 502.5, 1, 50.0, 5.0), ("m2", 225.0, 1, 20.0, 50.0)]
    assert collapsed(found) == spec and placed(found, held).spec == found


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


# What a reference says of the rows its definition is counted on.

ON_L1 = {"table": "plant.machines", "column": "line", "op": "=", "value": "L1"}
LONG = {"table": "plant.runs", "column": "hours", "op": ">", "value": "15"}
REWORK = {"aggregation": "count", "table": "plant.runs", "label": "long runs", "filters": [LONG]}
RUNS_COUNTED = {"aggregation": "count", "table": "plant.runs", "label": "all runs"}
SHARE = HeldDefinition(
    id="doc:cccccccc",
    term="Long run rate",
    kind="measures",
    table="plant.runs",
    measures=[
        REWORK,
        RUNS_COUNTED,
        {"derive": {"op": "ratio", "of": 0, "other": 1}, "label": "rate"},
    ],
    words="runs over 15 hours / runs",
    whole=True,
)
WITH_SHARE = {**HELD, SHARE.id: SHARE}


def of_all(*measures: dict, **extra) -> QuerySpec:
    return QuerySpec.model_validate({"answerable": True, "measures": list(measures), **extra})


def test_a_condition_beside_a_reference_is_asked_of_every_figure_its_definition_counts():
    spec = of_all(told(EER, "L1 효율", decimals=1, filters=[ON_L1]), RUN_COUNT)
    found = placed(spec, HELD).spec
    number, runs, energy, hours = found.measures
    assert (number.label, number.decimals, number.held) == ("L1 효율", 1, None)
    assert (number.narrowed.tag, number.narrowed.said) == (EER.tag(), {"filters": [ON_L1]})
    assert runs == spec.measures[1]
    assert [m.narrowed.tag for m in (energy, hours)] == [f"{EER.tag()}#0", f"{EER.tag()}#1"]
    assert [m.narrowed.said for m in (energy, hours)] == [{}, {}]
    # Each says whose rows it counts: the same figure of every machine may stand beside it.
    assert [m.label for m in (energy, hours)] == ["energy (L1 효율)", "TOH (L1 효율)"]
    by_hand = of_all(
        {"derive": {"op": "ratio", "of": 2, "other": 3}, "label": "x", "decimals": 1},
        RUN_COUNT,
        ENERGY | {"filters": [ON_L1]},
        MOST_HOURS | {"filters": [ON_L1]},
    )
    assert compiled(SHOT, found).sql == compiled(SHOT, by_hand).sql
    # 130 kWh over 40 hours; of every machine, 135 over 50.
    assert run(SHOT, found, ROWS) == [(3.3, 4, 130.0, 40.0)]
    assert run(SHOT, placed(of_all(told(EER, "x")), HELD).spec, ROWS) == [(2.7, 135.0, 50.0)]


def test_a_definition_of_one_figure_is_that_figure_of_the_rows_said():
    short = {"table": "plant.runs", "column": "hours", "op": "<", "value": "40"}
    spec = of_all(told(TOH, "짧은 가동", filters=[short]))
    found = placed(spec, HELD).spec
    assert run(SHOT, found, ROWS) == [(20.0,)]
    assert (found.measures[0].narrowed.tag, found.measures[0].held) == (TOH.tag(), None)
    # Beside the definition's own condition, never in its place.
    rate = placed(of_all(told(SHARE, "x", filters=[short])), WITH_SHARE).spec
    assert [[c.value for c in m.filters] for m in rate.measures] == [[], ["15", "40"], ["40"]]
    assert run(SHOT, rate, ROWS) == [(0.5, 1, 2)]


def test_one_definition_of_two_populations_counts_each_apart():
    spec = of_all(told(EER, "L1", filters=[ON_L1]), told(EER, "전체"))
    found = placed(spec, HELD).spec
    assert [m.label for m in found.measures] == [
        "L1",
        "전체",
        "energy (L1)",
        "TOH (L1)",
        "energy",
        "TOH",
    ]
    assert run(SHOT, found, ROWS) == [(3.25, 2.7, 130.0, 40.0, 135.0, 50.0)]
    assert tagged(found) == [EER.tag(), EER.tag()] and referenced(found) == [EER.id]
    assert collapsed(found) == spec and placed(found, HELD).spec == found
    # One the question computes of the same rows is that one, of others its own.
    of_l1 = MOST_HOURS | {"filters": [ON_L1], "label": "L1 hours"}
    for measure, added in ((of_l1, 3), (MOST_HOURS, 4)):
        assert len(
            placed(of_all(measure, told(EER, "x", filters=[ON_L1])), HELD).spec.measures
        ) == (added)


def test_a_figure_two_definitions_count_on_the_same_rows_is_one():
    spec = of_all(told(TOH, "hours", filters=[ON_L1]), told(EER, "x", filters=[ON_L1]))
    found = placed(spec, HELD).spec
    assert [m.label for m in found.measures] == ["hours", "x", "energy (x)"]
    assert (found.measures[1].derive.of, found.measures[1].derive.other) == (2, 0)
    assert run(SHOT, found, ROWS) == [(40.0, 3.25, 130.0)]


def test_a_definition_kept_with_its_rows_is_still_said_to_be_applied():
    # A conversation's own (never a document's: that one is said by the document it is of).
    own = TOH.model_copy(update={"id": "d22222222"})
    held = {own.id: own}
    found = placed(of_all(told(own, "x", filters=[ON_L1])), held)
    again = placed(found.spec, held)
    assert again == found and [n.code for n in again.notes] == ["held.applied"]


def test_a_condition_no_figure_of_a_definition_reaches_is_refused_never_asked_of_the_others():
    # The energy readings name no run: which of them a run's hours keep is not known.
    found = placed(of_all(told(EER, "x", filters=[LONG])), HELD).spec
    with pytest.raises(ResolveError) as refused:
        compiled(SHOT, found)
    assert refused.value.code == "path.none"


DAYS = {
    "column": {"table": "plant.runs", "column": "day"},
    "anchor": {"table": "plant.machines", "column": "since"},
    "start_days": 1,
    "end_days": 30,
}
SAID = {
    "filters": [ON_L1],
    "rows_in": [{"table": "plant.power", "period": {"start": "2026-07-01", "end": "2026-07-31"}}],
    "used_terms": ["night shift"],
    "excluded_terms": ["trial run"],
    "window": DAYS,
    "period_shift": "previous",
    "opening": True,
}


@pytest.mark.parametrize("name", sorted(SAID))
def test_each_field_that_says_the_rows_is_every_figures_and_is_written_back(name):
    assert set(SAID) == set(_ROWS)
    spec = of_all(told(EER, "x", **{name: SAID[name]}), RUN_COUNT)
    found = placed(spec, HELD).spec
    number, runs, *counted = found.measures
    said = getattr(spec.measures[0], name)
    assert said and [getattr(m, name) for m in counted] == [said, said]
    # The number is made of them: its own rows are none.
    assert not getattr(number, name) and not getattr(runs, name)
    # Kept as the spec is stored, a date its text.
    assert number.narrowed.said == {name: SAID[name]}
    assert collapsed(found) == spec and placed(found, HELD).spec == found


def test_what_a_definition_says_of_its_own_rows_stays_beside_what_is_said():
    own = MOST_HOURS | {
        "filters": [LONG],
        "used_terms": ["day shift"],
        "excluded_terms": ["trial run"],
        "window": DAYS,
    }
    d = TOH.model_copy(update={"measures": [Measure.model_validate(own)]})
    m = placed(of_all(told(d, "x", **SAID)), {d.id: d}).spec.measures[0]
    assert [c.column for c in m.filters] == ["hours", "line"]
    assert (m.used_terms, m.excluded_terms) == (["day shift", "night shift"], ["trial run"])
    assert (m.window, m.period_shift) == (Window.model_validate(DAYS), "previous")
    # Days of its own and other days said beside it are no one reading.
    for name, other in (("window", DAYS | {"end_days": 7}), ("period_shift", "year_ago")):
        d = TOH.model_copy(
            update={"measures": [Measure.model_validate(MOST_HOURS | {name: SAID[name]})]}
        )
        with pytest.raises(Unsupported) as refused:
            placed(of_all(RUN_COUNT, told(d, "x", **{name: other})), {d.id: d})
        assert (refused.value.code, refused.value.params) == (
            "plan.unplanned",
            {"field": f"measures[1].{name}"},
        )


ONE_LINE = ON_L1 | {"op": "in", "value": ["L1"]}
TWO_LINES = ON_L1 | {"op": "not in", "value": ["L1", "L2"]}


@pytest.mark.parametrize(
    ("own", "again"),
    [
        (LONG, LONG),
        (ONE_LINE, ON_L1),
        (ON_L1, ONE_LINE),
        (ONE_LINE | {"op": "not in"}, ON_L1 | {"op": "!="}),
        (TWO_LINES, TWO_LINES | {"value": ["L2", "L1"]}),
        (TWO_LINES, TWO_LINES | {"op": "!="}),
        (LONG, {"all_of": [{"all_of": [LONG]}]}),
    ],
)
def test_a_condition_the_definition_has_already_says_no_other_rows(own, again):
    """Read before the definition is placed (query/restated_rows.py), which places what is
    left as it is written: a condition both figures are then counted on."""
    kept = Measure.model_validate(REWORK | {"filters": [own]})
    d = SHARE.model_copy(update={"measures": [kept, *SHARE.measures[1:]]})
    held = {d.id: d}

    def read(*filters: dict) -> QuerySpec:
        spec = of_all(told(d, "x", filters=list(filters)))
        return placed(spec, held, lambda written: rows_read(SHOT, written, held, "?").spec).spec

    plain = placed(of_all(told(d, "x")), held).spec
    # Asked of the runs it divides by too, the rate would be 1 of any rows.
    assert read(again) == plain
    unread = of_all(told(d, "x", filters=[again]))
    assert placed(unread, held).spec.measures[-1].filters == unread.measures[0].filters
    # What is said beside it is asked of every figure, and is all the reference said.
    short = {"table": "plant.runs", "column": "hours", "op": "<", "value": "40"}
    for filters in ([again, short], [{"all_of": [short, again]}]):
        number, *counted = read(*filters).measures
        assert number.narrowed.said == {"filters": [short]}
        assert [m.filters for m in counted] == [
            [*kept.filters, Condition.model_validate(short)],
            [Condition.model_validate(short)],
        ]


def test_a_condition_of_other_rows_than_the_definitions_is_asked_as_it_is_written():
    for other in (
        LONG | {"value": "20"},
        LONG | {"op": ">="},
        ON_L1 | {"op": "!="},
        {"any_of": [LONG, ON_L1]},
        {"none_of": [LONG]},
        {"all_of": [ON_L1, ON_L1 | {"op": "!=", "value": "L2"}]},
    ):
        spec = of_all(told(SHARE, "x", filters=[other]))
        _, *counted = placed(spec, WITH_SHARE).spec.measures
        assert [m.filters for m in counted] == [
            [Condition.model_validate(LONG), *spec.measures[0].filters],
            spec.measures[0].filters,
        ]


def test_a_reference_with_its_rows_is_that_one_again_when_its_definition_changed():
    spec = of_all(told(TOH, "x", filters=[ON_L1], when_missing="unknown", decimals=1))
    kept = placed(spec, HELD).spec
    least = TOH.model_copy(
        update={"measures": [TOH.measures[0].model_copy(update={"aggregation": "min"})]}
    )
    found = placed(kept, {TOH.id: least})
    assert [n.code for n in found.notes] == ["held.changed"]
    assert found.spec == placed(spec, {TOH.id: least}).spec
    assert run(SHOT, found.spec, ROWS) == [(10.0,)]
    with pytest.raises(HeldRefused) as refused:
        placed(kept, {EER.id: EER})
    assert refused.value.code == "held.gone"


def test_a_relationship_picked_for_one_figures_condition_stays_when_placed_again():
    found = placed(of_all(told(EER, "x", filters=[ON_L1])), HELD).spec
    picked = found.model_copy(deep=True)
    picked.measures[2].filters[0].via = ["plant.runs.machine_id"]
    assert placed(picked, HELD).spec == picked


def test_an_earlier_release_reads_the_same_figures_of_a_kept_spec():
    # One that knows no such field: what was said beside the reference is never dropped.
    spec = of_all(told(EER, "L1", filters=[ON_L1]), RUN_COUNT)
    found = placed(spec, HELD).spec
    stored = found.model_dump(mode="json")
    for m in stored["measures"]:
        m.pop("narrowed", None)
        assert "held" not in m
    before = QuerySpec.model_validate(stored)
    assert placed(before, HELD).spec == before
    assert compiled(SHOT, before).sql == compiled(SHOT, found).sql


def test_rows_said_of_an_inner_querys_definition_are_its_figures():
    spec = QuerySpec.model_validate(
        {
            "answerable": True,
            "over": {
                "measures": [told(TOH, "hours", filters=[LONG])],
                "dimensions": [{"table": "plant.runs", "column": "machine_id", "label": "machine"}],
            },
            "measures": [{"aggregation": "count", "table": "over", "column": "m0", "label": "n"}],
        }
    )
    found = placed(spec, HELD).spec
    assert [c.column for c in found.over.measures[0].filters] == ["hours"]
    assert run(SHOT, found, {**ROWS, "plant.runs": [("r1", "m1", 10.0), ("r2", "m2", 20.0)]}) == [
        (1,)
    ]
    assert collapsed(found) == spec and placed(found, HELD).spec == found
    whole = spec.model_copy(deep=True)
    whole.over.measures[0].overall = Overall()
    assert placed(whole, HELD).altered == (Altered(TOH.id, "over.measures[0]", ("overall",)),)


def test_a_condition_held_by_its_own_id_is_said_beside_a_reference_too():
    busy = HeldDefinition(
        id="d11111111",
        term="busy",
        kind="condition",
        table="plant.runs",
        condition=LONG,
        words="over 15 hours",
        whole=True,
    )
    held = {**HELD, busy.id: busy}
    spec = of_all(told(TOH, "x", filters=[{"definition": busy.id}]))
    found = placed(spec, held)
    assert [n.code for n in found.notes] == ["held.applied"]
    assert found.spec.measures[0].filters[0].held == busy.tag()
    assert unplaced(found.spec) == []
    assert referenced(found.spec) == [TOH.id, busy.id] and collapsed(found.spec) == spec
    # Placed again from what was kept, as the condition is now.
    now = busy.model_copy(update={"condition": Condition.model_validate(LONG | {"value": "45"})})
    again = placed(found.spec, {**HELD, busy.id: now}).spec
    assert again.measures[0].filters[0].all_of[0].value == "45"


# What computes another number than the definition's.

OTHER = {
    "metric": "m",
    "reading": "holders",
    "aggregation": "sum",
    "by": "day",
    "descending": True,
    "separator": "; ",
    "table": "plant.machines",
    "column": "kwh",
    "expression": {"number": 1},
    "derive": {"op": "ratio", "of": 0, "other": 1},
    "gap": {"by": "day", "per": "machine_id"},
    "between": {
        "start": {"table": "plant.runs", "column": "day"},
        "end": {"table": "plant.runs", "column": "day"},
    },
    "divide_by": "m",
    "denominator_scope": "all_rows",
    "overall": {},
    "labels": {
        "branches": [{"when": {"figure": {"measure": 0, "op": ">", "value": 1}}, "label": "y"}]
    },
    "ranked_by": "m0",
}


def test_every_other_field_beside_a_reference_is_sent_back_never_left_out():
    # A field a measure gains later is one of them, until it is said to be the rows'.
    shown = {"label", "decimals", "when_missing", "stated", "definition"}
    ours = {"held", "narrowed", "repeats", "given_in"}
    assert set(OTHER) == set(Measure.model_fields) - shown - ours - set(_ROWS)
    for name, value in OTHER.items():
        found = placed(of_all(told(TOH, "x", **{name: value})), HELD)
        assert found.altered == (Altered(TOH.id, "measures[0]", (name,)),), name
        assert found.spec == of_all(told(TOH, "x", **{name: value}))
        said = found.repair(HELD)
        assert said.startswith("[held.altered]") and "[held.unknown]" not in said
        assert f'measures[0]: {{"definition": "{TOH.id}"}} 옆의 {name}\n' in said


def test_the_writer_is_told_which_reference_and_which_fields():
    spec = of_all(told(TOH, "x", metric="m", overall={}), told(EER, "y", ranked_by="m0"))
    assert placed(spec, HELD).repair(HELD) == (
        "[held.altered] 자료가 정한 계산을 id로 가리키면서, 그 수를 다른 수로 바꾸는 필드를 함께 "
        "썼습니다:\n"
        f'- measures[0]: {{"definition": "{TOH.id}"}} 옆의 metric, overall\n'
        f'- measures[1]: {{"definition": "{EER.id}"}} 옆의 ranked_by\n'
        "그 정의의 수를 묻는 질문이면 그 필드를 빼세요. 다른 수를 묻는 질문이면 id로 가리키지 말고 "
        "그 계산을 쓰세요. 셀 행을 좁히는 filters·rows_in·used_terms·excluded_terms·window·"
        "period_shift는 id와 함께 써도 됩니다."
    )
    # And where one stands, of an id that is no definition's.
    unknown = TOH.model_copy(update={"id": "document.nowhere"})
    assert (
        " measures는 측정값(measures)의 자리에 그 id와 label을 쓰고, 그 계산이 셀 행을 좁힐 때만 "
        "filters·rows_in·used_terms·excluded_terms·window·period_shift를 함께 쓰세요."
    ) in placed(of_all(told(unknown, "x")), HELD).repair(HELD)


def test_what_the_definition_says_already_may_be_written_again():
    plain = placed(of_all(told(TOH, "x")), HELD).spec
    for again in (
        {"table": "plant.runs"},
        {"table": "plant.runs", "aggregation": "max", "column": "hours"},
        {"stated": [0]},
    ):
        found = placed(of_all(told(TOH, "x", **again)), HELD)
        assert found.spec == plain and not found.altered
    # A table one of its figures counts; its number's own field, none of theirs.
    for again in ({"table": "plant.power"}, {"table": "plant.runs"}, {"derive": EER_RATIO}):
        found = placed(of_all(told(EER, "x", **again)), HELD)
        assert found.spec == placed(of_all(told(EER, "x")), HELD).spec and not found.altered
    assert placed(of_all(told(EER, "x", aggregation="sum")), HELD).altered
    # A field every figure it counts has, though its number is made of them.
    runs = {"aggregation": "count", "table": "plant.runs", "label": "runs"}
    share = EER.model_copy(
        update={"measures": [Measure.model_validate(m) for m in (runs, runs)] + EER.measures[2:]}
    )
    for name, altered in (("count", ()), ("sum", ("aggregation",))):
        found = placed(of_all(told(share, "x", aggregation=name)), {share.id: share})
        assert tuple(f for a in found.altered for f in a.fields) == altered


def test_ids_and_fields_are_told_together_and_each_once():
    spec = of_all(told(TOH, "x", overall={}), {"definition": "doc:nothing", "label": "y"})
    found = placed(spec, HELD)
    assert (found.unknown, len(found.altered)) == (("doc:nothing",), 1)
    unknown, altered = found.repair(HELD).split("\n[held.altered]")
    assert unknown.startswith("[held.unknown]") and "doc:nothing" in unknown
    assert "overall" in altered and "doc:nothing" not in altered
    assert "[held.altered]" not in placed(of_all(spec.measures[1].model_dump()), HELD).repair(HELD)


def test_a_reference_of_another_number_is_sent_back_once_then_left_to_a_later_path():
    term = TermKnowledge(
        term=TOH.term,
        meaning="longest run",
        source="document:manual",
        added_by="u",
        added_at=datetime(2026, 1, 1, tzinfo=UTC),
        held=TOH.model_dump(mode="json"),
    )
    view = SHOT.model_copy(update={"terms": [term]})
    spec = of_all(told(TOH, "x", overall={}))
    first = read_held(view, spec, "longest run", may_send_back=True)
    assert "[held.altered]" in first.correction and first.unplanned is None
    again = read_held(view, spec, "longest run", may_send_back=False)
    assert (again.correction, again.refused, again.spec) == (None, None, spec)
    assert (again.unplanned.code, again.unplanned.params) == (
        "plan.unplanned",
        {"field": "measures[0].overall"},
    )
    # An id held nowhere is refused, whatever else was written.
    lost = of_all(told(TOH, "x", overall={}), {"definition": "doc:nothing", "label": "y"})
    unknown = read_held(view, lost, "longest run", may_send_back=False)
    assert unknown.refused == ("held.unknown", {"definition": "doc:nothing"})
    assert unknown.spec == lost and unknown.unplanned is None


def test_a_missing_value_said_beside_a_ratio_of_said_rows_is_still_refused():
    spec = of_all(told(EER, "x", filters=[ON_L1], when_missing="unknown"))
    found = placed(spec, HELD).spec
    assert collapsed(found) == spec
    with pytest.raises(Unsupported) as refused:
        compiled(SHOT, found)
    assert refused.value.params == {"field": "measures[0].when_missing"}
