"""A share of compared measures divides by the rows the measure holds a value on
(2026-10-23 flights: "지연된 항공편 비율" counted the cancelled flights, whose arrival
delay is empty, in its denominator: 39.49% for 40.63%). Synthetic tables only."""

import sys
from pathlib import Path

from core.analysis.interpret import Filter
from core.knowledge.model import MetricKnowledge
from core.query.plan import compile_plan
from core.query.spec import Condition, Measure, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _ran, column, loaded, snapshot, table

TRIPS = table(
    "d.trips",
    [
        column("id", "string", "identifier"),
        column("late", "bigint", "measure"),
        column("seats", "bigint", "attribute"),
    ],
    key_columns=["id"],
    key_verified=True,
)
LATE = Filter(column="late", op=">", value="0")


def count(name, *filters, over=None):
    return MetricKnowledge(
        id=f"d.trips.{name}",
        name=name,
        label=name,
        table="d.trips",
        aggregation="count",
        target_column=None,
        filters=list(filters),
        time_column=None,
        divide_by=f"d.trips.{over}" if over else None,
    )


TRIPS_N = count("trips")
LATE_N = count("late_trips", LATE)
ROWS = {
    "d.trips": [("a", 5, 1), ("b", -3, 2), ("c", 0, 3), ("d", None, 4)],
}


def share(known, measure):
    compiled = compile_plan(known, QuerySpec(answerable=True, measures=[measure]))
    [[value]] = _ran(loaded(known, ROWS), compiled.sql)
    return value, [n.code for n in compiled.notes]


def test_a_share_of_a_compared_measure_counts_the_rows_it_holds_a_value_on():
    known = snapshot([TRIPS], metrics=[TRIPS_N, LATE_N, count("rate", LATE, over="trips")])
    # The spec's own ratio, and the metric's: 1 of the 3 trips with a delay, not of 4.
    for measure in (
        Measure(metric=LATE_N.id, label="지연 비율", divide_by=TRIPS_N.id),
        Measure(metric="d.trips.rate", label="지연 비율"),
        Measure(
            metric=TRIPS_N.id,
            label="지연 비율",
            filters=[Condition(table="d.trips", column="late", op=">", value="0")],
            divide_by=TRIPS_N.id,
        ),
    ):
        value, notes = share(known, measure)
        assert round(value, 4) == round(1 / 3, 4), measure
        assert "ratio.defined_rows" in notes


def test_a_condition_on_no_measure_or_a_denominator_of_its_own_is_left_as_written():
    seats = Filter(column="seats", op=">", value="1")
    known = snapshot(
        [TRIPS],
        metrics=[
            TRIPS_N,
            count("big", seats),
            count("timed", Filter(column="late", op="is not null", value="")),
            LATE_N,
        ],
    )
    # An attribute compared: over every row (3 of 4).
    value, notes = share(known, Measure(metric="d.trips.big", label="x", divide_by=TRIPS_N.id))
    assert value == 0.75 and "ratio.defined_rows" not in notes
    # A denominator conditioning the measure itself: as written.
    value, notes = share(known, Measure(metric=LATE_N.id, label="x", divide_by="d.trips.timed"))
    assert round(value, 4) == round(1 / 3, 4) and "ratio.defined_rows" not in notes


def test_the_note_names_the_ratio_and_each_measure_its_denominator_counted_on():
    early = column("early", "bigint", "measure")
    late = column("late", "bigint", "measure", label="지연")
    trips = TRIPS.model_copy(update={"columns": [TRIPS.columns[0], late, early]})
    both = count("both", LATE, Filter(column="early", op="<", value="0"))
    known = snapshot([trips], metrics=[TRIPS_N, both])
    compiled = compile_plan(
        known,
        QuerySpec(
            answerable=True,
            measures=[Measure(metric=both.id, label="지연 비율", divide_by=TRIPS_N.id)],
        ),
    )
    [said] = [n for n in compiled.notes if n.code == "ratio.defined_rows"]
    # A column's label, else its name, each once, in the numerator's order.
    assert said.params == {"measure": "지연 비율", "columns": "지연, early"}
