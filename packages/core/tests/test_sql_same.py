"""Two pieces of SQL are compared by what they compute (sql_same.py): what changes no value
is left out, a column is read through the steps that compute it, and a level is known to
show a table's rows once each by the columns counted unique. Synthetic warehouse only."""

from datetime import UTC, datetime

import pytest
import sqlglot

from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.exact_numbers import decimal_round, double_digits
from core.query.sql_same import Steps, grouped_by, normal, unique_sets

UNIQUE = {
    "db.orders": [frozenset({"id"})],
    "db.regions": [frozenset({"code"})],
    "db.prices": [frozenset({"product", "month"})],
}


def said(expression: str) -> str:
    return normal(sqlglot.parse_one(expression, dialect="trino"))


def steps(sql: str) -> Steps:
    return Steps.of(sqlglot.parse_one(sql, dialect="trino"))


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("o.amount > 100", '("O"."AMOUNT" > 100.0)'),
        ("o.amount > 100", "100 < amount"),
        ("o.amount <= 100", "100 >= amount"),
        ("a = b", "b = a"),
        ("a <> b", "b != a"),
        ("a = 1 AND b = 2 AND c = 3", "(c = 3 AND a = 1) AND b = 2"),
        ("a = 1 OR b = 2", "b = 2 OR a = 1"),
        ("a + b - c", "(b - c) + a"),
        ("a - (b - c)", "a + c - b"),
        ("a * b / c", "b / c * a"),
        ("a / NULLIF(b, 0)", "a / b"),
        ("a / NULLIF(CAST(b AS DOUBLE), 0)", "CAST(a AS DOUBLE) / b"),
        ("SUM(CAST(a AS DOUBLE)) / COUNT(*)", 'SUM("a") / COUNT(*)'),
        ("CAST(TRY_CAST(o.a AS DOUBLE) AS BIGINT) > 5", "a > 5"),
        ("a > CAST('0.5' AS DOUBLE)", "a > 0.50"),
        ("status = 'Done'", "o.status = 'done'"),
        ("a IN (1, 2)", "o.a IN (1.0, 2)"),
        ("a NOT LIKE 'x%'", "NOT o.a LIKE 'x%'"),
        ("a NOT LIKE 'x%' AND b = 1", "b = 1 AND NOT (a LIKE 'x%')"),
    ],
)
def test_what_changes_no_value_is_left_out(one, other):
    assert said(one) == said(other)


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("a > 100", "a >= 100"),
        ("a > 100", "a < 100"),
        ("a > 100", "a > 101"),
        ("a > 100", "b > 100"),
        ("a - b", "b - a"),
        ("a - (b - c)", "a - b - c"),
        ("a / b", "b / a"),
        ("a / NULLIF(b, 1)", "a / b"),
        ("a * NULLIF(b, 0)", "a * b"),
        ("a = 1 AND b = 2", "a = 1 OR b = 2"),
        ("a = 1 AND b = 2", "a = 1"),
        ("NOT a = 1", "a = 1"),
        ("a NOT LIKE 'x%'", "a LIKE 'x%'"),
        ("SUM(a)", "AVG(a)"),
        ("COUNT(DISTINCT a)", "COUNT(a)"),
        ("ROUND(a, 1)", "ROUND(a, 2)"),
        ("a = '1'", "a = 1"),
        ("COALESCE(a, 0) > 1", "a > 1"),
        ("SUM(a) OVER (PARTITION BY b)", "SUM(a)"),
        ("CASE WHEN a = 1 THEN b END", "CASE WHEN a = 1 THEN c END"),
    ],
)
def test_what_changes_a_value_is_kept(one, other):
    assert said(one) != said(other)


def test_the_host_s_own_reading_of_a_number_is_the_number():
    """A figure compared or rounded is written at the digits a double holds before it runs
    (exact_numbers): the model's plain form of it is the same figure."""
    amount = sqlglot.parse_one("SUM(o.amount) / COUNT(*)", dialect="trino")
    assert normal(double_digits(amount.copy())) == normal(amount)
    rounded = sqlglot.parse_one("ROUND(SUM(o.amount) / COUNT(*), 2)", dialect="trino")
    hosted = decimal_round(amount.copy(), 2)
    assert "FORMAT" in hosted.sql(dialect="trino").upper()
    assert normal(hosted) == normal(rounded)
    assert normal(hosted) != normal(sqlglot.parse_one("ROUND(SUM(amount) / COUNT(*), 1)"))


def test_a_condition_is_read_through_the_steps_computing_its_columns():
    query = steps(
        "WITH lines AS (SELECT o.region, o.score / NULLIF(o.amount, 0) AS rate FROM db.orders o), "
        "kept AS (SELECT l.region, l.rate * 100 AS pct FROM lines l) "
        "SELECT k.region FROM kept k WHERE k.pct > 5"
    )
    assert said("score / amount * 100 > 5") in set(query.conditions())
    assert said("100.0 * score / amount > 5") in set(query.conditions())
    assert said("score > 5") not in set(query.conditions())


def test_a_condition_on_a_group_s_figure_is_read_through_the_step_grouping_it():
    query = steps(
        "WITH per AS (SELECT o.region, SUM(o.score) - SUM(o.cost) AS net, COUNT(*) AS n "
        "FROM db.orders o GROUP BY 1) SELECT p.region FROM per p WHERE p.net / p.n >= 2"
    )
    assert said("(SUM(score) - SUM(cost)) / COUNT(*) >= 2") in set(query.conditions())


def test_a_column_two_sources_may_hold_is_read_as_its_name():
    """`rate` with no table named may be the table's own column: read as the step's figure
    it could be told as a condition the query does not hold."""
    query = steps(
        "WITH lines AS (SELECT o.region, o.score / o.amount AS rate FROM db.orders o) "
        "SELECT r.code FROM lines l JOIN db.regions r ON r.code = l.region WHERE rate > 5"
    )
    assert said("score / amount > 5") not in set(query.conditions())
    assert said("rate > 5") in set(query.conditions())
    named = steps(
        "WITH lines AS (SELECT o.region, o.score / o.amount AS rate FROM db.orders o) "
        "SELECT r.code FROM lines l JOIN db.regions r ON r.code = l.region WHERE l.rate > 5"
    )
    assert said("score / amount > 5") in set(named.conditions())


def test_a_figure_doubling_at_each_step_is_read_as_its_name_not_written_out():
    levels = ["s0 AS (SELECT o.amount AS v FROM db.orders o)"]
    levels += [f"s{i} AS (SELECT p.v * p.v + p.v AS v FROM s{i - 1} p)" for i in range(1, 40)]
    query = steps(f"WITH {', '.join(levels)} SELECT z.v FROM s39 z WHERE z.v > 1")
    assert max(map(len, query.conditions())) < 100_000


def test_what_a_level_makes_one_row_of_each_of():
    def keys(sql):
        select = sqlglot.parse_one(sql, dialect="trino")
        return [normal(k) for k in grouped_by(select)]

    assert keys("SELECT o.region AS r, SUM(o.score) FROM db.orders o GROUP BY 1") == ["region"]
    assert keys("SELECT o.region AS r, SUM(o.score) FROM db.orders o GROUP BY r") == ["region"]
    assert keys("SELECT DISTINCT o.region AS r, o.id FROM db.orders o") == ["region", "id"]
    assert keys("SELECT o.region FROM db.orders o") == []
    assert keys("SELECT o.region FROM db.orders o GROUP BY 7") == []


@pytest.mark.parametrize(
    ("sql", "once"),
    [
        ("SELECT o.id FROM db.orders o", True),
        ("SELECT o.id, SUM(o.score) OVER () AS s FROM db.orders o", True),
        # Another table met by a key of it adds no row; by anything else it may.
        ("SELECT o.id FROM db.orders o LEFT JOIN db.regions r ON r.code = o.region", True),
        ("SELECT o.id FROM db.orders o LEFT JOIN db.regions r ON r.label = o.region", False),
        ("SELECT o.id FROM db.orders o, db.regions r WHERE o.region = r.code", True),
        ("SELECT o.id FROM db.orders o CROSS JOIN db.regions r", False),
        # A key of two columns wants both, and one may be a value the query names.
        ("SELECT o.id FROM db.orders o JOIN db.prices p ON p.product = o.product", False),
        (
            "SELECT o.id FROM db.orders o JOIN db.prices p "
            "ON p.product = o.product AND p.month = '2026-11'",
            True,
        ),
        # What a subquery groups by, or shows once, is a key of it; one row of all adds none.
        (
            "SELECT o.id FROM db.orders o LEFT JOIN "
            "(SELECT l.order_id AS k, COUNT(*) AS n FROM db.lines l GROUP BY 1) t ON t.k = o.id",
            True,
        ),
        (
            "SELECT o.id FROM db.orders o LEFT JOIN "
            "(SELECT DISTINCT l.order_id AS k FROM db.lines l) t ON t.k = o.id",
            True,
        ),
        (
            "SELECT o.id FROM db.orders o LEFT JOIN "
            "(SELECT DISTINCT l.order_id AS k, l.item FROM db.lines l) t ON t.k = o.id",
            False,
        ),
        ("SELECT o.id FROM db.orders o CROSS JOIN (SELECT MAX(l.at) AS m FROM db.lines l) t", True),
        ("SELECT o.id FROM db.orders o CROSS JOIN (SELECT l.at AS m FROM db.lines l) t", False),
        # A table met only through one that repeats the row repeats it too.
        (
            "SELECT o.id FROM db.orders o JOIN db.lines l ON l.order_id = o.id "
            "JOIN db.regions r ON r.code = l.region",
            False,
        ),
        ("SELECT o.id FROM db.orders o CROSS JOIN UNNEST(o.tags) AS u(tag)", False),
        # Rows of the other side the table has none for, a group and a total are not its rows.
        ("SELECT o.id FROM db.orders o RIGHT JOIN db.regions r ON r.code = o.region", False),
        ("SELECT o.id FROM db.orders o FULL JOIN db.regions r ON r.code = o.region", False),
        ("SELECT o.region FROM db.orders o GROUP BY 1", False),
        ("SELECT COUNT(o.id) FROM db.orders o", False),
    ],
)
def test_a_level_shows_a_table_s_rows_once_each_by_the_columns_counted_unique(sql, once):
    assert steps(sql).once("db.orders", UNIQUE) is once


def test_only_a_counted_key_is_unique():
    def table(name, **known):
        return TableKnowledge(
            id=f"DB.{name}",
            source_id="s",
            database="DB",
            name=name,
            role="event",
            columns=[ColumnKnowledge(name="Id", type="bigint", role="identifier")],
            **known,
        )

    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime(2026, 11, 5, tzinfo=UTC),
        analysis_runs=[],
        tables=[
            table("Counted", key_columns=["Id"], key_verified=True),
            table("Guessed", key_columns=["Id"]),
            table("Beside", unique_sets=[["Id", "Region"]]),
        ],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )
    assert unique_sets(snapshot) == {
        "db.counted": [frozenset({"id"})],
        "db.guessed": [],
        "db.beside": [frozenset({"id", "region"})],
    }


def test_a_query_naming_two_tables_alike_has_no_levels_to_read_through():
    """What it selects from cannot be told apart: nothing is said of it, nor raised."""
    twice = steps("SELECT a.id FROM db.orders a JOIN db.regions a ON a.id = a.id WHERE a.id > 1")
    assert twice.levels == []
    assert not twice.once("db.orders", UNIQUE)
    assert list(twice.conditions()) == []


def test_a_number_moved_by_half_its_last_digit_is_the_number():
    """As a plan writes one beside a number worked out in doubles (exact_numbers.moved)."""
    assert said("n > 0.3 + 5E-16") == said("n > 0.3") != said("n >= 0.3")
    assert said("n BETWEEN 0.3 - 4.4E-16 AND 0.3 + 5E-16") == said("n = 0.3") == said("0.3 = n")
    assert said("n BETWEEN 0.3 AND 0.4") != said("n = 0.3")
    assert said("n > 0.3 + 5E-10") != said("n > 0.3")
