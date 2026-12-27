"""A figure rounded to decimal places as the last step of its measure is shown to them
(core/query/shown_places.py): the number shown is the same, and whatever reads the figure (a
rank, a cut, another figure) reads it as calculated, as the definition table has it
(measure.decimals). What is added up of rounded rows, or read again, stays as written. The
places asked of an inner query's figure are those of the outer figure that shows it, and the
outer question reads it as calculated too."""

import sys
from datetime import date
from pathlib import Path

import pytest

from core.query.intent import to_spec
from core.query.plan import PlanRefusal, compile_plan
from core.query.previous_answer import PreviousAnswer, following
from core.query.shown_places import places_shown

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_rounded import BY_LOAD, KNOWN, T, answered, col, figure, num, op, rounded, spec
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


# ======================================================================================
# The places of an inner query's figure
# ======================================================================================

WEIGHT = {
    **{"table": "wash.loads", "aggregation": "max", "column": "weight", "label": "weight"},
    "decimals": 2,
}
MINUTES = {"table": "wash.loads", "aggregation": "max", "column": "minutes", "label": "minutes"}
LOADS = {"table": "over", "aggregation": "count", "label": "loads"}
M0 = {"table": "over", "column": "m0"}


def again(aggregation: str, **extra) -> dict:
    return {**M0, "aggregation": aggregation, "label": aggregation, **extra}


def two(*outer: dict, inner: tuple[dict, ...] = (WEIGHT,), **extra):
    """A question over each load's figures."""
    return spec(*outer, over={"dimensions": BY_LOAD, "measures": list(inner)}, **extra)


def places(s) -> tuple[list[int | None], list[int | None]]:
    """(the outer figures' places, the inner ones')."""
    return [m.decimals for m in s.measures], [m.decimals for m in s.over.measures]


@pytest.mark.parametrize(
    ("aggregation", "by", "shown"),
    [("max", None, 10.0), ("min", None, 3.11), ("first", "m1", 3.11), ("last", "m1", 10.0)],
)
def test_an_inner_figure_s_places_are_those_of_the_figure_that_is_one_of_its_values(
    aggregation, by, shown
):
    """The heaviest load, its weight to 2 decimals, beside the average as calculated:
    3.114, 3.106 and 9.999 are 16.219 over 3, where the three rounded are 16.22."""
    asked = [again(aggregation, by=by), again("avg"), again("sum")]
    read = places_shown(two(*asked, inner=(WEIGHT, MINUTES)))
    assert places(read) == ([2, None, None], [None, None])
    [row] = answered(read, rows=ROWS)[1]
    assert (float(row[0]), round(float(row[2]), 6)) == (shown, 16.219)
    assert float(row[1]) == pytest.approx(16.219 / 3)


def test_the_places_an_outer_figure_asks_itself_are_its_own():
    read = places_shown(two(again("max", decimals=1), again("avg", decimals=3), again("min")))
    assert places(read) == ([1, 3, 2], [None])
    [row] = answered(read, rows=ROWS)[1]
    assert [float(v) for v in row] == [10.0, 5.406, 3.11]


def test_a_number_made_of_the_figure_or_another_figure_s_value_takes_none_of_its_places():
    half = {
        **{"table": "over", "aggregation": "max", "label": "half"},
        "expression": op("/", col("m0", "over"), num(2)),
    }
    read = places_shown(two(again("max", column="m1"), half, again("max"), inner=(WEIGHT, MINUTES)))
    assert places(read) == ([None, None, 2], [None, None])
    [row] = answered(read, rows=ROWS)[1]
    assert [float(v) for v in row] == [3.0, 4.9995, 10.0]


def test_the_outer_question_reads_the_figure_as_calculated():
    """3.114 is over 3.11 and 3.106 is not, though both are shown as 3.11."""
    over = {**M0, "op": ">", "value": "3.11"}
    ranges = [{**M0, "label": "weight", "bins": [3.11, 5]}]
    read = places_shown(two(LOADS, again("min"), filters=[over]))
    assert places(read) == ([None, 2], [None])
    assert [(n, float(least)) for n, least in answered(read, rows=ROWS)[1]] == [(2, 3.11)]
    read = places_shown(two(LOADS, again("max"), dimensions=ranges))
    assert places(read) == ([None, 2], [None])
    # (The load of no weight is of no range.)
    counted = {label: n for label, n, _ in answered(read, rows=ROWS)[1] if label is not None}
    assert counted == {"< 3.11": 1, "3.11~5": 1, "≥ 5": 1}


@pytest.mark.parametrize(
    ("op", "value", "counted"),
    [
        *(("<", "3.11", 1), ("<=", "3.106", 1), (">", "3.114", 1), (">=", "3.114", 2)),
        *(("between", ["3.11", "4"], 1), ("is null", None, 1), ("is not null", None, 3)),
    ],
)
def test_a_condition_of_where_it_lies_reads_it_as_calculated(op, value, counted):
    kept = {**M0, "op": op} | ({} if value is None else {"value": value})
    read = places_shown(two(LOADS, again("max"), filters=[kept]))
    assert places(read) == ([None, 2], [None])
    assert [n for n, _ in answered(read, rows=ROWS)[1]] == [counted]


TWICE_M0 = op("*", col("m0", "over"), num(2))
MORE = {"compared": {"expression": col("m0", "over"), "op": ">", "value": 3.11}}
UNDER = {"compared": {"expression": TWICE_M0, "op": "<=", "other": col("m1", "over")}}
UNDER_IT = {"columns": {"column": {**M0, "column": "m1"}, "op": "<", "other": M0}}


@pytest.mark.parametrize(("kept", "counted"), [(MORE, 2), (UNDER, 0), (UNDER_IT, 3)])
def test_a_number_compared_with_it_by_order_does_too(kept, counted):
    """Minutes of 1, 2 and 3 beside weights of 3.114, 3.106 and 9.999."""
    read = places_shown(two(LOADS, again("max"), inner=(WEIGHT, MINUTES), filters=[kept]))
    assert places(read) == ([None, 2], [None, None])
    assert [n for n, _ in answered(read, rows=ROWS)[1]] == [counted]


BY_ITS_VALUE = {
    "a breakdown by each": {"dimensions": [{**M0, "label": "weight"}]},
    "an equality": {"filters": [{**M0, "op": "=", "value": "3.11"}]},
    "one of several": {"filters": [{**M0, "op": "in", "value": ["3.11", "10"]}]},
    "all but one": {"filters": [{**M0, "op": "!=", "value": "3.11"}]},
    "a number of the row": {
        "filters": [{"compared": {"expression": col("m0", "over"), "op": "=", "value": 3.11}}]
    },
    "a number beside another": {
        "filters": [
            {
                "compared": {
                    "expression": col("m1", "over"),
                    "op": "!=",
                    "other": TWICE_M0,
                }
            }
        ]
    },
    "two columns alike": {
        "filters": [{"columns": {"column": {**M0, "column": "m1"}, "op": "=", "other": M0}}]
    },
    "two columns alike, the other way": {
        "filters": [{"columns": {"column": M0, "op": "!=", "other": {**M0, "column": "m1"}}}]
    },
    "a label": {
        "dimensions": [
            {
                "table": "over",
                "label": "kind",
                "labels": {
                    "branches": [{"when": {**M0, "op": "=", "value": "3.11"}, "label": "light"}],
                    "otherwise": "other",
                },
            }
        ]
    },
}


@pytest.mark.parametrize("told_apart", BY_ITS_VALUE)
def test_one_told_apart_by_its_value_stays_as_written(told_apart):
    """Grouped or chosen by 3.11, the loads of 3.114 and 3.106 are one: rounded it is another
    figure, which nobody has said is the one meant. The compiler refuses it by name."""
    written = two(LOADS, again("max", decimals=2), inner=(WEIGHT, MINUTES))
    written = written.model_copy(
        update={
            k: getattr(two(LOADS, **BY_ITS_VALUE[told_apart]), k) for k in ("dimensions", "filters")
        }
    )
    assert places_shown(written, written) == written
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(KNOWN, written, today_is=T)
    assert (refused.value.code, refused.value.params) == (
        "decimals.unshown",
        {"measure": "weight"},
    )


@pytest.mark.parametrize(
    "every_value",
    [
        again("count_distinct"),
        again("list"),
        {
            **{"table": "over", "aggregation": "sum", "label": "points"},
            "expression": {"mapped": {**M0, "numbers": [{"value": "3.11", "number": 1}]}},
        },
        {
            **{"table": "over", "aggregation": "count_distinct", "label": "halves"},
            "expression": op("/", col("m0", "over"), num(2)),
        },
    ],
)
def test_so_does_one_whose_every_value_is_shown_or_told_from_the_others(every_value):
    written = two(every_value, again("max", decimals=2))
    assert places_shown(written, written) == written


def test_places_this_question_asks_of_a_figure_it_does_not_show_stay_as_written():
    """ "The average of the loads' weights, to 2 decimals": written on each load's weight alone
    they would be left out of the average without a word, so its writer is told."""
    written = two(again("avg"))
    assert places_shown(written) == written
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(KNOWN, written, today_is=T)
    assert refused.value.code == "decimals.unshown"


def test_the_last_answer_s_places_are_left_out_of_a_question_over_it():
    """Each load's weight to 2 decimals, then "and on average over all of them?"."""
    before = spec(WEIGHT, dimensions=BY_LOAD)
    written = two(again("avg"), LOADS, inner=(WEIGHT, MINUTES))
    assert places(places_shown(written, before)) == ([None, None], [None, None])
    # Of another number of places, they are this question's own.
    for others in ({**WEIGHT, "decimals": 1}, {**WEIGHT, "decimals": None}):
        assert places_shown(written, spec(others, dimensions=BY_LOAD)) == written


@pytest.mark.parametrize(("edits", "left"), [(True, None), (False, 2), (None, 2)])
def test_an_edit_of_the_last_answer_is_read_so(edits, left):
    before = spec(WEIGHT, dimensions=BY_LOAD)
    answer = two(again("avg")).model_dump(mode="json") | {"changed": []}
    if edits is not None:
        answer["edits_previous"] = edits
    last = PreviousAnswer(
        "Each load's weight, to 2 decimals", "query_spec", "SELECT 1", spec=before
    )
    with following(last):
        read, _ = to_spec("And on average?", KNOWN, FakeModel(answer), "m", date(2026, 9, 24))
    assert places(read) == ([None], [left])
    # With no answer before it, it edits none.
    alone = FakeModel(two(again("avg")).model_dump(mode="json"))
    read, _ = to_spec("The average weight of a load", KNOWN, alone, "m", date(2026, 9, 24))
    assert places(read) == ([None], [2])


def test_a_question_with_no_places_inside_is_the_same_one():
    for written in (two(LOADS, inner=(MINUTES,)), two(again("max", decimals=1), inner=(MINUTES,))):
        assert places_shown(written, spec(WEIGHT)) is written
