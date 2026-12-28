import re

import pytest

from core.query.firewall import DataScope, Refused, guard_sql

TABLES = {
    "dw.sales": {"guid", "amt", "country_cd", "base_dt"},
    "dw.users": {"guid", "amt", "email"},
    "meta.country": {"country_iso2_cd", "country_ko_nm"},
}
COMPILED = (
    'SELECT t1."country_ko_nm" AS "d0", sum(t0."amt") AS "m0" FROM "dw"."sales" t0 '
    'LEFT JOIN "meta"."country" t1 ON t0."country_cd" = t1."country_iso2_cd" '
    "WHERE t0.\"base_dt\" = '2026-07-29' GROUP BY 1 ORDER BY 2 DESC LIMIT 100"
)


def test_a_compiled_query_reads_what_it_names():
    assert guard_sql(COMPILED, TABLES) == {"dw.sales", "meta.country"}
    # A count of rows reads no column.
    scope = DataScope(denied_columns=frozenset({"dw.sales.guid"}))
    assert guard_sql('SELECT count(*) FROM "dw"."sales"', TABLES, scope) == {"dw.sales"}
    with_cte = "WITH s AS (SELECT amt FROM dw.sales) SELECT sum(amt) FROM s"
    assert guard_sql(with_cte, TABLES) == {"dw.sales"}


@pytest.mark.parametrize(
    "sql, reason",
    [
        ("DROP TABLE dw.sales", "조회"),
        ("INSERT INTO dw.sales SELECT * FROM dw.sales", "조회"),
        ("CREATE TABLE dw.copy AS SELECT * FROM dw.sales", "조회"),
        ("SELECT 1; SELECT 2", "한 문장"),
        ("SELECT * FROM information_schema.tables", "지식에 없는"),
        ("SELECT * FROM dw.secrets", "지식에 없는"),
        ("SELECT * FROM sales", "데이터베이스가 없습니다"),
    ],
)
def test_anything_but_one_read_of_known_tables_is_refused(sql, reason):
    with pytest.raises(Refused, match=reason):
        guard_sql(sql, TABLES)


@pytest.mark.parametrize(
    "sql",
    [
        # Made after the query that reads the name.
        "WITH a AS (SELECT * FROM users), users AS (SELECT 1 AS q) SELECT a.* FROM a",
        # Its own name, in a WITH whose queries do not read themselves.
        "WITH users AS (SELECT * FROM users) SELECT * FROM users",
        # Made inside another part of the statement.
        "SELECT u.* FROM users u CROSS JOIN (WITH users AS (SELECT 1 AS q) SELECT q FROM users) x",
        "SELECT (WITH users AS (SELECT 1 AS q) SELECT max(q) FROM users) AS q FROM users",
        "WITH a AS (WITH users AS (SELECT 1 AS q) SELECT q FROM users) SELECT u.* FROM a, users u",
        # A recursive WITH lets a query read itself, and none made after it.
        "WITH RECURSIVE a(q) AS (SELECT amt FROM users), users(q) AS (SELECT 1) SELECT q FROM a",
        # Nor one with a query in it that takes its name: Trino 478 looks for a table there.
        "WITH RECURSIVE users(q) AS (SELECT q FROM (WITH users AS (SELECT amt AS q FROM users) "
        "SELECT q FROM users) x) SELECT q FROM users",
        "WITH RECURSIVE users(q) AS (SELECT 1 UNION ALL SELECT x.q FROM (SELECT q FROM users) x "
        "CROSS JOIN (WITH users AS (SELECT 1 AS q) SELECT q FROM users) y) SELECT q FROM users",
    ],
)
def test_a_table_is_not_taken_for_a_query_the_engine_would_not_read_there(sql):
    # The engine reads such a name in its own default database, past every rule of a scope.
    with pytest.raises(Refused, match="users에 데이터베이스가 없습니다"):
        guard_sql(sql, TABLES)


@pytest.mark.parametrize(
    "sql",
    [
        "WITH a AS (SELECT amt AS q FROM dw.users), b AS (SELECT q FROM a) SELECT q FROM b",
        "WITH a AS (SELECT amt AS q FROM dw.users) SELECT q FROM a UNION ALL SELECT q FROM a",
        "WITH a AS (SELECT amt AS q FROM dw.users) SELECT 1 AS n WHERE EXISTS (SELECT q FROM a)",
        "WITH a AS (SELECT amt AS q FROM dw.users) "
        "SELECT x.q FROM (WITH b AS (SELECT q FROM a) SELECT q FROM b) x",
        # The inner query of a name reads the outer one of that name.
        "WITH a AS (SELECT amt AS q FROM dw.users) "
        "SELECT x.q FROM (WITH a AS (SELECT q FROM a) SELECT q FROM a) x",
        "WITH RECURSIVE a(q) AS "
        "(SELECT amt AS q FROM dw.users UNION ALL SELECT q - 1 AS q FROM a WHERE q > 0) "
        "SELECT q FROM a",
    ],
)
def test_a_query_of_a_with_is_read_wherever_the_engine_reads_it(sql):
    assert guard_sql(sql, TABLES) == {"dw.users"}


def test_a_table_named_with_its_database_is_read_whatever_a_with_makes():
    both = "WITH users AS (SELECT 1 AS q) SELECT u.amt FROM dw.users u CROSS JOIN users"
    assert guard_sql(both, TABLES) == {"dw.users"}
    with pytest.raises(Refused, match=re.escape("dw.users을(를) 볼 권한")):
        guard_sql(both, TABLES, DataScope(tables=frozenset({"dw.sales"})))


def test_a_query_reads_only_the_source_it_runs_on():
    with pytest.raises(Refused, match=re.escape("meta.country")):
        guard_sql(COMPILED, {t: TABLES[t] for t in ("dw.sales", "dw.users")})


def test_a_person_reads_only_the_tables_and_columns_they_may():
    tables_only = DataScope(tables=frozenset({"dw.sales"}))
    with pytest.raises(Refused, match=re.escape("meta.country을(를) 볼 권한")):
        guard_sql(COMPILED, TABLES, tables_only)

    no_amount = DataScope(denied_columns=frozenset({"dw.sales.amt"}))
    with pytest.raises(Refused, match=re.escape("dw.sales.amt")):
        guard_sql(COMPILED, TABLES, no_amount)
    with pytest.raises(Refused, match=re.escape("dw.sales.amt")):
        guard_sql("SELECT sum(amt) FROM dw.sales", TABLES, no_amount)
    with pytest.raises(Refused, match=r"\*"):
        guard_sql("SELECT s.* FROM dw.sales s", TABLES, no_amount)
    # Another table's column of the same name is not the denied one.
    assert guard_sql('SELECT t."amt" FROM "dw"."users" t', TABLES, no_amount) == {"dw.users"}


def test_names_are_read_the_way_athena_reads_them():
    no_email = DataScope(denied_columns=frozenset({"dw.users.email"}))
    for sql in [
        "SELECT EMAIL FROM dw.users",
        'SELECT "EMAIL" FROM dw.users',
        'SELECT u."Email" FROM "DW"."Users" u',
    ]:
        with pytest.raises(Refused, match="email"):
            guard_sql(sql, TABLES, no_email)
    assert guard_sql('SELECT count(*) FROM "DW"."SALES"', TABLES) == {"dw.sales"}


def test_an_alias_reused_in_a_subquery_does_not_hide_the_outer_table():
    no_email = DataScope(denied_columns=frozenset({"dw.users.email"}))
    sql = (
        "SELECT t.guid FROM dw.users t WHERE EXISTS "
        "(SELECT 1 FROM dw.sales t WHERE t.amt > 0) AND t.email IS NOT NULL"
    )
    with pytest.raises(Refused, match=re.escape("dw.users.email")):
        guard_sql(sql, TABLES, no_email)
    # A correlated subquery's reference to the outer alias is the outer table.
    correlated = (
        "SELECT s.guid FROM dw.sales s WHERE EXISTS "
        "(SELECT 1 FROM dw.sales x WHERE x.guid = s.guid AND s.amt > 0)"
    )
    assert guard_sql(correlated, TABLES, DataScope()) == {"dw.sales"}
    with pytest.raises(Refused, match=re.escape("dw.sales.amt")):
        guard_sql(correlated, TABLES, DataScope(denied_columns=frozenset({"dw.sales.amt"})))


@pytest.mark.parametrize(
    "sql",
    [
        # A rule written for the outer rows, read with the inner ones under its name.
        "SELECT count(*) FROM dw.users x0 WHERE NOT EXISTS "
        "(SELECT 1 FROM dw.users x0 WHERE x0.guid = x0.guid AND x0.amt > 0)",
        "SELECT t.guid FROM dw.users t WHERE EXISTS (SELECT 1 FROM dw.sales t WHERE t.amt > 0)",
        "SELECT guid FROM dw.sales WHERE amt > (SELECT avg(sales.amt) FROM dw.sales)",
    ],
)
def test_a_subquery_naming_its_relation_as_an_outer_one_does_is_refused(sql):
    with pytest.raises(Refused, match="같은 이름"):
        guard_sql(sql, TABLES)


def test_a_subquery_may_read_the_outer_table_again_under_its_own_name():
    unqualified = "SELECT guid FROM dw.sales WHERE amt > (SELECT avg(amt) FROM dw.sales)"
    assert guard_sql(unqualified, TABLES) == {"dw.sales"}
    renamed = (
        "SELECT count(*) FROM dw.users x0 WHERE NOT EXISTS "
        "(SELECT 1 FROM dw.users r0 WHERE r0.guid = x0.guid AND r0.amt > 0)"
    )
    assert guard_sql(renamed, TABLES) == {"dw.users"}
    side_by_side = "SELECT (SELECT sum(t.amt) FROM dw.sales t), (SELECT sum(t.amt) FROM dw.users t)"
    assert guard_sql(side_by_side, TABLES) == {"dw.sales", "dw.users"}
    # A CTE or a derived table sees nothing of the query that reads it.
    in_a_cte = (
        "WITH k AS (SELECT max(u.amt) m FROM dw.users u) "
        "SELECT sum(u.amt) FROM dw.sales u CROSS JOIN k WHERE u.amt < k.m"
    )
    assert guard_sql(in_a_cte, TABLES) == {"dw.sales", "dw.users"}
    derived = "SELECT sum(u.amt) FROM (SELECT u.amt FROM dw.users u) d CROSS JOIN dw.sales u"
    assert guard_sql(derived, TABLES) == {"dw.sales", "dw.users"}


def test_a_table_is_read_only_through_the_source_and_its_known_columns():
    with pytest.raises(Refused, match="카탈로그"):
        guard_sql("SELECT guid FROM othercat.dw.sales", TABLES)
    with pytest.raises(Refused, match="숨은 컬럼"):
        guard_sql('SELECT s."$path" FROM dw.sales s', TABLES)
    with pytest.raises(Refused, match="지식에 없는 컬럼"):
        guard_sql("SELECT s.secret FROM dw.sales s", TABLES)
    no_email = DataScope(denied_columns=frozenset({"dw.users.email"}))
    with pytest.raises(Refused, match="행 전체"):
        guard_sql("SELECT u FROM dw.users u", TABLES, no_email)
    # What a subquery or a CTE names is checked where it reads the table.
    nested = "SELECT x.total FROM (SELECT sum(amt) AS total FROM dw.sales) x"
    assert guard_sql(nested, TABLES) == {"dw.sales"}
    with pytest.raises(Refused, match=re.escape("dw.users.email")):
        guard_sql("WITH e AS (SELECT email FROM dw.users) SELECT count(*) FROM e", TABLES, no_email)


ROWS = {"dw.users": {"guid", "amt", "email", "profile"}, "dw.sales": {"guid", "amt", "base_dt"}}
NO_PROFILE = DataScope(denied_columns=frozenset({"dw.users.email", "dw.users.profile"}))


@pytest.mark.parametrize(
    "sql",
    [
        # A field of a row column is that column (sqlglot reads profile.phone as a
        # column of a table named profile).
        "SELECT profile.phone FROM dw.users",
        "SELECT u.profile.phone FROM dw.users u",
        # A table named by database and name, read as a value, is its whole row.
        "SELECT dw.users FROM dw.users",
        "SELECT dw.users.email FROM dw.users",
        # A column read only inside HAVING is read all the same.
        "SELECT count(*) AS n FROM dw.users HAVING max(email) LIKE 'a%'",
        "SELECT guid FROM dw.users GROUP BY guid HAVING count(email) > 0",
        # A column joined on by name.
        "SELECT s.amt FROM dw.sales s JOIN dw.users u USING (email)",
        "SELECT count(*) FROM dw.sales NATURAL JOIN dw.users",
    ],
)
def test_a_denied_column_is_refused_however_the_query_names_it(sql):
    with pytest.raises(Refused):
        guard_sql(sql, ROWS, NO_PROFILE)


@pytest.mark.parametrize(
    "sql", ['SELECT "$path" FROM dw.sales', 'SELECT count(DISTINCT "$file_size") FROM dw.sales']
)
def test_a_hidden_column_of_the_files_is_never_read(sql):
    with pytest.raises(Refused):
        guard_sql(sql, ROWS)


def test_a_name_no_table_or_query_level_holds_is_refused():
    with pytest.raises(Refused):
        guard_sql("SELECT nowhere.amt FROM dw.sales", ROWS)
    with pytest.raises(Refused):
        guard_sql("SELECT sum(secret) FROM dw.sales", ROWS)


def test_what_a_query_names_itself_stays_readable():
    for sql in [
        # An output alias ordered by, a derived table's columns, an UNNEST's columns, a
        # lambda's parameter, a CTE's columns read unqualified.
        "SELECT guid AS g, sum(amt) AS m FROM dw.sales GROUP BY 1 ORDER BY m DESC",
        "SELECT x.total FROM (SELECT sum(amt) AS total FROM dw.sales) x",
        "SELECT total FROM (SELECT sum(amt) AS total FROM dw.sales)",
        "SELECT u.d FROM UNNEST(sequence(1, 3)) AS u(d)",
        "SELECT c.d, s.amt FROM (SELECT 1 AS d) c LEFT JOIN dw.sales s ON s.amt = c.d",
        "SELECT transform(ARRAY[amt], x -> x + 1) FROM dw.sales",
        "WITH t AS (SELECT guid, amt FROM dw.sales) SELECT guid, sum(amt) FROM t GROUP BY guid",
        "SELECT s.guid FROM dw.sales s JOIN dw.users u USING (guid)",
    ]:
        guard_sql(sql, ROWS, NO_PROFILE)


def test_a_column_is_not_made_readable_by_naming_its_output_after_itself():
    for sql in [
        "SELECT secret FROM dw.sales",
        "SELECT secret AS secret FROM dw.sales",
        "SELECT sum(secret) AS secret FROM dw.sales",
        "SELECT amt AS secret FROM dw.sales ORDER BY secret, sum(hidden)",
    ]:
        with pytest.raises(Refused):
            guard_sql(sql, ROWS)
    # An output alias is read where it may be: ordering by it.
    guard_sql("SELECT amt AS secret FROM dw.sales ORDER BY secret", ROWS)


NESTED = {"dw.users": {"id", "name", "secret"}, "dw.orders": {"id", "user_id", "amt"}}
NO_SECRET = DataScope(denied_columns=frozenset({"dw.users.secret"}))


@pytest.mark.parametrize(
    "sql",
    [
        # A deeper level's alias or column list does not stand for anything at the level
        # above it: u.secret there is the outer users table's.
        "SELECT count(*) FROM dw.users u WHERE EXISTS (SELECT 1 FROM dw.orders o "
        "WHERE u.secret LIKE 'a%' AND EXISTS (SELECT 1 FROM (SELECT 1 AS z) u))",
        "SELECT count(*) FROM dw.users u WHERE EXISTS (SELECT 1 FROM dw.orders o "
        "WHERE u.secret LIKE 'a%' AND EXISTS (SELECT 1 FROM dw.orders u))",
        "SELECT count(*) FROM dw.users u WHERE EXISTS (SELECT 1 FROM dw.orders o "
        "WHERE secret LIKE 'a%' AND EXISTS (SELECT 1 FROM (VALUES 1) AS v(secret)))",
        # A CTE defined in the inner level under the outer alias, and never selected.
        "SELECT u.name FROM dw.users u WHERE EXISTS "
        "(WITH u AS (SELECT 1 AS z) SELECT 1 FROM dw.orders o WHERE u.secret = 'bravo')",
        "SELECT u.name FROM dw.users u WHERE EXISTS "
        "(WITH c(secret) AS (SELECT 1) SELECT 1 FROM dw.orders o WHERE secret = 'bravo')",
        # A selected relation under the outer alias that does not hold the column: the
        # engine reads the outer table's.
        "SELECT count(*) FROM dw.users u WHERE EXISTS "
        "(SELECT 1 FROM (dw.orders o JOIN (SELECT 1 AS z) u ON true) WHERE u.secret = 'x')",
        "SELECT count(*) FROM dw.users u WHERE EXISTS "
        "(SELECT 1 FROM dw.orders o, (VALUES 1) AS u(z) WHERE u.secret = 'x')",
    ],
)
def test_a_name_made_deeper_does_not_hide_the_outer_table_s_column(sql):
    with pytest.raises(Refused):
        guard_sql(sql, NESTED, NO_SECRET)


def test_a_column_no_query_level_reads_is_refused():
    # A table function's query is text no level of the statement reads.
    with pytest.raises(Refused):
        guard_sql(
            "SELECT * FROM TABLE(system.query(query => 'SELECT secret FROM users'))",
            NESTED,
            NO_SECRET,
        )


def test_the_columns_a_query_makes_itself_are_read_by_their_names():
    for sql in [
        "WITH c(v) AS (SELECT 1) SELECT v FROM c",
        "WITH c(v) AS (SELECT 1) SELECT c.v FROM c",
        "WITH c AS (SELECT amt AS v FROM dw.orders) SELECT c.v FROM c",
        "SELECT d.v FROM (SELECT amt AS v FROM dw.orders) d",
        "SELECT t.x FROM (VALUES 1) AS t(x)",
        # A column list on a derived relation renames what it makes; ordinality adds one.
        "SELECT d.a FROM (SELECT id FROM dw.orders) AS d(a)",
        "SELECT t.n FROM UNNEST(ARRAY[1]) WITH ORDINALITY AS t(x, n)",
        # A relation made of a table's columns and one more, as a gap is computed.
        "SELECT avg(t.gap) FROM (SELECT g.*, 1 AS gap FROM dw.orders g) t WHERE t.amt > 0",
    ]:
        guard_sql(sql, NESTED, NO_SECRET)
    # Through a * of another table, the users table's column is not made.
    with pytest.raises(Refused):
        guard_sql(
            "SELECT count(*) FROM dw.users u WHERE EXISTS "
            "(SELECT 1 FROM (SELECT o.* FROM dw.orders o) u WHERE u.secret = 'x')",
            NESTED,
            NO_SECRET,
        )
    # A column the relation does not make is no column of it.
    with pytest.raises(Refused):
        guard_sql("SELECT d.nothing FROM (SELECT amt AS v FROM dw.orders) d", NESTED, NO_SECRET)
