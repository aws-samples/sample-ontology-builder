"""The lag of a date behind the dated partition its rows sit in, measured exactly at
analysis over the newest partitions (analysis/lag.py): one pruned aggregate per table,
never the profile's sample, which misses the rare rows that arrive late."""

import sys
from datetime import date, timedelta
from pathlib import Path

import sqlglot

from knoria_core.analysis.athena import QueryResult
from knoria_core.analysis.lag import lag_query, measure_lags
from knoria_core.analysis.profile import RECENT_PARTITIONS, PartitionPin, TableProfile
from knoria_core.knowledge.model import PartitionLag
from knoria_core.query.firewall import DataScope, visible
from knoria_core.query.spec import Period
from knoria_core.sqltree import render

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, loaded, snapshot, table

T = date(2026, 9, 27)
DAYS = [date(2026, 7, 1) + timedelta(days=i) for i in range(34)]  # 07-01 .. 08-03
PER_DAY = 20
SALES = table(
    "dw.sales",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("paid_on", "date", "time"),
        column("amt", "double", "measure"),
    ],
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-08-03"},
)
# Each partition holds its own day's sales; three rare ones are not: a sale of 07-29
# loaded three days late (08-01), one dated the day after its load (paid 08-02, loaded
# 08-01), and one of June loaded on 07-02, before the newest 14 partitions.
ROWS = {
    "dw.sales": [(d.isoformat(), d, 1.0) for d in DAYS for _ in range(PER_DAY)]
    + [
        ("2026-08-01", date(2026, 7, 29), 100.0),
        ("2026-08-01", date(2026, 8, 2), 1000.0),
        ("2026-07-02", date(2026, 6, 1), 5.0),
    ]
}
RECENT = [d.isoformat() for d in DAYS[-RECENT_PARTITIONS:]]
PROFILE = TableProfile(
    database="dw",
    table="sales",
    status="profiled",
    partition=PartitionPin(
        values={"base_dt": "2026-08-03"},
        partition_count=len(DAYS),
        first={"base_dt": "2026-07-01"},
        last={"base_dt": "2026-08-03"},
        temporal_keys=["base_dt"],
        recent=RECENT,
    ),
)
JULY = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))


def on_duck(knowledge):
    db = loaded(knowledge, ROWS)
    sent: list[str] = []

    def query(sql: str) -> QueryResult:
        sent.append(sql)
        [duck] = sqlglot.transpile(sql, read="trino", write="duckdb")
        return QueryResult(
            columns=[], rows=[list(r) for r in db.sql(duck).fetchall()], scanned_bytes=0
        )

    return query, sent


def measured(knowledge=None):
    knowledge = knowledge or snapshot([SALES])
    query, sent = on_duck(knowledge)
    return measure_lags(knowledge, {"dw.sales": PROFILE}, query), sent


def test_the_lag_is_measured_exactly_over_the_newest_partitions_rare_late_rows_and_all():
    knowledge, sent = measured()
    [sales] = knowledge.tables
    rows = PER_DAY * RECENT_PARTITIONS + 2
    assert sales.partition_lag == {
        "paid_on": PartitionLag(
            min_days=-3, max_days=1, first="2026-07-21", last="2026-08-03", rows=rows
        )
    }
    # One query, pruned to the newest partitions by the key itself.
    [sql] = sent
    assert "\"base_dt\" IN ('2026-07-21'" in sql
    # The profile's sample, of the newest partition only, holds no late row: it would
    # have measured 0 and read too few partitions.
    newest = [r for r in ROWS["dw.sales"] if r[0] == "2026-08-03"]
    assert {(r[1] - date(2026, 8, 3)).days for r in newest} == {0}


def test_a_table_whose_lag_query_fails_is_left_unmeasured():
    from knoria_core.analysis.athena import QueryFailed

    def failing(_sql: str) -> QueryResult:
        raise QueryFailed("no")

    knowledge = measure_lags(snapshot([SALES]), {"dw.sales": PROFILE}, failing)
    assert knowledge.tables[0].partition_lag == {}


def test_a_person_kept_from_a_date_is_not_told_its_lag():
    knowledge, _ = measured()
    seen = visible(knowledge, DataScope(denied_columns=frozenset({"dw.sales.paid_on"})))
    assert seen.tables[0].partition_lag == {}


def test_the_lag_query_is_a_tree_of_one_aggregate_per_date():
    sql = render(lag_query(SALES, RECENT))
    assert sql.count("MIN(") == 1 and sql.count("MAX(") == 1 and sql.count("COUNT(") == 1
    assert "DATE_DIFF('DAY'" in sql
