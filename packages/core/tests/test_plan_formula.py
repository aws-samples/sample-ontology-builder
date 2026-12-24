"""A figure computed from several of its group's by a formula (definition table derive.formula,
D47): a rate times 100, the mean of two averages, three rates added with their weights. Each
figure and number is read as a fraction; it has no value where one it reads has none or where
a divisor is 0. The rows are cut, kept, labelled, placed and first by it as by any figure
made of others. Compiled and run on DuckDB as Trino runs it. Synthetic data."""

import json
import sys
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from core.query.intent import tool_spec
from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.bound import BoundFigure, BoundFormula, BoundNumber
from core.query.plan.check import changes_meaning
from core.query.plan.errors import PlanBug
from core.query.plan.nodes import Derive, DerivedFigure, walk
from core.query.plan.render import describe
from core.query.readings import spec_readings
from core.query.spec import FORMULA_NODES, Derived, FigureFormula, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_ranks import DEALS as DEALS_TABLE
from test_plan_ranks import KNOWN, REP, ROWS, TEAM, T, answered, place, spec, total
from test_query_semantics import column, join, snapshot, table

DEALS = {"table": "crm.deals", "aggregation": "count", "label": "deals"}
WON = {
    **DEALS,
    "label": "won",
    "filters": [{"table": "crm.deals", "column": "stage", "op": "=", "value": "won"}],
}
MONTH = {"start": date(2026, 7, 1), "end": date(2026, 7, 31)}
DAY = {"table": "crm.deals", "column": "closed_on", "label": "day", "time_grain": "day"}


def formula(written) -> dict:
    """A formula of the measures' places written as (left, op, right), a place as "m0"."""
    if isinstance(written, tuple):
        left, op, right = written
        return {"op": op, "left": formula(left), "right": formula(right)}
    if isinstance(written, str):
        return {"measure": int(written[1:])}
    return {"number": written}


def computed(written, label: str = "made", **extra) -> dict:
    made = FigureFormula.model_validate(formula(written))
    derive = {"op": "formula", "of": made.reads()[0], "formula": made.model_dump()}
    return {"label": label, "derive": derive, **extra}


def by_rep(got: list[tuple]) -> dict:
    return {row[0]: row[-1] for row in got}


# ---- what it computes ----------------------------------------------------------------


def test_a_rate_times_a_number_is_computed_from_the_group_s_own_figures():
    planned, got = answered(
        spec(WON, DEALS, computed((("m0", "/", "m1"), "*", 100)), dimensions=[TEAM])
    )
    # Team A: 4 of 5 won; B: 2 of 4.
    assert got == [("A", 4, 5, 80.0), ("B", 2, 4, 50.0)]
    said = [(n.code, n.params) for n in planned.notes if n.code == "measure.formula"]
    assert said == [("measure.formula", {"measure": "made", "formula": "(won / deals) * 100"})]


def test_no_value_where_a_figure_has_none_or_a_divisor_is_0():
    average = total("mean", aggregation="avg")
    _, got = answered(
        spec(total(), DEALS, average, computed(("m0", "/", ("m1", "-", 1)), "over the rest"))
    )
    rest = by_rep(got)
    assert rest.pop("R1") == 100.0  # two deals, one beside the first
    assert rest == dict.fromkeys(("R2", "R3", "R4", "R5", "R6", "R7", "R8"))
    # R8's one deal has no amount: no total, so none of what is made of it, 0 times or not.
    _, got = answered(spec(total(), DEALS, computed((("m0", "*", 0), "+", "m1"))))
    assert by_rep(got) == {**dict.fromkeys(("R1",), 2.0), **ONES, "R8": None}


ONES = dict.fromkeys(("R2", "R3", "R4", "R5", "R6", "R7"), 1.0)


def test_several_figures_are_weighed_and_added():
    """An average, a maximum and a count, none of them a figure added up over groups."""
    average, most = total("mean", aggregation="avg"), total("most", aggregation="max")
    written = ((("m0", "*", 0.5), "+", ("m1", "*", 0.25)), "-", ("m2", "/", 4))
    _, got = answered(spec(average, most, DEALS, computed(written)))
    assert by_rep(got)["R1"] == pytest.approx(50 * 0.5 + 60 * 0.25 - 2 / 4)
    assert by_rep(got)["R7"] == pytest.approx(50 * 0.5 + 50 * 0.25 - 1 / 4)


def test_whole_numbers_and_decimals_are_read_as_fractions():
    """5 deals over 2 is 2.5, a 0.1 of a formula the number a DOUBLE holds of it."""
    planned, got = answered(spec(DEALS, computed(("m0", "/", 2)), dimensions=[TEAM]))
    assert got == [("A", 5, 2.5), ("B", 4, 2.0)]
    assert 'CAST("m0" AS DOUBLE) / NULLIF(CAST(2 AS DOUBLE), 0)' in planned.sql
    [node] = [n for n in walk(planned.plan) if isinstance(n, Derive)]
    assert node.figures[0].formula == BoundFormula("/", BoundFigure(0), BoundNumber(Decimal("2")))


# ---- what is done with it ------------------------------------------------------------


def test_the_rows_are_first_by_it_when_no_order_is_asked():
    planned, _ = answered(spec(DEALS, total(), computed((0, "-", "m1"))))
    assert "ORDER BY 4 DESC" in planned.sql  # after the group and the two it reads
    # Beside a figure of two, the first of them in the measures.
    two = {"label": "each", "derive": {"op": "ratio", "of": 1, "other": 0}}
    planned, _ = answered(spec(DEALS, total(), two, computed(("m0", "*", 2))))
    assert "ORDER BY 4 DESC" in planned.sql  # after the group and the two it reads


def test_it_cuts_keeps_labels_and_places_the_groups():
    made = computed(("m0", "/", ("m1", "+", 1)))
    asked = spec(
        total(),
        DEALS,
        made,
        place("rank", of=2),
        {
            "label": "size",
            "labels": {
                "branches": [
                    {"when": {"figure": {"measure": 2, "op": ">=", "value": 45}}, "label": "big"}
                ],
                "otherwise": "small",
            },
        },
        compare=[{"measure": 2, "op": ">", "value": 30}],
        top={"n": 3, "measure": 2},
    )
    _, got = answered(asked)
    # R2 95/2, R3 90/2, R4 85/2; R1's 100 over its two deals and one is 33.
    assert got == [
        ("R2", 95.0, 1, 47.5, 1, "big"),
        ("R3", 90.0, 1, 45.0, 2, "big"),
        ("R4", 85.0, 1, 42.5, 3, "small"),
    ]


def test_it_is_shown_in_the_places_asked_and_never_as_a_percentage():
    written = ("m0", "/", ("m1", "*", 9))
    _, got = answered(spec(WON, DEALS, computed(written, decimals=2), dimensions=[TEAM]))
    assert got == [("A", 4, 5, 0.09), ("B", 2, 4, 0.06)]
    # Of no places below a tenth: 4/45 is 0, not the 1 its first digit rounds to.
    _, got = answered(spec(WON, DEALS, computed(written, decimals=0), dimensions=[TEAM]))
    assert got == [("A", 4, 5, 0.0), ("B", 2, 4, 0.0)]
    # A share of the deals won is shown as a percentage; a formula of the two says itself what
    # it computes (that share times 100 already).
    share = {"label": "made", "derive": {"op": "ratio", "of": 0, "other": 1}}
    columns = ["team", "won", "deals", "made"]
    read = [
        spec_readings(KNOWN, spec(WON, DEALS, made, dimensions=[TEAM]), columns)[-1]
        for made in (share, computed((("m0", "/", "m1"), "*", 100)))
    ]
    assert read == ["percent", "number"]


def test_over_a_calendar_a_day_of_no_rows_counts_0():
    _, got = answered(
        spec(
            DEALS,
            computed(((10, "-", "m0"), "/", 2)),
            dimensions=[{**DAY, "fill": True}],
            period={**MONTH, "end": date(2026, 7, 10)},
        )
    )
    days = {day: made for day, _, made in got}
    assert len(days) == 10
    assert days[date(2026, 7, 10)] == 5.0 and days[date(2026, 7, 9)] == 4.5


def test_a_share_of_every_row_s_figure_is_written_with_it():
    """A team's total of every team's, times 100: the total over every row beside it."""
    everyone = total("all", overall={})
    _, got = answered(
        spec(total(), everyone, computed((("m0", "/", "m1"), "*", 100)), dimensions=[TEAM])
    )
    assert by_rep(got) == {"A": pytest.approx(62.5), "B": pytest.approx(37.5)}


def test_inside_an_inner_query_and_outside_one():
    each = {
        "measures": [total(), DEALS, computed((("m0", "/", "m1"), "/", 10))],
        "dimensions": [REP, TEAM],
    }
    outer = [
        {"table": "over", "aggregation": "avg", "column": "m2", "label": "mean"},
        {"table": "over", "aggregation": "count", "label": "reps"},
        computed((("m0", "*", "m1"), "-", 1)),
    ]
    team = {"table": "over", "column": "d1", "label": "team"}
    planned, got = answered(spec(*outer, over=each, dimensions=[team]))
    # Team A's reps: 5, 9.5, 8.5 and 7; B's: 9, 7, 5 and one of no amount.
    assert got == [("A", 7.5, 4, 29.0), ("B", 7.0, 4, 27.0)]
    said = [n.params for n in planned.notes if n.code == "measure.formula"]
    assert said == [
        {"measure": "made", "formula": "(total / deals) / 10"},
        {"measure": "made", "formula": "(mean * reps) - 1"},
    ]


def test_the_explain_tree_says_what_it_computes():
    planned, _ = answered(spec(WON, DEALS, computed((("m0", "/", "m1"), "*", 0.1))))
    [node] = [n for n in walk(planned.plan) if isinstance(n, Derive)]
    assert describe(node)["figures"] == ["m2=(m0 / m1) * 0.1"]
    # The answer owes a note of what it computes, and none of a share its label says.
    assert changes_meaning(node)
    [made] = node.figures
    share = replace(made, op="ratio", other="m1", formula=None)
    assert not changes_meaning(replace(node, figures=(share,)))


def test_a_number_is_said_by_its_digits():
    """The smallest and the largest a formula writes, as no power of ten."""
    planned, _ = answered(spec(DEALS, computed((("m0", "*", 1e-7), "+", 1e16))))
    [said] = [n.params for n in planned.notes if n.code == "measure.formula"]
    assert said["formula"] == "(deals * 0.0000001) + 10000000000000000"


def test_figures_of_two_tables_are_met_before_it():
    reps = table(
        "crm.reps",
        [
            column("rep_id", "string", "identifier"),
            column("region", "string", "code", values=["N", "S"]),
        ],
        role="dimension",
        key_columns=["rep_id"],
        key_verified=True,
    )
    calls = table(
        "crm.calls",
        [column("call_id", "string", "identifier"), column("rep_id", "string", "identifier")],
        key_columns=["call_id"],
        key_verified=True,
    )
    joins = [join(t, "crm.reps", ("rep_id", "rep_id")) for t in ("crm.deals", "crm.calls")]
    known = snapshot([DEALS_TABLE, reps, calls], joins)
    rows = {
        **ROWS,
        "crm.reps": [(f"R{i}", "N" if i < 5 else "S") for i in range(1, 9)],
        "crm.calls": [(f"c{i}", rep) for i, rep in enumerate(["R1", "R2", "R2", "R4", "R5"])],
    }
    called = {"table": "crm.calls", "aggregation": "count", "label": "calls"}
    region = {"table": "crm.reps", "column": "region", "label": "region"}
    written = (("m0", "/", "m1"), "*", 2)
    _, got = answered(spec(total(), called, computed(written), dimensions=[region]), known, rows)
    # The north's 370 over 4 calls, the south's 190 over one.
    assert got == [("N", 370.0, 4, 185.0), ("S", 190.0, 1, 380.0)]


OF_TWO = {
    "difference": lambda a, b: a - b,
    "sum": lambda a, b: a + b,
    "ratio": lambda a, b: a / b,
    "change_rate": lambda a, b: (a - b) / b,
}


@pytest.mark.parametrize("op", OF_TWO)
def test_a_figure_of_two_is_planned_where_a_formula_of_them_is(op):
    """Inside an inner query, outside one, and beside a figure over every row."""
    two = {"label": "two", "derive": {"op": op, "of": 0, "other": 1}}
    made = OF_TWO[op]
    each = {"measures": [total(), DEALS, two], "dimensions": [REP, TEAM]}
    added = {"table": "over", "aggregation": "sum", "column": "m2", "label": "added"}
    reps = {"table": "over", "aggregation": "count", "label": "reps"}
    team = {"table": "over", "column": "d1", "label": "team"}
    _, got = answered(spec(added, reps, two, over=each, dimensions=[team]))
    of_reps = {
        "A": [made(100, 2), made(95, 1), made(85, 1), made(70, 1)],
        "B": [made(90, 1), made(70, 1), made(50, 1)],
    }
    for name, inner, count, outer in got:
        assert inner == pytest.approx(sum(of_reps[name]))
        assert (count, outer) == (4, pytest.approx(made(inner, 4)))
    everyone = total("all", overall={})
    _, got = answered(spec(total(), everyone, two, dimensions=[TEAM]))
    assert by_rep(got) == {"A": pytest.approx(made(350, 560)), "B": pytest.approx(made(210, 560))}


# ---- what is refused -----------------------------------------------------------------


def formula_refused() -> list[tuple[QuerySpec, object]]:
    """(spec, knowledge) each refused as the plan's (test_plan_check's every code)."""
    last = {"table": "crm.deals", "column": "closed_on", "aggregation": "max", "label": "last"}
    return [
        (spec(total(), computed(("m0", "*", 2)), computed(("m1", "*", 2), "again")), KNOWN),
        (spec(total(), computed(("m0", "/", "m7"))), KNOWN),
        (spec(total(), last, computed(("m0", "/", "m1"))), KNOWN),
    ]


def test_each_formula_refusal_is_said_by_its_code_and_what_it_names():
    said = []
    for s, known in formula_refused():
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(known, s, today_is=T)
        said.append((refused.value.code, refused.value.params))
    assert said == [
        ("derive.of", {"measure": "again", "ref": 1}),
        ("derive.of", {"measure": "made", "ref": 7}),
        ("derive.formula_kind", {"measure": "made", "of": "last", "kind": "date"}),
    ]


@pytest.mark.parametrize(
    ("node", "code"),
    [
        ({}, "formula_node"),
        ({"measure": 0, "number": 2}, "formula_node"),
        ({"op": "+", "left": {"number": 1}}, "formula_sides"),
        ({"number": 1, "left": {"number": 1}, "right": {"number": 1}}, "formula_sides"),
    ],
)
def test_a_node_is_one_thing_with_the_sides_an_operation_has(node, code):
    with pytest.raises(ValidationError) as refused:
        FigureFormula.model_validate(node)
    assert [e["type"] for e in refused.value.errors()] == [code]


def test_a_formula_holds_so_many_nodes():
    made = FigureFormula(measure=0)
    while made.size() + 2 <= FORMULA_NODES:
        made = FigureFormula(op="+", left=made, right=FigureFormula(number=1))
    assert made.size() == FORMULA_NODES - 1
    with pytest.raises(ValidationError, match=f"at most {FORMULA_NODES}"):
        FigureFormula(op="+", left=made, right=FigureFormula(number=1))


def test_a_figure_holds_a_formula_when_it_is_one_and_names_the_first_it_reads():
    made = FigureFormula.model_validate(formula((("m2", "+", "m0"), "/", "m2")))
    assert Derived(op="formula", of=2, formula=made).reads() == (2, 0)
    for fields in ({"op": "formula", "of": 0}, {"op": "ratio", "of": 2, "formula": made}):
        with pytest.raises(ValidationError, match="holds a formula"):
            Derived.model_validate(fields)
    for of, only in ((0, made), (0, FigureFormula(number=3))):
        with pytest.raises(ValidationError, match="first measure"):
            Derived(op="formula", of=of, formula=only)


def test_the_measures_it_reads_are_found_and_moved_with_it():
    made = Derived.model_validate(computed((("m2", "+", "m0"), "/", ("m2", "*", 3)))["derive"])
    moved = made.moved({2: 5, 0: 4}.__getitem__)
    assert (moved.of, moved.reads()) == (5, (5, 4))
    assert moved.formula == FigureFormula.model_validate(
        formula((("m5", "+", "m4"), "/", ("m5", "*", 3)))
    )
    two = Derived(op="ratio", of=1, other=0).moved({1: 3, 0: 2}.__getitem__)
    assert (two.of, two.other, two.reads()) == (3, 2, (3, 2))
    assert Derived(op="share", of=1).reads() == (1,)


def test_a_figure_of_a_formula_is_one_the_plan_holds_whole():
    made = BoundFormula("*", BoundFigure(0), BoundNumber(Decimal(2)))
    assert DerivedFigure(name="m1", op="formula", of="m0", formula=made).other is None
    for wrong in (
        {"op": "formula"},
        {"op": "formula", "other": "m2", "formula": made},
        {"op": "share", "formula": made},
    ):
        with pytest.raises(PlanBug):
            DerivedFigure(name="m1", of="m0", **wrong)


@pytest.mark.parametrize("membership", [False, True])
def test_the_model_is_not_shown_it(membership):
    """A formula is the code's, of a definition that says one: the writer's tool lists the
    operations it may write, the API's schema this one too."""
    tool = tool_spec(None, membership=membership)["toolSpec"]["inputSchema"]["json"]
    shown = tool["$defs"]["Derived"]["properties"]
    assert "formula" not in shown and "formula" not in shown["op"]["enum"]
    assert "FigureFormula" not in json.dumps(tool)
    read = QuerySpec.model_json_schema()["$defs"]
    assert read["Derived"]["properties"]["op"]["enum"] == [*shown["op"]["enum"], "formula"]
    assert "FigureFormula" in read


def test_what_a_spec_without_one_is_stored_as_does_not_change():
    stored = Derived(op="ratio", of=0, other=1).model_dump(exclude_none=False)
    assert "formula" not in stored
    assert ROWS  # the deals the figures above are of
