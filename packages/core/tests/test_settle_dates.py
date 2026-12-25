"""An ad-hoc aggregate is the published metric of its column only where it is counted by that
metric's date (settle.settle): the parcels delivered in March, counted by the day they were
delivered, are no metric of the parcels received in March, and are answered as asked, never
refused for a date the metric does not use. Synthetic."""

import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_query import FakeModel
from test_query_semantics import column, snapshot, table

from core.analysis.athena import QueryResult
from core.knowledge.model import MetricKnowledge
from core.query.answer import answer
from core.query.settle import settle
from core.query.spec import ColumnRef, Dimension, Measure, Period, QuerySpec

PARCELS = table(
    "p.parcels",
    [
        column("parcel_id", "string", "identifier"),
        column("got_on", "date", "time"),
        column("out_on", "date", "time"),
        column("loaded_at", "date", "time"),
    ],
)
MARCH = Period(start=date(2026, 3, 1), end=date(2026, 3, 31))
ASKED = "How many parcels were delivered in March 2026?"


def known(*times: str | None):
    counted = [
        MetricKnowledge(
            id=f"p.parcels.by_{at}",
            name=f"parcels_by_{at}",
            label=f"Parcels by {at}",
            table="p.parcels",
            aggregation="count_distinct",
            target_column="parcel_id",
            time_column=at,
            status="valid",
        )
        for at in times
    ]
    return snapshot([PARCELS], metrics=counted)


def spec(on: str | None = None, *, by: str | None = None, period: Period | None = MARCH):
    named = ColumnRef(table="p.parcels", column=on) if on else None
    return QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="p.parcels", column="parcel_id", aggregation="count_distinct", label="Parcels"
            )
        ],
        period=period.model_copy(update={"column": named}) if period else None,
        dimensions=[Dimension(table="p.parcels", column=by, time_grain="month", label="Month")]
        if by
        else [],
    )


def read_as(knowledge, written) -> str | None:
    [measure] = settle(knowledge, written).measures
    return measure.metric


@pytest.mark.parametrize(
    ("on", "by", "found"),
    [
        (None, None, "got_on"),  # no date named: the metric's
        ("got_on", None, "got_on"),
        ("out_on", None, None),  # another figure
        (None, "got_on", "got_on"),
        (None, "out_on", None),  # broken down by the day it left: counted by that
        ("got_on", "out_on", "got_on"),  # the period's date is the one it is counted by
        ("out_on", "got_on", None),
    ],
)
def test_a_count_is_the_metric_only_by_the_metric_s_own_date(on, by, found):
    expected = f"p.parcels.by_{found}" if found else None
    assert read_as(known("got_on"), spec(on, by=by)) == expected


def test_a_date_named_picks_the_metric_counted_by_it_among_those_of_one_column():
    both = known("got_on", "out_on")
    assert read_as(both, spec("out_on")) == "p.parcels.by_out_on"
    assert read_as(both, spec("got_on")) == "p.parcels.by_got_on"
    assert read_as(both, spec()) is None  # neither: the figure as written


def test_a_metric_of_no_date_is_the_figure_whatever_date_is_named():
    assert read_as(known(None), spec("out_on")) == "p.parcels.by_None"


def test_a_figure_with_no_period_broken_down_by_another_date_is_not_the_metric():
    assert read_as(known("got_on"), spec(by="out_on", period=None)) is None
    assert read_as(known("got_on"), spec(by="got_on", period=None)) == "p.parcels.by_got_on"


def test_the_figure_of_another_date_is_answered_by_that_date():
    ran: list[str] = []

    def run_sql(_table, sql, *_):
        ran.append(sql)
        return QueryResult(["m0"], [["7"]], 0)

    written = spec("out_on")
    written.period.quote = "March 2026"
    found = answer(
        ASKED, known("got_on"), client=FakeModel(written.model_dump(mode="json")), model_id="m",
        run_sql=run_sql, today=date(2026, 9, 27),
    )  # fmt: skip
    assert (found.status, found.engine, found.rows) == ("answered", "queryspec", [["7"]])
    [sql] = ran
    assert "out_on" in sql and "got_on" not in sql
