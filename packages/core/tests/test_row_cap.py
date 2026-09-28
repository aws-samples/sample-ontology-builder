"""The cap on SQL another path wrote, checked by the engine: DuckDB runs the SQL as written
and as capped, and the capped rows are the first rows of the written ones, in order."""

import duckdb
import pytest
import sqlglot

from knoria_core.query.row_cap import at_most

CAP = 1001


@pytest.fixture(scope="module")
def db():
    db = duckdb.connect()
    db.execute("SET threads = 1")
    db.execute("CREATE SCHEMA game")
    db.execute(
        "CREATE TABLE game.sales AS SELECT i AS id, 'user-' || lpad(i::VARCHAR, 6, '0') AS "
        "player, (i * 7919) % 5000 AS amount, i % 7 AS channel FROM range(5000) t(i)"
    )
    db.execute(
        "CREATE TABLE game.refunds AS SELECT i + 100000 AS id, i % 3000 AS amount "
        "FROM range(3000) t(i)"
    )
    return db


def rows(db, sql: str) -> list[tuple]:
    return db.execute(sqlglot.transpile(sql, read="trino", write="duckdb")[0]).fetchall()


ORDERED = [
    # Ordered in full: the capped rows are the written ones' first, in order.
    "SELECT player, amount FROM game.sales ORDER BY amount DESC, id",
    'SELECT player AS "유저", amount AS "매출" FROM game.sales ORDER BY 2 DESC, 1 -- 상위',
    "SELECT id, amount FROM game.sales UNION ALL SELECT id, amount FROM game.refunds "
    "ORDER BY amount, id",
    "WITH ranked AS (SELECT player, amount, row_number() OVER (ORDER BY amount DESC, id) AS n "
    "FROM game.sales) SELECT player, n FROM ranked ORDER BY n",
    "SELECT channel, id FROM game.sales ORDER BY channel, id OFFSET 3",
    "SELECT id FROM game.sales ORDER BY id DESC LIMIT 4000",
    "SELECT id FROM game.sales ORDER BY id FETCH FIRST 4500 ROWS ONLY",
    "SELECT id FROM game.sales ORDER BY id;",
    "SELECT id FROM game.sales ORDER BY id LIMIT ALL",
]


@pytest.mark.parametrize("sql", ORDERED)
def test_the_capped_rows_are_the_first_rows_in_their_order(db, sql):
    written = rows(db, sql)
    assert len(written) > CAP

    capped = rows(db, at_most(sql, CAP))

    assert capped == written[:CAP]


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT id FROM game.sales ORDER BY id LIMIT 10",
        "SELECT channel, sum(amount) AS total FROM game.sales GROUP BY channel ORDER BY 2 DESC",
        "SELECT id FROM game.sales ORDER BY id FETCH FIRST 5 ROWS ONLY",
    ],
)
def test_a_query_that_reads_no_more_runs_as_written(db, sql):
    assert rows(db, at_most(sql, CAP)) == rows(db, sql)


def test_a_query_already_limited_below_the_cap_is_the_same_text():
    sql = "SELECT id FROM game.sales ORDER BY id LIMIT 10"

    assert at_most(sql, CAP) == sql


def test_the_cap_goes_on_the_top_level_not_on_a_subquery(db):
    # The inner LIMIT is the query's own; the cap is the outer one's.
    sql = "SELECT id FROM (SELECT id FROM game.sales ORDER BY id LIMIT 4000) ORDER BY id DESC"

    assert rows(db, at_most(sql, CAP)) == rows(db, sql)[:CAP]


def test_an_unordered_query_keeps_rows_it_returns(db):
    sql = "SELECT id, amount FROM game.sales WHERE channel < 3"
    written = set(rows(db, sql))

    capped = rows(db, at_most(sql, CAP))

    assert len(capped) == CAP and set(capped) <= written


@pytest.mark.parametrize(
    "sql", ["not sql at all ((", "SELECT 1; SELECT 2", "DELETE FROM game.sales", ""]
)
def test_what_is_not_one_query_is_left_to_the_firewall(sql):
    assert at_most(sql, CAP) == sql
