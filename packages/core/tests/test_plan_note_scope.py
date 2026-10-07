"""A note about a part's time bucket names only the figures counted by that bucket,
not another part's figures, which may be counted on a different date."""

from datetime import date

import pytest
from test_query_semantics import column, snapshot, table

from knoria_core.query.plan import compile_plan
from knoria_core.query.spec import Dimension, Measure, QuerySpec

KNOWN = snapshot(
    [
        table("club.visits", [column("visited_on", "date", "time")]),
        table(
            "club.sales", [column("paid_on", "date", "time"), column("amount", "double", "measure")]
        ),
    ]
)
FIGURES = [
    Measure(table="club.visits", aggregation="count", label="방문"),
    Measure(table="club.sales", aggregation="count", label="결제"),
    Measure(table="club.sales", aggregation="sum", column="amount", label="매출"),
]


@pytest.mark.parametrize(
    "axis,day,figures,own_day",
    [
        ("club.visits", "visited_on", "결제, 매출", "paid_on"),
        ("club.sales", "paid_on", "방문", "visited_on"),
    ],
)
def test_a_bucket_note_names_only_its_part_s_figures(axis, day, figures, own_day):
    spec = QuerySpec(
        answerable=True,
        measures=FIGURES,
        dimensions=[
            Dimension(table=axis, column=day, label="일", time_grain="day"),
        ],
    )
    compiled = compile_plan(KNOWN, spec, today_is=date(2026, 9, 27))
    [said] = [n for n in compiled.notes if n.code == "measure.bucket_on"]
    assert said.params == {"measure": figures, "dimension": "일", "column": own_day}
    assert said.text == f"{figures}: 일은(는) 제 날짜인 {own_day} 기준으로 나눴습니다."
