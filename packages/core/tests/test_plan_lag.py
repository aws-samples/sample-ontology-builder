"""A period on a date other than the partition key reads the partitions its days can be
in: a measured lag widens them (rows arriving late caught), a lag of 0 reads the
period's own, no measurement reads the period's own and says rows may be missed."""

import sys
from pathlib import Path

from knoria_core.knowledge.model import PartitionLag
from knoria_core.query.plan import compile_plan
from knoria_core.query.spec import Measure, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_partition_lag import JULY, PER_DAY, ROWS, SALES, T, measured
from test_query_semantics import _plain, _ran, loaded, snapshot


def _july(knowledge):
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.sales", aggregation="sum", column="amt", label="매출")],
        period=JULY,
    )
    c = compile_plan(knowledge, spec, today_is=T)
    got = [tuple(_plain(v) for v in r) for r in _ran(loaded(knowledge, ROWS), c.sql)]
    return c, got


def test_a_measured_lag_reads_the_partitions_a_period_s_rows_can_be_in():
    knowledge, _ = measured()
    c, got = _july(knowledge)
    # Rows 3 days late (-3) are in partitions up to 08-03; rows a day early (+1) from 06-30.
    assert "\"base_dt\" BETWEEN '2026-06-30' AND '2026-08-03'" in c.sql
    # Every July sale: 31 days of PER_DAY, and the one of 07-29 loaded on 08-01.
    assert got == [(31 * PER_DAY + 100.0,)]
    # How the partitions were read is the basis's (render.Said), not a reader's note.
    assert "scan.lag" not in [n.code for n in c.notes]
    [lag] = [n for n in c.basis if n.code == "scan.lag"]
    assert "시차 -3~+1일" in lag.text and "2026-07-21~2026-08-03" in lag.text
    assert "늦게 도착한 행은 빠질 수 있으며" in lag.text
    assert "paid_on lag -3~1 (2026-07-21~2026-08-03)" in c.explain


def test_a_lag_measured_always_0_reads_the_period_s_own_partitions():
    zero = SALES.model_copy(
        update={
            "partition_lag": {
                "paid_on": PartitionLag(
                    min_days=0, max_days=0, first="2026-07-21", last="2026-08-03", rows=1120
                )
            }
        }
    )
    c, _ = _july(snapshot([zero]))
    assert "\"base_dt\" BETWEEN '2026-07-01' AND '2026-07-31'" in c.sql
    assert "scan.lag" in [n.code for n in c.basis]


def test_an_unmeasured_lag_reads_every_partition_and_says_so():
    """Read on the period's own days, the 07-29 sale loaded on 08-01 was lost: a low
    number with a note is still quoted. Every partition is read (the scan limit bounds
    it), as phase 1 does (knowledge.sql.partition_pin)."""
    c, got = _july(snapshot([SALES]))
    assert 'base_dt" BETWEEN' not in c.sql
    assert got == [(31 * PER_DAY + 100.0,)]
    assert any(n.code == "period.lag_unmeasured" for n in c.notes)


def test_the_last_days_whose_rows_can_still_arrive_are_said_to_the_reader_by_both():
    """(e5, 2026-10-02) The lag is the basis's, but when the period ends within it of the
    newest partition, its last days may still change: both compilers tell the reader, from
    one function (knowledge.sql.late_days). Rows up to 3 days late, newest 08-03: a sale
    of 08-01 or 08-02 can still be loaded."""
    from datetime import date

    from knoria_core.query.compiler import compile_spec
    from knoria_core.query.spec import Period

    knowledge, _ = measured()
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.sales", aggregation="sum", column="amt", label="매출")],
        period=Period(start=date(2026, 7, 25), end=date(2026, 8, 2)),
    )
    plan = compile_plan(knowledge, spec, today_is=T)
    phase1 = compile_spec(knowledge, spec)
    for said in ([*plan.head, *plan.notes], phase1.notes):
        [late] = [n for n in said if n.code == "period.late_rows"]
        assert late.params["n"] == 2
    # July ends 3 days before the newest: nothing left to arrive, nothing said.
    july, _ = _july(knowledge)
    assert "period.late_rows" not in [n.code for n in [*july.head, *july.notes]]


def test_the_partitions_read_by_a_lag_are_said_in_the_answer_s_read():
    from knoria_core.knowledge.labels import table_label
    from knoria_core.query.notes import note
    from knoria_core.query.read import _period

    knowledge, _ = measured()
    named = table_label(knowledge, "dw.sales")  # as the plan's note names it
    said = note(
        "scan.lag",
        column="paid_on",
        low="-3",
        high="+1",
        first="a",
        last="b",
        rows=1,
        start="2026-06-30",
        end="2026-08-03",
        key="base_dt",
        table=named,
    )
    read = _period(knowledge, "dw.sales.base_dt", "2026-06-30", "2026-08-03", [said])
    assert read.how == "scan.lag"
