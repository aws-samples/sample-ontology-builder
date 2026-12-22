"""A WITH RECURSIVE is written as the engine takes it and read as the engine reads it
(query/recursive_with.py): what a recursive part reads of its own query is named by the
query's column list, every query of it lists its columns, and nothing of what it computes
or of what a person may not read changes."""

import pytest
import sqlglot
from sqlglot import exp

from core.analysis.athena import QueryFailed
from core.query.exact_numbers import exact_numbers
from core.query.firewall import DataScope, Refused, guard_sql, source_columns
from core.query.recursive_with import recursion_listed

from .test_query_semantics import _ran, column, loaded, snapshot, table

STAFF = snapshot(
    [
        table(
            "hr.staff",
            [
                column("staff_id", "bigint", "identifier"),
                column("boss_id", "bigint", "identifier"),
                column("pay", "bigint", "measure"),
            ],
        ),
        table(
            "hr.site",
            [column("site_id", "bigint", "identifier"), column("order", "string", "attribute")],
        ),
    ]
)
ROWS = {
    "hr.staff": [(1, None, 90), (2, 1, 50), (3, 1, 40), (4, 2, 30), (5, 4, 20), (6, 3, 10)],
    "hr.site": [(1, "x"), (2, "y")],
}
STEP = "SELECT t.top, s.staff_id FROM t JOIN hr.staff s ON s.boss_id = t.member"
ASKED = "SELECT top, count(*) AS n FROM t GROUP BY top ORDER BY top"
BELOW = [(2, 2), (3, 1)]


def read(sql: str) -> str:
    """The SQL as it runs, past the check every path's SQL passes."""
    listed = recursion_listed(sql, STAFF)
    guard_sql(listed, source_columns(STAFF))
    return exact_numbers(listed, STAFF)


def lists(sql: str) -> dict[str, list[str]]:
    tree = sqlglot.parse_one(sql, dialect="trino")
    return {c.alias: [i.name for i in c.args["alias"].columns] for c in tree.find_all(exp.CTE)}


@pytest.mark.parametrize(
    "first",
    [
        # Listed, the first part's columns named otherwise or not at all.
        "t(top, member) AS (SELECT s.boss_id, s.staff_id",
        "t(top, member) AS (SELECT s.boss_id AS a, s.staff_id AS b",
        # Not listed.
        "t AS (SELECT s.boss_id AS top, s.staff_id AS member",
    ],
)
def test_a_recursive_part_reads_its_query_by_the_column_list(first):
    sql = (
        f"WITH RECURSIVE {first} FROM hr.staff s WHERE s.boss_id IN (2, 3) "
        f"UNION ALL {STEP}) {ASKED}"
    )
    ran = read(sql)
    assert lists(ran) == {"t": ["top", "member"]}
    assert _ran(loaded(STAFF, ROWS), ran) == BELOW


def test_a_column_the_list_does_not_name_is_still_refused():
    sql = (
        "WITH RECURSIVE t(top, member) AS (SELECT s.boss_id, s.staff_id FROM hr.staff s "
        "UNION ALL SELECT t.boss_id, s.staff_id FROM t JOIN hr.staff s ON s.boss_id = t.member) "
        "SELECT count(*) FROM t"
    )
    with pytest.raises(Refused, match="boss_id"):
        guard_sql(sql, source_columns(STAFF))


def test_a_column_kept_from_the_person_is_not_read_under_the_lists_name():
    no_pay = DataScope(denied_columns=frozenset({"hr.staff.pay"}))
    for first in ("SELECT s.staff_id, s.pay", "SELECT s.staff_id, s.pay AS amount"):
        sql = (
            f"WITH RECURSIVE t(member, amount) AS ({first} FROM hr.staff s UNION ALL "
            "SELECT s.staff_id, t.amount FROM t JOIN hr.staff s ON s.boss_id = t.member) "
            "SELECT sum(amount) FROM t"
        )
        guard_sql(sql, source_columns(STAFF))
        with pytest.raises(Refused, match="pay"):
            guard_sql(sql, source_columns(STAFF), no_pay)


def test_a_star_beside_a_recursion_is_listed_as_the_columns_it_stands_for():
    sql = (
        "WITH RECURSIVE s AS (SELECT * FROM hr.site), "
        "k AS (SELECT s.*, row_number() OVER (ORDER BY site_id) AS nth FROM s), "
        "n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 3) "
        "SELECT count(*) AS c, max(k.nth) AS m, (SELECT max(i) FROM n) AS i FROM k"
    )
    ran = read(sql)
    assert lists(ran)["s"] == ["site_id", "order"]
    assert lists(ran)["k"] == ["site_id", "order", "nth"]
    assert '"*"' not in ran
    assert _ran(loaded(STAFF, ROWS), ran) == [(2, 2, 3)]


@pytest.mark.parametrize(
    "query",
    [
        "SELECT * FROM hr.staff JOIN hr.site USING (staff_id)",  # one column of two
        "SELECT * FROM hr.staff a JOIN hr.staff b ON a.staff_id = b.boss_id",  # names twice
        "SELECT DISTINCT * FROM hr.staff",  # rows compared whole
    ],
)
def test_columns_only_the_writer_can_list_are_asked_of_it(query):
    sql = f"WITH RECURSIVE s AS ({query}), n(i) AS (SELECT 1) SELECT count(*) FROM s"
    with pytest.raises(QueryFailed, match=r"list the columns of s after its name"):
        recursion_listed(sql, STAFF)


@pytest.mark.parametrize(
    "sql",
    [
        "WITH s AS (SELECT * FROM hr.staff) SELECT count(*) FROM s",
        "SELECT 'recursive' AS word FROM hr.staff",
        "WITH RECURSIVE n(i) AS (SELECT 1 AS i UNION ALL SELECT i + 1 FROM n) SELECT max(i) FROM n",
        "WITH RECURSIVE broken AS (SELECT",
    ],
)
def test_sql_missing_nothing_is_left_as_it_was_written(sql):
    assert recursion_listed(sql, STAFF) is sql


def test_a_first_part_ordered_by_its_own_name_keeps_it():
    sql = (
        "WITH RECURSIVE t(top) AS ((SELECT staff_id AS a FROM hr.staff ORDER BY a LIMIT 1) "
        "UNION ALL SELECT top + 1 FROM t WHERE top < 3) SELECT max(top) AS m FROM t"
    )
    assert recursion_listed(sql, STAFF) is sql


def test_a_query_that_reads_itself_is_recursive_without_the_word():
    """The engine takes the name for a table of no database: a schema it does not have."""
    sql = (
        "WITH held AS (SELECT staff_id FROM hr.staff), t AS (SELECT s.boss_id AS top, "
        f"s.staff_id AS member FROM hr.staff s WHERE s.boss_id IN (2, 3) UNION ALL {STEP}) {ASKED}"
    )
    ran = read(sql)
    assert "WITH RECURSIVE" in ran
    assert lists(ran) == {"held": ["staff_id"], "t": ["top", "member"]}
    assert _ran(loaded(STAFF, ROWS), ran) == BELOW


@pytest.mark.parametrize(
    "sql",
    [
        # One WITH's query reads another's of the same name, around it or inside it.
        "WITH t AS (SELECT staff_id FROM hr.staff) SELECT count(*) AS n FROM "
        "(WITH t AS (SELECT staff_id FROM t WHERE staff_id > 2) SELECT staff_id FROM t) x",
        "WITH t AS (SELECT staff_id FROM (WITH t AS (SELECT staff_id FROM hr.staff) "
        "SELECT staff_id FROM t) x) SELECT count(*) AS n FROM t",
        # A table's own name, its database said.
        "WITH staff AS (SELECT staff_id FROM hr.staff) SELECT count(*) AS n FROM staff",
    ],
)
def test_a_query_that_reads_another_of_its_name_is_not_recursive(sql):
    assert recursion_listed(sql, STAFF) == sql
