"""The oracle must not infer a text format from whichever execution row is first."""

from datetime import date

from test_query_semantics import column, snapshot, table

from core.query.spec import Condition, Dimension, Measure, QuerySpec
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
