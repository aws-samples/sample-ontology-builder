"""A note about a part's time bucket names only the figures counted by that bucket,
not another part's figures, which may be counted on a different date."""

from datetime import date

import pytest
from test_query_semantics import column, snapshot, table

from core.query.plan import PlanRefusal, compile_plan
from core.query.spec import Dimension, Measure, PlanSpec, QuerySpec, RelativePeriod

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


@pytest.mark.parametrize(
    "period,words,start,end",
    [
        (RelativePeriod(relative="last_n_months", n=3), "최근 3개월", "2026-06-27", "2026-09-26"),
        (
            RelativePeriod(relative="named_range", month=7, day=1, to_month=7, to_day=3),
            "7월 1일~7월 3일",
            "2026-07-01",
            "2026-07-03",
        ),
        (
            RelativePeriod(relative="month_last_week", month=8),
            "8월 마지막 주",
            "2026-08-31",
            "2026-09-06",
        ),
    ],
)
def test_a_relative_period_note_keeps_the_fields_its_words_need(period, words, start, end):
    spec = PlanSpec(answerable=True, measures=[FIGURES[0]], period=period)
    compiled = compile_plan(KNOWN, spec, today_is=date(2026, 9, 27))
    [said] = [n for n in compiled.head if n.code == "period.relative"]
    assert said.params["asked"].params == period.model_dump(
        include={"n", "month", "day", "to_month", "to_day"},
        exclude_none=True,
    )
    assert said.params["asked"].text == words
    assert (said.params["start"], said.params["end"]) == (start, end)
    assert said.text == f"{words}({start}~{end}) 기준입니다."


def test_an_entries_refusal_says_the_key_requirement_when_the_condition_is_placed_right():
    from test_plan_entered import KNOWN, USERS, churned, spec

    known = KNOWN.model_copy(update={"tables": [USERS.model_copy(update={"key_verified": False})]})
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(known, spec(churned("entries")), today_is=date(2026, 7, 29))
    assert refused.value.code == "condition.entries_where"
    assert refused.value.params == {"column": "user_type"}
    assert "날짜 파티션" in refused.value.text
    assert "검증된 대상 키" in refused.value.text


def test_a_snapshot_read_whole_names_only_its_own_dates_beside_a_part_of_another_table():
    from core.knowledge.model import MetricKnowledge
    from core.query.spec import Period

    def counted(name, label, time):
        return MetricKnowledge(
            id=f"club.members.{name}",
            name=name,
            label=label,
            table="club.members",
            aggregation="count",
            target_column=None,
            time_column=time,
        )

    members = table(
        "club.members",
        [
            column("base_dt", "string", "time", partition_key=True),
            column("joined_on", "date", "time"),
            column("left_on", "date", "time"),
        ],
        role="snapshot",
        temporal_partition_keys=["base_dt"],
        latest_partition={"base_dt": "2026-07-29"},
    )
    known = snapshot(
        [members, *KNOWN.tables],
        metrics=[counted("joined", "가입", "joined_on"), counted("left", "탈퇴", "left_on")],
    )
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(metric="club.members.joined", label="가입"),
            Measure(metric="club.members.left", label="탈퇴"),
            FIGURES[0],
        ],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 31)),
    )
    compiled = compile_plan(known, spec, today_is=date(2026, 9, 27))
    # Counted on its own dates, the snapshot is read as of one day within the period (D28),
    # not whole: no note says it read every partition (where it once named the visits' date).
    assert not [n for n in compiled.notes if n.code == "scan.all_partitions"]


@pytest.mark.parametrize(
    "figures, dates",
    [
        # Each figure on its own date: both dates, each once.
        (("joined_fee", "left_fee"), "joined_on, left_on"),
        (("joined_fee",), "joined_on"),
    ],
)
def test_a_snapshot_read_whole_names_every_date_its_period_is_on_and_every_key(figures, dates):
    """A sum along a snapshot's other dates is no state of one day (snap.as_of is a
    count's): every partition is read, the note naming the dates the period is on and each
    key of the partitions not filtered (the day and the hour)."""
    from core.knowledge.model import MetricKnowledge
    from core.query.spec import Period

    def summed(name, label, time):
        return MetricKnowledge(
            id=f"club.dues.{name}",
            name=name,
            label=label,
            table="club.dues",
            aggregation="sum",
            target_column="fee",
            time_column=time,
        )

    dues = table(
        "club.dues",
        [
            column("base_dt", "string", "time", partition_key=True),
            column("base_hh", "string", "time", partition_key=True),
            column("joined_on", "date", "time"),
            column("left_on", "date", "time"),
            column("fee", "double", "measure"),
        ],
        role="snapshot",
        temporal_partition_keys=["base_dt", "base_hh"],
        latest_partition={"base_dt": "2026-07-29", "base_hh": "23"},
    )
    known = snapshot(
        [dues],
        metrics=[
            summed("joined_fee", "가입 회비", "joined_on"),
            summed("left_fee", "탈퇴 회비", "left_on"),
        ],
    )
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric=f"club.dues.{f}", label=f) for f in figures],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 31)),
    )
    compiled = compile_plan(known, spec, today_is=date(2026, 9, 27))
    [whole] = [n for n in compiled.notes if n.code == "scan.all_partitions"]
    assert whole.params == {"table": "dues", "column": dates, "key": "base_dt, base_hh"}
