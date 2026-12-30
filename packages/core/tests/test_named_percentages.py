"""A ratio its writer names a percentage ("(%)"): shown a hundredfold where what it divides
makes it a fraction, as it stands where its value is the percentage already or is not known
to be either (query/named_percentages.py). Synthetic."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, join, snapshot, table

from core.knowledge.model import MetricKnowledge
from core.query.named_percentages import _alone, _hundredfold, named_percent
from core.query.readings import spec_readings
from core.query.spec import (
    Case,
    CaseBranch,
    ColumnRef,
    Condition,
    Derived,
    Dimension,
    Expression,
    InnerQuery,
    Mapped,
    MappedNumber,
    Measure,
    QuerySpec,
    Rounded,
)

SHIFT = table(
    "yard.shift",
    [
        column("shift_id", "string", "identifier"),
        column("dock_id", "string", "identifier"),
        column("state", "string", "code", values=["done", "late", "void"]),
        column("uptime_pct", "double", "measure", unit="%"),
        column("score", "double", "measure"),  # its unit is not known
        column("crates", "double", "measure"),  # nor is its
        column("hours", "double", "measure", unit="hours"),
        column("open_hours", "double", "measure", unit="hours"),
        column("on_time", "int", "measure", values=["1", "0"]),
        column("tries", "int", "measure", values=["1", "2", "0"]),
    ],
    key_columns=["shift_id"],
    key_verified=True,
)
DOCK = table(
    "yard.dock",
    [
        column("dock_id", "string", "identifier"),
        column("room_hours", "double", "measure", unit="hours"),
        column("target_pct", "double", "measure", unit="percent (%)"),
    ],
    key_columns=["dock_id"],
    key_verified=True,
)


def _metric(name: str, aggregation: str, of: str | None = None, over: str | None = None):
    return MetricKnowledge(
        id=f"yard.shift.{name}",
        name=name,
        label=name,
        table="yard.shift",
        aggregation=aggregation,
        target_column=of,
        time_column=None,
        divide_by=over and f"yard.shift.{over}",
    )


KNOWN = snapshot(
    [SHIFT, DOCK],
    [join("yard.shift", "yard.dock", ("dock_id", "dock_id"))],
    metrics=[
        _metric("shifts", "count"),
        _metric("docks_used", "count_distinct", "dock_id"),
        _metric("uptime", "sum", "uptime_pct", "shifts"),
        _metric("scored", "sum", "score", "shifts"),
        _metric("worked", "sum", "hours", "open"),
        _metric("open", "sum", "open_hours"),
        _metric("per_dock", "count", None, "docks_used"),
    ],
)


def of(name: str, at: str = "yard.shift") -> Expression:
    return Expression(column=ColumnRef(table=at, column=name))


def num(value: float) -> Expression:
    return Expression(number=value)


def op(sign: str, left: Expression, right: Expression) -> Expression:
    return Expression(op=sign, left=left, right=right)


def one_when(state: str, otherwise: float = 0, one: float = 1) -> Expression:
    held = Condition(table="yard.shift", column="state", op="=", value=state)
    return Expression(
        case=Case(branches=[CaseBranch(when=held, then=num(one))], otherwise=num(otherwise))
    )


def total(number: Expression | str, at: str = "yard.shift", aggregation: str = "sum") -> Measure:
    if isinstance(number, str):
        return Measure(table=at, aggregation=aggregation, column=number, label=number)
    return Measure(table=at, aggregation=aggregation, expression=number, label="made")


def rows(at: str = "yard.shift", *held: Condition) -> Measure:
    return Measure(table=at, aggregation="count", label=f"rows of {at}", filters=list(held))


def shown(*measures: Measure, over: InnerQuery | None = None) -> str:
    """How a ratio of the first two of `measures`, named a percentage, reads."""
    made = Measure(label="Named (%)", derive=Derived(op="ratio", of=0, other=1))
    spec = QuerySpec(answerable=True, measures=[*measures, made], over=over)
    return spec_readings(KNOWN, spec, [m.label for m in spec.measures])[len(measures)]


IS = {s: Condition(table="yard.shift", column="state", op="=", value=s) for s in ("done", "late")}
NOT_VOID = Condition(table="yard.shift", column="state", op="!=", value="void")


@pytest.mark.parametrize(
    ("above", "below"),
    [
        # Two counts, whatever each counts: the rows late over those neither void, whose
        # conditions are written otherwise; the shifts over the docks.
        (rows("yard.shift", IS["late"]), rows("yard.shift", NOT_VOID)),
        (rows(), rows("yard.dock")),
        (rows(), total("dock_id", aggregation="count_distinct")),
        # Two amounts in one unit, of one table or two, and a count over an amount.
        (total("hours"), total("open_hours")),
        (total("hours"), total("room_hours", "yard.dock")),
        (total("hours", aggregation="avg"), total("open_hours", aggregation="avg")),
        (rows(), total("open_hours")),
        # One column's some over all of it, and two percentages of each other.
        (total("score").model_copy(update={"filters": [IS["done"]]}), total("score")),
        (total("uptime_pct"), total("target_pct", "yard.dock")),
        # A mean of what is 1 or 0 on each row, by a condition or by a value's reading; of
        # one column over another; weighted by what is added up below.
        (total(one_when("done")), rows()),
        (
            total(
                Expression(
                    mapped=Mapped(
                        table="yard.shift",
                        column="state",
                        numbers=[MappedNumber(value="done", number=1)],
                        otherwise=0.5,
                    )
                )
            ),
            rows(),
        ),
        (total(op("/", of("hours"), of("open_hours"))), rows()),
        (total(op("*", of("hours"), one_when("done"))), total("hours")),
        (total(op("*", op("/", of("score"), of("open_hours")), of("hours"))), total("hours")),
        # An amount of a known unit over the rows of another table, and one amount over one.
        (total("hours"), rows("yard.dock")),
        (total("crates"), total("room_hours", "yard.dock")),
        # A hundredth of an amount in no percent (cents as dollars) is an amount still.
        (total(op("*", of("hours"), num(0.01))), total("room_hours", "yard.dock")),
    ],
)
def test_a_fraction_named_a_percentage_is_shown_as_one(above, below):
    assert shown(above, below) == "percent"


@pytest.mark.parametrize(
    ("above", "below"),
    [
        # The mean of a column kept in percent, over its rows or weighted: 17.5 is 17.5%
        # (shown as 1,750% before).
        (total("uptime_pct"), rows()),
        (total(op("*", of("uptime_pct"), of("hours"))), total("hours")),
        (total(op("*", of("hours"), of("uptime_pct"))), total("hours")),
        (total("uptime_pct"), rows("yard.dock")),
        (total("uptime_pct"), total("hours")),
        (total("uptime_pct", aggregation="max"), total("hours", aggregation="max")),
        # And of one whose unit nothing says: not known to be a fraction.
        (total("score"), rows()),
        (total("score"), total("dock_id", aggregation="count_distinct")),
        (total("score"), rows("yard.dock")),
        (total(op("*", of("score"), of("hours"))), total("hours")),
        # Weighted by its rows' own number, over what another table adds up (65 as 6,500%).
        (total(op("*", of("score"), of("crates"))), total("room_hours", "yard.dock")),
        # More than one by a row's own number, and a number with no other column under it.
        (total(one_when("done", otherwise=3)), rows()),
        (total(op("/", of("score"), num(10))), rows()),
        # A percentage of each row over a column that is none, taken over the rows.
        (total(op("/", of("uptime_pct"), of("hours"))), rows()),
        # Made a hundredfold on its rows already, above the line or below it (61% as 6,104%).
        (total(op("*", of("hours"), num(100))), total("open_hours")),
        (total(op("/", of("hours"), num(0.01))), total("open_hours")),
        (total("hours"), total(op("/", of("open_hours"), num(100)))),
        (total("hours"), total(op("*", of("open_hours"), num(0.01)))),
        # A percent of each row brought to a fraction: what it is over does not say so.
        (total(op("*", op("*", of("uptime_pct"), of("hours")), num(0.01))), total("hours")),
        # A mean over a count is no part of anything.
        (total("hours", aggregation="avg"), rows("yard.dock")),
    ],
)
def test_a_percentage_already_or_not_known_is_shown_as_it_stands(above, below):
    assert shown(above, below) == "number"


@pytest.mark.parametrize(
    ("metric", "reading"),
    [("uptime", "number"), ("scored", "number"), ("worked", "percent"), ("per_dock", "percent")],
)
def test_a_metric_named_so_reads_by_what_it_divides_too(metric, reading):
    def read(label: str, over: InnerQuery | None = None, taken: Measure | None = None) -> str:
        measure = taken or Measure(metric=f"yard.shift.{metric}", label=label)
        spec = QuerySpec(answerable=True, measures=[measure], over=over)
        return spec_readings(KNOWN, spec, [label])[0]

    assert read("Named (%)") == reading
    assert read("Named") == "number"  # a ratio of two things is no part by itself
    # The mean of its monthly values is in its own unit.
    inner = InnerQuery(
        dimensions=[Dimension(table="yard.shift", column="dock_id", label="dock")],
        measures=[Measure(metric=f"yard.shift.{metric}", label="Each (%)")],
    )
    mean = Measure(table="over", column="m0", aggregation="avg", label="Mean")
    assert read("Mean", inner, mean) == reading


def cut(number: Expression) -> Expression:
    """What is left of it after its second place."""
    return Expression(rounded=Rounded(of=number, way="down", unit=0.01))


def through(name: str, number: Expression, by: Expression | None = None) -> Expression:
    return Expression.model_validate({"applied": {"name": name, "of": number, "by": by}})


def averaged(number: Expression | str, label: str = "Named (%)", **asked) -> Measure:
    return total(number, aggregation="avg").model_copy(update={"label": label, **asked})


def read(measure: Measure) -> str:
    spec = QuerySpec(answerable=True, measures=[measure])
    return spec_readings(KNOWN, spec, [measure.label])[0]


FLAGGED = Expression(
    mapped=Mapped(
        table="yard.shift",
        column="state",
        numbers=[MappedNumber(value="done", number=1), MappedNumber(value="late", number=0)],
        otherwise=0,
    )
)


@pytest.mark.parametrize("number", [one_when("done"), FLAGGED], ids=["case", "mapped"])
def test_the_average_of_ones_and_zeros_is_a_share_whatever_it_is_named(number):
    """The rate of what was done on time written as each row's 1 or 0 (2026-12-25: 0.93 shown
    in one place as 0.9 under "(%)", where 93.3 was asked)."""
    assert read(averaged(number)) == "percent"
    assert read(averaged(number, "Done on time")) == "percent"
    # Added up, they are how many: no share, named a percentage or not.
    assert read(total(number).model_copy(update={"label": "Done (%)"})) == "number"


@pytest.mark.parametrize(
    ("number", "reading"),
    [
        ("on_time", "percent"),  # a flag kept as 1 and 0
        (op("*", one_when("done"), one_when("late")), "percent"),
        (one_when("done", otherwise=0.5), "percent"),  # half of one, where it is not
        (op("/", of("hours"), of("open_hours")), "percent"),
        (cut(op("/", of("hours"), of("open_hours"))), "percent"),
        (cut(of("score")), "number"),
        # Without its sign a share is one still; its logarithm, its root and e to it are none.
        (through("abs", op("/", of("hours"), of("open_hours"))), "percent"),
        (through("abs", one_when("done")), "percent"),
        (through("abs", of("score")), "number"),
        (through("ln", op("/", of("hours"), of("open_hours"))), "number"),
        (through("exp", one_when("done")), "number"),
        (through("power", op("/", of("hours"), of("open_hours")), num(0.3)), "number"),
        (cut(op("*", one_when("done"), num(100))), "number"),
        ("tries", "number"),
        ("uptime_pct", "number"),
        ("score", "number"),
        (one_when("done", otherwise=3), "number"),
        (op("*", one_when("done"), num(100)), "number"),  # made a hundredfold already
        (op("*", one_when("done"), of("hours")), "number"),
    ],
    ids=str,
)
def test_an_average_named_a_percentage_reads_by_what_each_row_holds(number, reading):
    assert read(averaged(number)) == reading
    assert read(averaged(number, "Named")) == "number"  # of no ones and zeros by itself


def test_the_places_of_a_share_written_as_ones_and_zeros_are_its_percentage_s():
    from datetime import date

    from test_query_semantics import _plain, _ran, loaded

    from core.query.plan import compile_plan

    shifts = [("s1", "done"), ("s2", "done"), ("s3", "late")]
    row = [(s, "d1", state, 1.0, 1.0, 1.0, 1.0, 1.0, 1, 1) for s, state in shifts]
    for number, label in ((one_when("done"), "Done on time"), ("on_time", "On time (%)")):
        measure = averaged(number, label, decimals=1)
        spec = QuerySpec(answerable=True, measures=[measure])
        compiled = compile_plan(KNOWN, spec, today_is=date(2026, 9, 27), question="done")
        [(value,)] = _ran(loaded(KNOWN, {"yard.shift": row}), compiled.sql)
        assert _plain(value) == (0.667 if number != "on_time" else 1.0)


def test_figures_of_an_inner_query_and_figures_put_together_read_as_what_they_add_up():
    inner = InnerQuery(
        dimensions=[Dimension(table="yard.shift", column="dock_id", label="dock")],
        measures=[total("hours"), total("open_hours"), total("uptime_pct"), rows()],
    )

    def outer(at: int, aggregation: str = "sum") -> Measure:
        return Measure(table="over", column=f"m{at}", aggregation=aggregation, label=f"o{at}")

    assert shown(outer(0), outer(1), over=inner) == "percent"
    assert shown(outer(2), outer(1), over=inner) == "number"
    assert shown(outer(2), outer(3), over=inner) == "number"  # percentages over their rows
    assert shown(outer(3), outer(1), over=inner) == "percent"
    # Of an inner mean: no amount to be a part of.
    means = inner.model_copy(update={"measures": [total("hours", aggregation="avg"), rows()]})
    assert shown(outer(0), outer(1), over=means) == "number"

    def put_together(op_: str, *measures: Measure) -> str:
        both = Measure(label="both", derive=Derived(op=op_, of=0, other=1))
        named = Measure(label="Named (%)", derive=Derived(op="ratio", of=2, other=1))
        spec = QuerySpec(answerable=True, measures=[*measures, both, named])
        return spec_readings(KNOWN, spec, [m.label for m in spec.measures])[3]

    # What is left of the open hours once the worked ones are taken: a part of them.
    assert put_together("difference", total("hours"), total("open_hours")) == "percent"
    assert put_together("sum", rows("yard.shift", IS["late"]), rows()) == "percent"
    assert put_together("difference", total("uptime_pct"), total("open_hours")) == "number"
    # A ratio over an amount is none.
    assert put_together("ratio", total("hours"), total("open_hours")) == "number"


def test_amounts_put_together_in_steps_are_one_amount():
    """What is left of the hours a dock is open and worked, once those worked are taken, over
    the two: each step an amount in the unit of the ones it is made of."""

    def stepped(*steps: tuple[str, int, int | None], of: tuple[Measure, ...]) -> str:
        made = [
            Measure(label=f"step {n}", derive=Derived(op=op_, of=a, other=b))
            for n, (op_, a, b) in enumerate(steps)
        ]
        made[-1] = made[-1].model_copy(update={"label": "Named (%)"})
        spec = QuerySpec(answerable=True, measures=[*of, *made])
        return spec_readings(KNOWN, spec, [m.label for m in spec.measures])[-1]

    hours, open_hours = total("hours"), total("open_hours")
    left_of_both = (("sum", 0, 1), ("difference", 2, 0), ("ratio", 3, 2))
    assert stepped(*left_of_both, of=(hours, open_hours)) == "percent"
    assert stepped(*left_of_both, of=(rows("yard.shift", IS["late"]), rows())) == "percent"
    for along in ("previous", "running_total", "moving_average"):
        before = (("sum", 0, 1), (along, 2, None), ("ratio", 3, 2))
        assert stepped(*before, of=(hours, open_hours)) == "percent", along
    # Less a mean of its rows, it is no amount.
    assert stepped(*left_of_both, of=(total("hours", aggregation="avg"), open_hours)) == "number"
    # Of percentages put together over what is none: in percent already. Over the same ones, a
    # part of them.
    percents = (total("uptime_pct"), hours, open_hours)
    over_hours = (("sum", 0, 0), ("sum", 1, 2), ("ratio", 3, 4))
    assert stepped(*over_hours, of=percents) == "number"
    assert stepped(*left_of_both, of=percents[:2]) == "percent"
    two_sums = (("sum", 0, 1), ("sum", 2, 3), ("ratio", 4, 5))
    targets, score = total("target_pct", "yard.dock"), total("score")
    for kept in ((percents[0], targets), (percents[0], score)):
        assert stepped(*two_sums, of=(*kept, hours, open_hours)) == "number"
    # Of numbers whose unit nothing says, over the rows: not known to be a fraction.
    over_rows = (("sum", 0, 1), ("ratio", 3, 2))
    assert stepped(*over_rows, of=(score, total("crates"), rows())) == "number"
    # A ratio, however many steps below, is no amount.
    of_a_ratio = (("ratio", 0, 1), ("difference", 0, 2), ("ratio", 3, 1))
    assert stepped(*of_a_ratio, of=(hours, open_hours)) == "number"
    # A figure that comes to itself, or to none there is, is refused and is none here.
    assert stepped(("sum", 3, 0), ("sum", 2, 0), ("ratio", 2, 0), of=(hours, open_hours)) == (
        "percent"
    )
    assert stepped(("sum", 9, 9), ("ratio", 2, 0), of=(hours, open_hours)) == "number"


def held(at: int) -> Expression:
    """An outer number: the inner query's figure at a place, as each dock has it."""
    return Expression(column=ColumnRef(table="over", column=f"m{at}"))


def where_any(then: Expression, otherwise: Expression, at: int = 0) -> Expression:
    any_ = Condition(table="over", column=f"m{at}", op=">", value="0")
    return Expression(case=Case(branches=[CaseBranch(when=any_, then=then)], otherwise=otherwise))


def of_docks(number: Expression | int, aggregation: str = "sum", label: str = "outer") -> Measure:
    if isinstance(number, int):
        return Measure(table="over", aggregation=aggregation, column=f"m{number}", label=label)
    return Measure(table="over", aggregation=aggregation, expression=number, label=label)


EACH_DOCK = InnerQuery(
    dimensions=[Dimension(table="yard.shift", column="dock_id", label="dock")],
    measures=[
        total("hours"),
        total("open_hours"),
        total("open_hours", aggregation="max"),
        Measure(label="held", derive=Derived(op="ratio", of=0, other=1)),
        total(one_when("late"), aggregation="max"),
        total("uptime_pct", aggregation="max"),
        rows(),
        rows("yard.shift", IS["late"]),
        total("score", aggregation="max"),
        total(one_when("late")),
    ],
)
DOCKS = Measure(table="over", aggregation="count", label="docks")


@pytest.mark.parametrize(
    ("above", "below"),
    [
        # The lesser of two of a dock's amounts, and one of them where another holds, over what
        # the docks have: added up of its rows, or said of the dock on each of them.
        (of_docks(where_any(held(0), held(1))), of_docks(1)),
        (of_docks(where_any(held(0), num(0))), of_docks(1)),
        (of_docks(where_any(held(0), num(0))), of_docks(where_any(held(1), num(0)))),
        (of_docks(where_any(held(0), held(2))), of_docks(2)),
        # One of two counts of its rows, over the other.
        (of_docks(where_any(held(7), held(6))), of_docks(6)),
        # The docks where it holds, over the docks, whether each is counted or says so itself.
        (of_docks(where_any(num(1), num(0))), DOCKS),
        (of_docks(4), DOCKS),
        # Each dock's own rate, by its hours; and over the docks, their mean.
        (of_docks(op("*", held(3), held(1))), of_docks(1)),
        (of_docks(3), DOCKS),
        (of_docks(op("/", held(0), held(1))), DOCKS),
    ],
)
def test_a_figure_made_in_two_steps_is_a_fraction_by_what_its_first_is(above, below):
    """0.473 rounded to the one place asked of a percentage was 0.5 (2026-12-27)."""
    assert shown(above, below, over=EACH_DOCK) == "percent"


@pytest.mark.parametrize(
    ("above", "below"),
    [
        # What is in percent on each dock: over the docks, over their hours, by their hours.
        (of_docks(5), DOCKS),
        (of_docks(where_any(held(5), num(0))), of_docks(1)),
        (of_docks(op("*", held(5), held(1))), of_docks(1)),
        # The hours of a shift or of a dock, a mean: no part of anything.
        (of_docks(0), of_docks(6)),
        (of_docks(2), DOCKS),
        (of_docks(2), of_docks(6)),
        # A count for each unit of another weighs in as many: no fraction by itself.
        (of_docks(op("*", held(7), held(6))), of_docks(6)),
        # Made a hundredfold on each dock already, and a figure there is none of.
        (of_docks(op("*", where_any(held(0), held(1)), num(100))), of_docks(1)),
        (of_docks(where_any(held(0), held(12))), of_docks(1)),
    ],
)
def test_a_figure_made_in_two_steps_of_what_is_none_is_shown_as_it_stands(above, below):
    assert shown(above, below, over=EACH_DOCK) == "number"


def test_figures_of_two_steps_put_together_read_as_what_they_add_up():
    def over_the_third(*measures: Measure) -> str:
        """The first two put together, over the third."""
        both = Measure(label="both", derive=Derived(op="sum", of=0, other=1))
        named = Measure(label="Named (%)", derive=Derived(op="ratio", of=3, other=2))
        spec = QuerySpec(answerable=True, measures=[*measures, both, named], over=EACH_DOCK)
        return spec_readings(KNOWN, spec, [m.label for m in spec.measures])[-1]

    hours, open_hours, shifts = of_docks(0), of_docks(1), of_docks(6)
    lesser = of_docks(where_any(held(0), held(1)))
    assert over_the_third(hours, lesser, open_hours) == "percent"
    assert over_the_third(hours, lesser, of_docks(5)) == "number"  # over what is in percent
    # The hours of a shift, added up of its rows or said of its dock.
    assert over_the_third(hours, open_hours, shifts) == "number"
    assert over_the_third(of_docks(2), of_docks(where_any(held(2), num(0))), shifts) == "number"


def test_one_of_the_values_each_a_fraction_is_one():
    """The mean, the middle or the most of what each row, or each dock, has over what it can."""

    def reads(measure: Measure, over: InnerQuery | None = None) -> str:
        spec = QuerySpec(answerable=True, measures=[measure], over=over)
        return spec_readings(KNOWN, spec, [measure.label])[0]

    share = op("/", of("hours"), of("open_hours"))
    for aggregation in ("avg", "max", "min", "median", "p90"):
        rate = total(share, aggregation=aggregation)
        assert reads(rate.model_copy(update={"label": "Named (%)"})) == "percent", aggregation
        assert reads(rate) == "number", aggregation  # a ratio of two things is no part by itself
        already = total("uptime_pct", aggregation=aggregation)
        assert reads(already.model_copy(update={"label": "Named (%)"})) == "number", aggregation
        for number in (3, op("/", held(0), held(1))):
            named = of_docks(number, aggregation, "Named (%)")
            assert reads(named, EACH_DOCK) == "percent", (aggregation, number)
            assert reads(of_docks(number, aggregation), EACH_DOCK) == "number"
        assert reads(of_docks(5, aggregation, "Named (%)"), EACH_DOCK) == "number"
    # What is left of one, and two rates by their weights; a hundred less one is a percentage.
    left = op("-", num(1), share)
    both = op("+", op("*", num(0.3), share), op("*", num(0.7), left))
    for number, reading in ((left, "percent"), (both, "percent"), (op("-", num(100), share), None)):
        assert reads(averaged(number)) == (reading or "number")


def test_the_mean_of_what_each_group_has_or_has_not_is_a_share_whatever_it_is_named():
    def reads(measure: Measure) -> str:
        spec = QuerySpec(answerable=True, measures=[measure], over=EACH_DOCK)
        return spec_readings(KNOWN, spec, [measure.label])[0]

    assert reads(of_docks(4, "avg", "Docks with a late shift")) == "percent"
    assert reads(of_docks(4, "avg", "Docks with a late shift (%)")) == "percent"
    assert reads(of_docks(4, "max", "Any late")) == "number"
    assert reads(of_docks(4, "sum", "Docks with a late shift")) == "number"  # how many
    assert reads(of_docks(5, "avg", "Uptime")) == "number"
    assert reads(of_docks(9, "avg", "Late shifts of a dock")) == "number"
    # The rates of the docks added up are no rate.
    assert reads(of_docks(3, "sum", "Named (%)")) == "number"


def made_of(written, *measures: Measure, label: str = "Named (%)", **asked) -> QuerySpec:
    """A question of these measures and one computed of them as `written`: a place, a number, or
    (left, sign, right)."""

    def node(x) -> dict:
        if isinstance(x, tuple):
            return {"op": x[1], "left": node(x[0]), "right": node(x[2])}
        return {"measure": int(x[1:])} if isinstance(x, str) else {"number": x}

    formula = node(written)
    first = next(int(x[1:]) for x in str(written).replace("'", " ").split() if x[:1] == "m")
    made = {"label": label, "derive": {"op": "formula", "of": first, "formula": formula}, **asked}
    return QuerySpec.model_validate({"answerable": True, "measures": [*measures, made]})


@pytest.mark.parametrize(
    ("written", "reading"),
    [
        ((("m0", "-", "m1"), "/", "m0"), "percent"),
        ((("m0", "+", "m1"), "/", ("m0", "+", "m1")), "percent"),
        ((1, "-", ("m1", "/", "m0")), "percent"),
        (((0.3, "*", ("m1", "/", "m0")), "+", (0.7, "*", ("m0", "/", "m0"))), "percent"),
        # Times 100 as it is written, in percent as it is read, and no part of one.
        (((("m0", "-", "m1"), "/", "m0"), "*", 100), "number"),
        (("m1", "/", ("m0", "*", 0.01)), "number"),
        ((("m1", "/", "m0"), "/", 0.01), "number"),
        ((100, "-", ("m1", "/", "m0")), "number"),
        ((("m2", "-", "m2"), "/", "m0"), "number"),
        ((("m1", "/", "m0"), "+", 3), "number"),
        ((("m0", "-", "m1"), "/", "m3"), "number"),
        ((("m0", "*", "m1"), "/", "m0"), "number"),
        # What is left of one once a share is taken, and of a hundred.
        ((1, "-", "m4"), "percent"),
        ((30, "-", "m4"), "number"),
    ],
    ids=str,
)
def test_a_figure_computed_of_several_reads_by_what_it_divides(written, reading):
    figures = (total("open_hours"), total("hours"), total("uptime_pct"), rows())
    share = Measure(label="share", derive=Derived(op="share", of=1))
    spec = made_of(written, *figures, share)
    labels = [m.label for m in spec.measures]
    assert spec_readings(KNOWN, spec, labels)[-1] == reading


def test_a_named_percentage_of_which_nothing_says_the_unit_keeps_the_places_of_a_fraction():
    """What it is of is not known: shown as it stands, and not rounded away should it be one."""
    from datetime import date

    from test_query_semantics import _plain, _ran, loaded

    from core.query.plan import compile_plan
    from core.query.readings import percentages_unsaid

    row = [("s1", "d1", "done", 1.0, 0.94, 1.0, 1.0, 2.0, 1, 1)]
    docks = [("d1", 5.0, 1.0), ("d2", 5.0, 1.0)]

    def answered(*measures: Measure, label: str = "Named (%)") -> tuple[float, frozenset[int]]:
        made = Measure(label=label, decimals=1, derive=Derived(op="ratio", of=0, other=1))
        spec = QuerySpec(answerable=True, measures=[*measures, made])
        compiled = compile_plan(KNOWN, spec, today_is=date(2026, 9, 27), question="named")
        world = loaded(KNOWN, {"yard.shift": row, "yard.dock": docks})
        [values] = _ran(world, compiled.sql)
        return _plain(values[-1]), percentages_unsaid(KNOWN, spec)

    # A score over the docks: 0.94 / 2, of the score's unit nothing says.
    assert answered(total("score"), rows("yard.dock")) == (0.47, {2})
    assert answered(total("score"), rows("yard.dock"), label="Named") == (0.5, frozenset())
    # A fraction by what it divides is a percentage in the places asked, and one already in
    # percent, or a mean, is in the places asked.
    assert answered(total("hours"), total("open_hours")) == (0.5, frozenset())
    assert answered(total("uptime_pct"), total("open_hours")) == (0.5, frozenset())
    # So too of a rate over something, and of what is left of one once an unknown part is taken;
    # times 100 it says itself what it is.
    score, docks_, hours = total("score"), rows("yard.dock"), total("hours")
    rate = Measure(label="rate", derive=Derived(op="ratio", of=0, other=1))
    of_a_rate = Measure(label="Named (%)", derive=Derived(op="ratio", of=2, other=0))
    spec = QuerySpec(answerable=True, measures=[hours, docks_, rate, of_a_rate])
    assert percentages_unsaid(KNOWN, spec) == {3}
    for written, unsaid in (
        ((1, "-", ("m0", "/", "m1")), {3}),
        ((1, "-", ("m2", "/", "m2")), set()),
        ((("m0", "/", "m1"), "*", 100), set()),
    ):
        assert percentages_unsaid(KNOWN, made_of(written, score, docks_, hours)) == unsaid


def hundredfold_forms() -> dict[str, QuerySpec]:
    """Two shifts' scores over two docks, 0.9412 / 2, and over their rooms' 10 hours, each made
    in percent some way as it is written. Of the score's unit nothing says."""
    ratio = Measure(label="Named (%)", decimals=1, derive=Derived(op="ratio", of=0, other=1))
    score, docks, room = total("score"), rows("yard.dock"), total("room_hours", "yard.dock")

    def made(above: Measure, below: Measure, *more: Measure, **said) -> QuerySpec:
        return QuerySpec(answerable=True, measures=[above, below, *more, ratio], **said)

    times = total(op("*", of("score"), num(100)))
    mapped = Mapped(
        table="yard.shift",
        column="state",
        numbers=[MappedNumber(value="done", number=100), MappedNumber(value="late", number=0)],
    )
    by_dock = InnerQuery(
        dimensions=[Dimension(table="yard.shift", column="dock_id", label="dock")],
        measures=[times.model_copy(update={"label": "score, in percent"}), rows()],
    )
    of_inner = [Measure(table="over", column=m, aggregation="sum", label=m) for m in ("m0", "m1")]
    both = Measure(label="both", derive=Derived(op="sum", of=2, other=3))
    crates = total(op("*", of("crates"), num(100))).model_copy(update={"label": "crates"})
    return {
        "times 100": made(times, docks),
        "over 0.01": made(total(op("/", of("score"), num(0.01))), docks),
        "over a hundredth": made(score, total(op("*", of("room_hours", "yard.dock"), num(0.01)))),
        "a hundred of a value": made(total(Expression(mapped=mapped)), docks),
        "a hundred where it is so": made(total(one_when("done", one=100)), docks),
        "cut on each row": made(total(cut(op("*", of("score"), num(100)))), docks),
        "of an inner figure": made(*of_inner, over=by_dock),
        "a formula": made_of((("m0", "/", "m1"), "*", 100), score, docks, decimals=1),
        "a formula of one": made_of(("m0", "/", "m1"), times, docks, decimals=1),
        "a formula of two": made_of(
            ((("m0", "/", "m1"), "*", 100), "+", (("m0", "/", "m2"), "*", 100)),
            *(score, docks, room),
            decimals=1,
        ),
        "of two put together": made(both, docks, times, crates),
        "over what is no hundredth": made(times, room),
    }


@pytest.mark.parametrize(
    ("written", "value"),
    [
        ("times 100", 47.1),
        ("over 0.01", 47.1),
        ("over a hundredth", 9.4),
        ("a hundred of a value", 50.0),
        ("a hundred where it is so", 50.0),
        ("cut on each row", 47.1),
        ("of an inner figure", 47.1),
        ("a formula", 47.1),
        ("a formula of one", 47.1),
        ("a formula of two", 56.5),
        ("of two put together", 147.1),
        ("over what is no hundredth", 9.4),
    ],
)
def test_a_figure_made_in_percent_as_it_is_written_is_in_the_places_asked(written, value):
    """47.06 asked in one place is 47.1: in percent already, whatever else is not known of it, it
    is no fraction to keep two more places of (47.06, as it was shown)."""
    from datetime import date

    from test_query_semantics import _plain, _ran, loaded

    from core.query.plan import compile_plan
    from core.query.readings import percentages_unsaid

    spec = hundredfold_forms()[written]
    held = [("s1", "d1", "done", 1.0, 0.5, 1.0, 1.0, 2.0, 1, 1)]
    held.append(("s2", "d1", "late", 1.0, 0.4412, 1.0, 1.0, 2.0, 1, 1))
    world = loaded(KNOWN, {"yard.shift": held, "yard.dock": [("d1", 5.0, 1.0), ("d2", 5.0, 1.0)]})
    compiled = compile_plan(KNOWN, spec, today_is=date(2026, 9, 27), question="named")
    assert percentages_unsaid(KNOWN, spec) == frozenset()
    labels = [m.label for m in spec.measures]
    assert spec_readings(KNOWN, spec, labels)[-1] == "number"
    [values] = _ran(world, compiled.sql)
    assert _plain(values[-1]) == value


def told(*numbers: float, otherwise: float | None = None) -> Expression:
    """A state read as those numbers."""
    assert FLAGGED.mapped is not None
    each = [MappedNumber(value=f"v{i}", number=n) for i, n in enumerate(numbers)]
    more = {"numbers": each, "otherwise": otherwise}
    return Expression(mapped=FLAGGED.mapped.model_copy(update=more))


@pytest.mark.parametrize(
    ("number", "times"),
    [
        (of("score"), 0),
        (op("*", of("score"), num(100)), 1),
        (op("*", op("*", of("score"), num(100)), num(100)), 2),
        (op("/", of("score"), num(0.01)), 1),
        (op("*", of("score"), num(0.01)), -1),
        (op("*", op("*", of("score"), num(0.01)), num(0.01)), -2),
        (op("*", of("score"), num(5)), 0),
        (op("-", op("*", of("score"), num(100)), op("*", of("crates"), num(100))), 1),
        (told(1, 100), 1),
        (told(1, 0, otherwise=100), 1),
        (told(1, 0, otherwise=2), 0),
        # Of a number told elsewhere nothing is written.
        (Expression(definition="told elsewhere"), 0),
    ],
)
def test_how_many_times_over_a_number_is_made_a_hundredfold(number, times):
    assert _hundredfold(total(number), []) == times


def test_a_figure_of_one_that_is_not_asked_is_made_no_hundredfold():
    over = Measure(label="over", derive=Derived(op="ratio", of=0, other=1))
    figures = [total(op("*", of("score"), num(100)))]
    assert _hundredfold(over, figures) == 1  # by what it is of; what it is over is none of them


@pytest.mark.parametrize(
    ("number", "alone"),
    [
        (told(0.5, 0, otherwise=1), True),
        (told(0.5, 1.5), False),
        (told(0.5, 0, otherwise=50), False),
    ],
)
def test_values_read_as_numbers_are_fractions_where_every_one_of_them_is(number, alone):
    assert _alone(KNOWN, number) is alone


def test_a_hundredth_of_what_is_not_known_keeps_the_places_of_a_fraction():
    from core.query.readings import percentages_unsaid

    ratio = Measure(label="Named (%)", derive=Derived(op="ratio", of=0, other=1))
    weighted = {c: op("*", of("hours"), of(c)) for c in ("score", "uptime_pct", "open_hours")}
    for number, below, unsaid in (
        (of("score"), rows("yard.dock"), {2}),
        # Weighted by what is added up below: the mean of a percent made a fraction, perhaps.
        (weighted["score"], total("hours"), {2}),
        (weighted["uptime_pct"], total("hours"), {2}),
        (weighted["uptime_pct"], total("room_hours", "yard.dock"), {2}),
        # Of a number in no percent it is a mean in its own unit, in the places asked.
        (weighted["open_hours"], total("hours"), set()),
    ):
        spec = QuerySpec(
            answerable=True, measures=[total(op("*", number, num(0.01))), below, ratio]
        )
        assert percentages_unsaid(KNOWN, spec) == unsaid
    # A hundred above and below the line is of neither.
    both = [total(op("*", of(c), num(100))) for c in ("score", "crates")]
    spec = QuerySpec(answerable=True, measures=[*both, ratio])
    assert percentages_unsaid(KNOWN, spec) == {2}


def test_a_share_of_what_is_in_percent_is_a_share_still():
    times = total(op("*", of("hours"), num(100)))
    share = Measure(label="share", derive=Derived(op="share", of=0))
    spec = made_of((1, "-", "m1"), times, share)
    assert spec_readings(KNOWN, spec, [m.label for m in spec.measures])[-1] == "percent"


def test_only_the_sign_at_the_end_names_a_percentage():
    named = ["Rate (%)", "점유율(%)", "稼働率\uff08\uff05\uff09", "rate %", "rate [%]", "%"]
    assert all(named_percent(x) for x in named)
    assert not any(named_percent(x) for x in ["% of plan, times", "percent", "rate", ""])


def test_a_percentage_already_scaled_or_of_unknown_unit_cannot_make_a_gap_in_points():
    fraction = made_of(("m0", "/", "m1"), total("hours"), total("open_hours"), label="share (%)")
    scaled = made_of((("m0", "/", "m1"), "*", 100), *fraction.measures, label="scaled (%)")
    other = Measure(label="unknown (%)", table="yard.shift", column="score", aggregation="avg")
    for side in (scaled.measures[-1], other):
        gap = Measure(label="gap (%)", derive=Derived(op="difference", of=2, other=3))
        asked = QuerySpec(answerable=True, measures=[*fraction.measures, side, gap])
        assert spec_readings(KNOWN, asked, ["share (%)", side.label, gap.label]) == [
            "percent",
            "number",
            "number",
        ]
    explicit = made_of((("m2", "-", "m2"), "*", 100), *fraction.measures)
    assert spec_readings(KNOWN, explicit, ["Named (%)"]) == ["number"]
