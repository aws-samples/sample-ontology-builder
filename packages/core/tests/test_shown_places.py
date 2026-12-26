"""A figure rounded to decimal places as the last step of its measure is shown to them
(core/query/shown_places.py): the number shown is the same, and whatever reads the figure (a
rank, a cut, another figure) reads it as calculated, as the definition table has it
(measure.decimals). What is added up of rounded rows, or read again, stays as written."""

import sys
from datetime import date
from pathlib import Path

import pytest

from core.query.intent import to_spec
from core.query.shown_places import places_shown

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_rounded import BY_LOAD, KNOWN, answered, col, figure, num, op, rounded, spec
from test_query import FakeModel

ROWS = {
    "wash.loads": [
        ("w1", "s1", "quilt", 3.114, None, 1),
        ("w2", "s1", "shirt", 3.106, None, 2),
        ("w3", "s1", "shirt", 9.999, None, 3),
        ("w4", "s1", "shirt", None, None, None),
    ],
    "wash.shops": [],
}
TO_CENT = rounded(col("weight"), "nearest", 0.01)
RANKED = {"label": "place", "derive": {"op": "rank", "of": 0, "lowest": False}}


@pytest.mark.parametrize("aggregation", ["max", "min"])
def test_a_last_rounding_is_how_the_figure_is_shown(aggregation):
    written = spec(figure(TO_CENT, aggregation), RANKED, dimensions=BY_LOAD)
    read = places_shown(written)
    assert read.measures[0].decimals == 2
    assert read.measures[0].expression == spec(figure(col("weight"))).measures[0].expression
    assert read.measures[1:] == written.measures[1:]
    shown, places = [], []
    for s in (written, read):
        rows = sorted(answered(s, rows=ROWS)[1])
        shown.append({load: None if n is None else float(n) for load, n, _ in rows})
        places.append({load: place for load, _, place in rows})
    assert shown[0] == shown[1] == {"w1": 3.11, "w2": 3.11, "w3": 10.0, "w4": None}
    # 3.114 and 3.106 are no longer one place.
    assert places[0] == {"w1": 2, "w2": 2, "w3": 1, "w4": None}
    assert places[1] == {"w1": 2, "w2": 3, "w3": 1, "w4": None}


def test_the_first_and_the_last_of_a_group_too():
    for aggregation in ("first", "last"):
        read = places_shown(spec(figure(TO_CENT, aggregation, by="minutes")))
        assert (read.measures[0].decimals, read.measures[0].expression.rounded) == (2, None)


@pytest.mark.parametrize(("written", "shown"), [(1, 1), (2, 2), (4, 2), (0, 0)])
def test_the_fewer_places_of_the_two_written(written, shown):
    read = places_shown(spec(figure(TO_CENT, decimals=written)))
    assert read.measures[0].decimals == shown


@pytest.mark.parametrize(
    "measure",
    [
        figure(TO_CENT, "sum"),  # each row's, then added up: another number
        figure(TO_CENT, "avg"),
        figure(rounded(col("weight"), "down", 0.01)),  # dropped, not the nearest
        figure(rounded(col("weight"), "up", 0.01)),
        figure(rounded(col("weight"), "nearest")),  # a whole number: what is charged
        figure(rounded(col("weight"), "nearest", 10)),
        figure(rounded(col("weight"), "nearest", 0.05)),  # every five cents
        figure(op("*", TO_CENT, num(3))),  # a step on the way, not the last
        figure(col("weight"), decimals=2),
        {"table": "wash.loads", "aggregation": "max", "column": "weight", "label": "heaviest"},
    ],
)
def test_what_the_figure_is_computed_of_stays_as_written(measure):
    written = spec(measure, dimensions=BY_LOAD)
    assert places_shown(written) is written


def test_an_inner_figure_is_read_again_as_written():
    inner = {"dimensions": BY_LOAD, "measures": [figure(TO_CENT)]}
    total = {"table": "over", "aggregation": "sum", "column": "m0", "label": "all charges"}
    written = spec(total, over=inner)
    assert places_shown(written) is written


def test_every_spec_the_model_writes_is_read_so():
    written = spec(figure(TO_CENT), dimensions=BY_LOAD)
    model = FakeModel(written.model_dump(mode="json"))
    read, _ = to_spec("Each load's weight, to 2 decimals", KNOWN, model, "m", date(2026, 9, 24))
    assert read == places_shown(written)
    assert read.measures[0].decimals == 2
