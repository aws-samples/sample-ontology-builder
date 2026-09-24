import re

import pytest

from knoria_core.query.firewall import DataScope, Refused, guard_sql

TABLES = {"dw.sales", "dw.users", "meta.country"}
COMPILED = (
    'SELECT t1."col_06" AS "d0", sum(t0."amt") AS "m0" FROM "dw"."sales" t0 '
    'LEFT JOIN "meta"."country" t1 ON t0."country_cd" = t1."col_04" '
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


def test_a_query_reads_only_the_source_it_runs_on():
    with pytest.raises(Refused, match=re.escape("meta.country")):
        guard_sql(COMPILED, {"dw.sales", "dw.users"})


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
