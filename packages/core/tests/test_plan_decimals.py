"""Figures shown in the decimal places the question asks, through the plan compiler
(definition table measure.decimals): rounded where the answer shows them and nowhere
below, half away from zero as the decimal they stand for (a DOUBLE as the decimal its 15
significant digits write: 0.285, held as 0.28499999999999998, rounds to 0.29, 0.125 to
0.13; a DECIMAL exactly), a share at its percentage's places; ordered, cut, compared and
derived from by the value before. Run on DuckDB as Trino runs it and held to the
interpreter's."""

import sys
from dataclasses import fields, replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.check import check_decimals, project_of
from core.query.plan.decimals import shown_rounded
from core.query.plan.errors import PlanBug, Unsupported
from core.query.plan.lower import lower
from core.query.plan.nodes import Part, Project, walk
from core.query.plan.resolve import resolve
from core.query.plan.single import plan_single
from core.query.spec import (
    ColumnRef,
    Condition,
    Derived,
    Dimension,
    InnerQuery,
    Measure,
    MeasureCompare,
    Period,
    QuerySpec,
    Sort,
    Top,
)
from core.query.told_parts import said, spec_unheld, told_with
from core.sqltree import render

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import compare
from oracle.interpreter import Undefined, held_rounded, interpret
from test_plan_resolve import SHOP, T
from test_query_semantics import _plain, _ran, loaded

# The orders' month, by the day ordered (no period reads the newest partition alone).
JULY = Period(
    start=date(2026, 7, 1),
    end=date(2026, 7, 31),
    column=ColumnRef(table="dw.orders", column="ordered_on"),
)
USER = Dimension(table="dw.orders", column="user_id", label="사용자")
DAY = Dimension(table="dw.orders", column="ordered_on", label="일", time_grain="day")


def _orders(*placed: tuple[str, float | Decimal]) -> dict[str, list[tuple]]:
    """An order of each (user, amount), one a day from 7/1, none cancelled."""
    orders = [
        (f"202607{i + 1:02d}", date(2026, 7, i + 1), None, user, "OK", amount)
        for i, (user, amount) in enumerate(placed)
    ]
    return {"dw.orders": orders, "dw.users": [], "dw.guilds": [], "dw.logs": [], "dw.daily": []}


ROWS = _orders(("u1", 0.285), ("u2", 0.125), ("u3", 2.675), ("u4", 1.005))


def _asked(**fields) -> QuerySpec:
    return QuerySpec(answerable=True, period=JULY, **fields)


def _average(**extra) -> Measure:
    return Measure(table="dw.orders", aggregation="avg", column="amt", label="평균", **extra)


def _total(**extra) -> Measure:
    return Measure(table="dw.orders", aggregation="sum", column="amt", label="합", **extra)


def _answer(spec: QuerySpec, rows: dict[str, list[tuple]], knowledge=SHOP) -> list[tuple]:
    """The compiled answer on DuckDB, held to the interpreter's."""
    c = compile_plan(knowledge, spec, today_is=T)
    # The answer's own columns, as the engine gives them (a DECIMAL as a Decimal).
    got = [r[: len(r) - len(c.carried)] for r in _ran(loaded(knowledge, rows), c.sql)]
    assert compare(interpret(knowledge, spec, rows), got) is None, got
    return [tuple(_plain(v) for v in r) for r in got]


def test_a_double_is_shown_rounded_as_the_decimal_it_stands_for():
    """A DOUBLE is rounded half away from zero as the decimal its 15 significant digits
    write (exact_numbers.decimal_round, as a model's SQL is rounded): 0.285 and 1.005, held
    a little below their halves, are 0.29 and 1.01, never the 0.28 and 1.0 the engine's
    ROUND of the double gives (ROUND(0.285, 2) is 0.28 on Athena: tests/conformance/
    trino.json round.double_binary, round.double_as_decimal.*); 2.675 is 2.68, and 0.125,
    held exactly, 0.13, never the even 0.12 Python's round gives."""
    spec = _asked(measures=[_average(decimals=2)], dimensions=[USER])
    assert sorted(_answer(spec, ROWS)) == [("u1", 0.29), ("u2", 0.13), ("u3", 2.68), ("u4", 1.01)]
    assert round(0.125, 2) == 0.12 and held_rounded(0.125, 2) == 0.13
    assert round(0.285, 2) == 0.28 and held_rounded(0.285, 2) == 0.29
    c = compile_plan(SHOP, spec, today_is=T)
    assert "CAST(CAST(FORMAT('%.14e', r0.\"m0\") AS DECIMAL(38, 2)) AS DOUBLE)" in c.sql
    assert "m0 DOUBLE round 2" in c.explain
    # Asked in no places, the figure is the value as it is.
    plain = _asked(measures=[_average()], dimensions=[USER])
    assert "ROUND" not in compile_plan(SHOP, plain, today_is=T).sql
    assert sorted(_answer(plain, ROWS))[0] == ("u1", 0.285)


def test_an_average_computed_below_its_half_is_rounded_as_the_decimal_it_stands_for():
    """12872.06 and 12872.07 average 12872.065, computed as 12872.064999999999: 12872.07,
    where the engine's ROUND of the double gives 12872.06 (2026-12-09 BIRD measure of
    measure.decimals: figures asked to two places shown one hundredth low); 34.0 and
    34.01, computed as 34.004999999999995, 34.01. A value of more digits than a double
    holds at two places (1e20) is as the engine rounds it."""
    rows = _orders(("u1", 12872.06), ("u1", 12872.07), ("u2", 34.0), ("u2", 34.01), ("u3", 1e20))
    spec = _asked(measures=[_average(decimals=2)], dimensions=[USER])
    assert sorted(_answer(spec, rows)) == [("u1", 12872.07), ("u2", 34.01), ("u3", 1e20)]
    assert (12872.06 + 12872.07) / 2 == 12872.064999999999


def test_a_half_is_rounded_away_from_zero_on_either_side_and_a_whole_number_is_as_it_is():
    rows = _orders(("u1", 2.5), ("u2", -2.5), ("u3", 0.5), ("u4", -0.5))
    count = Measure(table="dw.orders", aggregation="count", label="건수", decimals=1)
    spec = _asked(measures=[_total(decimals=0), count], dimensions=[USER])
    assert sorted(_answer(spec, rows)) == [
        ("u1", 3.0, 1),
        ("u2", -3.0, 1),
        ("u3", 1.0, 1),
        ("u4", -1.0, 1),
    ]


def test_a_decimal_is_rounded_exactly():
    """A DECIMAL holds 0.285 itself and is rounded exactly (ROUND of the DECIMAL): 0.29."""
    exact = SHOP.model_copy(deep=True)
    orders = next(t for t in exact.tables if t.id == "dw.orders")
    next(c for c in orders.columns if c.name == "amt").type = "decimal(10,3)"
    rows = _orders(("u1", Decimal("0.285")), ("u2", Decimal("1.005")), ("u3", Decimal("-2.675")))
    spec = _asked(measures=[_total(decimals=2)], dimensions=[USER])
    assert sorted(_answer(spec, rows, exact)) == [("u1", 0.29), ("u2", 1.01), ("u3", -2.68)]


def test_a_share_is_rounded_at_its_percentage_s_places_and_a_number_at_its_own():
    """ "Each user's share of the amount, as a percentage to one decimal place": a share is
    shown as a percentage (readings.py), 1.04 of 3.1 as 33.5% (0.335); the amount beside
    it to one place of its own."""
    rows = _orders(("u1", 1.04), ("u2", 2.06))
    share = Measure(label="비중", derive=Derived(op="share", of=0), decimals=1)
    spec = _asked(measures=[_total(decimals=1), share], dimensions=[USER])
    assert sorted(_answer(spec, rows)) == [("u1", 1.0, 0.335), ("u2", 2.1, 0.665)]
    explained = compile_plan(SHOP, spec, today_is=T).explain
    assert "m0 DOUBLE round 1" in explained and "m1 DOUBLE round 3" in explained


def test_a_ratio_of_some_subjects_to_all_of_them_is_a_share_and_one_per_subject_a_number():
    """Of three payers two paid above 1.5: 66.7% to one place (0.667). The amount per
    payer, 6.2 over 3, is a number: 2.1."""
    payers = Measure(
        table="dw.orders", aggregation="count_distinct", column="user_id", label="결제자"
    )
    above = Condition(table="dw.orders", column="amt", op=">", value="1.5")
    big = payers.model_copy(update={"label": "큰 결제자", "filters": [above]})
    some = Measure(label="큰 결제자 비율", derive=Derived(op="ratio", of=1, other=0), decimals=1)
    per = Measure(label="결제자당", derive=Derived(op="ratio", of=2, other=0), decimals=1)
    rows = _orders(("u1", 1.0), ("u2", 2.0), ("u3", 3.2))
    spec = _asked(measures=[payers, big, _total(), some, per])
    assert _answer(spec, rows) == [(3, 2, 6.2, 0.667, 2.1)]


def test_a_place_read_as_a_fraction_of_the_rows_is_rounded_at_its_percentage_s_places():
    rows = _orders(("u1", 1.0), ("u2", 2.0), ("u3", 3.0), ("u4", 4.0))
    place = Measure(
        label="백분위", derive=Derived(op="percent_rank", of=0, lowest=True), decimals=0
    )
    spec = _asked(measures=[_total(), place], dimensions=[USER])
    assert sorted(_answer(spec, rows)) == [
        ("u1", 1.0, 0.0),
        ("u2", 2.0, 0.33),
        ("u3", 3.0, 0.67),
        ("u4", 4.0, 1.0),
    ]


def test_the_rows_are_ordered_and_cut_by_the_value_before_it_is_rounded():
    """u2's 2.004 and u1's 2.001 are both 2.0 shown: the first by the value is u2, which a
    tie of the rounded values would put after u1 (a tie goes by the breakdown)."""
    rows = _orders(("u1", 2.001), ("u2", 2.004), ("u3", 1.0))
    average = _average(decimals=2)
    first = _asked(measures=[average], dimensions=[USER], top=Top(n=1))
    assert _answer(first, rows) == [("u2", 2.0)]
    ordered = _asked(measures=[average], dimensions=[USER], sort=Sort(measure=0))
    assert _answer(ordered, rows) == [("u2", 2.0), ("u1", 2.0), ("u3", 1.0)]
    # The order is the value's, read under the rounded outputs, never their names.
    sql = compile_plan(SHOP, ordered, today_is=T).sql
    assert sql.endswith('AS r0 ORDER BY r0."m0" DESC, r0."d0" ASC LIMIT 1001')


def test_a_figure_made_of_a_rounded_one_and_a_comparison_of_it_read_the_value_before():
    """u1's two orders of 1.4 are 2.8, shown 3: 1.4 an order (never 1.5), and not above
    2.9."""
    rows = _orders(("u1", 1.4), ("u1", 1.4), ("u2", 3.0))
    count = Measure(table="dw.orders", aggregation="count", label="건수")
    per = Measure(label="건당", derive=Derived(op="ratio", of=0, other=1))
    spec = _asked(measures=[_total(decimals=0), count, per], dimensions=[USER])
    assert sorted(_answer(spec, rows)) == [("u1", 3.0, 2, 1.4), ("u2", 3.0, 1, 3.0)]
    above = MeasureCompare(measure=0, op=">", value=2.9)
    compared = _asked(measures=[_total(decimals=0)], dimensions=[USER], compare=[above])
    assert _answer(compared, rows) == [("u2", 3.0)]


def test_a_series_cut_to_its_newest_buckets_shows_its_figures_rounded():
    spec = _asked(measures=[_average(decimals=2)], dimensions=[DAY])
    got = _answer(spec, ROWS)
    assert got[:4] == [
        (date(2026, 7, 1), 0.29),
        (date(2026, 7, 2), 0.13),
        (date(2026, 7, 3), 2.68),
        (date(2026, 7, 4), 1.01),
    ]
    # Rounded in the rows the series is cut from, by its days.
    assert "kept_at" in compile_plan(SHOP, spec, today_is=T).sql


def test_a_series_cut_by_a_figure_rounded_is_a_plan_bug():
    """A series is cut by its buckets, and its figures are rounded in the rows it cuts: a
    bucket shown rounded would cut it by the rounded value, a plan bug."""
    spec = _asked(measures=[_average(decimals=2)], dimensions=[DAY])
    plan = shown_rounded(SHOP, spec, plan_single(resolve(SHOP, spec, today=T)))
    with pytest.raises(PlanBug) as cut:
        lower(_swapped(plan, project_of(plan), _marked(project_of(plan), "dimension")))
    assert cut.value.code == "bug.node"
    assert cut.value.params == {"node": "Sort", "detail": "a series is cut by a figure rounded"}


def test_ranges_in_their_order_show_their_figures_rounded():
    """A breakdown of ranges is in the ranges' order (dim.bins), each range's place read
    under the rounded figures, never the labels' text order ('2~10' before '< 2'): 0.25
    is 0.3, 2.25 and 9 are 5.6, 10 and 12.5 are 11.3."""
    rows = _orders(("u1", 0.25), ("u1", 2.25), ("u1", 9.0), ("u1", 10.0), ("u1", 12.5))
    ranges = Dimension(table="dw.orders", column="amt", label="금액대", bins=[2.0, 10.0])
    spec = _asked(measures=[_average(decimals=1)], dimensions=[ranges])
    assert _answer(spec, rows) == [("< 2", 0.3), ("2~10", 5.6), ("≥ 10", 11.3)]
    assert "ORDER BY CASE" in compile_plan(SHOP, spec, today_is=T).sql


def test_an_outer_figure_over_an_inner_query_is_rounded():
    """Each user's amount, then their average: 5 over 3 users is 1.67."""
    inner = InnerQuery(measures=[_total()], dimensions=[USER], period=JULY)
    outer = Measure(table="over", aggregation="avg", column="m0", label="평균", decimals=2)
    rows = _orders(("u1", 1.0), ("u2", 2.0), ("u3", 2.0))
    assert _answer(QuerySpec(answerable=True, over=inner, measures=[outer]), rows) == [(1.67,)]


def decimals_refused() -> list[tuple[QuerySpec, object]]:
    """(spec, knowledge) each refused as the plan's (test_plan_check's every code)."""
    inner = InnerQuery(measures=[_total(decimals=2)], dimensions=[USER], period=JULY)
    over = Measure(table="over", aggregation="avg", column="m0", label="평균")

    def text(**fields) -> Measure:
        return Measure(table="dw.orders", label="값", decimals=1, **fields)

    latest = Measure(table="dw.orders", aggregation="max", column="status", label="상태")
    before = Measure(label="직전", derive=Derived(op="previous", of=0), decimals=1)
    logins = Measure(table="dw.logs", aggregation="count", label="로그")
    count = Measure(table="dw.orders", aggregation="count", label="건수")
    branch = {"when": {"figure": {"measure": 0, "op": ">", "value": 1}}, "label": "많음"}
    labelled = Measure.model_validate(
        {"label": "구분", "labels": {"branches": [branch]}, "decimals": 0}
    )
    return [
        # An inner figure is read again by the outer question, never shown.
        (QuerySpec(answerable=True, over=inner, measures=[over]), SHOP),
        # A text, a day or a time is shown as it is: places are a number's.
        (_asked(measures=[text(aggregation="list", column="user_id")]), SHOP),
        (_asked(measures=[text(aggregation="max", column="status")], dimensions=[USER]), SHOP),
        (_asked(measures=[text(aggregation="first", column="user_id", by="ordered_on")]), SHOP),
        (_asked(measures=[text(aggregation="max", column="ordered_on")]), SHOP),
        # The bucket before a text's is a text too, beside another table's figures as well
        # (the whole spec reads it, not a part).
        (_asked(measures=[latest, before], dimensions=[DAY]), SHOP),
        (_asked(measures=[latest, logins, before], dimensions=[DAY]), SHOP),
        # A label has no places, 0 none either.
        (_asked(measures=[count, labelled], dimensions=[USER]), SHOP),
    ]


def test_places_on_a_figure_the_answer_does_not_show_as_a_number_are_refused_naming_it():
    found = []
    for s, known in decimals_refused():
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(known, s, today_is=T)
        with pytest.raises(Undefined) as undefined:
            interpret(known, s, ROWS)
        assert undefined.value.code == refused.value.code
        found.append((refused.value.code, refused.value.params))
    assert found == [
        ("decimals.unshown", {"measure": "합"}),
        ("decimals.not_number", {"measure": "값", "kind": "list"}),
        ("decimals.not_number", {"measure": "값", "kind": "string"}),
        ("decimals.not_number", {"measure": "값", "kind": "string"}),
        ("decimals.not_number", {"measure": "값", "kind": "date"}),
        ("decimals.not_number", {"measure": "직전", "kind": "string"}),
        ("decimals.not_number", {"measure": "직전", "kind": "string"}),
        ("labels.fields", {"label": "구분", "fields": "decimals"}),
    ]


def _swapped(node: Part, old: Part, new: Part) -> Part:
    """`node` with `old`, wherever it is, as `new`."""
    if node is old:
        return new
    changes = {}
    for f in fields(node):
        value = getattr(node, f.name)
        if isinstance(value, Part):
            changes[f.name] = _swapped(value, old, new)
        elif isinstance(value, tuple) and any(isinstance(v, Part) for v in value):
            changes[f.name] = tuple(
                _swapped(v, old, new) if isinstance(v, Part) else v for v in value
            )
    return replace(node, **changes) if changes else node


def _marked(project: Project, role: str) -> Project:
    outputs = tuple(replace(o, decimals=2) if o.role == role else o for o in project.outputs)
    return replace(project, outputs=outputs)


def test_a_figure_is_rounded_only_on_the_answer_s_own_outputs():
    """The order, the cut and the figures made of a figure read its value before: places on
    any output but the answer's own figures are a plan bug."""
    inner = InnerQuery(measures=[_total()], dimensions=[USER], period=JULY)
    outer = Measure(table="over", aggregation="avg", column="m0", label="평균")
    plan = plan_single(
        resolve(SHOP, QuerySpec(answerable=True, over=inner, measures=[outer]), today=T)
    )
    shown, below = [n for n in walk(plan) if isinstance(n, Project)][:2]
    check_decimals(_swapped(plan, shown, _marked(shown, "measure")))
    with pytest.raises(PlanBug) as inside:
        check_decimals(_swapped(plan, below, _marked(below, "measure")))
    assert inside.value.code == "bug.node" and "m0 rounded where it is not shown" in str(
        inside.value.params
    )
    keyed = plan_single(resolve(SHOP, _asked(measures=[_average()], dimensions=[USER]), today=T))
    with pytest.raises(PlanBug):
        check_decimals(_swapped(keyed, project_of(keyed), _marked(project_of(keyed), "dimension")))


def test_rows_in_no_order_are_rounded_as_they_are():
    """The answer's own figures lowered with no order above them (a part read alone)."""
    spec = _asked(measures=[_average(decimals=1)], dimensions=[USER])
    plan = shown_rounded(SHOP, spec, plan_single(resolve(SHOP, spec, today=T)))
    sql = render(lower(project_of(plan)).tree)
    assert "CAST(CAST(FORMAT('%.14e', r0.\"m0\") AS DECIMAL(38, 1)) AS DOUBLE)" in sql
    assert "ORDER BY" not in sql


def test_places_asked_of_a_figure_no_output_shows_are_unplanned():
    """A plan whose rows the answer shows are no projection of its own figures (none is
    planned yet) is refused, never shown unrounded."""
    spec = _asked(measures=[_average(decimals=1)], dimensions=[USER])
    plan = plan_single(resolve(SHOP, spec, today=T))
    unshown = replace(
        project_of(plan), outputs=tuple(o for o in project_of(plan).outputs if o.name != "m0")
    )
    for unrounded in (_swapped(plan, project_of(plan), unshown), project_of(plan).input):
        with pytest.raises(Unsupported) as refused:
            shown_rounded(SHOP, spec, unrounded)
        assert refused.value.code == "plan.unplanned"
        assert refused.value.params == {"field": "measures[0].decimals"}


def test_a_told_number_of_places_is_held_once_the_figure_asks_them():
    """ "Show the average to 3 decimal places": the person's 3 is held by the spec asking
    the figure in 3 places, and said missing by one that does not (told.number_unheld, the
    answer handed off before measure.decimals: 2026-12-08 QS loss)."""
    told = [{"term": "평균", "meaning": "Show the average to 3 decimal places."}]
    rounded = _asked(measures=[_average(decimals=3)], dimensions=[USER])
    plain = _asked(measures=[_average()], dimensions=[USER])
    with told_with(told):
        assert spec_unheld(SHOP, rounded) == []
        assert [u.missing for u in spec_unheld(SHOP, plain)] == ["3"]
        held = said(SHOP, compile_plan(SHOP, rounded, today_is=T).sql, spec=rounded)
        assert not [n for n in held if n.code.startswith("told.")]
        unheld = said(SHOP, compile_plan(SHOP, plain, today_is=T).sql, spec=plain)
        assert [n.params["number"] for n in unheld if n.code == "told.number_unheld"] == ["3"]


@pytest.mark.parametrize(
    ("places", "expected"), [(0, -0.21), (1, -0.208), (3, -0.20833), (6, -0.20833333)]
)
def test_two_shares_are_subtracted_before_rounding_to_points(places, expected):
    from core.query.readings import spec_readings

    def orders(user, paid):
        filters = [Condition(table="dw.orders", column="user_id", op="=", value=user)]
        if paid:
            filters.append(Condition(table="dw.orders", column="amt", op=">", value="0"))
        return Measure(
            table="dw.orders", aggregation="count", label=f"{user} {paid}", filters=filters
        )

    rows = _orders(("u1", 1.0), ("u2", 1.0), *[("u1", 0.0)] * 2, *[("u2", 0.0)] * 7)
    measures = [
        orders("u1", False),
        orders("u1", True),
        orders("u2", False),
        orders("u2", True),
        Measure(label="first", derive=Derived(op="ratio", of=1, other=0), decimals=0),
        Measure(label="second", derive=Derived(op="ratio", of=3, other=2), decimals=1),
        Measure(label="gap", derive=Derived(op="difference", of=5, other=4), decimals=places),
    ]
    spec = _asked(measures=measures)
    assert spec_readings(SHOP, spec, ["gap", "first", "second"]) == [
        "percentage_points",
        "percent",
        "percent",
    ]
    # 12.5% minus 33 1/3%, not 12.5 minus 33.
    got = _ran(loaded(SHOP, rows), compile_plan(SHOP, spec, today_is=T).sql)
    assert compare(interpret(SHOP, spec, rows), got) is None
    assert got[0][:7] == (3, 1, 8, 1, 0.33, 0.125, expected)
    assert spec_readings(SHOP, spec, ["unrelated"]) == ["number"]
    for op, other, unit in [
        ("change_rate", 4, "percent"),
        ("difference", 0, "number"),
        ("difference", 6, "number"),
    ]:
        last = Measure(label="gap", derive=Derived(op=op, of=5, other=other), decimals=places)
        assert spec_readings(SHOP, _asked(measures=[*measures[:-1], last]), ["gap"]) == [unit]
