"""Definition table join.snapshot_day: a condition or a breakdown read from a daily snapshot
reached by a join is that snapshot's state on the counted row's own day.

Holdings of goods by character, a daily snapshot, and the characters, another daily
snapshot (each character's level, by day), joined on the character. Asked the holdings of
characters at level 30 or more, day by day over a week:

- joined by the character and the day (a join measured aligned), each holding meets its
  own day's character, and the characters' partitions read are the week's too: the SQL
  bounds the joined snapshot by the holding's days, so it prunes (reading every partition
  of it stopped a question at the scan cap);
- through a join not aligned, the characters would be read as they are on their newest
  day, a character who reached level 30 on the 4th counted on the 1st (110 instead of
  10): refused (join.day_unmatched);
- with no period the holdings are read on their newest day, the characters on theirs
  (D4: now), said in a note (join.newest_day) where the join is not aligned.
"""

import re
from datetime import date, timedelta

import pytest
from test_query_semantics import column, compiled, join, run, snapshot, table

from core.query import scan_estimate
from core.query.plan import PlanRefusal
from core.query.spec import Condition, Dimension, Measure, Period, QuerySpec

FIRST, NEWEST = date(2026, 5, 25), date(2026, 6, 10)
DAYS = [FIRST + timedelta(days=n) for n in range((NEWEST - FIRST).days + 1)]
GB = 1024**3


def daily(id_, columns, grain, partition_bytes, column_bytes, **extra):
    return table(
        id_,
        [column("base_dt", "string", "time", partition_key=True), *columns],
        role="snapshot",
        temporal_partition_keys=["base_dt"],
        latest_partition={"base_dt": str(NEWEST)},
        earliest_partition={"base_dt": str(FIRST)},
        grain_columns=grain,
        key_columns=["base_dt", *grain],
        key_verified=True,
        partition_bytes=partition_bytes,
        storage_format="orc",
        column_bytes=column_bytes,
        **extra,
    )


HOLD = daily(
    "dw.holdings",
    [
        column("char_id", "string", "identifier"),
        column("item_cd", "string", "code"),
        column("qty", "bigint", "measure"),
    ],
    ["char_id", "item_cd"],
    8 * GB,
    {"char_id": 2 * GB, "item_cd": GB, "qty": 2 * GB},
)
CHARS = daily(
    "dw.chars",
    [
        column("char_id", "string", "identifier"),
        column("level", "bigint", "measure"),
        column("test_yn", "string", "code", excludes_rows_when="Y", exclusion_scope="entity"),
    ],
    ["char_id"],
    3 * GB,
    {"char_id": GB // 4, "level": GB // 32, "test_yn": GB // 64},
)
BY_CHARACTER = join(HOLD.id, CHARS.id, ("char_id", "char_id"))
ALIGNED = snapshot(
    [HOLD, CHARS], [BY_CHARACTER.model_copy(update={"aligned_on": ("base_dt", "base_dt")})]
)
UNALIGNED = snapshot([HOLD, CHARS], [BY_CHARACTER])
# The characters with no rule: nothing else says the day they are read on.
UNRULED = snapshot(
    [
        HOLD,
        CHARS.model_copy(
            update={
                "columns": [
                    c.model_copy(update={"excludes_rows_when": None, "exclusion_scope": None})
                    for c in CHARS.columns
                ]
            }
        ),
    ],
    [BY_CHARACTER],
)


def level(char_id: str, day: date) -> int | None:
    """A reaches level 30 on 06-04; B is past it throughout; C is first taken on 06-05."""
    if char_id == "A":
        return 29 if day < date(2026, 6, 4) else 32
    if char_id == "B":
        return 35
    return 31 if day >= date(2026, 6, 5) else None


HELD = {"A": 100, "B": 10, "C": 5}
ROWS = {
    CHARS.id: [(str(d), c, level(c, d), "N") for d in DAYS for c in HELD if level(c, d)],
    HOLD.id: [(str(d), c, "X", n) for d in DAYS for c, n in HELD.items() if level(c, d)],
}
WEEK = Period(start=date(2026, 6, 1), end=date(2026, 6, 7))
DAY_BY_DAY = QuerySpec(
    answerable=True,
    measures=[
        Measure(
            table=HOLD.id,
            column="qty",
            aggregation="sum",
            label="보유량",
            filters=[Condition(table=HOLD.id, column="item_cd", op="=", value="X")],
        )
    ],
    filters=[Condition(table=CHARS.id, column="level", op=">=", value="30")],
    dimensions=[Dimension(table=HOLD.id, column="base_dt", label="일자", time_grain="day")],
    period=WEEK,
)
# Each day's holdings of the characters at level 30 or more that day.
ON_EACH_DAY = [
    (date(2026, 6, 1), 10),
    (date(2026, 6, 2), 10),
    (date(2026, 6, 3), 10),
    (date(2026, 6, 4), 110),
    (date(2026, 6, 5), 115),
    (date(2026, 6, 6), 115),
    (date(2026, 6, 7), 115),
]
NOW = DAY_BY_DAY.model_copy(update={"period": None, "dimensions": []})


def _joined_on(sql: str) -> str:
    [on] = re.findall(r'LEFT JOIN "dw"\."chars" AS t1 ON (.*?) WHERE', sql)
    return on


def test_each_holding_meets_its_own_day_s_character_and_reads_only_those_days():
    plan = compiled(ALIGNED, DAY_BY_DAY)
    on = _joined_on(plan.sql)
    assert 'CAST(t0."base_dt" AS VARCHAR) = CAST(t1."base_dt" AS VARCHAR)' in on
    # The joined snapshot's partitions are the holdings' days: pruned, the same rows.
    assert "t1.\"base_dt\" BETWEEN '2026-06-01' AND '2026-06-07'" in on
    # Its inherited rule is read on each row's day, its partitions bounded alike.
    assert "x0.\"base_dt\" BETWEEN '2026-06-01' AND '2026-06-07'" in plan.sql
    rows = run(ALIGNED, DAY_BY_DAY, ROWS)
    assert [(r[0], r[1]) for r in rows] == ON_EACH_DAY
    assert "join.newest_day" not in {n.code for n in plan.notes}
    assert "days: row's own: base_dt = base_dt" in plan.explain


def test_the_joined_snapshot_s_bytes_are_the_week_s_not_every_partition_s():
    """scan_estimate.upper_bound: the characters' 7 partitions, not their 17 (with a
    year of daily partitions, a fiftieth)."""
    plan = compiled(ALIGNED, DAY_BY_DAY)
    reads = scan_estimate.estimate(ALIGNED, plan.sql).reads
    assert {r.partitions for r in reads if r.table == CHARS.id} == {7}
    whole = scan_estimate.upper_bound(ALIGNED, plan.sql)
    every = whole + 2 * (len(DAYS) - 7) * CHARS.partition_bytes  # t1 and the rule's x0
    assert whole is not None and whole < every
    bounded = re.sub(r" AND [tx][01]\.\"base_dt\" BETWEEN '[0-9-]+' AND '[0-9-]+'", "", plan.sql)
    assert scan_estimate.upper_bound(ALIGNED, bounded) == every


def test_through_a_join_not_aligned_a_week_is_refused_rather_than_read_on_the_newest_day():
    with pytest.raises(PlanRefusal) as refused:
        compiled(UNALIGNED, DAY_BY_DAY)
    assert refused.value.code == "join.day_unmatched"
    assert refused.value.params["newest"] == str(NEWEST)


@pytest.mark.parametrize(
    "asked",
    [
        DAY_BY_DAY.model_copy(update={"dimensions": [], "period": WEEK}),
        DAY_BY_DAY.model_copy(
            update={
                "filters": [],
                "dimensions": [Dimension(table=CHARS.id, column="level", label="레벨")],
            }
        ),
        DAY_BY_DAY.model_copy(
            update={
                "measures": [
                    DAY_BY_DAY.measures[0].model_copy(
                        update={"filters": [*DAY_BY_DAY.measures[0].filters, *DAY_BY_DAY.filters]}
                    )
                ],
                "filters": [],
            }
        ),
    ],
    ids=["condition, no bucket", "breakdown", "a figure's own condition"],
)
def test_any_state_read_from_it_over_a_period_is_refused(asked):
    with pytest.raises(PlanRefusal) as refused:
        compiled(UNALIGNED, asked)
    assert refused.value.code == "join.day_unmatched"


def test_with_no_period_it_is_read_on_its_newest_day_and_said():
    plan = compiled(UNRULED, NOW)
    assert "t1.\"base_dt\" = '2026-06-10'" in _joined_on(plan.sql)
    said = [n for n in plan.notes if n.code == "join.newest_day"]
    assert [n.params for n in said] == [{"table": "chars", "day": "2026-06-10"}]
    assert "days: newest base_dt=2026-06-10" in plan.explain
    assert run(UNRULED, NOW, ROWS) == [(115,)]
    # One partition of it, the newest, estimated so (its own join's ON keeps it).
    reads = scan_estimate.estimate(UNRULED, plan.sql).reads
    assert {r.partitions for r in reads if r.table == CHARS.id} == {1}


def test_a_rule_read_on_the_same_day_says_it_once():
    """Its inherited rule's note names the same table and day: the one note says both."""
    plan = compiled(UNALIGNED, NOW)
    codes = [n.code for n in plan.notes]
    assert "rows.inherited_day" in codes and "join.newest_day" not in codes


def test_with_no_period_an_aligned_join_reads_the_holdings_newest_day_of_it():
    plan = compiled(ALIGNED, NOW)
    assert "t1.\"base_dt\" BETWEEN '2026-06-10' AND '2026-06-10'" in _joined_on(plan.sql)
    assert "join.newest_day" not in {n.code for n in plan.notes}
    assert run(ALIGNED, NOW, ROWS) == [(115,)]


def test_a_join_aligned_on_days_named_apart_meets_each_row_s_own_day_by_both_names():
    """The aligned pair is (the child's date, the parent's): the characters' day may be
    named apart from the holdings' (snap_dt), each holding meeting its own day's
    character all the same."""
    chars = CHARS.model_copy(
        update={
            "columns": [
                c.model_copy(update={"name": "snap_dt"}) if c.name == "base_dt" else c
                for c in CHARS.columns
            ],
            "temporal_partition_keys": ["snap_dt"],
            "latest_partition": {"snap_dt": str(NEWEST)},
            "earliest_partition": {"snap_dt": str(FIRST)},
            "key_columns": ["snap_dt", "char_id"],
        }
    )
    known = snapshot(
        [HOLD, chars], [BY_CHARACTER.model_copy(update={"aligned_on": ("base_dt", "snap_dt")})]
    )
    plan = compiled(known, DAY_BY_DAY)
    assert 'CAST(t0."base_dt" AS VARCHAR) = CAST(t1."snap_dt" AS VARCHAR)' in _joined_on(plan.sql)
    assert "days: row's own: base_dt = snap_dt" in plan.explain
    assert [(r[0], r[1]) for r in run(known, DAY_BY_DAY, ROWS)] == ON_EACH_DAY


def test_a_parent_of_two_partition_keys_is_read_on_the_newest_of_each():
    """With no period, a joined snapshot partitioned by day and hour is read on its newest
    partition, both keys of it."""
    chars = next(t for t in UNRULED.tables if t.id == CHARS.id)
    hourly = chars.model_copy(
        update={
            "columns": [*chars.columns, column("base_hh", "string", "time", partition_key=True)],
            "temporal_partition_keys": ["base_dt", "base_hh"],
            "latest_partition": {"base_dt": str(NEWEST), "base_hh": "23"},
        }
    )
    plan = compiled(snapshot([HOLD, hourly], [BY_CHARACTER]), NOW)
    assert "t1.\"base_hh\" = '23'" in _joined_on(plan.sql)
    assert "days: newest base_dt=2026-06-10, base_hh=23" in plan.explain
