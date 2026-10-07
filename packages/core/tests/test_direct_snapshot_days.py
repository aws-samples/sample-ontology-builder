"""A snapshot's newest day is a default, never a rule: the direct path's catalog gives a
snapshot its partition range and keeps in its rules only the rows it leaves out, so an
earlier day of it can be asked; the compiler reads the day a spec states."""

import sys
from datetime import date
from pathlib import Path

from knoria_core.query.direct import catalog
from knoria_core.query.plan import compile_plan
from knoria_core.query.spec import Measure, Period, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, snapshot, table

USERS = table(
    "s.users",
    [
        column("day", "string", "time", partition_key=True),
        column("uid", "string", "identifier"),
        column("test_yn", "string", "code", excludes_rows_when="Y"),
    ],
    role="snapshot",
    temporal_partition_keys=["day"],
    latest_partition={"day": "2026-07-29"},
    earliest_partition={"day": "2026-03-28"},
    key_columns=["day", "uid"],
    key_verified=True,
)


def test_a_snapshot_is_told_its_days_and_its_rules_leave_rows_out_but_pin_no_day():
    [entry] = catalog(snapshot([USERS]))["tables"]
    assert entry["partition"] == {"key": "day", "first": "2026-03-28", "newest": "2026-07-29"}
    assert entry["rules"] and all("2026-07-29" not in r and "day" not in r for r in entry["rules"])
    assert any("test_yn" in r for r in entry["rules"])


def test_a_day_a_spec_states_of_a_snapshot_is_read_on_that_day():
    known = snapshot([USERS])
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table=USERS.id, aggregation="count_distinct", column="uid", label="유저")
        ],
        period=Period(start=date(2026, 7, 20), end=date(2026, 7, 20)),
    )
    sql = compile_plan(known, spec, today_is=date(2026, 7, 30), question="7월 20일 유저 수").sql
    assert "2026-07-20" in sql and "2026-07-29" not in sql
