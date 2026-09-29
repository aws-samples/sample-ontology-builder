"""I15 (COMPILER-DESIGN.md §2.4): what a plan reads is estimated from its nodes, and a
question over the scan budget is refused before anything runs, saying how far to narrow
it. Synthetic tables: a daily snapshot of each subject's holdings, the changes to them,
and the subjects' masters their rules and conditions are read through."""

import sys
from datetime import date
from pathlib import Path

import pytest

from knoria_core.knowledge.model import MetricKnowledge, SharedAxis
from knoria_core.query.plan import QUESTION_SCAN_BUDGET_BYTES, PlanRefusal, compile_plan
from knoria_core.query.plan.cost import Read, _grain, _parent_read, partitions_in
from knoria_core.query.plan.resolve import _bound_join, bound_table
from knoria_core.query.spec import Condition, Dimension, Measure, Period, QuerySpec, RowsIn

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, join, snapshot, table

T = date(2026, 9, 27)
GB = 1024**3
HOLDINGS = table(
    "x.holdings",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("subject_id", "string", "identifier"),
        column("item_cd", "string", "code"),
        column("held", "double", "measure"),
    ],
    role="snapshot",
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-07-29"},
)
CHANGES = table(
    "x.changes",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("subject_id", "string", "identifier"),
        column("item_cd", "string", "code"),
        column("got", "double", "measure"),
        column("used", "double", "measure"),
    ],
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-07-29"},
)
SUBJECTS = table(
    "x.subjects",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("subject_id", "string", "identifier"),
        column("owner_id", "string", "identifier"),
        column("level", "bigint", "measure"),
        column("excluded_yn", "string", "code", excludes_rows_when="Y"),
    ],
    role="snapshot",
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-07-29"},
    key_columns=["base_dt", "subject_id"],
    key_verified=True,
)
OWNERS = table(
    "x.owners",
    [
        column("owner_id", "string", "identifier"),
        column("excluded_yn", "string", "code", excludes_rows_when="Y"),
    ],
    role="dimension",
    key_columns=["owner_id"],
    key_verified=True,
)
HELD = MetricKnowledge(
    id="x.holdings.held",
    name="held",
    label="보유량",
    table="x.holdings",
    aggregation="sum",
    target_column="held",
    time_column="base_dt",
)
GOT = MetricKnowledge(
    id="x.changes.got",
    name="got",
    label="획득량",
    table="x.changes",
    aggregation="sum",
    target_column="got",
    time_column="base_dt",
)
USED = GOT.model_copy(
    update={"id": "x.changes.used", "name": "used", "label": "사용량", "target_column": "used"}
)
KNOWN = snapshot(
    [HOLDINGS, CHANGES, SUBJECTS, OWNERS],
    [
        join("x.holdings", "x.subjects", ("subject_id", "subject_id")),
        join("x.changes", "x.subjects", ("subject_id", "subject_id")),
        join("x.subjects", "x.owners", ("owner_id", "owner_id")),
    ],
    [HELD, GOT, USED],
)
# Bytes of one partition, as profiles measure them.
SIZES = {"x.holdings": 5 * GB, "x.changes": 1 * GB, "x.subjects": GB // 2, "x.owners": GB // 8}
WEEK = Period(start=date(2026, 6, 1), end=date(2026, 6, 7))
ITEMS = ["i1", "i2"]


def asked(measures, **fields) -> QuerySpec:
    return QuerySpec(answerable=True, measures=measures, **fields)


def refused(spec, **options) -> PlanRefusal:
    with pytest.raises(PlanRefusal) as error:
        compile_plan(KNOWN, spec, today_is=T, scan_sizes=SIZES, **options)
    return error.value


def test_each_read_is_counted_from_the_node_that_says_which_partitions():
    held = Measure(metric="x.holdings.held", label="보유량")
    c = compile_plan(
        KNOWN, asked([held], period=WEEK), today_is=T, scan_sizes=SIZES, budget_bytes=100 * GB
    )
    assert c.cost is not None
    reads = {(r.table, r.partitions, r.by_period) for r in c.cost.reads}
    # Seven days of the snapshot; the rules read the subjects' newest partition, and the
    # owners they reach through it, once each.
    assert reads == {("x.holdings", 7, True), ("x.subjects", 1, False), ("x.owners", 1, False)}
    assert c.cost.partitions == 9
    assert c.cost.known_bytes == 7 * 5 * GB + GB // 2 + GB // 8
    # No period: the newest partition only.
    newest = compile_plan(KNOWN, asked([held]), today_is=T, scan_sizes=SIZES)
    assert next(r for r in newest.cost.reads if r.table == "x.holdings").partitions == 1


def test_a_question_over_the_budget_is_refused_before_it_runs_saying_how_far_to_narrow_it():
    held = Measure(metric="x.holdings.held", label="보유량")
    month = Period(start=date(2026, 6, 1), end=date(2026, 6, 30))
    error = refused(asked([held], period=month))
    assert error.code == "cost.over_budget"
    # 30 days of 5GB; the rules' reads (0.6GB) do not follow the period.
    assert error.params["estimate"] == "150.6GB" and error.params["budget"] == "20.0GB"
    assert "기간을 3일로 좁히면 약 15.6GB입니다." in error.text
    # Narrowed so, it runs.
    three = Period(start=date(2026, 6, 1), end=date(2026, 6, 3))
    assert compile_plan(KNOWN, asked([held], period=three), today_is=T, scan_sizes=SIZES).sql


def test_a_budget_is_a_setting_and_a_day_over_it_says_so():
    held = Measure(metric="x.holdings.held", label="보유량")
    error = refused(asked([held], period=WEEK), budget_bytes=4 * GB)
    assert "하루로 좁혀도 약 5.6GB" in error.text
    assert QUESTION_SCAN_BUDGET_BYTES == 20 * GB


def test_what_is_not_sized_is_not_refused_and_the_answer_says_so():
    held = Measure(metric="x.holdings.held", label="보유량")
    month = Period(start=date(2026, 6, 1), end=date(2026, 6, 30))
    c = compile_plan(KNOWN, asked([held], period=month), today_is=T, scan_sizes={})
    assert "scan.unsized" in [n.code for n in c.notes]
    # Without sizes asked for, nothing is estimated in bytes and nothing is said.
    quiet = compile_plan(KNOWN, asked([held], period=month), today_is=T)
    assert quiet.cost is not None and quiet.cost.known_bytes == 0
    assert "scan.unsized" not in [n.code for n in quiet.notes]
    # A series of every partition: the knowledge holds no first partition to count from.
    by_day = Dimension(table="x.changes", column="base_dt", label="일", time_grain="day")
    got = Measure(metric="x.changes.got", label="획득량")
    series = compile_plan(KNOWN, asked([got], dimensions=[by_day]), today_is=T, scan_sizes=SIZES)
    assert next(r for r in series.cost.reads if r.table == "x.changes").partitions is None
    assert "x.changes" in series.cost.unsized


def test_a_partition_of_a_month_or_a_year_is_one_read_of_it():
    # A period on a key of months cannot be read as days yet (date.form_unknown); what a
    # range of it reads is counted all the same.
    assert partitions_in("day", date(2026, 6, 1), date(2026, 6, 7)) == 7
    assert partitions_in("month", date(2026, 5, 20), date(2026, 7, 2)) == 3
    assert partitions_in("year", date(2025, 12, 31), date(2026, 1, 1)) == 2
    assert partitions_in("day", date(2026, 6, 2), date(2026, 6, 1)) == 0


def test_figures_of_two_tables_over_a_week_are_refused_before_anything_runs():
    """A drill-across shaped like a live question: a snapshot's holdings beside the
    changes to them, by day, for two items, of subjects of a level, over a week. The two
    tables' item codes are one axis (measured), so each condition reads on both."""
    shared = SharedAxis(
        id="items",
        table="x.holdings",
        column="item_cd",
        other_table="x.changes",
        other_column="item_cd",
        shared=2,
        overlap=1.0,
    )
    knowledge = KNOWN.model_copy(update={"shared_axes": [shared]})
    spec = asked(
        [
            Measure(metric="x.holdings.held", label="보유량"),
            Measure(metric="x.changes.got", label="획득량"),
            Measure(metric="x.changes.used", label="사용량"),
        ],
        dimensions=[
            Dimension(table="x.holdings", column="base_dt", label="일자", time_grain="day")
        ],
        filters=[
            Condition(table="x.holdings", column="item_cd", op="in", value=ITEMS),
            Condition(table="x.changes", column="item_cd", op="in", value=ITEMS),
            Condition(table="x.subjects", column="level", op=">=", value="30"),
        ],
        period=WEEK,
    )
    # Planned (the two tables' parts met on the day), and estimated from that plan.
    planned = compile_plan(knowledge, spec, today_is=T, scan_sizes=SIZES, budget_bytes=100 * GB)
    assert planned.cost is not None
    reads = sorted((r.table, r.partitions) for r in planned.cost.reads)
    # Each part: its 7 days, the subjects joined for the level and read by the rules, the
    # owners the rules reach.
    assert reads == [
        ("x.changes", 7),
        ("x.holdings", 7),
        ("x.owners", 1),
        ("x.owners", 1),
        ("x.subjects", 1),
        ("x.subjects", 1),
        ("x.subjects", 1),
        ("x.subjects", 1),
    ]
    with pytest.raises(PlanRefusal) as error:
        compile_plan(knowledge, spec, today_is=T, scan_sizes=SIZES)
    assert error.value.code == "cost.over_budget"
    assert (error.value.params["partitions"], error.value.params["estimate"]) == (20, "44.2GB")
    assert "기간을 2일로 좁히면 약 14.2GB입니다." in error.value.text


def test_a_range_of_months_or_years_counts_across_the_turn_of_a_year():
    assert partitions_in("month", date(2025, 11, 15), date(2026, 2, 1)) == 4
    assert partitions_in("year", date(2024, 6, 1), date(2026, 1, 1)) == 3
    assert partitions_in("month", date(2026, 7, 1), date(2026, 6, 30)) == 0


def test_a_partition_holds_a_day_a_month_or_a_year_as_its_newest_is_written():
    def grain(latest, keys=("base_dt",)):
        t = CHANGES.model_copy(
            update={"latest_partition": latest, "temporal_partition_keys": list(keys)}
        )
        return _grain(bound_table(t))

    assert grain({"base_dt": "2026-07-29"}) == "day"
    assert grain({"base_dt": "202607"}) == "month"
    assert grain({"base_dt": "2026-07"}) == "month"
    assert grain({"base_dt": "2026"}) == "year"
    # Not known: a day each.
    assert grain({}) == "day"
    assert grain({"base_dt": "latest"}) == "day"
    unkeyed = OWNERS
    assert _grain(bound_table(unkeyed)) == "day"


def test_a_parent_is_read_by_its_newest_partition_or_by_the_child_s_days():
    child = (7, True)
    sizes = {"x.subjects": 3}
    by_day = _bound_join(
        KNOWN, KNOWN.joins[0].model_copy(update={"aligned_on": ("base_dt", "base_dt")})
    )
    assert _parent_read(by_day, child, sizes) == Read("x.subjects", 7, 3, True)
    newest = _bound_join(KNOWN, KNOWN.joins[0])
    assert _parent_read(newest, child, sizes) == Read("x.subjects", 1, 3)
    unknown = _bound_join(
        KNOWN, KNOWN.joins[0], parent=SUBJECTS.model_copy(update={"latest_partition": {}})
    )
    assert _parent_read(unknown, child, sizes) == Read("x.subjects", None, 3)
    owners = _bound_join(KNOWN, KNOWN.joins[2])
    assert _parent_read(owners, child, {}) == Read("x.owners", 1, None)


def test_a_refusal_over_the_budget_names_what_it_reads_and_when_no_narrowing_fits():
    held = Measure(metric="x.holdings.held", label="보유량")
    month = Period(start=date(2026, 6, 1), end=date(2026, 6, 30))
    error = refused(asked([held], period=month))
    assert error.params["partitions"] == 32
    assert error.params["tables"] == "x.holdings, x.subjects, x.owners"
    # Reads that follow no period (the newest partition) over the budget: no period fits.
    fixed = refused(asked([held]), budget_bytes=GB)
    assert "기간을 좁혀도 한도를 넘습니다" in fixed.text
    # Within the budget exactly: not refused.
    assert compile_plan(
        KNOWN,
        asked([held], period=WEEK),
        today_is=T,
        scan_sizes=SIZES,
        budget_bytes=7 * 5 * GB + GB // 2 + GB // 8,
    ).sql


def test_a_day_s_range_reads_its_one_partition_and_a_table_of_none_is_read_once():
    assert partitions_in("day", date(2026, 6, 1), date(2026, 6, 1)) == 1
    assert partitions_in("month", date(2026, 6, 1), date(2026, 6, 1)) == 1
    owners = Measure(table="x.owners", aggregation="count", label="소유자")
    c = compile_plan(KNOWN, asked([owners]), today_is=T, scan_sizes=SIZES)
    assert {(r.table, r.partitions, r.by_period) for r in c.cost.reads} == {("x.owners", 1, False)}


def test_a_parent_joined_by_its_day_is_read_on_the_child_s_days_rules_too():
    aligned = KNOWN.model_copy(
        update={
            "joins": [
                j.model_copy(update={"aligned_on": ("base_dt", "base_dt")})
                if j.child_table == "x.holdings"
                else j
                for j in KNOWN.joins
            ]
        }
    )
    held = Measure(metric="x.holdings.held", label="보유량")
    by_owner = Dimension(table="x.subjects", column="owner_id", label="소유자")
    c = compile_plan(
        aligned,
        asked([held], period=WEEK, dimensions=[by_owner]),
        today_is=T,
        scan_sizes=SIZES,
        budget_bytes=100 * GB,
    )
    reads = {(r.table, r.partitions, r.by_period) for r in c.cost.reads}
    # The subjects joined (and their rule read) on the holdings' seven days.
    assert ("x.subjects", 7, True) in reads
    assert ("x.subjects", 1, False) not in reads


def test_a_refusal_no_narrowing_fits_says_to_read_less_instead():
    held = Measure(metric="x.holdings.held", label="보유량")
    fixed = refused(asked([held]), budget_bytes=GB)
    assert fixed.params["alternative"] == (
        "기간을 좁혀도 한도를 넘습니다. 테이블이나 기준을 줄여 주세요."
    )
    day = refused(asked([held], period=WEEK), budget_bytes=4 * GB)
    assert day.params["alternative"] == (
        "기간을 하루로 좁혀도 약 5.6GB라 한도를 넘습니다. 테이블이나 기준을 줄여 주세요."
    )


def test_how_far_to_narrow_is_said_from_the_reads_that_follow_the_period():
    held = Measure(metric="x.holdings.held", label="보유량")

    def alternative(sizes, budget):
        with pytest.raises(PlanRefusal) as error:
            compile_plan(
                KNOWN,
                asked([held], period=WEEK),
                today_is=T,
                scan_sizes=sizes,
                budget_bytes=budget,
            )
        return error.value.params["alternative"]

    # Only reads that follow no period are sized: narrowing it frees nothing.
    assert alternative({"x.subjects": 3 * GB}, GB) == (
        "기간을 좁혀도 한도를 넘습니다. 테이블이나 기준을 줄여 주세요."
    )
    # Those alone are over it: not even a day fits.
    over = {"x.holdings": 5 * GB, "x.subjects": 3 * GB}
    assert alternative(over, 2 * GB) == (
        "기간을 하루로 좁혀도 약 8.0GB라 한도를 넘습니다. 테이블이나 기준을 줄여 주세요."
    )
    # One day fits, and not two.
    one = GB // 2 + GB // 8 + 5 * GB + 5 * GB // 2
    assert alternative(SIZES, one) == "기간을 1일로 좁히면 약 5.6GB입니다."


def test_rows_elsewhere_are_read_beside_the_rows_counted():
    held = Measure(metric="x.holdings.held", label="보유량")
    spec = asked([held], period=WEEK, rows_in=[RowsIn(table="x.changes")])
    c = compile_plan(KNOWN, spec, today_is=T, scan_sizes=SIZES, budget_bytes=100 * GB)
    tables = [r.table for r in c.cost.reads]
    assert "x.holdings" in tables and "x.changes" in tables
