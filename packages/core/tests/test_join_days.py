"""A join aligned by date compares the two days as text: written alike, they meet; not
(a DATE against 20260701), they would meet no row, and every row would silently go
unjoined (a breakdown all in its NULL group, a rule that leaves nothing out). Such a join
is refused with a code, on every path that joins: the compiler's, a rule's, the plan's,
the SQL the model writes over the catalog, the metric check."""

from datetime import date

import pytest
from test_query_semantics import column, compiled, join, run, snapshot, table

from knoria_core.knowledge.model import MetricKnowledge
from knoria_core.knowledge.sql import JoinDayMismatch, aligned_days, day_format
from knoria_core.query.direct import catalog
from knoria_core.query.plan import PlanRefusal
from knoria_core.query.spec import Dimension, Measure, Period, QuerySpec


def daily(day_type="string", newest="2026-07-29", **extra):
    return table(
        "dw.daily_users",
        [
            column("base_dt", day_type, "time", partition_key=True),
            column("guid", "string", "identifier"),
            column("country_cd", "string", "code"),
            column("test_yn", "string", "code", **extra),
        ],
        role="snapshot",
        temporal_partition_keys=["base_dt"],
        latest_partition={"base_dt": newest},
        grain_columns=["guid"],
        key_columns=["base_dt", "guid"],
        key_verified=True,
    )


def sales(day_type="string", newest="2026-07-29"):
    return table(
        "dw.sales",
        [
            column("base_dt", day_type, "time", partition_key=True),
            column("txn_id", "string", "identifier"),
            column("guid", "string", "identifier"),
            column("amt", "double", "measure"),
        ],
        temporal_partition_keys=["base_dt"],
        latest_partition={"base_dt": newest},
        grain_columns=["txn_id"],
        key_columns=["base_dt", "txn_id"],
        key_verified=True,
    )


TO_USER = join("dw.sales", "dw.daily_users", ("guid", "guid")).model_copy(
    update={"aligned_on": ("base_dt", "base_dt")}
)
AMT = MetricKnowledge(
    id="dw.sales.amt",
    name="amt",
    label="매출",
    table="dw.sales",
    aggregation="sum",
    target_column="amt",
    time_column="base_dt",
)
BY_COUNTRY = QuerySpec(
    answerable=True,
    period=Period(start=date(2026, 7, 27), end=date(2026, 7, 29)),
    measures=[Measure(metric=AMT.id, label="매출")],
    dimensions=[Dimension(table="dw.daily_users", column="country_cd", label="국가")],
)
# A DATE child against a parent partition written 20260729.
MISMATCHED = snapshot([daily(newest="20260729"), sales(day_type="date")], [TO_USER], [AMT])


@pytest.mark.parametrize(
    ("day_type", "newest", "form"),
    [
        ("date", "2026-07-29", "iso_date"),
        ("string", "2026-07-29", "iso_date"),
        ("string", "20260729", "compact_date"),
        ("string", "2026-07-29 00:00:00", "iso_time"),
        ("timestamp", "2026-07-29 00:00:00", None),  # cast to text it carries a time
        ("string", "2026-07", None),  # a partition of months: not a day
    ],
)
def test_a_day_is_written_as_measured(day_type, newest, form):
    assert day_format(sales(day_type, newest), "base_dt") == form


def test_a_text_day_whose_form_was_not_measured_cannot_be_aligned():
    unmeasured = sales().model_copy(update={"latest_partition": {}})
    assert day_format(unmeasured, "base_dt") is None
    with pytest.raises(JoinDayMismatch):
        aligned_days(TO_USER, unmeasured, daily())


def test_days_written_alike_are_aligned_a_date_and_iso_text_too():
    assert aligned_days(TO_USER, sales(), daily()) == ("base_dt", "base_dt")
    assert aligned_days(TO_USER, sales(day_type="date"), daily()) == ("base_dt", "base_dt")


def test_the_compiler_refuses_a_join_whose_days_differ_rather_than_meeting_no_row():
    """Before: every sale in the NULL country group, the total right, the breakdown
    silently wrong."""
    with pytest.raises(PlanRefusal) as refused:
        compiled(MISMATCHED, BY_COUNTRY)
    assert refused.value.code == "join.day_form"


def test_days_written_alike_still_join_on_each_day():
    rows = {
        "dw.daily_users": [("2026-07-28", "u1", "KR", "N"), ("2026-07-29", "u1", "US", "N")],
        "dw.sales": [("2026-07-28", "s1", "u1", 1.0), ("2026-07-29", "s2", "u1", 10.0)],
    }
    same = snapshot([daily(), sales()], [TO_USER], [AMT])
    assert sorted(run(same, BY_COUNTRY, rows)) == [("KR", 1.0), ("US", 10.0)]


def test_a_rule_through_such_a_join_is_refused_and_its_table_not_offered_to_sql(caplog):
    """A user flagged as a test account: the rule reaches the sale through the join. Its
    days not written alike, the rule could leave nothing out: the compiler refuses, the
    catalog for the SQL the model writes leaves the table out, and the metric is not
    valid."""
    from knoria_core.knowledge.verify import verify_metrics

    flagged = snapshot(
        [
            daily(newest="20260729", excludes_rows_when="Y", exclusion_scope="entity"),
            sales(day_type="date"),
        ],
        [TO_USER.model_copy(update={"cardinality": "N:1"})],
        [AMT],
    )
    total = QuerySpec(
        answerable=True,
        period=BY_COUNTRY.period,
        measures=[Measure(metric=AMT.id, label="매출")],
    )
    with pytest.raises(PlanRefusal) as refused:
        compiled(flagged, total)
    assert refused.value.code == "join.day_form"
    with caplog.at_level("WARNING", logger="knoria_core.query.direct"):
        offered = {t["table"] for t in catalog(flagged)["tables"]}
    assert "dw.sales" not in offered
    # Left out with its code, the table and the join (no values): explained and counted.
    [said] = [r.getMessage() for r in caplog.records if "join.day_form" in r.getMessage()]
    assert said == f"join.day_form table=dw.sales join={TO_USER.id}"
    [checked] = verify_metrics(flagged, lambda _sql: None).metrics
    assert checked.status == "invalid" and any("join.day_form" in p for p in checked.problems)


def test_the_plan_compiler_refuses_it_with_its_code():
    from knoria_core.query.plan.errors import ResolveError
    from knoria_core.query.plan.resolve import resolve

    with pytest.raises(ResolveError) as refused:
        resolve(MISMATCHED, BY_COUNTRY, today=date(2026, 7, 30))
    assert refused.value.code == "join.day_form"
