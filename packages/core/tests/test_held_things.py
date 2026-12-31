"""Definitions a document makes of the many rows of each thing (core.query.held): a condition on
the things by what their rows elsewhere come to (`rows_in`), and a number made of each thing's
own (`over`). Each is placed as the spec a question writes for the same, and computed as that
is; which days the rows are of is said where a question names any, never chosen. Synthetic
tables."""

import json
from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError
from test_held_mint import mint
from test_query_semantics import column, compiled, join, run, snapshot, table

from core.knowledge.document_definitions import read_by
from core.knowledge.model import TermKnowledge
from core.query.definition_notes import unseen_notes
from core.query.held import HeldDefinition, of_each_thing, reference, undated, with_references
from core.query.intent import system, system_for, tool_spec
from core.query.plan import ResolveError
from core.query.plan.errors import Unsupported
from core.query.plan.held import (
    Altered,
    HeldRefused,
    collapsed,
    hand_written,
    placed,
    referenced,
    rows_kept,
    tagged,
    unplaced,
)
from core.query.refusals import KO, to_person
from core.query.restated_rows import rows_read
from core.query.spec import QuerySpec
from core.query.spec_attempt import read_held

PRESSES = table(
    "mill.presses",
    [
        column("press_id", "string", "identifier"),
        column("site", "string", "code", values=["north", "south"]),
        column("force", "double", "measure"),
    ],
    role="dimension",
    label="Presses",
    key_columns=["press_id"],
    key_verified=True,
)
RUNS = table(
    "mill.runs",
    [
        column("run_id", "string", "identifier"),
        column("press_id", "string", "identifier"),
        column("day", "date", "time"),
        column("shift", "string", "code", values=["day", "night"]),
        column("hours", "double", "measure"),
    ],
    label="Runs",
    key_columns=["run_id"],
    key_verified=True,
)
CHECKS = table(
    "mill.checks",
    [
        column("check_id", "string", "identifier"),
        column("press_id", "string", "identifier"),
        column("result", "string", "code", values=["ok", "bad"]),
    ],
    label="Checks",
    key_columns=["check_id"],
    key_verified=True,
)
MILL = snapshot(
    [PRESSES, RUNS, CHECKS],
    [
        join("mill.runs", "mill.presses", ("press_id", "press_id")),
        join("mill.checks", "mill.presses", ("press_id", "press_id")),
    ],
)
ROWS = {
    "mill.presses": [
        ("p1", "north", 90.0),
        ("p2", "north", 10.0),
        ("p3", "south", 60.0),
        ("p4", "south", 80.0),
    ],
    # Hours in all: p1 70 (30 of them in March), p2 60 (60 in March), p3 20; p4 never ran.
    "mill.runs": [
        ("r1", "p1", date(2026, 2, 3), "day", 40.0),
        ("r2", "p1", date(2026, 3, 4), "night", 30.0),
        ("r3", "p2", date(2026, 3, 5), "day", 60.0),
        ("r4", "p3", date(2026, 2, 6), "day", 5.0),
        ("r5", "p3", date(2026, 3, 7), "night", 15.0),
        ("r6", None, date(2026, 3, 8), "day", 500.0),
    ],
    "mill.checks": [("c1", "p1", "ok"), ("c2", "p3", "bad"), ("c3", "p3", "ok")],
}
MARCH = {"start": "2026-03-01", "end": "2026-03-31"}


def held(id_: str, term: str, **parts) -> HeldDefinition:
    return HeldDefinition.model_validate(
        {"id": f"doc:{id_ * 8}", "term": term, "words": term, "whole": True} | parts
    )


OVER_50 = {
    "table": "mill.runs",
    "having": {"aggregation": "sum", "column": "hours", "op": ">", "value": 50},
}
STRONG = {"table": "mill.presses", "column": "force", "op": ">", "value": "50"}
# "A press is busy when its runs add up to more than 50 hours."
BUSY = held("a", "busy", kind="condition", table="mill.presses", rows_in=[OVER_50])
# "A strong press (force over 50) that is busy".
HEAVY = held(
    "b", "heavy duty", kind="condition", table="mill.presses", condition=STRONG, rows_in=[OVER_50]
)
# "A press never checked."
UNCHECKED = held(
    "c",
    "unchecked",
    kind="condition",
    table="mill.presses",
    rows_in=[{"table": "mill.checks", "present": False, "within": "ever"}],
)
TOTAL = {"table": "mill.runs", "aggregation": "sum", "column": "hours", "label": "hours"}
OF_A_PRESS = {"table": "mill.runs", "column": "press_id", "op": "is not null"}
OF_EACH_PRESS = {
    "dimensions": [{"table": "mill.runs", "column": "press_id", "label": "press"}],
    "measures": [TOTAL],
    "filters": [OF_A_PRESS],
}
MEAN = {"table": "over", "aggregation": "avg", "column": "m0", "label": "mean hours"}
# "A tried press: over 50 hours of runs, and checked."
TRIED = held(
    "8",
    "tried",
    kind="condition",
    table="mill.presses",
    rows_in=[OVER_50, {"table": "mill.checks", "within": "ever"}],
)
# "Mean press hours: the average of the total hours of each press."
MEAN_HOURS = held(
    "d", "mean press hours", kind="measures", table="mill.runs", measures=[MEAN], over=OF_EACH_PRESS
)
# "Spread: the most hours a press has less the least."
SPREAD = held(
    "e",
    "spread",
    kind="measures",
    table="mill.runs",
    measures=[
        {"table": "over", "aggregation": "max", "column": "m0", "label": "most"},
        {"table": "over", "aggregation": "min", "column": "m0", "label": "least"},
        {"derive": {"op": "difference", "of": 0, "other": 1}, "label": "spread"},
    ],
    over=OF_EACH_PRESS,
)
PRESS_COUNT = {"aggregation": "count", "table": "mill.presses", "label": "presses"}
# "Strong share: the share of the presses whose force is over 50."
STRONG_SHARE = held(
    "9",
    "strong share",
    kind="measures",
    table="mill.presses",
    measures=[
        PRESS_COUNT | {"label": "a", "filters": [STRONG]},
        PRESS_COUNT | {"label": "b"},
        {"derive": {"op": "ratio", "of": 0, "other": 1}, "label": "share"},
    ],
)
SMALL = held("f", "small", kind="condition", table="mill.presses", condition=STRONG | {"op": "<="})
HELD = {d.id: d for d in (BUSY, HEAVY, UNCHECKED, TRIED, MEAN_HOURS, SPREAD, SMALL, STRONG_SHARE)}

FORCE = {"aggregation": "sum", "table": "mill.presses", "column": "force", "label": "force"}
BY_SITE = {"table": "mill.presses", "column": "site", "label": "site"}
NIGHT = {"table": "mill.runs", "column": "shift", "op": "=", "value": "night"}
NORTH = {"table": "mill.presses", "column": "site", "op": "=", "value": "north"}


def asked(*measures: dict, **extra) -> QuerySpec:
    return QuerySpec.model_validate({"answerable": True, "measures": list(measures), **extra})


def of(d: HeldDefinition, **said) -> dict:
    return {"definition": d.id, **said}


def ever(rows: dict) -> dict:
    return rows | {"within": "ever"}


def same(found: QuerySpec, by_hand: QuerySpec) -> None:
    assert compiled(MILL, found).sql == compiled(MILL, by_hand).sql


# A condition on the things, by the rows of each.


def test_a_condition_by_the_rows_of_each_thing_is_what_the_same_rows_written_by_hand_are():
    spec = asked(PRESS_COUNT, filters=[NORTH, of(BUSY)])
    found = placed(spec, HELD)
    assert not (found.sent_back() or found.altered or found.undated or found.notes)
    [rows] = found.spec.rows_in
    assert (rows.table, rows.having.value, rows.within) == ("mill.runs", 50, "ever")
    assert (rows.narrowed.tag, rows.narrowed.said) == (BUSY.tag(), {})
    assert found.spec.filters == spec.filters[:1]
    same(found.spec, asked(PRESS_COUNT, filters=[NORTH], rows_in=[ever(OVER_50)]))
    assert run(MILL, found.spec, ROWS) == [(2,)]
    # Named by it alone, and of what is counted of the things.
    assert run(MILL, placed(asked(FORCE, filters=[of(BUSY)]), HELD).spec, ROWS) == [(100.0,)]


def test_the_thing_s_own_condition_stands_beside_its_rows():
    spec = asked(PRESS_COUNT, filters=[of(HEAVY)])
    found = placed(spec, HELD).spec
    [own] = found.filters
    assert (own.held, [c.column for c in own.all_of]) == (HEAVY.tag(), ["force"])
    same(found, asked(PRESS_COUNT, filters=[STRONG], rows_in=[ever(OVER_50)]))
    assert run(MILL, found, ROWS) == [(1,)]
    assert tagged(found) == [HEAVY.tag(), HEAVY.tag()] and collapsed(found) == spec


def test_a_thing_with_no_such_row_is_one_only_where_the_definition_says_so():
    assert run(MILL, placed(asked(PRESS_COUNT, filters=[of(UNCHECKED)]), HELD).spec, ROWS) == [
        (2,)  # p2 and p4
    ]
    # What is left out alone: the presses not busy, p4 of no run among them.
    spec = asked(PRESS_COUNT, filters=[{"none_of": [of(BUSY)]}])
    found = placed(spec, HELD).spec
    assert [(r.present, r.narrowed.said) for r in found.rows_in] == [(False, {"none_of": True})]
    assert run(MILL, found, ROWS) == [(2,)] and collapsed(found) == spec
    again = placed(asked(PRESS_COUNT, filters=[{"none_of": [of(UNCHECKED)]}]), HELD).spec
    assert run(MILL, again, ROWS) == [(2,)]


def test_a_measure_s_own_condition_by_rows_is_that_measure_s_alone():
    spec = asked(PRESS_COUNT, PRESS_COUNT | {"label": "busy", "filters": [of(BUSY)]})
    found = placed(spec, HELD).spec
    assert not found.rows_in and not found.measures[0].rows_in
    assert found.measures[1].rows_in[0].narrowed.tag == BUSY.tag()
    assert run(MILL, found, ROWS) == [(4, 2)]
    assert collapsed(found) == spec and placed(found, HELD).spec == found
    # Each of several conditions that all have to hold.
    both = {"all_of": [NORTH, of(BUSY), {"all_of": [of(UNCHECKED), STRONG | {"op": "<="}]}]}
    found = placed(asked(PRESS_COUNT | {"filters": [both]}), HELD).spec
    assert [r.table for r in found.measures[0].rows_in] == ["mill.runs", "mill.checks"]
    assert run(MILL, found, ROWS) == [(1,)]
    # And of a figure of an inner query.
    spec = asked(
        {"table": "over", "aggregation": "max", "column": "m0", "label": "most"},
        over={"measures": [PRESS_COUNT | {"filters": [of(BUSY)]}], "dimensions": [BY_SITE]},
    )
    found = placed(spec, HELD).spec
    assert run(MILL, found, ROWS) == [(2,)] and collapsed(found) == spec


@pytest.mark.parametrize(
    ("within", "busy"),
    [("question", 1), ("ever", 2)],
)
def test_a_question_of_days_says_whether_the_rows_are_of_them(within, busy):
    """Hours run in March by the presses busy in March (p2), or by those busy at all."""
    spec = asked(TOTAL, period=MARCH, filters=[of(BUSY, within=within)])
    found = placed(spec, HELD)
    assert not found.undated
    [rows] = found.spec.rows_in
    assert (rows.within, rows.narrowed.said) == (within, {"within": within})
    same(found.spec, asked(TOTAL, period=MARCH, rows_in=[OVER_50 | {"within": within}]))
    assert run(MILL, found.spec, ROWS) == [(60.0 if busy == 1 else 90.0,)]
    assert collapsed(found.spec) == spec and placed(found.spec, HELD).spec == found.spec


BY_MONTH = {"table": "mill.runs", "column": "day", "label": "month", "time_grain": "month"}
SINCE_MARCH = {"table": "mill.runs", "column": "day", "op": ">=", "value": "2026-03-01"}
RUN_DAY = {"table": "mill.runs", "column": "day"}
# The runs of a press the month before another of its runs.
RUN_AGAIN = {"table": "mill.runs", "date": "day", "of": RUN_DAY, "grain": "month", "after": 1}
# Those within 29 days of its first.
FIRST_DAYS = {"column": RUN_DAY, "anchor": RUN_DAY, "anchor_pick": "earliest", "end_days": 29}


@pytest.mark.parametrize(
    "days",
    [
        {"period": MARCH},
        {"period_relative": {"relative": "last_month", "quote": "last month"}},
        {"dimensions": [BY_MONTH]},
        {"filters": [SINCE_MARCH, of(BUSY)]},
        {"measures": [TOTAL | {"period_shift": "previous"}]},
        {"rows_in": [RUN_AGAIN]},
        {"windows": [FIRST_DAYS]},
        {"during": {"column": RUN_DAY, "table": "mill.checks", "start": "on", "end": "off"}},
    ],
)
def test_which_rows_a_question_of_days_means_is_asked_never_chosen(days):
    spec = (
        asked(**{"measures": [TOTAL], "filters": [of(BUSY)]} | days)
        if "measures" in days
        else (asked(TOTAL, **{"filters": [of(BUSY)]} | days))
    )
    found = placed(spec, HELD)
    assert found.undated == (BUSY.id,) and found.spec == spec
    said = found.repair(HELD)
    assert said.startswith("[held.rows_undated]") and BUSY.id in said and '"ever"' in said
    # One the document says it of is not asked.
    never = spec.model_copy(
        update={
            "filters": [
                c.model_copy(update={"definition": UNCHECKED.id}) for c in spec.filters[-1:]
            ]
        }
    )
    assert not placed(never, HELD).undated


def test_a_definition_that_says_its_days_takes_no_others():
    spec = asked(PRESS_COUNT, filters=[of(UNCHECKED, within="question")])
    assert placed(spec, HELD).altered == (Altered(UNCHECKED.id, "filters[0]", ("within",)),)
    # A condition of the thing's own row has none to say them of.
    spec = asked(PRESS_COUNT, filters=[of(SMALL, within="ever")])
    assert placed(spec, HELD).altered == (Altered(SMALL.id, "filters[0]", ("within",)),)
    with pytest.raises(ValidationError):
        asked(PRESS_COUNT, filters=[{"all_of": [STRONG], "within": "ever"}])


@pytest.mark.parametrize(
    "place",
    [
        {"filters": [{"any_of": [of(BUSY), NORTH]}]},
        {"filters": [{"none_of": [of(BUSY), NORTH]}]},
        # Not strong or not busy, not busy or not checked: no list of rows elsewhere says one
        # of two.
        {"filters": [{"none_of": [of(HEAVY)]}]},
        {"filters": [{"none_of": [of(TRIED)]}]},
        {"filters": [{"none_of": [{"all_of": [of(BUSY), NORTH]}]}]},
        {
            "dimensions": [
                {
                    "table": "mill.presses",
                    "label": "x",
                    "labels": {"branches": [{"when": of(BUSY), "label": "y"}], "otherwise": "z"},
                }
            ]
        },
    ],
)
def test_where_a_spec_has_no_rows_elsewhere_it_is_not_planned_never_left_out(place):
    with pytest.raises(Unsupported) as refused:
        placed(asked(PRESS_COUNT, **place), HELD)
    assert refused.value.code == "plan.unplanned"


# A number made of each thing's own.


def test_a_number_made_of_each_thing_s_own_is_the_question_over_a_query_of_each():
    spec = asked(of(MEAN_HOURS, label="평균", decimals=1))
    found = placed(spec, HELD)
    assert not (found.sent_back() or found.altered or found.notes)
    [mean] = found.spec.measures
    assert (mean.held, mean.label, mean.decimals) == (MEAN_HOURS.tag(), "평균", 1)
    assert found.spec.over.narrowed.tag == MEAN_HOURS.tag()
    same(found.spec, asked(MEAN | {"label": "평균", "decimals": 1}, over=OF_EACH_PRESS))
    # The run of no press is none's, as the definition's own query says.
    assert run(MILL, found.spec, ROWS) == [(50.0,)]
    assert collapsed(found.spec) == spec and placed(found.spec, HELD).spec == found.spec
    assert referenced(found.spec) == [MEAN_HOURS.id]


def test_its_groups_rows_and_days_are_those_of_the_query_of_each():
    spec = asked(
        of(MEAN_HOURS, label="mean"),
        dimensions=[BY_SITE, BY_MONTH],
        filters=[NORTH],
        rows_in=[{"table": "mill.checks", "within": "ever"}],
        period={"start": "2026-02-01", "end": "2026-03-31"},
    )
    found = placed(spec, HELD).spec
    query = found.over
    assert [d.label for d in query.dimensions] == ["press", "site", "month"]
    assert [(d.table, d.column, d.time_grain) for d in found.dimensions] == [
        ("over", "d1", None),
        ("over", "d2", "month"),
    ]
    assert [c.op for c in query.filters] == ["is not null", "="]
    assert (query.filters[1:], query.rows_in) == (spec.filters, spec.rows_in)
    assert not found.filters and not found.rows_in
    assert found.period == spec.period and query.period is None
    assert run(MILL, found, ROWS) == [
        ("north", date(2026, 2, 1), 40.0),
        ("north", date(2026, 3, 1), 30.0),
    ]
    assert collapsed(found) == spec and placed(found, HELD).spec == found


def test_each_thing_itself_is_a_group_too_and_the_first_n_are_the_outer_ones():
    spec = asked(
        of(MEAN_HOURS, label="mean"),
        dimensions=[{"table": "mill.runs", "column": "press_id", "label": "프레스"}],
        top={"n": 2, "measure": 0},
    )
    found = placed(spec, HELD).spec
    assert [d.column for d in found.dimensions] == ["d0"] and len(found.over.dimensions) == 1
    assert found.top.n == 2 and found.over.top is None
    assert run(MILL, found, ROWS) == [("p1", 70.0), ("p2", 60.0)]
    assert collapsed(found) == spec


def test_rows_said_beside_it_are_counted_for_each_thing():
    spec = asked(of(SPREAD, label="night spread", filters=[NIGHT]))
    found = placed(spec, HELD).spec
    assert [c.column for c in found.over.filters] == ["press_id", "shift"]
    number, most, least = found.measures
    assert (number.narrowed.tag, number.narrowed.said) == (SPREAD.tag(), {"filters": [NIGHT]})
    assert not most.filters and not least.filters and not found.over.measures[0].filters
    # p1 30 and p3 15 by night; p2 and the runs of no press have none.
    assert run(MILL, found, ROWS) == [(15.0, 30.0, 15.0)]
    assert collapsed(found) == spec and placed(found, HELD).spec == found


def test_days_said_beside_it_are_those_of_the_rows_counted_for_each_thing():
    """Hours in the 29 days from a press's first run: p1 40, p2 60 and p3 5."""
    spec = asked(of(MEAN_HOURS, label="mean", window=FIRST_DAYS))
    found = placed(spec, HELD).spec
    assert [w.end_days for w in found.over.windows] == [29] and found.over.measures[
        0
    ].window is None
    assert run(MILL, found, ROWS) == [(35.0,)]
    assert collapsed(found) == spec and placed(found, HELD).spec == found


def test_rows_elsewhere_said_beside_it_are_those_of_the_things_it_counts():
    """The mean hours of the presses checked: p1 70 and p3 20; asked of all of them, said once."""
    checked = {"table": "mill.checks", "within": "ever"}
    for said in ({}, {"rows_in": [checked]}):
        spec = asked(of(MEAN_HOURS, label="mean", rows_in=[checked]), **said)
        found = placed(spec, HELD).spec
        assert [r.table for r in found.over.rows_in] == ["mill.checks"]
        assert not found.over.measures[0].rows_in
        assert run(MILL, found, ROWS) == [(45.0,)]
        assert collapsed(found) == spec and placed(found, HELD).spec == found


def test_one_computed_of_it_stands_beside_it_and_no_other_figure_does():
    share = {"derive": {"op": "share", "of": 0}, "label": "share"}
    spec = asked(of(SPREAD, label="spread"), share, dimensions=[BY_SITE])
    found = placed(spec, HELD).spec
    assert collapsed(found) == spec
    for beside in (PRESS_COUNT, TOTAL, of(MEAN_HOURS, label="mean")):
        with pytest.raises(Unsupported) as refused:
            placed(asked(of(SPREAD, label="spread"), beside), HELD)
        assert refused.value.params == {"field": "measures[1]"}


@pytest.mark.parametrize(
    ("spec", "field"),
    [
        (asked(of(MEAN_HOURS, label="x", when_missing="unknown")), "measures[0].when_missing"),
        (asked(of(MEAN_HOURS, label="x", period_shift="previous")), "measures[0].period_shift"),
        (asked(of(MEAN_HOURS, label="x", opening=True)), "measures[0].opening"),
        (asked(of(MEAN_HOURS, label="x"), filters=[{"any_of": [NORTH, STRONG]}]), "filters[0]"),
        (asked(of(MEAN_HOURS, label="x"), filters=[NORTH, of(SMALL)]), "filters[1]"),
        (asked(of(MEAN_HOURS, label="x"), dimensions=[BY_MONTH | {"fill": True}]), "dimensions[0]"),
        (
            asked(
                {"table": "over", "aggregation": "max", "column": "m0", "label": "x"},
                over={"measures": [of(MEAN_HOURS, label="y")], "dimensions": [BY_SITE]},
            ),
            "over.measures[0]",
        ),
        (
            asked(of(MEAN_HOURS, label="x"), over={"measures": [TOTAL], "dimensions": [BY_SITE]}),
            "over",
        ),
    ],
)
def test_what_a_query_of_each_does_not_say_is_not_planned_never_left_out(spec, field):
    with pytest.raises(Unsupported) as refused:
        placed(spec, HELD)
    assert (refused.value.code, refused.value.params) == ("plan.unplanned", {"field": field})


def test_another_number_beside_it_is_sent_back_as_any_calculation_s():
    spec = asked(of(MEAN_HOURS, label="x", overall={}))
    found = placed(spec, HELD)
    assert found.altered == (Altered(MEAN_HOURS.id, "measures[0]", ("overall",)),)
    assert found.spec == spec


def test_a_condition_by_rows_beside_a_number_of_each_is_of_the_rows_it_counts():
    """The mean total of the busy presses: those of over 50 hours, 70 and 60."""
    spec = asked(of(MEAN_HOURS, label="mean"), filters=[of(HEAVY)])
    found = placed(spec, HELD).spec
    assert [r.narrowed.tag for r in found.over.rows_in] == [HEAVY.tag()]
    assert not found.filters and not found.rows_in
    assert run(MILL, found, ROWS) == [(70.0,)]
    assert collapsed(found) == spec and placed(found, HELD).spec == found
    assert rows_kept(found) == [HEAVY.id]


# Placed again, and what an earlier release reads.


def test_one_corrected_since_is_placed_as_it_is_now_and_one_gone_is_refused():
    less = OVER_50 | {"having": OVER_50["having"] | {"value": 65}}
    now = HEAVY.model_copy(update={"rows_in": [type(HEAVY.rows_in[0]).model_validate(less)]})
    for spec, before, after in (
        (asked(PRESS_COUNT, filters=[of(HEAVY)]), HEAVY, now),
        (asked(of(MEAN_HOURS, label="mean"), filters=[of(HEAVY)]), HEAVY, now),
        (asked(of(SPREAD, label="x", filters=[NIGHT]), filters=[of(HEAVY)]), HEAVY, now),
        (asked(of(STRONG_SHARE, label="x", filters=[NORTH, of(HEAVY)])), HEAVY, now),
        (asked(of(STRONG_SHARE, label="x"), filters=[of(HEAVY)]), HEAVY, now),
        (
            asked(of(MEAN_HOURS, label="mean")),
            MEAN_HOURS,
            MEAN_HOURS.model_copy(
                update={
                    "measures": [MEAN_HOURS.measures[0].model_copy(update={"aggregation": "max"})]
                }
            ),
        ),
    ):
        kept = placed(spec, HELD).spec
        again = placed(kept, HELD | {before.id: after})
        assert [n.code for n in again.notes] == ["held.changed"]
        assert again.spec == placed(spec, HELD | {before.id: after}).spec != kept
        with pytest.raises(HeldRefused) as refused:
            placed(kept, {i: d for i, d in HELD.items() if i != before.id})
        assert (refused.value.code, refused.value.params) == (
            "held.gone",
            {"definition": before.id},
        )
        # A replayed spec, none held: compiled as it was stored.
        assert placed(kept, {}).spec == kept


def test_an_earlier_release_reads_the_same_rows_and_the_same_query():
    for spec in (
        asked(PRESS_COUNT, filters=[of(HEAVY)]),
        asked(of(SPREAD, label="x", filters=[NIGHT]), dimensions=[BY_SITE]),
    ):
        found = placed(spec, HELD).spec

        def unmarked(x):
            if isinstance(x, dict):
                return {k: unmarked(v) for k, v in x.items() if k != "narrowed"}
            return [unmarked(v) for v in x] if isinstance(x, list) else x

        before = QuerySpec.model_validate(unmarked(found.model_dump(mode="json")))
        same(before, found)


def test_a_relationship_picked_since_stays_when_placed_again():
    for spec in (
        asked(PRESS_COUNT | {"filters": [of(BUSY), NORTH]}),
        asked(of(MEAN_HOURS, label="x"), filters=[NORTH]),
    ):
        found = placed(spec, HELD).spec
        picked = found.model_copy(deep=True)
        north = (picked.over or picked.measures[0]).filters[-1]
        north.via = ["mill.runs->mill.presses"]
        assert placed(picked, HELD).spec == picked


# The definition itself, and what the writer and the reader are told.


def test_a_definition_says_which_of_the_two_it_is_and_is_stored_as_before_where_neither():
    assert BUSY.undated and HEAVY.undated and not UNCHECKED.undated
    dated = [OVER_50 | {"period": MARCH | {"quote": "March 2026"}}]
    assert not held("a", "x", kind="condition", table="mill.presses", rows_in=dated).undated
    plain = held("a", "x", kind="measures", table="mill.runs", measures=[TOTAL])
    for d in (SMALL, plain):
        stored = d.model_dump(mode="json")
        assert "rows_in" not in stored and "over" not in stored
    # The digest of one that holds neither is the one it had, so what was placed by it is kept.
    assert (SMALL.digest(), plain.digest()) == ("cd6c4dc7531a", "c31f30d7d749")
    for wrong in (
        {"kind": "condition"},
        {"kind": "figure", "rows_in": [OVER_50]},
        {"kind": "condition", "condition": STRONG, "over": OF_EACH_PRESS},
    ):
        with pytest.raises(ValidationError):
            held("a", "x", table="mill.presses", **wrong)
    assert HEAVY.structure().keys() == {"condition", "rows_in"}
    assert MEAN_HOURS.structure().keys() == {"measures", "over"}
    assert HEAVY.digest() != BUSY.digest()


def test_everything_it_reads_is_said_and_the_figures_of_its_own_query_are_no_table_s():
    assert set(read_by(MEAN_HOURS.structure())) == {
        ("mill.runs", None, False),
        ("mill.runs", "hours", False),
        ("mill.runs", "press_id", False),
    }
    assert set(read_by(HEAVY.structure())) == {
        ("mill.presses", None, False),
        ("mill.presses", "force", False),
        ("mill.runs", None, False),
        ("mill.runs", "hours", False),
    }


def term(d: HeldDefinition) -> TermKnowledge:
    return TermKnowledge(
        term=d.term,
        meaning=d.words,
        source="document:manual",
        added_by="u",
        added_at=datetime(2026, 1, 1, tzinfo=UTC),
        held=d.model_dump(mode="json"),
    )


def with_terms(*definitions: HeldDefinition):
    return MILL.model_copy(update={"terms": [term(d) for d in definitions]})


def test_the_writer_is_told_of_each_only_while_one_is_shown():
    assert reference(BUSY) == {
        "definition": BUSY.id,
        "reads": "condition",
        "table": "mill.presses",
        "by_rows_of": ["mill.runs"],
        "within": ["question", "ever"],
    }
    assert "within" not in reference(UNCHECKED)
    assert reference(MEAN_HOURS)["of_each"] == ["mill.runs.press_id"]
    assert of_each_thing([BUSY]) and of_each_thing([MEAN_HOURS]) and not of_each_thing([SMALL])
    assert undated([SMALL, BUSY]) and not undated([UNCHECKED, MEAN_HOURS])
    schema = QuerySpec.model_json_schema()
    assert "within" not in schema["$defs"]["ConditionTree"]["properties"]
    with_references(schema, days=True)
    assert schema["$defs"]["ConditionTree"]["properties"]["within"]["enum"] == ["question", "ever"]
    rule = "`by_rows_of`"
    assert rule not in system() and rule not in system_for(with_terms(SMALL))
    assert rule in system_for(with_terms(MEAN_HOURS)) and rule in system_for(with_terms(BUSY))

    def written(*definitions: HeldDefinition) -> dict:
        shown = tool_spec(with_terms(*definitions))["toolSpec"]["inputSchema"]["json"]
        return shown["$defs"]["ConditionTree"]["properties"]

    assert "within" in written(BUSY) and "within" not in written(UNCHECKED, SMALL)


def test_a_question_of_days_is_sent_back_once_then_told_what_is_left_to_say():
    view = with_terms(BUSY)
    spec = asked(TOTAL, period=MARCH, filters=[of(BUSY)])
    first = read_held(view, spec, "hours in March of the busy presses", may_send_back=True)
    assert "[held.rows_undated]" in first.correction and first.refused is None
    again = read_held(view, spec, "hours in March of the busy presses", may_send_back=False)
    code, params = again.refused
    assert (code, params) == ("held.rows_undated", {"term": "busy"})
    for told in (KO[code].format(**params), *(to_person(code, params, x) for x in ("en", "ja"))):
        assert told and "busy" in told and "Runs" not in told
    said = asked(TOTAL, period=MARCH, filters=[of(BUSY, within="ever")])
    kept = read_held(view, said, "hours in March of the busy presses", may_send_back=True)
    assert kept.refused is None and kept.correction is None
    assert run(MILL, kept.spec, ROWS) == [(90.0,)]


def test_a_person_s_own_word_is_not_offered_what_the_rows_of_each_come_to():
    """A word a person defines is a figure or a condition of one row: a condition by the rows of
    each is none it can be made of, and one written all the same is not held whole."""
    view = with_terms(BUSY, SMALL)
    both = {"all_of": [{"definition": BUSY.id}, STRONG | {"value": "60"}]}
    term, request = mint(
        "busy, and a force over 60",
        {"meaning": "m", "table": "mill.presses", "condition": both},
        snap=view,
    )
    shown = json.loads(request["messages"][0]["content"][0]["text"])["held"]
    assert [x["id"] for x in shown] == [SMALL.id]
    assert term.held is None or not term.held["whole"]


def test_what_a_question_writes_by_hand_is_not_held_to_what_many_rows_come_to():
    """The presses over 50, and a sum of hours of its own: neither is one of these definitions."""
    by_rows = {d.id: d for d in (BUSY, HEAVY, MEAN_HOURS)}
    spec = asked(TOTAL, filters=[STRONG | {"column": "force"}], rows_in=[ever(OVER_50)])
    read = hand_written(spec, by_rows, "hours of the presses with a force over 50")
    assert read.spec == spec and not read.unequal


def test_a_value_no_row_holds_is_said_of_the_rows_a_definition_keeps_things_by():
    def by(value: str, present: bool) -> HeldDefinition:
        rows = {"table": "mill.checks", "present": present, "within": "ever"}
        rows["filters"] = [{"table": "mill.checks", "column": "result", "op": "=", "value": value}]
        return held("a", "x", kind="condition", table="mill.presses", rows_in=[rows])

    for value, present, codes in (
        ("worn", True, ["figure.definition_value_unseen"]),
        ("ok", True, []),
        ("worn", False, []),
    ):
        d = by(value, present)
        spec = placed(asked(PRESS_COUNT, filters=[of(d)]), {d.id: d}).spec
        assert [n.code for n in unseen_notes(with_terms(d), spec)] == codes


def test_a_condition_beside_a_calculation_is_read_through_the_rows_it_stands_for():
    """The strong presses' share counted on the heavy duty ones alone: strong already, the share
    is 1 whatever the data hold. On the busy ones, it is theirs."""
    for d, codes in ((HEAVY, ["held.rows_constant"]), (BUSY, [])):
        spec = asked(of(STRONG_SHARE, label="x", filters=[of(d)]))
        assert [u.code for u in rows_read(MILL, spec, HELD, "the share").unsettled] == codes
    assert run(MILL, placed(spec, HELD).spec, ROWS) == [(0.5, 1, 2)]


@pytest.mark.parametrize("d", [BUSY, HEAVY])
def test_a_condition_by_rows_beside_a_calculation_stands_on_each_figure_it_counts(d):
    spec = asked(of(STRONG_SHARE, label="x", filters=[NORTH, of(d)]), PRESS_COUNT)
    found = placed(spec, HELD).spec
    number, others, strong, every = found.measures
    assert not others.rows_in and not number.rows_in
    assert [[r.narrowed.tag for r in m.rows_in] for m in (strong, every)] == [[d.tag()], [d.tag()]]
    # Of the two northern presses both are busy, and p1 is strong.
    assert run(MILL, found, ROWS) == [(0.5, 4, 1, 2) if d is BUSY else (1.0, 4, 1, 1)]
    assert collapsed(found) == spec and placed(found, HELD).spec == found


def test_a_number_of_each_thing_is_read_by_the_figures_it_is_made_of():
    """The mean night hours of a press by its mean hours: "at night" said beside it may be what
    it says already, or have all of it counted at night. The writer is told both, once."""
    both = [TOTAL | {"label": "night hours", "filters": [NIGHT]}, TOTAL]
    night_share = held(
        "9",
        "night share",
        kind="measures",
        table="mill.runs",
        measures=[
            MEAN,
            MEAN | {"column": "m1"},
            {"derive": {"op": "ratio", "of": 0, "other": 1}, "label": "share"},
        ],
        over=OF_EACH_PRESS | {"measures": both},
    )
    all_held = HELD | {night_share.id: night_share}
    for said, codes in ((NIGHT, ["held.rows_unsettled"]), (STRONG, [])):
        spec = asked(of(night_share, label="x", filters=[said]))
        read = rows_read(MILL, spec, all_held, "night share")
        assert [u.code for u in read.unsettled] == codes and read.spec == spec
    # Hours at night 30, 0 and 15 of 70, 60 and 20 in all (a press counted by any of its figures
    # is one of each: over.population); of the strong presses, p1 and p3.
    whole = placed(asked(of(night_share, label="x")), all_held).spec
    assert run(MILL, whole, ROWS) == [(0.3, 15.0, 50.0)]
    assert run(MILL, placed(spec, all_held).spec, ROWS) == [(0.5, 22.5, 45.0)]
    # The conditions its query says are its figures' too: said again, they are its own, and of
    # the rows they leave out it is no number.
    whose = asked(of(night_share, label="x", filters=[OF_A_PRESS]))
    assert not rows_read(MILL, whose, all_held, "night share").unsettled
    at_night = held(
        "7",
        "mean night hours",
        kind="measures",
        table="mill.runs",
        measures=[MEAN],
        over=OF_EACH_PRESS | {"filters": [OF_A_PRESS, NIGHT]},
    )
    for shift, codes in (("day", ["held.rows_constant"]), ("night", [])):
        spec = asked(of(at_night, label="x", filters=[NIGHT | {"value": shift}]))
        read = rows_read(MILL, spec, HELD | {at_night.id: at_night}, "mean night hours")
        assert [u.code for u in read.unsettled] == codes


def test_unplaced_is_still_said_of_a_reference_to_one_never_placed():
    spec = asked(PRESS_COUNT, filters=[of(BUSY)])
    assert unplaced(spec) == ["filters[0]"]
    with pytest.raises(ResolveError) as refused:
        compiled(MILL, spec)
    assert refused.value.code == "definition.unplaced"
