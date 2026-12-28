"""A figure beside the same figure over every row of the question, or over each group of
some of its dimensions (definition table measure.overall, D35): counted afresh over the
question's rows (never from the groups' figures, which an average or a distinct count does
not add up from), each figure's own conditions within them, set beside each group by its
keys (a group of no value meets the figures of no value), and compared or made into a
figure with the group's own. Compiled and run on DuckDB as Trino runs it. Synthetic data."""

import math
import sys
from collections import Counter
from dataclasses import replace
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

import pytest
import sqlglot
from sqlglot import exp

from core.query.plan import PlanRefusal, answer_rows, compile_plan
from core.query.plan.check import check_beside, check_i2, check_plan
from core.query.plan.errors import PlanBug, Unsupported
from core.query.plan.lower import lower
from core.query.plan.nodes import Aggregate, Beside, Filter, walk
from core.query.plan.resolve import resolve
from core.query.spec import QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import differ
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
    # Every group kept, its site's figure set beside it by name (a group of no site's too),
    # on an equality Trino hashes the join by and IS NOT DISTINCT FROM (same_keys).
    assert 'q0."m0", o0."m1" AS "m1" FROM' in planned.sql
    assert ") AS q0 LEFT JOIN (SELECT" in planned.sql
    assert (
        ") AS o0 ON COALESCE(q0.\"d0\", '') = COALESCE(o0.\"d0\", '') "
        'AND q0."d0" IS NOT DISTINCT FROM o0."d0")'
    ) in planned.sql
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


def _air_beside_every_reading_of_july() -> QuerySpec:
    return spec(
        _count("air readings", overall={}, filters=[_air()]),
        _count("every reading", overall={}),
        dimensions=[SITE],
        period=JULY,
    )


def test_figures_over_every_row_alone_stand_beside_every_group_of_the_period():
    """With no figure of the groups' own the groups are those of the rows the question reads:
    every site of July, one whose rows are of another kind too, beside the July readings of
    the air alone and of every kind; and each site's own beside each kind of it."""
    every = _air_beside_every_reading_of_july()
    assert answered(every)[1] == [("north", 3, 5), ("south", 3, 5), (None, 3, 5)]
    assert differ(KNOWN, every, ROWS).kind == "match"
    of_site = spec(_count("the site's", overall={"within": [0]}), dimensions=[SITE, KIND])
    july = of_site.model_copy(update={"period": every.period})
    assert answered(july)[1] == [
        ("north", "air", 3),
        ("north", "soil", 3),
        ("south", "air", 1),
        (None, "soil", 1),
    ]
    assert ("south", "soil", 2) in answered(of_site)[1]  # of June too, with no period
    assert differ(KNOWN, july, ROWS).kind == differ(KNOWN, of_site, ROWS).kind == "match"


def test_the_groups_of_figures_over_every_row_alone_are_of_the_figures_own_date():
    """The groups hold no figure to say the date by, and the period is still held to that of
    the figures beside them: on another date of the rows it is no plan of the question."""
    planned = compile_plan(KNOWN, _air_beside_every_reading_of_july(), today_is=T)
    groups = next(n for n in walk(planned.plan) if isinstance(n, Aggregate) and not n.measures)
    check_i2(groups, planned.bound)
    held = next(n for n in walk(groups) if isinstance(n, Filter) and n.source == {"period"})
    other = replace(held.predicate.column, name="logged_on")
    period = replace(held, predicate=replace(held.predicate, column=other))
    with pytest.raises(PlanBug, match=r"bug\.period_column.*logged_on"):
        check_i2(replace(groups, input=period), planned.bound)


def _count(label: str, **extra) -> dict:
    return {"table": "lab.readings", "aggregation": "count", "label": label, **extra}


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
    with pytest.raises(PlanBug) as error:
        check_plan(narrower, bound)  # asked of every plan, before its scans are shared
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


MONTH = {"table": "lab.readings", "column": "taken_on", "label": "month", "time_grain": "month"}


def made(op: str, **more) -> dict:
    return {"label": op, "derive": {"op": op, "of": 0, **more}}


@pytest.mark.parametrize(
    ("figure", "worth"),
    [
        (made("previous"), 50.0),
        (made("change_rate"), -0.24),
        (made("moving_average", periods=2), 44.0),
    ],
    ids=lambda x: x["label"] if isinstance(x, dict) else "",
)
def test_a_month_beside_every_row_of_the_period_and_the_month_before_it(figure, worth):
    asked = spec(mean(), mean("overall mean", overall={}), figure, dimensions=[MONTH], period=JULY)
    planned, got = answered(asked)
    # July's rows: 190 over five. The month before is June's one row of 50: read in one scan with
    # July's for the figure made of both, and no row of the period every row is of.
    [(month, own, whole, read)] = got
    assert (str(month)[:10], own, whole, round(read, 10)) == ("2026-07-01", 38.0, 38.0, worth)
    assert planned.sql.count('"lab"."readings"') == 2
    assert differ(KNOWN, asked, ROWS).kind == "match"


def test_a_month_s_site_beside_the_site_s_every_row_and_its_month_before():
    beside = mean("site mean", overall={"within": [0]})
    asked = spec(mean(), beside, made("previous"), dimensions=[SITE, MONTH], period=JULY)
    _, got = answered(asked)
    # South's one row of June is the month before its July; north's and no site's months had none.
    assert [(site, own, whole, before) for site, _, own, whole, before in got] == [
        ("north", 40.0, 40.0, None), ("south", 40.0, 40.0, 50.0), (None, 30.0, 30.0, None),
    ]  # fmt: skip
    assert differ(KNOWN, asked, ROWS).kind == "match"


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


# The figures beside joined by their keys (lower_nodes.same_keys): a key of each type a
# group key is written in (single._key_outputs, from the column's knowledge type), the
# zero a key of no value stands at in the equality Trino hashes the join on, and whether
# a NaN stands there too (NaN = NaN is false on Trino).
KEY_ZEROS = {
    "string": ("''", False),
    "bigint": ("CAST(0 AS BIGINT)", False),
    "int": ("CAST(0 AS INTEGER)", False),
    "smallint": ("CAST(0 AS SMALLINT)", False),
    "tinyint": ("CAST(0 AS TINYINT)", False),
    "decimal(10,2)": ("CAST(0 AS DECIMAL(10, 2))", False),
    "double": ("CAST(0 AS DOUBLE)", True),
    "float": ("CAST(0 AS REAL)", True),
    "date": ("CAST('1970-01-01' AS DATE)", False),
    "timestamp": ("CAST('1970-01-01' AS TIMESTAMP)", False),
    "time": ("CAST('00:00:00' AS TIME)", False),
    "boolean": ("FALSE", False),
}
# Of each, the sites rows are of: of no value, the zero, others (a DOUBLE's and a REAL's
# NaN, both zeros and both infinities; a DECIMAL written in two scales).
NAN, INF = float("nan"), float("inf")
SITES = {
    "string": [None, "", "∅", "north"],
    "bigint": [None, 0, -1, 9223372036854775807],
    "int": [None, 0, -1, 7],
    "smallint": [None, 0, -1, 7],
    "tinyint": [None, 0, -1, 7],
    "decimal(10,2)": [None, Decimal("0.00"), Decimal("-1.25"), Decimal("1.50"), Decimal("1.5")],
    "double": [None, 0.0, -0.0, NAN, INF, -INF, 1.5],
    "float": [None, 0.0, -0.0, NAN, INF, -INF, 1.5],
    "date": [None, date(1970, 1, 1), date(2026, 7, 1)],
    "timestamp": [None, datetime(1970, 1, 1), datetime(2026, 7, 1, 10, 0, 0, 123000)],
    "time": [None, time(0, 0), time(10, 0, 0, 123000), time(10, 0, 0, 124000)],
    "boolean": [None, False, True],
}
TAKEN = {**JULY, "column": {"table": "lab.readings", "column": "taken_on"}}


def _sited(kind: str):
    """READINGS with its site of the knowledge type `kind`."""
    return snapshot(
        [
            table(
                "lab.readings",
                [
                    column("reading_id", "string", "identifier"),
                    column("site", kind, "code"),
                    column("kind", "string", "code", values=["air", "soil"]),
                    column("level", "bigint", "measure"),
                    column("taken_on", "date", "time"),
                ],
                key_columns=["reading_id"],
                key_verified=True,
            )
        ]
    )


def _site_readings() -> QuerySpec:
    return spec(
        {"table": "lab.readings", "aggregation": "count", "label": "readings"},
        {
            "table": "lab.readings",
            "aggregation": "count",
            "label": "site readings",
            "overall": {"within": [0]},
        },
        dimensions=[SITE, KIND],
        period=TAKEN,
    )


def _met_on(sql: str) -> str:
    """The condition the figures beside are joined on."""
    [join] = [j for j in sqlglot.parse_one(sql, read="trino").find_all(exp.Join) if j.side]
    assert join.side == "LEFT"
    return join.args["on"].sql("trino")


@pytest.mark.parametrize("kind", sorted(KEY_ZEROS))
def test_each_key_type_is_met_on_an_equality_beside_is_not_distinct_from(kind):
    """Trino hashes a join on an equality alone (on IS NOT DISTINCT FROM alone it compares
    every pair of rows): beside it, the two sites equal with a site of no value at its
    type's zero, a NaN too; IS NOT DISTINCT FROM keeps the rows met its own (conformance
    beside.*, recorded on Athena)."""
    zero, floating = KEY_ZEROS[kind]

    def at_zero(alias: str) -> str:
        key = f'{alias}."d0"'
        if floating:
            key = f"CASE WHEN NOT IS_NAN({key}) THEN {key} END"
        return f"COALESCE({key}, {zero})"

    planned = compile_plan(_sited(kind), _site_readings(), today_is=T)
    assert _met_on(planned.sql) == (
        f'{at_zero("q0")} = {at_zero("o0")} AND q0."d0" IS NOT DISTINCT FROM o0."d0"'
    )


def test_a_key_of_a_type_of_no_zero_is_met_by_is_not_distinct_from_alone():
    """An ARRAY's `=` is NULL of a NULL element: no equality of two is true of every two
    not distinct, so none is beside it."""
    planned = compile_plan(_sited("array<string>"), _site_readings(), today_is=T)
    assert _met_on(planned.sql) == 'q0."d0" IS NOT DISTINCT FROM o0."d0"'


def _alike(value):
    """A site as GROUP BY and IS NOT DISTINCT FROM hold it: NaN alike, -0 as 0, a DECIMAL
    as its number."""
    if isinstance(value, float):
        return "NaN" if math.isnan(value) else value + 0.0
    return float(value) if isinstance(value, Decimal) else value


@pytest.mark.parametrize("kind", sorted(SITES))
def test_each_group_meets_its_own_site_s_figure_whatever_the_site_s_type(kind):
    """A group of no site beside the rows of no site, never those of the zero its join's
    equality puts it at; a NaN beside the NaN's, -0 beside 0's; each site's groups (two
    kinds, one of them of many rows) beside every row of their site. Run on DuckDB, where
    NaN = NaN is true (Trino holds it false: conformance beside.double, on Athena)."""
    rows, of_site, of_group = [], Counter(), Counter()
    for n, site in enumerate(SITES[kind]):
        for m in range(n + 2):
            kind_of = "soil" if m == 0 else "air"
            rows.append((f"r{n}-{m}", site, kind_of, m, date(2026, 7, 1 + m)))
            of_site[_alike(site)] += 1
            of_group[(_alike(site), kind_of)] += 1
    _, got = answered(_site_readings(), _sited(kind), {"lab.readings": rows})
    assert Counter((_alike(s), k, a, b) for s, k, a, b in got) == Counter(
        (s, k, n, of_site[s]) for (s, k), n in of_group.items()
    )


def test_two_keys_partly_of_no_value_each_meet_their_own_group_s_figure():
    """Within a site and a kind (a BIGINT and a text), either of no value, both, neither or
    at its zero: each group beside the rows of its own site and kind alone."""
    known = snapshot(
        [
            table(
                "lab.shifted",
                [
                    column("reading_id", "string", "identifier"),
                    column("site", "bigint", "code"),
                    column("kind", "string", "code", values=["air", "soil"]),
                    column("shift", "string", "code", values=["day", "night"]),
                    column("level", "bigint", "measure"),
                    column("taken_on", "date", "time"),
                ],
                key_columns=["reading_id"],
                key_verified=True,
            )
        ]
    )
    keys = [
        (None, "", "day"),
        (None, "", "night"),
        (0, None, "day"),
        (None, None, "day"),
        (None, None, "night"),
        (None, None, "night"),
        (0, "", "day"),
        (7, "air", "day"),
        (7, "air", "night"),
    ]
    rows = {"lab.shifted": [(f"r{i}", *k, i, date(2026, 7, 1 + i)) for i, k in enumerate(keys)]}
    counted = {"table": "lab.shifted", "aggregation": "count"}
    _, got = answered(
        spec(
            {**counted, "label": "readings"},
            {**counted, "label": "site and kind readings", "overall": {"within": [0, 1]}},
            dimensions=[
                {"table": "lab.shifted", "column": c, "label": c} for c in ("site", "kind", "shift")
            ],
            period=JULY,
        ),
        known,
        rows,
    )
    assert got == sorted(
        [
            (None, "", "day", 1, 2),
            (None, "", "night", 1, 2),
            (0, None, "day", 1, 1),
            (None, None, "day", 1, 3),
            (None, None, "night", 2, 3),
            (0, "", "day", 1, 1),
            (7, "air", "day", 1, 2),
            (7, "air", "night", 1, 2),
        ],
        key=repr,
    )
