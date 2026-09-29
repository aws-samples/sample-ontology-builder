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
    [lag] = [n for n in c.notes if n.code == "scan.lag"]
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
    assert "scan.lag" in [n.code for n in c.notes]


def test_an_unmeasured_lag_reads_every_partition_and_says_so():
    """Read on the period's own days, the 07-29 sale loaded on 08-01 was lost: a low
    number with a note is still quoted. Every partition is read (the scan limit bounds
    it), as phase 1 does (knowledge.sql.partition_pin)."""
    c, got = _july(snapshot([SALES]))
    assert 'base_dt" BETWEEN' not in c.sql
    assert got == [(31 * PER_DAY + 100.0,)]
    assert any(n.code == "period.lag_unmeasured" for n in c.notes)
