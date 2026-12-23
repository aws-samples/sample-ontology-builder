"""A ratio its writer names a percentage ("(%)"): shown a hundredfold where what it divides
makes it a fraction, as it stands where its value is the percentage already or is not known
to be either (query/named_percentages.py). Synthetic."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, join, snapshot, table

from core.knowledge.model import MetricKnowledge
from core.query.named_percentages import named_percent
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


def one_when(state: str, otherwise: float = 0) -> Expression:
    held = Condition(table="yard.shift", column="state", op="=", value=state)
    return Expression(
        case=Case(branches=[CaseBranch(when=held, then=num(1))], otherwise=num(otherwise))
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
        # Made a hundredfold on its rows already.
        (total(op("*", of("hours"), num(100))), total("open_hours")),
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


def test_only_the_sign_at_the_end_names_a_percentage():
    named = ["Rate (%)", "점유율(%)", "稼働率\uff08\uff05\uff09", "rate %", "rate [%]", "%"]
    assert all(named_percent(x) for x in named)
    assert not any(named_percent(x) for x in ["% of plan, times", "percent", "rate", ""])
