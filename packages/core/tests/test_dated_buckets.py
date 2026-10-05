"""§2.1 and D9 on all three (the interpreter, phase 1, the plan): a bucketed date is the
figures' own time only where it is the date they are counted on. A second date of their
table beside it, and a date of an inner query's result, are plain breakdowns, no calendar
(the base world's guided draws, 2026-10-04: thirteen inner-result buckets the interpreter
had laid a calendar of, once its dated columns took any date)."""

import sys
from datetime import date, datetime
from pathlib import Path

from knoria_core.query.spec import Dimension, InnerQuery, Measure, Period, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import differ
from oracle.generator import RandomChooser, world

W = world(RandomChooser(0))


def _all_three(snapshot, spec: QuerySpec, rows) -> list[str]:
    return [differ(snapshot, spec, rows, c).kind for c in ("phase1", "plan")]


def test_a_bucket_of_an_inner_query_s_date_is_a_breakdown_of_its_rows():
    inner = InnerQuery(
        measures=[
            Measure(table="o.logins", aggregation="count", label="건수"),
            Measure(table="o.logins", aggregation="max", column="login_on", label="마지막"),
        ],
        dimensions=[Dimension(table="o.logins", column="player_id", label="대상")],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 31)),
    )
    spec = QuerySpec(
        answerable=True,
        over=inner,
        measures=[Measure(table="over", aggregation="count", label="사람")],
        dimensions=[Dimension(table="over", column="m1", label="마지막 날", time_grain="day")],
    )
    assert _all_three(W.snapshot, spec, W.rows) == ["match", "match"]


def test_a_second_date_of_the_figures_table_beside_their_own_time_is_a_plain_bucket():
    logins = W.snapshot.table("o.logins")
    seen = logins.columns[0].model_copy(
        update={"name": "seen_at", "type": "timestamp", "role": "attribute"}
    )
    snapshot = W.snapshot.model_copy(
        update={
            "tables": [
                t.model_copy(update={"columns": [*t.columns, seen]}) if t.id == "o.logins" else t
                for t in W.snapshot.tables
            ]
        }
    )
    rows = {
        **W.rows,
        "o.logins": [(*r, datetime(2026, 8, 1, 9, 0)) for r in W.rows["o.logins"]],
    }
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="o.logins", aggregation="count", label="로그인")],
        dimensions=[
            Dimension(table="o.logins", column="login_on", label="월", time_grain="month"),
            Dimension(table="o.logins", column="seen_at", label="본 달", time_grain="month"),
        ],
    )
    assert _all_three(snapshot, spec, rows) == ["match", "match"]
