"""A condition on a value held on day after day, read as its entries or its holders and
said which (query/sticky.py): entries are the rows holding it whose entity's row of the
day before does not; the plan alone answers them (plan_only `entered`)."""

from datetime import date

import pytest
from test_query_semantics import _plain, _ran, column, loaded, snapshot, table

from core.knowledge.model import ValueDynamics
from core.query.plan import compile_plan
from core.query.plan.errors import ResolveError
from core.query.spec import Condition, ConditionTree, Dimension, Measure, Period, QuerySpec

USERS = table(
    "dw.users",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("guid", "string", "identifier"),
        column(
            "user_type",
            "string",
            "code",
            label="유저 유형",
            values=["ACTIVE", "CHURN", "RETURN"],
            value_dynamics={
                "CHURN": ValueDynamics(kind="sticky", held_share=0.998, pairs=7),
                "RETURN": ValueDynamics(kind="transition", held_share=0.0, pairs=7),
                "ACTIVE": ValueDynamics(kind="mixed", held_share=0.7, pairs=7),
            },
        ),
    ],
    role="snapshot",
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-07-28"},
    earliest_partition={"base_dt": "2026-07-24"},
    key_columns=["base_dt", "guid"],
    key_verified=True,
)
KNOWN = snapshot([USERS])
DAYS = ["2026-07-24", "2026-07-25", "2026-07-26", "2026-07-27", "2026-07-28"]
STATES = {
    "g1": ["ACTIVE", "CHURN", "CHURN", "CHURN", "CHURN"],  # entered 07-25
    "g2": ["ACTIVE", "ACTIVE", "ACTIVE", "ACTIVE", "CHURN"],  # entered 07-28
    "g3": [None, None, None, None, "CHURN"],  # first seen churned 07-28: entered
    "g4": ["CHURN"] * 5,  # held throughout
    "g5": ["ACTIVE", "ACTIVE", "ACTIVE", "ACTIVE", "RETURN"],
    "g6": ["CHURN", "ACTIVE", "CHURN", "CHURN", "CHURN"],  # entered again 07-26
}
ROWS = {
    "dw.users": [
        (day, guid, state)
        for guid, states in STATES.items()
        for day, state in zip(DAYS, states, strict=True)
        if state is not None
    ]
}
USERS_COUNTED = Measure(table="dw.users", aggregation="count_distinct", column="guid", label="유저")


def churned(reading=None, value="CHURN", op="="):
    return Condition(table="dw.users", column="user_type", op=op, value=value, reading=reading)


def spec(*filters, start="2026-07-28", end="2026-07-28", **extra):
    return QuerySpec(
        answerable=True,
        measures=[USERS_COUNTED],
        filters=list(filters),
        period=Period(start=date.fromisoformat(start), end=date.fromisoformat(end)),
        **extra,
    )


def planned(s: QuerySpec):
    """The answer's own columns of each row (the counts carried after them cut)."""
    c = compile_plan(KNOWN, s, today_is=date(2026, 7, 29))
    own = slice(0, -len(c.carried) or None)
    return [tuple(_plain(v) for v in r[own]) for r in _ran(loaded(KNOWN, ROWS), c.sql)], c


def test_entries_are_those_holding_it_whose_day_before_did_not():
    rows, compiled = planned(spec(churned("entries")))
    assert rows == [(2,)]  # g2 and g3 (new that day); not g1, g4, g6 who held it 07-27
    assert [n.code for n in compiled.notes if n.code.startswith("condition.")] == [
        "condition.entries"
    ]


def test_holders_are_everyone_holding_it_that_day_and_say_so():
    rows, compiled = planned(spec(churned("holders")))
    assert rows == [(5,)]
    assert "condition.holders" in [n.code for n in compiled.notes]


def test_entries_over_a_period_are_each_day_s_and_the_period_s_first_day_reads_the_day_before():
    rows, _ = planned(spec(churned("entries"), start="2026-07-26"))
    assert rows == [(3,)]  # g6 (07-26), g2, g3 (07-28); g1 held it on 07-25
    daily, _ = planned(
        spec(
            churned("entries"),
            start="2026-07-26",
            dimensions=[
                Dimension(
                    table="dw.users", column="base_dt", label="일", time_grain="day", fill=True
                )
            ],
        )
    )
    # Asked to fill, each day of the period is a row, a day no one entered it said as 0.
    assert {str(d)[:10]: n for d, n in daily} == {"2026-07-26": 1, "2026-07-27": 0, "2026-07-28": 2}


def test_entries_along_every_day_there_is_read_each_day_s_day_before():
    """How many entered it by day, of no period: every day is read, and so is the one before each.
    Read on the newest day's alone, every holder of an earlier day had entered it that day."""
    by_day = Dimension(table="dw.users", column="base_dt", label="일", time_grain="day")
    asked = QuerySpec(
        answerable=True,
        measures=[USERS_COUNTED],
        filters=[churned("entries")],
        dimensions=[by_day],
    )
    rows, _ = planned(asked)
    # On the first day there is, those who hold it: no day before it is known.
    entered = {"2026-07-24": 2, "2026-07-25": 1, "2026-07-26": 1, "2026-07-28": 2}
    assert {str(d)[:10]: n for d, n in rows if n} == entered
    by_month = by_day.model_copy(update={"time_grain": "month"})
    [(_, of_july)] = planned(asked.model_copy(update={"dimensions": [by_month]}))[0]
    assert of_july == 5  # g1, g2, g3 and g6 entered it, g4 and g6 held it on the first day
    # Along none, it is the newest day's, against the one before it.
    assert planned(asked.model_copy(update={"dimensions": []}))[0] == [(2,)]


def entries_beside(kind: str) -> ConditionTree:
    """Entries in a tree beside another condition on whose the rows are (cond.tree)."""
    other = Condition(table="dw.users", column="guid", op="=", value="g4")
    return ConditionTree.model_validate({kind: [churned("entries"), other]})


def test_entries_in_an_all_of_are_entries_and_in_an_alternative_are_refused():
    # An all_of written at the top is its conditions, each its own: entries as alone.
    rows, _ = planned(spec(entries_beside("all_of")))
    assert rows == [(0,)]  # g4 held it the day before
    for kind in ("any_of", "none_of"):
        with pytest.raises(ResolveError) as refused:
            planned(spec(entries_beside(kind)))
        assert refused.value.code == "condition.entries_alternative"


def test_the_day_before_is_read_on_its_own_partitions_never_every_one():
    _, compiled = planned(spec(churned("entries")))
    sql = compiled.sql
    assert "'2026-07-27'" in sql and "'2026-07-28'" in sql
    assert "'2026-07-26'" not in sql


def test_a_sticky_value_with_no_reading_is_sent_back_with_the_two_readings():
    with pytest.raises(ResolveError) as refused:
        planned(spec(churned()))
    assert refused.value.code == "condition.sticky_reading"
    assert "entries" in refused.value.text and "holders" in refused.value.text


def test_a_reading_of_a_value_that_takes_none_is_refused_too():
    with pytest.raises(ResolveError) as refused:
        planned(spec(churned("entries", value="RETURN")))
    assert refused.value.code == "condition.reading_unneeded"


@pytest.mark.parametrize(
    "asked",
    [
        spec(churned("entries")),
        spec(churned("entries"), start="2026-07-25"),
        spec(churned("holders"), start="2026-07-26"),
        spec(
            churned("entries"),
            start="2026-07-25",
            dimensions=[
                Dimension(table="dw.users", column="base_dt", label="일", time_grain="day")
            ],
        ),
    ],
)
def test_the_plan_s_entries_and_holders_are_the_definition_s(asked):
    """Definition table condition.entries (oracle D21): the plan's answer is the interpreter's."""
    from oracle.engine import differ

    outcome = differ(KNOWN, asked, ROWS)
    assert outcome.kind == "match", (outcome.kind, outcome.detail)


def _with_country(lifecycle=None, user_type_lifecycle=None):
    """The users with a country column whose every value is sticky (an attribute)."""
    country = column(
        "country",
        "string",
        "code",
        values=["KR", "US"],
        value_dynamics={
            "KR": ValueDynamics(kind="sticky", held_share=1.0, pairs=7),
            "US": ValueDynamics(kind="sticky", held_share=1.0, pairs=7),
        },
        lifecycle=lifecycle,
    )
    columns = [
        c.model_copy(update={"lifecycle": user_type_lifecycle}) if c.name == "user_type" else c
        for c in USERS.columns
    ]
    return snapshot([USERS.model_copy(update={"columns": [*columns, country]})])


def test_a_column_of_sticky_values_alone_is_an_attribute_and_takes_no_reading():
    from core.query.sticky import problems

    known = _with_country()
    korean = Condition(table="dw.users", column="country", op="=", value="KR")
    assert problems(known, spec(korean)) == []
    said = korean.model_copy(update={"reading": "holders"})
    assert [code for code, _ in problems(known, spec(said))] == ["condition.reading_unneeded"]


def test_a_person_says_which_columns_are_lifecycles_where_the_measure_cannot():
    from core.knowledge.edit import ColumnUpdate, apply_change
    from core.query.sticky import problems

    korean = Condition(table="dw.users", column="country", op="=", value="KR")
    assert [c for c, _ in problems(_with_country(lifecycle=True), spec(korean))] == [
        "condition.sticky_reading"
    ]
    # And unsays one: the lifecycle measured is no longer read so.
    assert problems(_with_country(user_type_lifecycle=False), spec(churned())) == []
    # Said through an edit, as any person's word on a column.
    marked = apply_change(
        _with_country(), ColumnUpdate(table="dw.users", column="country", lifecycle=True)
    )
    assert [c for c, _ in problems(marked, spec(korean))] == ["condition.sticky_reading"]


def _with_metrics():
    from core.knowledge.model import Filter, MetricKnowledge

    churn = MetricKnowledge(
        id="dw.users.churned",
        name="churned",
        label="이탈 유저 수",
        table="dw.users",
        aggregation="count_distinct",
        target_column="guid",
        time_column="base_dt",
        filters=[Filter(column="user_type", op="=", value="CHURN")],
    )
    users = MetricKnowledge(
        id="dw.users.users",
        name="users",
        label="유저 수",
        table="dw.users",
        aggregation="count_distinct",
        target_column="guid",
        time_column="base_dt",
    )
    return KNOWN.model_copy(update={"metrics": [churn, users]})


def metric_spec(metric, reading=None):
    return QuerySpec(
        answerable=True,
        measures=[Measure(metric=metric, label="m", reading=reading)],
        period=Period(start=date(2026, 7, 28), end=date(2026, 7, 28)),
    )


def test_a_metric_counting_a_sticky_value_is_read_by_its_measure_s_reading():
    known = _with_metrics()
    db = loaded(known, ROWS)

    def counted(s):
        c = compile_plan(known, s, today_is=date(2026, 7, 29))
        return [tuple(_plain(v) for v in r) for r in _ran(db, c.sql)], c

    entries, compiled = counted(metric_spec("dw.users.churned", "entries"))
    assert entries == [(2,)] and "condition.entries" in [n.code for n in compiled.notes]
    holders, _ = counted(metric_spec("dw.users.churned", "holders"))
    assert holders == [(5,)]
    with pytest.raises(ResolveError) as unsaid:
        counted(metric_spec("dw.users.churned"))
    assert unsaid.value.code == "measure.sticky_reading"
    with pytest.raises(ResolveError) as needless:
        counted(metric_spec("dw.users.users", "holders"))
    assert needless.value.code == "measure.reading_unneeded"
