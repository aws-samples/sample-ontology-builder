"""A question worked out in steps, each a question of its own: what a first one makes of every
subject (its latest row, its figures of several tables), given a grade and counted again
(definition table over.inner, with cond.tree, expression.case, dim.labels, measure.labels and
roster.every inside it); and the same conditions and labels asked of figures of several tables,
each table's rows by the way it reaches what they read (across.via). Every answer is the
interpreter's too (oracle/engine.differ). Synthetic data."""

import sys
from datetime import date
from pathlib import Path

import pytest

from core.knowledge.model import Filter, MetricKnowledge, SharedAxis
from core.query.plan import PlanRefusal, answer_rows, compile_plan
from core.query.spec import QuerySpec, Sort

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import differ
from test_query_semantics import _plain, _ran, column, join, loaded, snapshot, table

T = date(2026, 7, 31)
PLOTS = table(
    "farm.plots",
    [
        column("plot_id", "string", "identifier"),
        column("region", "string", "code", values=["north", "south"]),
        column("hectares", "bigint", "measure"),
    ],
    role="dimension",
    key_columns=["plot_id"],
    key_verified=True,
)
READINGS = table(
    "farm.readings",
    [
        column("reading_id", "string", "identifier"),
        column("plot_id", "string", "identifier"),
        column("beside_id", "string", "identifier"),
        column("taken_on", "date", "time"),
        column("moisture", "bigint", "measure"),
        column("state", "string", "code", values=["wet", "dry"]),
    ],
    key_columns=["reading_id"],
    key_verified=True,
)
HARVESTS = table(
    "farm.harvests",
    [
        column("harvest_id", "string", "identifier"),
        column("plot_id", "string", "identifier"),
        column("crop", "string", "code", values=["corn", "rye"]),
        column("kilos", "bigint", "measure"),
        column("cut_on", "date", "time"),
    ],
    key_columns=["harvest_id"],
    key_verified=True,
)


def _to_plots(of: str, key: str, name: str):
    return join(of, "farm.plots", (key, "plot_id")).model_copy(update={"id": name})


OF_PLOT = _to_plots("farm.readings", "plot_id", "of_plot")
BESIDE = _to_plots("farm.readings", "beside_id", "beside")
CUT_AT = _to_plots("farm.harvests", "plot_id", "cut_at")
KNOWN = snapshot([PLOTS, READINGS, HARVESTS], [OF_PLOT, CUT_AT])
# A reading is also of the plot beside the one it was taken on: two ways to a plot.
TWO_WAYS = snapshot([PLOTS, READINGS, HARVESTS], [OF_PLOT, BESIDE, CUT_AT])
ROWS = {
    "farm.plots": [
        ("p1", "north", 10),
        ("p2", "north", 5),
        ("p3", "south", 8),
        ("p4", "south", 2),  # never read, never cut
    ],
    "farm.readings": [
        ("r1", "p1", "p2", date(2026, 7, 1), 30, "dry"),
        ("r2", "p1", "p3", date(2026, 7, 9), 55, "wet"),
        ("r3", "p2", "p1", date(2026, 7, 3), 20, "dry"),
        ("r4", "p2", "p3", date(2026, 7, 8), 25, None),
        ("r5", "p3", "p1", date(2026, 7, 2), 80, "wet"),
        ("r6", "p3", "p2", date(2026, 6, 20), 10, "dry"),  # another month
    ],
    "farm.harvests": [
        ("h1", "p1", "rye", 100, date(2026, 7, 2)),
        ("h2", "p1", "corn", 50, date(2026, 7, 10)),
        ("h3", "p2", "rye", 30, date(2026, 7, 4)),
        ("h4", "p3", "corn", 200, date(2026, 7, 5)),
    ],
}
JULY = {"start": "2026-07-01", "end": "2026-07-31"}
JUNE = {"start": "2026-06-01", "end": "2026-06-30"}
PLOT = {"table": "farm.plots", "column": "plot_id", "label": "plot"}
EVERY_PLOT = {**PLOT, "fill": True}
REGION = {"table": "farm.plots", "column": "region", "label": "region"}
WEEK = {"table": "farm.readings", "column": "taken_on", "label": "week", "time_grain": "week"}


def figure(of: str, aggregation: str, column_: str | None = None, **more) -> dict:
    label = more.pop("label", column_ or aggregation)
    return {
        "table": f"farm.{of}",
        "aggregation": aggregation,
        "column": column_,
        "label": label,
        **more,
    }


def cond(of: str, column_: str, op: str, value: object = "") -> dict:
    name = of if of == "over" else f"farm.{of}"
    return {"table": name, "column": column_, "op": op, "value": value}


def made(column_: str, op: str, value: object = "") -> dict:
    """A condition on what the first question made of a subject."""
    return cond("over", column_, op, value)


def labelled(*branches: tuple[dict, str], otherwise: str | None = None, of: str = "over") -> dict:
    said = [{"when": when, "label": label} for when, label in branches]
    name = of if of == "over" else f"farm.{of}"
    return {"table": name, "label": "grade", "labels": {"branches": said, "otherwise": otherwise}}


KILOS = figure("harvests", "sum", "kilos")
READ = figure("readings", "count", label="readings")
WET = cond("readings", "state", "=", "wet")
DRY = cond("readings", "state", "=", "dry")
LATEST = [figure("readings", "last", c, by="taken_on") for c in ("moisture", "state")]
COUNTED = {"table": "over", "aggregation": "count", "label": "plots"}


def again(column_: str, aggregation: str = "sum", **more) -> dict:
    return {
        "table": "over",
        "aggregation": aggregation,
        "column": column_,
        "label": f"{aggregation} {column_}",
        **more,
    }


def two(*measures: dict, by: list[dict] | None = None, **more) -> QuerySpec:
    """Figures of July of one table or several."""
    fields = {"measures": list(measures), "dimensions": by or [], "period": JULY, **more}
    return QuerySpec.model_validate({"answerable": True, **fields})


def over(*inner: dict, each: list[dict] | None = None, by=(), outer=(COUNTED,), **more):
    """What `inner` makes of each plot in July, read again."""
    filters = more.pop("kept", [])
    asked = {"measures": list(inner), "dimensions": each or [PLOT], "period": JULY, **more}
    return QuerySpec.model_validate(
        {
            "answerable": True,
            "over": asked,
            "measures": list(outer),
            "dimensions": list(by),
            "filters": filters,
        }
    )


def answer(asked: QuerySpec, known=KNOWN, rows=ROWS) -> list[tuple]:
    planned = compile_plan(known, asked, today_is=T)
    got, _ = answer_rows(planned, _ran(loaded(known, rows), planned.sql))
    counted = differ(known, asked, rows)
    assert counted.kind == "match", (counted.kind, counted.detail)
    return sorted((tuple(_plain(v) for v in r) for r in got), key=repr)


def refused(asked: QuerySpec, known=KNOWN) -> tuple[str, dict]:
    with pytest.raises(PlanRefusal) as error:
        compile_plan(known, asked, today_is=T)
    return error.value.code, error.value.params


# ======================================================================================
# The latest row of each subject, graded and counted again
# ======================================================================================

NEED = labelled(
    (made("m1", "=", "wet"), "less water"),
    (made("m0", "<", "30"), "more water"),
    (made("m0", "is null"), "never read"),
    otherwise="as it is",
)


def test_the_latest_row_of_each_subject_is_graded_and_the_grades_are_counted():
    # p1's latest is 55, wet; p2's 25, of no state; p3's 80, wet.
    assert answer(over(*LATEST, by=[NEED])) == [("less water", 2), ("more water", 1)]
    # Every registered plot: the one never read has no latest row, and says so.
    assert answer(over(*LATEST, each=[EVERY_PLOT], by=[NEED])) == [
        ("less water", 2),
        ("more water", 1),
        ("never read", 1),
    ]


def test_a_score_of_the_latest_row_is_averaged_by_what_the_subject_is():
    taken = {"branches": [{"when": made("m1", "=", "wet"), "then": {"number": 10}}]}
    score = {
        "op": "-",
        "left": {"column": {"table": "over", "column": "m0"}},
        "right": {"case": {**taken, "otherwise": {"number": 0}}},
    }
    scored = {"table": "over", "aggregation": "avg", "label": "score", "expression": score}
    by = [{"table": "over", "column": "d1", "label": "region"}]
    # north: 55 less 10, and 25; south: 80 less 10.
    asked = over(*LATEST, each=[PLOT, REGION], by=by, outer=[scored, COUNTED])
    assert answer(asked) == [("north", 35.0, 2), ("south", 70.0, 1)]


# ======================================================================================
# Figures of several tables met on the subject, graded and counted again
# ======================================================================================


def test_figures_of_two_tables_are_met_on_the_subject_graded_and_counted():
    moisture = figure("readings", "avg", "moisture")
    yields = labelled(
        ({"all_of": [made("m0", ">=", "150"), made("m1", "<", "60")]}, "good"),
        (made("m0", ">=", "150"), "good and wet"),
        otherwise="poor",
    )
    outer = [COUNTED, again("m0")]
    # p1 150 kilos at 42.5, p3 200 at 80, p2 30 at 22.5.
    assert answer(over(KILOS, moisture, by=[yields], outer=outer)) == [
        ("good and wet", 1, 200),
        ("good", 1, 150),
        ("poor", 1, 30),
    ]
    # The plot of neither is one of the poor where every registered one is asked.
    every = over(KILOS, moisture, each=[EVERY_PLOT], by=[yields], outer=outer)
    assert answer(every)[-1] == ("poor", 2, 30)


def test_figures_of_two_tables_each_of_its_own_conditions_say_whom_they_count():
    rye = {"any_of": [cond("harvests", "crop", "=", "rye"), cond("harvests", "kilos", ">", "150")]}
    large = {**KILOS, "filters": [rye]}
    not_wet = {**READ, "label": "not wet", "filters": [{"none_of": [WET]}]}
    # Rye: p1, p2; over 150: p3. Not wet: one of p1, two of p2 (of no state: one).
    asked = over(large, not_wet, outer=[COUNTED, again("m0"), again("m1")])
    assert answer(asked) == [(3, 330, 3)]
    # Neither keeps a row of p3 now: no subject, though both its tables have rows of it.
    rye_only = {**KILOS, "filters": [cond("harvests", "crop", "=", "rye")]}
    assert answer(over(rye_only, not_wet)) == [(2,)]
    # A figure of no condition of its own counts every row of its table: p3 is one of them. Beside
    # one, a plot is a subject whatever the other's condition keeps of it: p3, dry in June.
    assert answer(over(rye_only, READ)) == [(3,)]
    assert answer(over(KILOS, WET_READ, period=JUNE)) == [(1,)]
    # Asked itself, not over: every plot with a row of July, a count of none of them 0.
    corn = {**KILOS, "filters": [cond("harvests", "crop", "=", "corn")]}
    assert answer(two(corn, WET_READ, by=[PLOT])) == [("p1", 50, 1), ("p2", 0, 0), ("p3", 200, 1)]
    [said] = [n for n in _notes(asked) if n.code == "over.population_any"]
    assert said.params["by"] == "plot"


def metric(of: str, name: str, aggregation: str, target: str | None = None, **more):
    return MetricKnowledge(
        id=f"farm.{of}.{name}",
        name=name,
        label=name,
        table=f"farm.{of}",
        aggregation=aggregation,
        target_column=target,
        time_column={"readings": "taken_on", "harvests": "cut_on"}[of],
        **more,
    )


WET_READINGS = metric(
    "readings", "wet", "count", filters=[Filter(column="state", op="=", value="wet")]
)
CUTS = metric("harvests", "cuts", "count")
A_CUT = metric("harvests", "a_cut", "sum", "kilos", divide_by=CUTS.id)
MEASURED = KNOWN.model_copy(update={"metrics": [WET_READINGS, CUTS, A_CUT]})


def test_the_condition_a_metric_is_defined_by_says_whom_it_counts_too():
    # Corn: p1, p3; wet: p1, p3. Neither keeps a row of p2, read and cut in July.
    corn = {**KILOS, "filters": [cond("harvests", "crop", "=", "corn")]}
    assert answer(over(corn, {"metric": WET_READINGS.id, "label": "wet"}), MEASURED) == [(2,)]


def test_a_subject_no_figure_counts_in_its_own_period_is_none_of_them():
    # Wet in July: p1, p3; dry in the month before: p3. p2's dry readings are of July.
    wet = {**READ, "label": "wet", "filters": [WET]}
    before = {**READ, "label": "dry before", "filters": [DRY], "period_shift": "previous"}
    assert answer(over(wet, before, outer=[COUNTED, again("m0"), again("m1")])) == [(2, 2, 1)]
    # Of every reading of July, and the dry ones before: every plot read in July.
    assert answer(over(READ, before, outer=[COUNTED, again("m0"), again("m1")])) == [(3, 5, 1)]


def _notes(asked: QuerySpec, known=KNOWN):
    return compile_plan(known, asked, today_is=T).notes


# ======================================================================================
# Conditions and labels of the first question's own
# ======================================================================================


def test_a_tree_of_the_first_question_keeps_the_rows_every_figure_of_it_counts():
    either = {"any_of": [WET, cond("readings", "moisture", "<", "22")]}
    # r2, r3, r5 of July: one reading of each of three plots.
    asked = over(READ, filters=[either], outer=[COUNTED, again("m0")])
    assert answer(asked) == [(3, 3)]
    assert "filter.tree" in {n.code for n in _notes(asked)}
    # Of a column of the plot the reading is of, and of one it is not: numbers compared.
    large = {
        "compared": {
            "expression": {"column": {"table": "farm.plots", "column": "hectares"}},
            "op": ">",
            "other": {"number": 5},
        }
    }
    assert answer(over(READ, filters=[{"none_of": [large]}])) == [(1,)]


def test_a_tree_of_one_figure_of_the_first_question_is_of_that_figure_alone():
    either = {"any_of": [WET, cond("readings", "moisture", "<", "22")]}
    some = {**READ, "label": "some", "filters": [either]}
    assert answer(over(some, READ, outer=[COUNTED, again("m0"), again("m1")])) == [(3, 3, 5)]
    # Of its rows only, where no other figure says there are more subjects.
    only_wet = {**READ, "label": "wet", "filters": [{"all_of": [WET]}]}
    assert answer(over(only_wet, outer=[COUNTED, again("m0")])) == [(2, 2)]


def test_the_rows_of_the_first_question_are_labelled_and_the_labels_read_again():
    kind = labelled(
        (cond("readings", "moisture", ">=", "50"), "wet"), otherwise="dry", of="readings"
    )
    by = [{"table": "over", "column": "d1", "label": "kind"}]
    # p1 has one of each, p2 two dry, p3 one wet.
    asked = over(READ, each=[PLOT, kind], by=by, outer=[COUNTED, again("m0")])
    assert answer(asked) == [("dry", 2, 3), ("wet", 2, 2)]
    kept = over(READ, each=[PLOT, kind], kept=[made("d1", "=", "wet")])
    assert answer(kept) == [(2,)]


def test_a_range_of_the_first_question_is_read_again_as_the_text_it_is():
    ranges = {"table": "farm.readings", "column": "moisture", "label": "range", "bins": [30, 60]}
    by = [{"table": "over", "column": "d1", "label": "range"}]
    asked = over(READ, each=[PLOT, ranges], by=by, outer=[COUNTED, again("m0")])
    assert answer(asked) == [("30~60", 1, 2), ("< 30", 1, 2), ("≥ 60", 1, 1)]
    kept = over(READ, each=[PLOT, ranges], kept=[made("d1", "=", "< 30")], outer=[again("m0")])
    assert answer(kept) == [(2,)]


def test_what_the_first_question_calls_its_groups_is_a_text_whatever_it_is_made_of():
    """A range of years is no year, and with rows elsewhere or without no number written beside
    it: neither is read again as the column it is of."""
    since = PLOTS.model_copy(
        update={"columns": [*PLOTS.columns, column("since", "bigint", "time")]}
    )
    known = snapshot([since, READINGS, HARVESTS], [OF_PLOT, CUT_AT])
    years = (1995, 2005, 2015, 2025)
    plots = [(*row, year) for row, year in zip(ROWS["farm.plots"], years, strict=True)]
    rows = {**ROWS, "farm.plots": plots}
    decade = {"table": "farm.plots", "column": "since", "label": "since", "bins": [2000, 2010]}
    by = [{"table": "over", "column": "d1", "label": "since"}]
    asked = over(READ, each=[PLOT, decade], by=by, kept=[made("d1", "!=", "< 2000")])
    assert answer(asked, known, rows) == [("2000~2010", 1), ("≥ 2010", 1)]
    cut = {
        "table": "farm.readings",
        "column": "moisture",
        "label": "cut",
        "rows_in": {"table": "farm.harvests", "present": True},
    }
    [(with_rows, plots_cut)] = answer(over(READ, each=[PLOT, cut], by=by))
    assert plots_cut == 3
    assert answer(over(READ, each=[PLOT, cut], kept=[made("d1", "=", with_rows)])) == [(3,)]


def test_the_subjects_labelled_by_their_own_figures_are_counted_by_label():
    high = {"figure": {"measure": 0, "op": ">=", "value": 150}}
    grade = {
        "label": "grade",
        "labels": {"branches": [{"when": high, "label": "high"}], "otherwise": "low"},
    }
    by = [{"table": "over", "column": "m1", "label": "grade"}]
    assert answer(over(KILOS, grade, by=by)) == [("high", 2), ("low", 1)]
    [said] = [n for n in _notes(over(KILOS, grade, by=by)) if n.code == "measure.labels"]
    assert said.params["measure"] == "grade" and "kilos >= 150" in str(said.params["branches"])
    # A label is no figure the first ones are taken by.
    top = {"n": 1, "measure": 1}
    assert refused(over(KILOS, grade, by=by, top=top)) == (
        "labels.as_figure",
        {"measure": "grade"},
    )


# ======================================================================================
# Every registered one of the first question's subjects
# ======================================================================================

NEVER = labelled((made("m0", ">", "0"), "wet once"), otherwise="never wet")
WET_READ = {**READ, "label": "wet", "filters": [WET]}


@pytest.mark.parametrize(
    ("asked", "found"),
    [
        # A figure's own condition says nothing of which there are.
        ({}, [("never wet", 2), ("wet once", 2)]),
        # A condition of the first question about the plots keeps some of them: p1, p2.
        (
            {"filters": [cond("plots", "region", "=", "north")]},
            [("never wet", 1), ("wet once", 1)],
        ),
        # Either of two about them: p1, p2 of the north, p4 of 2 hectares.
        (
            {
                "filters": [
                    {
                        "any_of": [
                            cond("plots", "region", "=", "north"),
                            cond("plots", "hectares", "<", "3"),
                        ]
                    }
                ]
            },
            [("never wet", 2), ("wet once", 1)],
        ),
        # One of the readings says which are counted: r5 alone is over 70 and wet.
        (
            {"filters": [{"any_of": [DRY, cond("readings", "moisture", ">", "70")]}]},
            [("never wet", 3), ("wet once", 1)],
        ),
        # The first two by the figure.
        ({"top": {"n": 2, "measure": 0}}, [("wet once", 2)]),
    ],
)
def test_every_registered_subject_is_a_row_the_next_question_reads(asked, found):
    question = over(WET_READ, each=[EVERY_PLOT], by=[NEVER], **asked)
    assert answer(question) == found
    said = {n.code: n.params for n in _notes(question)}
    assert said["roster.every"] == {"table": "plots", "breakdown": "plot"}
    # Whom the figure counts is not whom the next question reads: all of them.
    assert not {c for c in said if c.startswith("over.population")}


def test_every_registered_subject_twice_and_what_else_it_is():
    every_again = [{"table": "over", "column": "d0", "label": "plot", "fill": True}]
    twice = over(WET_READ, each=[EVERY_PLOT], by=every_again, outer=[COUNTED, again("m0")])
    assert answer(twice) == [("p1", 1, 1), ("p2", 1, 0), ("p3", 1, 1), ("p4", 1, 0)]
    # Its region is of the plot itself; the crop is of its harvests, and which a plot of none
    # would have is not known.
    by = [{"table": "over", "column": "d1", "label": "region"}]
    asked = over(KILOS, READ, each=[EVERY_PLOT, REGION], by=by, outer=[COUNTED, again("m0")])
    assert answer(asked) == [("north", 2, 180), ("south", 2, 200)]
    crop = {"table": "farm.harvests", "column": "crop", "label": "crop"}
    kept = {"field": "dimensions[0].fill"}
    assert refused(over(KILOS, each=[EVERY_PLOT, crop])) == ("plan.unplanned", kept)
    # One partly about the plots does not say which of them there are.
    partly = {"any_of": [DRY, cond("plots", "region", "=", "north")]}
    assert refused(over(READ, each=[EVERY_PLOT], filters=[partly])) == ("plan.unplanned", kept)


def test_a_first_question_of_plain_figures_is_one_select_within_the_next():
    # Nothing is made of its groups after they are counted: no select over them but the next's.
    asked = over(READ, figure("readings", "max", "moisture"), outer=[COUNTED, again("m1", "max")])
    assert compile_plan(KNOWN, asked, today_is=T).sql.count("SELECT") == 2
    assert answer(asked) == [(3, 80)]


def test_every_week_of_the_first_question_is_a_row_only_where_it_is_asked_for():
    outer = [COUNTED, again("m0")]
    # Weeks from June 29, July 6: p1 and p2 in both, p3 in the first.
    assert answer(over(READ, each=[PLOT, WEEK], outer=outer)) == [(5, 5)]
    # Five weeks of July, of each of the three plots read in it.
    filled = {**WEEK, "fill": True}
    assert answer(over(READ, each=[PLOT, filled], outer=outer)) == [(15, 5)]


# ======================================================================================
# The same conditions and labels of figures of several tables
# ======================================================================================


def test_which_registered_subjects_are_asked_for_is_said_or_refused():
    kept = ("plan.unplanned", {"field": "dimensions[0].fill"})
    # A reading that says a region of its own: whether the plots are to be of it is not said,
    # of the question, of one within it, or of the next that asks for every plot of that one.
    regional = READINGS.model_copy(
        update={"columns": [*READINGS.columns, column("region", "string", "code")]}
    )
    known = snapshot([PLOTS, regional, HARVESTS], [OF_PLOT, CUT_AT])
    said = cond("readings", "region", "=", "north")
    assert refused(two(READ, by=[EVERY_PLOT], filters=[said]), known) == kept
    assert refused(over(READ, each=[EVERY_PLOT], filters=[said]), known) == kept
    every = {"table": "over", "column": "d0", "label": "plot", "fill": True}
    assert refused(over(READ, by=[every], filters=[said]), known) == kept
    # A condition the harvests read of the plots, by the values both hold, and the readings of
    # themselves: which plots there are is not one answer for both.
    alike = SharedAxis(
        id="axis",
        table="farm.readings",
        column="state",
        other_table="farm.plots",
        other_column="region",
        shared=2,
        overlap=1.0,
    )
    known = KNOWN.model_copy(update={"shared_axes": [alike]})
    assert refused(two(READ, KILOS, by=[EVERY_PLOT], filters=[WET]), known) == kept
    # Nor of what is asked again of every plot of the two.
    for figures in ([READ, KILOS], [KILOS, READ]):
        assert refused(over(*figures, by=[every], filters=[WET]), known) == kept
        assert answer(over(*figures, by=[every])) == [("p1", 1), ("p2", 1), ("p3", 1), ("p4", 0)]


def test_a_tree_of_the_question_is_read_from_each_table_s_own_rows():
    south_or_large = {
        "any_of": [cond("plots", "region", "=", "south"), cond("plots", "hectares", ">", "9")]
    }
    assert answer(two(KILOS, READ, by=[PLOT], filters=[south_or_large])) == [
        ("p1", 150, 2),
        ("p3", 200, 1),
    ]
    assert answer(two(KILOS, READ, filters=[south_or_large])) == [(350, 3)]
    north = cond("plots", "region", "=", "north")
    beside = two(KILOS, READ, by=[PLOT], filters=[north, south_or_large])
    assert answer(beside) == [("p1", 150, 2)]
    # What only the harvests say is of no reading: said so, never left out.
    of_one = {
        "any_of": [cond("plots", "region", "=", "south"), cond("harvests", "crop", "=", "rye")]
    }
    assert refused(two(KILOS, READ, by=[PLOT], filters=[of_one])) == (
        "across.unreachable",
        {
            "what": "farm.harvests.crop",
            "table": "farm.readings",
            "table_label": "farm.readings",
        },
    )


def test_a_figure_s_own_tree_and_case_are_of_its_own_rows_beside_another_table_s():
    either = {"any_of": [WET, cond("plots", "hectares", "<", "6")]}
    own = {**READ, "label": "own", "filters": [either]}
    case = {"branches": [{"when": WET, "then": {"number": 5}}], "otherwise": {"number": 1}}
    scored = figure("readings", "sum", expression={"case": case}, label="score")
    assert answer(two(KILOS, own, scored, by=[PLOT])) == [
        ("p1", 150, 1, 6),
        ("p2", 30, 2, 2),
        ("p3", 200, 1, 5),
    ]


def test_rows_and_groups_of_figures_of_two_tables_are_labelled():
    size = labelled((cond("plots", "hectares", ">=", "8"), "large"), otherwise="small", of="plots")
    assert answer(two(KILOS, READ, by=[size])) == [("large", 350, 3), ("small", 30, 2)]
    month = {**WEEK, "time_grain": "month", "label": "month"}
    assert answer(two(KILOS, READ, by=[month, size])) == [
        (date(2026, 7, 1), "large", 350, 3),
        (date(2026, 7, 1), "small", 30, 2),
    ]
    both = {
        "all_of": [
            {"figure": {"measure": 0, "op": ">=", "value": 150}},
            {"figure": {"measure": 1, "op": ">=", "value": 2}},
        ]
    }
    grade = {
        "label": "grade",
        "labels": {"branches": [{"when": both, "label": "high"}], "otherwise": "low"},
    }
    assert answer(two(KILOS, READ, grade, by=[PLOT])) == [
        ("p1", 150, 2, "high"),
        ("p2", 30, 2, "low"),
        ("p3", 200, 1, "low"),
    ]
    # A label only one of the tables' rows can be given is no breakdown of both.
    crop = labelled((cond("harvests", "crop", "=", "rye"), "rye"), of="harvests")
    code, params = refused(two(KILOS, READ, by=[crop]))
    assert (code, params["what"]) == ("across.unreachable", "farm.harvests.crop")


def test_a_tree_and_labels_find_a_column_of_another_table_by_the_values_both_hold():
    """A table of no relation to the plots, whose column the analysis measured to hold the
    regions': the conditions read it there, and say so."""
    rain = table(
        "farm.rain",
        [
            column("area", "string", "code", values=["north", "south"]),
            column("fell_on", "date", "time"),
            column("mm", "bigint", "measure"),
        ],
    )
    alike = SharedAxis(
        id="axis",
        table="farm.rain",
        column="area",
        other_table="farm.plots",
        other_column="region",
        shared=2,
        overlap=1.0,
    )
    known = snapshot([PLOTS, HARVESTS, rain], [CUT_AT]).model_copy(update={"shared_axes": [alike]})
    rows = {
        **{name: ROWS[name] for name in ("farm.plots", "farm.harvests")},
        "farm.rain": [
            ("north", date(2026, 7, 2), 10),
            ("north", date(2026, 7, 20), 1),
            ("south", date(2026, 7, 3), 4),
        ],
    }

    def found(asked: QuerySpec) -> list[tuple]:
        planned = compile_plan(known, asked, today_is=T)
        [said] = [n for n in planned.notes if n.code == "across.axis"]
        assert said.params["n"] == 2
        got, _ = answer_rows(planned, _ran(loaded(known, rows), planned.sql))
        return sorted(tuple(_plain(v) for v in r) for r in got)

    fell = figure("rain", "sum", "mm")
    north = cond("plots", "region", "=", "north")
    either = {"any_of": [north, cond("plots", "region", "is null")]}
    assert found(two(KILOS, fell, filters=[either])) == [(180, 11)]
    side = labelled((north, "dry side"), otherwise="wet side", of="plots")
    assert found(two(KILOS, fell, by=[side])) == [("dry side", 180, 11), ("wet side", 200, 4)]
    # What the values do not say of the rain is of no row of it.
    hectares = {"column": {"table": "farm.plots", "column": "hectares"}}
    compared = {"compared": {"expression": hectares, "op": ">", "other": {"number": 7}}}
    plain = cond("plots", "hectares", ">", "7")
    for large in (plain, {"any_of": [north, plain]}, {"any_of": [north, compared]}):
        code, params = refused(two(KILOS, fell, filters=[large]), known)
        assert (code, params["what"]) == ("across.unreachable", "farm.plots.hectares")


def test_groups_of_figures_moved_in_time_are_labelled_by_them():
    before = {**READ, "label": "before", "period_shift": "previous"}
    more = {"figure": {"measure": 1, "op": ">", "other": 2}}
    grade = {
        "label": "grade",
        "labels": {"branches": [{"when": more, "label": "read more"}], "otherwise": "read less"},
    }
    asked = two(KILOS, READ, before, grade, by=[PLOT])
    assert answer(asked.model_copy(update={"sort": Sort(measure=1)})) == [
        ("p1", 150, 2, 0, "read more"),
        ("p2", 30, 2, 0, "read more"),
        ("p3", 200, 1, 1, "read less"),
    ]
    # The period on the harvests' date: the readings of July and of June are by their own.
    july = {**JULY, "column": {"table": "farm.harvests", "column": "cut_on"}}
    assert answer(two(KILOS, READ, before, period=july)) == [(380, 5, 1)]


def by_way(way, of: dict) -> dict:
    return {**of, "via": [way.id]}


def test_a_way_named_to_a_column_is_said_of_the_rows_it_starts_from():
    # A reading is of a plot and of the one beside it; a harvest is of one.
    assert refused(two(KILOS, READ, by=[PLOT]), TWO_WAYS)[0] == "path.ambiguous"
    assert answer(two(KILOS, READ, by=[by_way(OF_PLOT, PLOT)]), TWO_WAYS) == [
        ("p1", 150, 2),
        ("p2", 30, 2),
        ("p3", 200, 1),
    ]
    assert answer(two(KILOS, READ, by=[by_way(BESIDE, PLOT)]), TWO_WAYS) == [
        ("p1", 150, 2),
        ("p2", 30, 1),
        ("p3", 200, 2),
    ]
    # The harvests' own way leaves the readings' two: which is meant is not said.
    assert refused(two(KILOS, READ, by=[by_way(CUT_AT, PLOT)]), TWO_WAYS)[0] == "path.ambiguous"
    # A way from a table no figure counts is of no row: of one table's figures, or of two's.
    cuts = figure("harvests", "count", label="cuts")
    assert refused(two(KILOS, cuts, by=[by_way(OF_PLOT, PLOT)]), TWO_WAYS)[0] == "path.invalid"
    named = [column(c, "string", "identifier") for c in ("visit_id", "plot_id")]
    visits = table("farm.visits", named, key_columns=["visit_id"], key_verified=True)
    seen_at = _to_plots("farm.visits", "plot_id", "seen_at")
    known = snapshot([PLOTS, READINGS, HARVESTS, visits], [OF_PLOT, CUT_AT, seen_at])
    assert refused(two(KILOS, READ, by=[by_way(seen_at, PLOT)]), known)[0] == "path.invalid"


def test_a_condition_a_tree_and_labels_name_a_way_as_a_breakdown_does():
    beside_north = by_way(BESIDE, cond("plots", "region", "=", "north"))
    of_plot = [by_way(OF_PLOT, PLOT)]
    # Beside a plot of the north: r1, r3, r5. The harvests are of plots of the north.
    assert answer(two(KILOS, READ, by=of_plot, filters=[beside_north]), TWO_WAYS) == [
        ("p1", 150, 1),
        ("p2", 30, 1),
        ("p3", 0, 1),
    ]
    # The same, by the number a code is read as.
    coded = {
        **{"table": "farm.plots", "column": "region", "via": [BESIDE.id]},
        **{"numbers": [{"value": "north", "number": 1}], "otherwise": 0},
    }
    as_one = {"compared": {"expression": {"mapped": coded}, "op": "=", "value": 1}}
    assert answer(two(KILOS, READ, by=of_plot, filters=[as_one]), TWO_WAYS) == [
        ("p1", 150, 1),
        ("p2", 30, 1),
        ("p3", 0, 1),
    ]
    small = by_way(OF_PLOT, cond("plots", "hectares", "<", "8"))
    either = {"any_of": [beside_north, small]}
    assert answer(two(KILOS, READ, by=of_plot, filters=[either]), TWO_WAYS) == [
        ("p1", 150, 1),
        ("p2", 30, 2),
        ("p3", 0, 1),
    ]
    beside = labelled((beside_north, "north"), otherwise="south", of="readings")
    assert answer(two(KILOS, READ, by=[beside]), TWO_WAYS) == [
        ("north", 180, 3),
        ("south", 200, 2),
    ]
    # In a first question as in one of its own.
    often = labelled((made("m1", ">", "1"), "often"), otherwise="once")
    asked = over(KILOS, READ, each=[by_way(BESIDE, PLOT)], by=[often], outer=[COUNTED, again("m0")])
    assert answer(asked, TWO_WAYS) == [("often", 2, 350), ("once", 1, 30)]
    # A figure's own condition is of its own rows: the harvests have no such way.
    own = {**KILOS, "filters": [beside_north]}
    assert refused(two(own, READ, by=of_plot), TWO_WAYS)[0] == "path.invalid"


# ======================================================================================
# What is still handed on, with its reason
# ======================================================================================


def test_what_a_first_question_s_figure_reads_beside_its_own_condition_is_handed_on():
    """Which subjects such a figure counts is not said once its own condition stands beside
    rows elsewhere, days counted from a moment, a denominator or a gap."""
    cut_too = {**READ, "label": "cut too", "rows_in": [{"table": "farm.harvests", "present": True}]}
    first_days = {
        **READ,
        "label": "first days",
        "window": {
            "column": {"table": "farm.readings", "column": "taken_on"},
            "anchor": {"table": "farm.harvests", "column": "cut_on"},
            "anchor_pick": "earliest",
            "start_days": 0,
            "end_days": 7,
        },
    }
    between = figure(
        "readings", "avg", gap={"by": "taken_on", "per": "plot_id"}, label="days between"
    )
    a_cut = {"metric": A_CUT.id, "label": "kilos a cut"}
    for beside in (cut_too, first_days, between, a_cut):
        assert refused(over(WET_READ, beside), MEASURED) == (
            "plan.unplanned",
            {"field": "measures[0].filters"},
        )


def test_what_a_first_question_shows_in_decimals_or_along_time_is_refused():
    assert refused(over({**KILOS, "decimals": 1})) == (
        "decimals.unshown",
        {"measure": "kilos"},
    )
    running = {"label": "so far", "derive": {"op": "running_total", "of": 0}}
    week = {**WEEK, "table": "farm.harvests", "column": "cut_on"}
    assert refused(over(KILOS, running, each=[week])) == (
        "over.inner_along",
        {"measure": "so far"},
    )


def test_the_top_percents_of_the_subjects_are_by_any_figure_of_the_first_question():
    rate = {"label": "kilos a reading", "derive": {"op": "ratio", "of": 0, "other": 1}}
    first = again("m2", "max", ranked_by="m2")
    by_rate = over(KILOS, READ, rate, outer=[first]).model_dump() | {
        "top_share": {"percents": [34]}
    }
    # p3 200 of one reading, p1 75, p2 15: two of three are past a third.
    asked = QuerySpec.model_validate(by_rate)
    assert answer(asked) == [(34.0, 200.0)]
    [said] = [n for n in _notes(asked) if n.code == "over.top_share"]
    assert (said.params["by"], said.params["order"]) == ("kilos a reading", "plot")


def test_the_top_percents_of_the_subjects_take_no_tree_yet():
    share = {
        "top_share": {"percents": [50]},
        "filters": [{"any_of": [made("m0", ">", "1"), made("d0", "=", "p1")]}],
    }
    ranked = again("m0", ranked_by="m0")
    asked = over(KILOS, outer=[ranked]).model_dump() | share
    assert refused(QuerySpec.model_validate(asked)) == ("plan.unplanned", {"field": "filters[0]"})


def test_what_follows_a_tree_or_labels_of_two_tables_is_read_too():
    either = {
        "any_of": [cond("plots", "region", "=", "north"), cond("plots", "hectares", ">", "7")]
    }
    size = labelled((cond("plots", "hectares", ">", "7"), "large"), otherwise="small", of="plots")
    # p1 is of 10 hectares and p4 of the south's 2; p2 of 5 and p3 of 8 are left.
    kept = [either, cond("plots", "hectares", "<", "9")]
    asked = two(KILOS, READ, by=[size, REGION], filters=kept)
    assert answer(asked) == [("large", "south", 200, 1), ("small", "north", 30, 2)]
    # Whether a plot has rows elsewhere is each table's to ask, and so is what comes after it.
    wet = {"table": "farm.readings", "subject": "farm.plots", "filters": [WET]}
    once = {"table": "farm.plots", "label": "wet once", "rows_in": wet}
    assert answer(two(KILOS, READ, by=[once, REGION])) == [
        ("없음", "north", 30, 2),
        ("있음", "north", 150, 2),
        ("있음", "south", 200, 1),
    ]


def test_a_rate_of_the_rows_a_condition_keeps_is_of_the_subjects_it_keeps():
    # Wet: one reading of p1 at 55, one of p3 at 80. p2 has readings, none of them wet.
    moisture = {**figure("readings", "sum", "moisture"), "filters": [WET]}
    rate = {"label": "a reading", "derive": {"op": "ratio", "of": 0, "other": 1}}
    asked = over(moisture, WET_READ, rate, outer=[COUNTED, again("m2", "min")])
    assert answer(asked) == [(2, 55)]


def test_the_values_a_first_question_lists_are_read_again_as_the_text_they_are():
    # p1 grew both, p2 rye, p3 corn.
    crops = figure("harvests", "list", "crop")
    by = [{"table": "over", "column": "m0", "label": "crops"}]
    assert answer(over(crops, by=by)) == [("corn", 1), ("corn, rye", 1), ("rye", 1)]
    assert answer(over(crops, kept=[made("m0", "=", "rye")])) == [(1,)]
    assert answer(over(crops, outer=[again("m0", "max")])) == [("rye",)]


def test_a_day_of_the_first_question_written_as_text_is_still_a_day():
    written = [
        column("cut_on", "string", "time", values=["20260702"]) if c.name == "cut_on" else c
        for c in HARVESTS.columns
    ]
    as_text = HARVESTS.model_copy(update={"columns": written})
    known = snapshot([PLOTS, as_text], [CUT_AT])
    cuts = [(*cut, day.strftime("%Y%m%d")) for *cut, day in ROWS["farm.harvests"]]
    day = {"table": "farm.harvests", "column": "cut_on", "label": "day"}
    week = {"table": "over", "column": "d1", "label": "week", "time_grain": "week"}
    asked = over(KILOS, each=[PLOT, day], by=[week])
    rows = {"farm.plots": ROWS["farm.plots"], "farm.harvests": cuts}
    assert answer(asked, known, rows) == [(date(2026, 6, 29), 3), (date(2026, 7, 6), 1)]


# ======================================================================================
# A middle of the subjects
# ======================================================================================

EITHER_STATE = {"any_of": [WET, DRY]}
RYE_KILOS = {**KILOS, "filters": [cond("harvests", "crop", "=", "rye")]}
AS_TAKEN = {"column": {"table": "farm.readings", "column": "moisture"}}
NONE_WET = {"case": {"branches": [{"when": WET, "then": {"number": 0}}], "otherwise": AS_TAKEN}}
WET_METRIC = {"metric": WET_READINGS.id, "label": "wet"}


# What the first question makes of the subjects it chooses, and the middle of it: of the readings
# of p1, p2 and p3 of either state (2, 1, 1); of their driest (30, 25, 0); of the readings of each
# plot by its state (1, 1, 2, 1); of every plot's (2, 2, 1, 0); and of the rye of each (100, 30, 0).
CHOSEN = [
    ([READ], {"filters": [EITHER_STATE]}, 1),
    ([{**READ, "filters": [EITHER_STATE]}], {}, 1),
    ([figure("readings", "max", expression=NONE_WET)], {}, 25),
    ([READ], {"each": [PLOT, labelled((WET, "wet"), otherwise="not", of="readings")]}, 1),
    ([READ], {"each": [EVERY_PLOT]}, 1.5),
    ([RYE_KILOS, WET_READ], {}, 30),
    ([RYE_KILOS, WET_METRIC], {}, 30),
]


@pytest.mark.parametrize(("inner", "more", "middle"), CHOSEN)
def test_a_middle_of_chosen_subjects_is_theirs_to_the_half(inner, more, middle):
    """Of an even number of subjects, halfway between the two in the middle (agg.median)."""
    asked = over(*inner, outer=[COUNTED, again("m0", "median")], **more)
    [(_, found)] = answer(asked, MEASURED)
    assert found == middle


@pytest.mark.parametrize(("inner", "more", "middle"), CHOSEN)
def test_a_percentile_of_chosen_subjects_is_left_to_a_way_that_works_it_out(inner, more, middle):
    """The engine's percentile is one of the values it reads, where an exact one may stand between
    two of them."""
    for rank in ("p90", "p95", "p99"):
        asked = over(*inner, outer=[COUNTED, again("m0", rank)], **more)
        assert refused(asked, MEASURED) == (
            "plan.unplanned",
            {"field": "measures[1].aggregation"},
        )
    assert answer(over(*inner, outer=[COUNTED, again("m0", "avg")], **more), MEASURED)


def test_a_percentile_of_the_subjects_plain_conditions_keep_is_the_engine_s():
    for inner, more in (([READ], {"filters": [WET]}), ([KILOS, READ], {}), ([KILOS, WET_READ], {})):
        for rank, estimated in (("p90", True), ("median", False)):
            asked = over(*inner, outer=[again("m0", rank)], **more)
            planned = compile_plan(KNOWN, asked, today_is=T)
            assert ("APPROX_PERCENTILE" in planned.sql.upper()) is estimated
