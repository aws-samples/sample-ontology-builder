"""A figure beside the same figure over every row of the question, or over each group of
some of its dimensions (definition table measure.overall, D35): counted afresh over the
question's rows (never from the groups' figures, which an average or a distinct count does
not add up from), each figure's own conditions within them, set beside each group by its
keys (a group of no value meets the figures of no value), and compared or made into a
figure with the group's own. Compiled and run on DuckDB as Trino runs it. Synthetic data."""

import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from core.query.plan import PlanRefusal, answer_rows, compile_plan
from core.query.plan.check import check_beside
from core.query.plan.errors import PlanBug, Unsupported
from core.query.plan.lower import lower
from core.query.plan.nodes import Aggregate, Beside, Filter, walk
from core.query.plan.resolve import resolve
from core.query.spec import QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _ran, column, loaded, snapshot, table

T = date(2026, 7, 31)
READINGS = table(
    "lab.readings",
    [
        column("reading_id", "string", "identifier"),
        column("site", "string", "code", values=["north", "south"]),
        column("kind", "string", "code", values=["air", "soil"]),
        column("level", "bigint", "measure"),
        column("taken_on", "date", "time"),
    ],
    key_columns=["reading_id"],
    key_verified=True,
)
KNOWN = snapshot([READINGS])
ROWS = {
    "lab.readings": [
        ("r1", "north", "air", 10, date(2026, 7, 1)),
        ("r2", "north", "air", 20, date(2026, 7, 2)),
        ("r3", "north", "soil", 90, date(2026, 7, 3)),
        ("r4", "south", "air", 40, date(2026, 7, 4)),
        ("r5", None, "soil", 30, date(2026, 7, 5)),
        ("r6", "south", "soil", 50, date(2026, 6, 20)),
    ]
}
JULY = {"start": "2026-07-01", "end": "2026-07-31"}
SITE = {"table": "lab.readings", "column": "site", "label": "site"}
KIND = {"table": "lab.readings", "column": "kind", "label": "kind"}


def mean(label: str = "mean level", **extra) -> dict:
    return {
        "table": "lab.readings",
        "column": "level",
        "aggregation": "avg",
        "label": label,
        **extra,
    }


def spec(*measures: dict, **extra) -> QuerySpec:
    return QuerySpec.model_validate({"answerable": True, "measures": list(measures), **extra})


def answered(s: QuerySpec, known=KNOWN, rows=ROWS):
    planned = compile_plan(known, s, today_is=T)
    got, _ = answer_rows(planned, _ran(loaded(known, rows), planned.sql))
    return planned, sorted((tuple(r) for r in got), key=repr)


def test_each_group_beside_the_average_of_every_row_and_kept_above_it():
    asked = spec(
        mean(),
        mean("overall mean", overall={}),
        dimensions=[SITE],
        period=JULY,
        compare=[{"measure": 0, "op": ">", "other": 1}],
    )
    planned, got = answered(asked)
    # July's rows: north 10, 20, 90 (avg 40), south 40, no site 30: every row's avg 38. The
    # groups' averages (40, 40, 30) average to 36.67, not the rows' 38.
    assert got == [("north", 40.0, 38.0), ("south", 40.0, 38.0)]
    assert "measure.overall" in [n.code for n in planned.notes]
    assert "CROSS JOIN" in planned.sql


def test_within_a_dimension_each_group_beside_its_own_group_s_rows_null_alike():
    planned, got = answered(
        spec(
            {"table": "lab.readings", "aggregation": "count", "label": "readings"},
            {
                "table": "lab.readings",
                "aggregation": "count",
                "label": "site readings",
                "overall": {"within": [0]},
            },
            {"label": "share of the site", "derive": {"op": "ratio", "of": 0, "other": 1}},
            dimensions=[SITE, KIND],
            period=JULY,
        )
    )
    # A site's rows, each kind's beside: the readings of no site meet those of no site.
    assert got == sorted(
        [
            ("north", "air", 2, 3, 2 / 3),
            ("north", "soil", 1, 3, 1 / 3),
            ("south", "air", 1, 1, 1.0),
            (None, "soil", 1, 1, 1.0),
        ],
        key=repr,
    )
    # Every group kept, its site's figure set beside it by name (a group of no site's too).
    assert 'q0."m0", o0."m1" AS "m1" FROM' in planned.sql
    assert ") AS q0 LEFT JOIN (SELECT" in planned.sql
    assert ') AS o0 ON q0."d0" IS NOT DISTINCT FROM o0."d0"' in planned.sql
    said = next(n for n in planned.notes if n.code == "measure.overall_within")
    assert said.params["within"] == "site"


def test_a_figure_s_own_conditions_count_within_every_row_not_only_the_kept_groups():
    _, got = answered(
        spec(
            mean(),
            mean("air overall", overall={}, filters=[_air()]),
            dimensions=[SITE],
            period=JULY,
            compare=[{"measure": 0, "op": ">=", "value": 35}],
        )
    )
    # The groups kept are north and south (40, 40); the air rows of every site: 10, 20, 40.
    assert got == [("north", 40.0, 70 / 3), ("south", 40.0, 70 / 3)]


def test_an_empty_period_leaves_no_group_and_an_adding_figure_counts_zero():
    _, got = answered(
        spec(
            {"table": "lab.readings", "aggregation": "count", "label": "readings"},
            {
                "table": "lab.readings",
                "aggregation": "count",
                "label": "every reading",
                "overall": {},
            },
            dimensions=[SITE],
            period={"start": "2026-05-01", "end": "2026-05-31"},
        )
    )
    assert got == []


def test_the_rows_are_ordered_by_the_group_s_figure_never_the_overall():
    planned = compile_plan(
        KNOWN, spec(mean("overall", overall={}), mean(), dimensions=[SITE]), today_is=T
    )
    assert planned.sql.rstrip().endswith("LIMIT 1001")
    bound = resolve(KNOWN, spec(mean("overall", overall={}), mean(), dimensions=[SITE]), today=T)
    assert bound.ranked == 1


def _air() -> dict:
    return {"table": "lab.readings", "column": "kind", "op": "=", "value": "air"}


def overall_refused() -> list[tuple[QuerySpec, object]]:
    """(spec, knowledge) each refused as the plan's (test_plan_check's every code)."""
    by = {"dimensions": [SITE, KIND]}
    return [
        (
            spec(mean(), {"label": "d", "derive": {"op": "share", "of": 0}, "overall": {}}, **by),
            KNOWN,
        ),
        (spec(mean(), mean("o", overall={}, period_shift="previous"), period=JULY, **by), KNOWN),
        (spec(mean(), mean("o", overall={"within": [2]}), **by), KNOWN),
        (spec(mean(), mean("o", overall={"within": [0, 1]}), **by), KNOWN),
        (spec(mean(), mean("o", overall={}), top={"n": 1, "measure": 1}, **by), KNOWN),
        (
            spec(
                {"table": "lab.readings", "aggregation": "count", "label": "n"},
                {"table": "lab.readings", "aggregation": "count", "label": "o", "overall": {}},
                {"label": "s", "derive": {"op": "share", "of": 1}},
                **by,
            ),
            KNOWN,
        ),
    ]


def test_each_overall_refusal_is_said_by_its_code():
    codes = []
    for s, known in overall_refused():
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(known, s, today_is=T)
        codes.append(refused.value.code)
    assert codes == [
        "overall.derived",
        "overall.shift",
        "overall.within",
        "overall.within_all",
        "overall.ranked",
        "overall.along",
    ]


def test_a_dimension_named_twice_is_no_overall():
    with pytest.raises(ValueError):
        spec(mean(), mean("o", overall={"within": [0, 0]}), dimensions=[SITE, KIND])


def test_i3_prime_the_figures_beside_are_of_the_groups_rows_by_fewer_of_their_keys():
    asked = spec(mean(), mean("o", overall={"within": [0]}), dimensions=[SITE, KIND], period=JULY)
    planned = compile_plan(KNOWN, asked, today_is=T)
    bound = resolve(KNOWN, asked, today=T)
    beside = next(n for n in walk(planned.plan) if isinstance(n, Beside))
    check_beside(planned.plan, bound)
    grouped = beside.other.input
    assert isinstance(grouped, Aggregate)
    # Other rows: a condition the groups' rows do not hold.
    rows = grouped.input
    assert isinstance(rows, Filter)
    narrower = beside.__class__(
        input=beside.input,
        other=beside.other.__class__(
            input=grouped.__class__(
                input=rows.__class__(
                    input=rows, predicate=rows.predicate, scope="row", source=frozenset({"x"})
                ),
                grain=grouped.grain,
                measures=grouped.measures,
            ),
            outputs=beside.other.outputs,
        ),
        on=beside.on,
        figures=beside.figures,
    )
    with pytest.raises(PlanBug) as error:
        check_beside(narrower, bound)
    assert (error.value.code, error.value.params["detail"]) == ("bug.beside", "rows")
    # Every key the groups have: the same figure again, not one over more rows.
    main = next(n for n in walk(beside.input) if isinstance(n, Aggregate))
    whole = beside.other.__class__(
        input=grouped.__class__(input=rows, grain=main.grain, measures=grouped.measures),
        outputs=(*(o for o in _key_outputs(beside, main)), *beside.other.outputs[1:]),
    )
    with pytest.raises(PlanBug) as error:
        check_beside(
            beside.__class__(
                input=beside.input,
                other=whole,
                on=tuple(k.name for k in main.grain),
                figures=beside.figures,
            ),
            bound,
        )
    assert (error.value.code, error.value.params["detail"]) == ("bug.beside", "grain")
    # A figure over every row the plan dropped: not beside.
    with pytest.raises(PlanBug) as error:
        check_beside(beside.input, bound)
    assert (error.value.code, error.value.params["detail"]) == ("bug.beside", "figures")
    # Figures beside that are not a figure over every row: the groups' own again.
    own = beside.other.__class__(
        input=grouped.__class__(
            input=rows,
            grain=grouped.grain,
            measures=tuple(
                replace(m, measure=replace(m.measure, overall=None)) for m in grouped.measures
            ),
        ),
        outputs=beside.other.outputs,
    )
    with pytest.raises(PlanBug) as error:
        check_beside(replace(beside, other=own), bound)
    assert (error.value.code, error.value.params["detail"]) == ("bug.beside", "figures")
    # Beside rows that are no group's: nothing to set the figures beside.
    with pytest.raises(PlanBug) as error:
        check_beside(replace(beside, input=rows), bound)
    assert (error.value.code, error.value.params["detail"]) == ("bug.beside", "groups")


def test_a_group_s_conditioned_figure_beside_every_row_of_the_question_and_of_its_site():
    planned, got = answered(
        spec(
            mean("air mean", filters=[_air()]),
            mean("site mean", overall={"within": [0]}),
            mean("overall mean", overall={}),
            dimensions=[SITE, KIND],
            period=JULY,
            filters=[{"table": "lab.readings", "column": "level", "op": "<", "value": "80"}],
        )
    )
    # The question's rows: July's, level under 80 (r1, r2, r4, r5), each group's figure of
    # its air rows only; each site's rows and every row are the question's, not only the air
    # rows: north 10, 20; south 40; no site 30; every row 25. Two figures beside, each by
    # its own keys.
    assert got == sorted(
        [
            ("north", "air", 15.0, 15.0, 25.0),
            ("south", "air", 40.0, 40.0, 25.0),
            (None, "soil", None, 30.0, 25.0),
        ],
        key=repr,
    )
    assert sum(isinstance(n, Beside) for n in walk(planned.plan)) == 2


def test_a_plan_of_no_shown_rows_is_not_lowered():
    planned = compile_plan(
        KNOWN, spec(mean(), mean("o", overall={}), dimensions=[SITE]), today_is=T
    )
    beside = next(n for n in walk(planned.plan) if isinstance(n, Beside))
    with pytest.raises(Unsupported) as refused:
        lower(beside)
    assert (refused.value.code, refused.value.params) == ("plan.unplanned", {"field": "Beside"})


def _key_outputs(beside: Beside, main: Aggregate):
    shown = next(n for n in walk(beside.input) if hasattr(n, "outputs"))
    return [o for o in shown.outputs if o.name in {k.name for k in main.grain}]


SHIFTED = table(
    "lab.shifted",
    [
        column("reading_id", "string", "identifier"),
        column("site", "string", "code", values=["north", "south"]),
        column("kind", "string", "code", values=["air", "soil"]),
        column("shift", "string", "code", values=["day", "night"]),
        column("level", "bigint", "measure"),
        column("taken_on", "date", "time"),
    ],
    key_columns=["reading_id"],
    key_verified=True,
)


def test_an_overall_is_said_by_its_figure_and_the_dimensions_it_keeps_in_order():
    from core.query.plan.render import describe

    planned, _ = answered(
        spec(mean(), mean("overall mean", overall={}), dimensions=[SITE], period=JULY)
    )
    [said] = [n for n in planned.notes if n.code.startswith("measure.overall")]
    assert (said.code, said.params) == ("measure.overall", {"measure": "overall mean"})
    beside = next(n for n in walk(planned.plan) if isinstance(n, Beside))
    shown = describe(beside)
    assert shown["on"] == "every row" and shown["figures"] == list(beside.figures)
    assert shown["parts"] == [describe(beside.other)] and "input" in shown

    known = snapshot([SHIFTED])
    rows = {"lab.shifted": [("r1", "north", "air", "day", 10, date(2026, 7, 1))]}
    shifted = {"table": "lab.shifted", "column": "level", "aggregation": "avg"}
    planned, _ = answered(
        spec(
            {**shifted, "label": "mean level"},
            {**shifted, "label": "site and kind mean", "overall": {"within": [0, 1]}},
            dimensions=[
                {"table": "lab.shifted", "column": c, "label": c} for c in ("site", "kind", "shift")
            ],
            period=JULY,
        ),
        known,
        rows,
    )
    [said] = [n for n in planned.notes if n.code.startswith("measure.overall")]
    assert (said.code, said.params) == (
        "measure.overall_within",
        {"measure": "site and kind mean", "within": "site, kind"},
    )
    beside = next(n for n in walk(planned.plan) if isinstance(n, Beside))
    assert describe(beside)["on"] == list(beside.on) and len(beside.on) == 2
