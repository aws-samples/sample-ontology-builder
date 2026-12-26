"""How far apart many values lie (definition table agg.spread): a variance or a standard deviation,
divided by how many values there are or by one less. Code writes one for a definition whose words
say which of the two; the writer of a question is shown none, and told of one it writes what it
is told of any word that is no aggregation. Synthetic tables."""

import json
import statistics
from typing import Literal

import pytest
from pydantic import TypeAdapter, ValidationError
from test_query import SNAPSHOT
from test_query_semantics import column, compiled, run, snapshot, table

from core.knowledge.model import MODEL
from core.query import intent
from core.query.plan import PlanRefusal
from core.query.spec import (
    SPREADS,
    Aggregation,
    Between,
    ColumnRef,
    DatePoint,
    Derived,
    Dimension,
    Expression,
    FigureFormula,
    Measure,
    QuerySpec,
)

CHECKS = table(
    "plant.checks",
    [
        column("check_id", "string", "identifier"),
        column("machine", "string", "code"),
        column("heat", "double", "measure"),
        column("grams", "real", "measure"),
        column("paid", "decimal(14,2)", "measure"),
        column("turns", "integer", "measure"),
        column("state", "string", "code"),
        column("made_on", "date", "time"),
        column("left_on", "date", "attribute"),
    ],
    key_columns=["check_id"],
)
PLANT = snapshot([CHECKS])
BY_MACHINE = Dimension(table="plant.checks", column="machine", label="기계")
# What the values of three machines are: several, one alone, and none (a row of no value).
HELD: dict[str, list[int | None]] = {"m1": [1, 2, 4, None], "m2": [7], "m3": [None]}
WORKED = {
    "var_pop": statistics.pvariance,
    "var_samp": statistics.variance,
    "stddev_pop": statistics.pstdev,
    "stddev_samp": statistics.stdev,
}


def rows(of: dict[str, list]) -> dict[str, list[tuple]]:
    """Each machine's values, each held by every number of a row, and as the day in May it left."""
    each = [(machine, value) for machine, values in of.items() for value in values]
    return {
        "plant.checks": [
            (f"c{i}", m, v, v, v, v, "ok", "2026-05-01", f"2026-05-{v if type(v) is int else 1:02}")
            for i, (m, v) in enumerate(each)
        ]
    }


def asked(*measures: Measure, of: dict[str, list] | None = None) -> dict[str, tuple]:
    """The figures of each machine."""
    spec = QuerySpec(answerable=True, measures=list(measures), dimensions=[BY_MACHINE])
    return {machine: tuple(told) for machine, *told in run(PLANT, spec, rows(of or HELD))}


def spread(aggregation: str, column: str = "heat", label: str = "n", **more) -> Measure:
    return Measure.model_validate(
        {"table": "plant.checks", "aggregation": aggregation, "column": column, "label": label}
        | more
    )


# ---- what the writer is shown --------------------------------------------------------


@pytest.mark.parametrize(
    "tool",
    [
        lambda: intent.tool_spec(),
        lambda: intent.tool_spec(SNAPSHOT, square_root=True, period_order=True),
        lambda: intent.tool_spec(membership=True),
    ],
)
def test_the_writer_is_shown_no_spread(tool):
    schema = tool()["toolSpec"]["inputSchema"]["json"]
    assert not any(name in json.dumps(schema) for name in SPREADS)
    shown = schema["$defs"]["Measure"]["properties"]["aggregation"]["anyOf"]
    before = Aggregation | Literal["first", "last", "list"] | None
    assert shown == TypeAdapter(before).json_schema()["anyOf"]


def test_a_spread_the_writer_writes_is_told_as_any_word_that_is_no_aggregation():
    def told(aggregation: str, **how) -> list[tuple]:
        measure = {"label": "n", "table": "plant.checks", "column": "heat"}
        wrote = {"answerable": True, "measures": [{**measure, "aggregation": aggregation}]}
        with pytest.raises(ValidationError) as refused:
            QuerySpec.model_validate(wrote, **how)
        return [(e["type"], e["loc"][:3]) for e in refused.value.errors()]

    no_aggregation = told("spread", context=MODEL)
    assert no_aggregation == [("literal_error", ("measures", 0, "aggregation"))] * 2
    for name in SPREADS:
        assert told(name, context=MODEL) == no_aggregation


def test_a_spec_that_holds_one_is_read_again_as_it_is():
    for name in SPREADS:
        spec = QuerySpec(answerable=True, measures=[spread(name)])
        assert QuerySpec.model_validate(spec.model_dump(mode="json")) == spec
        assert QuerySpec.model_validate_json(spec.model_dump_json()) == spec


# ---- what it comes to ----------------------------------------------------------------


@pytest.mark.parametrize("column", ["heat", "grams", "paid", "turns"])
@pytest.mark.parametrize("name", sorted(SPREADS))
def test_values_lie_as_far_apart_as_they_do_whatever_number_holds_them(name, column):
    """One value lies 0 from itself, and says nothing of those it would be a sample of; a
    machine of no value has none."""
    alone = 0.0 if name.endswith("_pop") else None
    assert asked(spread(name, column)) == {
        "m1": (pytest.approx(WORKED[name]([1, 2, 4])),),
        "m2": (alone,),
        "m3": (None,),
    }
    # (Of a REAL Trino's own answers a REAL, of fewer digits; of an INTEGER it is no integer.)
    sql = compiled(PLANT, QuerySpec(answerable=True, measures=[spread(name, column)])).sql
    written = {"var_samp": "VARIANCE"}.get(name, name.upper())  # its other name
    assert f'CAST({written}(CAST(t0."{column}" AS DOUBLE)) AS DOUBLE)' in sql


def test_values_near_one_another_and_far_from_0_lose_no_digits():
    """Of these the average of the squares less the square of the average is rounding alone
    (same_figures.digits_lost)."""
    near = [100_000_001.0, 99_999_999.0, 100_000_000.0, 100_000_002.0]
    squares, average = statistics.fmean(v * v for v in near), statistics.fmean(near)
    assert squares - average * average != pytest.approx(1.25, rel=0.1)
    found = asked(spread("var_pop"), spread("stddev_samp", label="s"), of={"m1": near})
    assert found["m1"] == (1.25, pytest.approx(statistics.stdev([1, -1, 0, 2])))


def test_a_figure_made_of_a_spread_and_an_exact_number_is_a_fraction():
    """A share of the average, and of an exact total: neither is brought to the digits of a
    DECIMAL, or to a whole number."""
    average = spread("avg", "paid", "average")
    share = Measure(label="share", derive=Derived(op="ratio", of=0, other=1))
    found = asked(spread("stddev_pop", "paid"), average, share)
    assert found["m1"][-1] == pytest.approx(statistics.pstdev([1, 2, 4]) / (7 / 3))
    assert (found["m2"][-1], found["m3"][-1]) == (0.0, None)
    # (total - 1) / deviation: of one value the deviation is 0, and nothing is so many times it.
    less = FigureFormula(op="-", left=FigureFormula(measure=0), right=FigureFormula(number=1))
    formula = FigureFormula(op="/", left=less, right=FigureFormula(measure=1))
    made = Measure(label="made", derive=Derived(op="formula", of=0, formula=formula))
    found = asked(spread("sum", "paid", "total"), spread("stddev_pop", "turns"), made)
    assert found["m1"][-1] == pytest.approx(6 / statistics.pstdev([1, 2, 4]))
    assert (found["m2"][-1], found["m3"][-1]) == (None, None)


def test_a_number_of_each_row_and_the_time_between_two_dates_lie_apart_as_a_column_does():
    def ref(name: str) -> Expression:
        return Expression(column=ColumnRef(table="plant.checks", column=name))

    twice = Expression(op="+", left=ref("heat"), right=ref("turns"))
    of_rows = {"table": "plant.checks", "aggregation": "var_samp", "label": "n"}
    found = asked(Measure.model_validate(of_rows | {"expression": twice}))
    assert found["m1"] == (pytest.approx(4 * statistics.variance([1, 2, 4])),)
    ends = {
        "start": DatePoint(table="plant.checks", column="made_on"),
        "end": DatePoint(table="plant.checks", column="left_on"),
    }
    between = Between(**ends, unit="day")
    found = asked(
        Measure.model_validate(of_rows | {"between": between, "aggregation": "stddev_pop"})
    )
    assert found["m1"] == (pytest.approx(statistics.pstdev([0, 1, 3, 0])),)


def test_a_value_not_known_leaves_the_spread_unknown_where_the_definition_says_so():
    found = asked(spread("var_pop"), spread("var_pop", label="known", when_missing="unknown"))
    assert found["m1"] == (pytest.approx(14 / 9), None)
    assert found["m2"] == (0.0, 0.0)


@pytest.mark.parametrize("column", ["state", "made_on"])
def test_of_a_text_or_a_day_there_is_none(column):
    with pytest.raises(PlanRefusal) as refused:
        compiled(PLANT, QuerySpec(answerable=True, measures=[spread("stddev_pop", column)]))
    assert refused.value.code == "measure.not_number"
