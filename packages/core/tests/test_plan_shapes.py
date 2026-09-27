"""The figures of other shapes through the plan compiler (M3 part 5): the time since the
row before (a Gaps node below the aggregation), … Each is held to the interpreter by the
oracle; these pin what each plan is made of."""

import sys
from datetime import date
from pathlib import Path

from knoria_core.query.plan import compile_plan
from knoria_core.query.plan.nodes import EveryPartition, Filter, Gaps, walk
from knoria_core.query.spec import ColumnRef, Gap, Measure, Period, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_resolve import SHOP, T
from test_query_semantics import _plain, _ran, loaded

ROWS = {
    "dw.orders": [
        # base_dt, ordered_on, shipped_on, user_id, status, amt
        ("20260620", date(2026, 6, 20), date(2026, 6, 21), "u1", "OK", 1.0),
        ("20260705", date(2026, 7, 5), date(2026, 7, 6), "u1", "CANCEL", 1.0),
        ("20260710", date(2026, 7, 10), date(2026, 7, 11), "u1", "OK", 1.0),
        ("20260712", date(2026, 7, 12), date(2026, 7, 13), None, "OK", 1.0),
    ],
    "dw.users": [("u1", "g1", date(2026, 1, 1))],
    "dw.guilds": [("g1", "N")],
    "dw.logs": [],
    "dw.daily": [],
}


def test_the_time_since_the_row_before_reads_every_partition_and_reports_the_period_s():
    gap = Measure(
        table="dw.orders",
        aggregation="avg",
        label="간격",
        gap=Gap(by="ordered_on", per="user_id"),
    )
    july = Period(
        start=date(2026, 7, 1),
        end=date(2026, 7, 31),
        column=ColumnRef(table="dw.orders", column="ordered_on"),
    )
    c = compile_plan(SHOP, QuerySpec(answerable=True, measures=[gap], period=july), today_is=T)
    [gaps] = [n for n in walk(c.plan) if isinstance(n, Gaps)]
    below = [n for n in walk(gaps.input) if isinstance(n, Filter)]
    # Every partition read below the gaps, the cancelled row left out before them (a rule).
    assert any(isinstance(f.predicate, EveryPartition) for f in below)
    assert any(f.scope == "rule" for f in below)
    rows = [tuple(_plain(v) for v in r) for r in _ran(loaded(SHOP, ROWS), c.sql)]
    # 7/10 is 20 days after 6/20 (the cancelled 7/5 is no row before); the row of no user
    # has no gap.
    assert rows == [(20.0,)]
    assert "measure.gap" in [n.code for n in c.notes]
