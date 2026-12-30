"""Which buckets of a calendar the reference says rows can be of (definition table
spine.kept_days): it infers no text format from whichever execution row is first, and reads the
conditions on the date the rows are bucketed by."""

from datetime import date

import pytest
from test_query_semantics import column, snapshot, table

from core.knowledge.model import MetricKnowledge
from core.query.spec import Condition, Dimension, Measure, QuerySpec
from oracle.engine import differ
from oracle.interpreter import Data, _bucket_kept


def test_unknown_date_text_form_keeps_the_same_calendar_under_row_permutation():
    source = table("d.events", [column("day", "string", "time")])
    known = snapshot([source], [])
    dim = Dimension(table=source.id, column="day", label="day", time_grain="day")
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table=source.id, aggregation="count", label="n"),
        ],
        dimensions=[dim],
        filters=[
            Condition(table=source.id, column="day", op=">", value="2026-07-01"),
        ],
    )
    for rows in [
        [("2026-07-06",), ("20260706",)],
        [("20260706",), ("2026-07-06",)],
        [("2026-07-06",)],
    ]:
        assert _bucket_kept(Data(known, {source.id: rows}), spec, dim, date(2026, 7, 1), "day")
    source.columns[0].values = ["2026-07-06"]
    assert not _bucket_kept(
        Data(known, {source.id: [("2026-07-06",)]}), spec, dim, date(2026, 7, 1), "day"
    )


SALES = table(
    "d.sales",
    [
        column("sold_on", "date", "time"),
        column("sent_on", "date", "time"),
        column("amount", "double", "measure"),
    ],
    earliest_date="2026-05-01",
    newest_date="2026-08-31",
)
SOLD = [
    (date(2026, 5, 30), date(2026, 6, 2), 5.0),
    (date(2026, 6, 10), date(2026, 6, 12), 3.0),
    (date(2026, 6, 30), date(2026, 7, 4), 7.0),
    (date(2026, 8, 3), date(2026, 8, 9), 2.0),
]


def _takings(own: str | None) -> tuple[object, Measure]:
    """What was taken, and what is known of it: a metric counted by a date of its own, or the
    column alone."""
    if own is None:
        plain = Measure(table=SALES.id, column="amount", aggregation="sum", label="Takings")
        return snapshot([SALES], []), plain
    metric = MetricKnowledge(
        id="d.sales.takings",
        name="Takings",
        label="Takings",
        aggregation="sum",
        table=SALES.id,
        target_column="amount",
        time_column=own,
    )
    return snapshot([SALES], [], [metric]), Measure(metric=metric.id, label="Takings")


@pytest.mark.parametrize(
    ("own", "months"),
    [
        # Sent in June: sold in May and June. By the month each was sent, June alone.
        (None, {6: 8.0}),
        ("sent_on", {6: 8.0}),
        # The metric is of the day of the sale: no month is left out by the day of sending.
        ("sold_on", {5: 5.0, 6: 3.0, 7: 0.0, 8: 0.0}),
    ],
)
def test_the_buckets_left_out_are_those_of_the_date_the_rows_are_bucketed_by(own, months):
    known, takings = _takings(own)
    sent = {"table": SALES.id, "column": "sent_on"}
    spec = QuerySpec(
        answerable=True,
        measures=[takings],
        dimensions=[Dimension(**sent, label="Month", time_grain="month", fill=True)],
        filters=[
            Condition(**sent, op=">=", value="2026-06-01"),
            Condition(**sent, op="<=", value="2026-06-30"),
        ],
    )
    out = differ(known, spec, {SALES.id: SOLD})
    assert out.kind == "match", out.detail
    assert {row[0].month: row[1] for row in out.actual} == months
