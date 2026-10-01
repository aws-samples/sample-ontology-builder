"""A figure of one label measured two ways: over a period on an event table, and on a
daily snapshot whose time semantics was never measured. Asked over a period longer than
a day, the figure is the one defined over a period (the event's); a snapshot's daily
state, unmeasured, never qualifies by default (e5's ruling of 2026-10-01: a prompt edit
moved the choice between the two). One day, or a question asking the day's state, keeps
the snapshot's. Decided from measured fields and table roles only."""

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, snapshot, table

from knoria_core.knowledge.model import MetricKnowledge
from knoria_core.query.settle import by_sense
from knoria_core.query.spec import Measure, Period, QuerySpec

PAID = table(
    "n.paid",
    [
        column("paid_on", "date", "time"),
        column("guid", "string", "identifier"),
        column("amt", "double", "measure"),
    ],
)
DAILY = table(
    "n.daily",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("guid", "string", "identifier"),
        column("amt", "double", "measure"),
    ],
    role="snapshot",
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-07-31"},
)


def figure(table_id: str, semantics: str | None) -> MetricKnowledge:
    return MetricKnowledge(
        id=f"{table_id}.per_payer",
        name="per_payer",
        label="객단가",
        table=table_id,
        aggregation="sum",
        target_column="amt",
        time_column="paid_on" if table_id == "n.paid" else "base_dt",
        time_semantics=semantics,
    )


def known(daily_semantics: str | None):
    return snapshot(
        [PAID, DAILY], metrics=[figure("n.paid", "event"), figure("n.daily", daily_semantics)]
    )


def asked(period: Period | None, sense: str = "unstated") -> QuerySpec:
    return QuerySpec(
        answerable=True,
        measures=[Measure(metric="n.daily.per_payer", label="객단가")],
        period=period,
        time_sense=sense,
    )


JULY = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
ONE_DAY = Period(start=date(2026, 7, 5), end=date(2026, 7, 5))


def test_over_a_period_the_figure_defined_over_a_period_is_read():
    reading = by_sense(known(None), asked(JULY))
    assert reading.spec.measures[0].metric == "n.paid.per_payer"
    assert "measure.namesake_period" in [n.code for n in reading.notes]
    assert reading.read == (0,)


def test_a_measured_daily_state_beside_an_event_is_read_as_the_event_over_a_period():
    reading = by_sense(known("state"), asked(JULY))
    assert reading.spec.measures[0].metric == "n.paid.per_payer"


def test_one_day_or_the_day_s_state_asked_keeps_the_snapshot_s():
    assert by_sense(known(None), asked(ONE_DAY)).spec.measures[0].metric == "n.daily.per_payer"
    assert by_sense(known(None), asked(None)).spec.measures[0].metric == "n.daily.per_payer"
    stated = by_sense(known(None), asked(JULY, "day_state"))
    assert stated.spec.measures[0].metric == "n.daily.per_payer"


def test_a_figure_of_the_same_name_labelled_apart_on_the_snapshot_is_read_the_same_way():
    daily = figure("n.daily", None).model_copy(update={"label": "유저 객단가"})
    knowledge = snapshot([PAID, DAILY], metrics=[figure("n.paid", "event"), daily])
    reading = by_sense(knowledge, asked(JULY))
    assert reading.spec.measures[0].metric == "n.paid.per_payer"


def test_a_measured_cumulative_beside_an_event_is_read_as_the_event_over_a_period():
    """Measured state and cumulative go the same way: with no sense stated, the event
    metric comes first (DEFAULT_ORDER), so a period question reads the flow."""
    reading = by_sense(known("cumulative"), asked(JULY))
    assert reading.spec.measures[0].metric == "n.paid.per_payer"
    assert by_sense(known("state"), asked(JULY, "period")).spec.measures[0].metric == (
        "n.paid.per_payer"
    )
    # Asked for the day's state, the measured state is read.
    assert by_sense(known("state"), asked(JULY, "day_state")).spec.measures[0].metric == (
        "n.daily.per_payer"
    )


def test_a_breakdown_the_event_s_rows_do_not_reach_keeps_the_snapshot_s_figure():
    """A breakdown by the snapshot's own column: no event row reaches it, so the figure
    stays the snapshot's (3 sample pins compiled no more when it moved)."""
    from knoria_core.query.spec import Dimension

    spec = asked(JULY).model_copy(
        update={"dimensions": [Dimension(table="n.daily", column="guid", label="대상")]}
    )
    assert by_sense(known(None), spec).spec.measures[0].metric == "n.daily.per_payer"
