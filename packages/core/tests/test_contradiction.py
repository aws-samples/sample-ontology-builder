"""A contradictory inner query is rejected before it becomes a silent outer zero."""

from datetime import date

import pytest

from core.query.contradiction import contradiction, in_spec
from core.query.plan import PlanRefusal, compile_plan
from core.query.spec import Condition, Dimension, InnerQuery, Measure, QuerySpec
from core.tests.test_query_semantics import column, snapshot, table


def inner_case(second="2026-07-05 09:00:00"):
    events = table(
        "d.events",
        [
            column("id", "string", "identifier"),
            column("seen_at", "timestamp", "time"),
        ],
    )
    known = snapshot([events])
    spec = QuerySpec(
        answerable=True,
        over=InnerQuery(
            measures=[Measure(table=events.id, aggregation="count", label="n")],
            dimensions=[Dimension(table=events.id, column="id", label="id")],
            filters=[
                Condition(table=events.id, column="seen_at", op="in", value=[value])
                for value in ("2026-07-01 00:00:00", second)
            ],
        ),
        measures=[Measure(table="over", aggregation="count", label="groups")],
    )
    return known, spec


def test_distinct_single_value_in_conditions_in_inner_query_are_refused():
    known, spec = inner_case()
    assert in_spec(known, spec) == "d.events.seen_at"
    with pytest.raises(PlanRefusal) as error:
        compile_plan(known, spec, today_is=date(2026, 9, 27))
    assert error.value.code == "spec.contradiction"


def test_in_of_one_value_written_alone_is_that_value_beside_another():
    # A figure's own conditions, `in` of one value not in a list and `=` of another (or two
    # such): refused before SQL, never left to I17 to find in the plan's.
    events = table(
        "d.events",
        [column("id", "string", "identifier"), column("kind", "string", "code", values=["a", "b"])],
    )
    known = snapshot([events])
    for second in ("=", "in"):
        own = [
            Condition(table=events.id, column="kind", op="in", value="a"),
            Condition(table=events.id, column="kind", op=second, value="b"),
        ]
        spec = QuerySpec(
            answerable=True,
            measures=[Measure(table=events.id, aggregation="count", label="n", filters=own)],
        )
        assert in_spec(known, spec) == "d.events.kind"
        with pytest.raises(PlanRefusal) as error:
            compile_plan(known, spec, today_is=date(2026, 9, 27))
        assert error.value.code == "spec.contradiction"


def test_repeating_the_same_inner_condition_is_not_a_contradiction():
    known, spec = inner_case("2026-07-01 00:00:00")
    assert in_spec(known, spec) is None
    assert compile_plan(known, spec, today_is=date(2026, 9, 27)).sql


def test_outer_and_inner_conditions_are_separate_scopes():
    known, spec = inner_case("2026-07-01 00:00:00")
    spec.filters = [Condition(table="over", column="d0", op="=", value="another-group")]
    assert in_spec(known, spec) is None


@pytest.mark.parametrize(
    "condition",
    [
        "t.k IN ('a') AND t.k IN ('b')",
        "t.k = 'a' AND t.k IN ('b')",
        "t.k IN (CAST('2026-07-01' AS DATE)) AND t.k IN (CAST('2026-07-05' AS DATE))",
    ],
)
def test_sql_invariant_recognizes_a_single_value_in_as_equality(condition):
    assert contradiction(f"SELECT COUNT(*) FROM d AS t WHERE {condition}") == "t.k"


@pytest.mark.parametrize(
    "condition",
    [
        "t.k IN ('a', 'b') AND t.k = 'b'",
        "t.k IN ('a') OR t.k IN ('b')",
        "t.k NOT IN ('a') AND t.k = 'b'",
        "t.k IN ('2026-07-01') AND t.k = '20260701'",
    ],
)
def test_alternatives_and_equivalent_days_remain_valid(condition):
    assert contradiction(f"SELECT COUNT(*) FROM d AS t WHERE {condition}") is None


def test_nested_selects_reusing_an_alias_do_not_share_conditions():
    sql = (
        "SELECT (SELECT COUNT(CASE WHEN t.k IN ('b') THEN 1 END) "
        "FROM inner_rows AS t) AS n FROM outer_rows AS t WHERE t.k = 'a'"
    )
    assert contradiction(sql) is None
