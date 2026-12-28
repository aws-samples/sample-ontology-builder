"""The firewall's verdict does not depend on how a query names a column.

Queries are generated to read one column of dw.users in every place a column can sit
(the select list, WHERE, HAVING, GROUP BY, ORDER BY, a join's ON or USING, a CASE, a
function, a subquery, a CTE, a derived table, an UNNEST) and by every way of naming it
(bare, by alias, by table name, by database and table, quoted in another case, a field
of it). A denied column is refused in all of them; an allowed one is read in all.

Nor does it depend on where a WITH stands: a name with no database is let through where an
engine reads a WITH's query by it, and nowhere else.
"""

import duckdb
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from core.query.firewall import DataScope, Refused, guard_sql

TABLES = {
    "dw.users": {"guid", "email", "profile", "amt", "nick"},
    "dw.sales": {"guid", "amt", "base_dt"},
}
SCOPE = DataScope(denied_columns=frozenset({"dw.users.email", "dw.users.profile"}))


def names(column: str) -> list[str]:
    """Ways of naming a column of dw.users read as u (or unaliased where it says so)."""
    return [
        column,
        f"u.{column}",
        f'u."{column.upper()}"',
        f'"{column.capitalize()}"',
        f"u.{column}.inner_field",
    ]


PLACES = [
    "SELECT {c} FROM dw.users u",
    "SELECT count(*) FROM dw.users u WHERE {c} IS NOT NULL",
    "SELECT count(*) AS n FROM dw.users u HAVING max({c}) IS NOT NULL",
    "SELECT u.guid FROM dw.users u GROUP BY u.guid HAVING count({c}) > 0",
    "SELECT u.guid FROM dw.users u GROUP BY u.guid, {c}",
    "SELECT u.guid FROM dw.users u ORDER BY {c}",
    "SELECT s.amt FROM dw.sales s JOIN dw.users u ON s.guid = u.guid AND {c} IS NULL",
    "SELECT CASE WHEN {c} IS NULL THEN 0 ELSE 1 END FROM dw.users u",
    "SELECT length(CAST({c} AS VARCHAR)) FROM dw.users u",
    "SELECT s.amt FROM dw.sales s WHERE EXISTS (SELECT 1 FROM dw.users u WHERE {c} = s.guid)",
    "WITH x AS (SELECT {c} AS v FROM dw.users u) SELECT count(v) FROM x",
    "SELECT d.v FROM (SELECT {c} AS v FROM dw.users u) d",
    "SELECT count(*) FROM dw.users u CROSS JOIN UNNEST(ARRAY[{c}]) AS t(v)",
    "SELECT max({c}) OVER (PARTITION BY u.guid) FROM dw.users u",
]

UNALIASED = [
    "SELECT {c} FROM dw.users",
    "SELECT count(*) FROM dw.users HAVING max({c}) IS NOT NULL",
]


def unaliased(column: str) -> list[str]:
    return [column, f"users.{column}", f"dw.users.{column}", f'"DW"."USERS"."{column}"']


@settings(max_examples=300, deadline=None)
@given(
    st.sampled_from(PLACES),
    st.integers(0, len(names("x")) - 1),
    st.sampled_from(["email", "profile"]),
)
def test_a_denied_column_is_refused_wherever_and_however_it_is_named(place, way, column):
    with pytest.raises(Refused):
        guard_sql(place.format(c=names(column)[way]), TABLES, SCOPE)


@settings(max_examples=100, deadline=None)
@given(st.sampled_from(UNALIASED), st.sampled_from(["email", "profile"]), st.integers(0, 3))
def test_a_denied_column_of_an_unaliased_table_is_refused_by_every_name(place, column, way):
    with pytest.raises(Refused):
        guard_sql(place.format(c=unaliased(column)[way]), TABLES, SCOPE)


@settings(max_examples=300, deadline=None)
@given(st.sampled_from(PLACES), st.integers(0, 3))
def test_an_allowed_column_is_read_wherever_and_however_it_is_named(place, way):
    # A column of the users table alone (a bare name both tables hold is ambiguous, and
    # refused as the engine would); the field of a scalar is not tried.
    guard_sql(place.format(c=names("nick")[way]), TABLES, SCOPE)


def test_a_join_by_a_denied_name_is_refused_and_by_an_allowed_one_read():
    with pytest.raises(Refused):
        guard_sql("SELECT s.amt FROM dw.sales s JOIN dw.users u USING (email)", TABLES, SCOPE)
    guard_sql("SELECT s.amt FROM dw.sales s JOIN dw.users u USING (guid)", TABLES, SCOPE)


DEEPER = [
    "(SELECT 1 AS z) {a}",
    "dw.sales {a}",
    "(VALUES 1) AS {a}(email)",
    "(VALUES 1) AS v({c})",
]


# CTEs the correlated level defines and does not select.
UNSELECTED = ["WITH {a} AS (SELECT 1 AS z) ", "WITH c({c}) AS (SELECT 1) ", ""]
# Relations the correlated level selects under the outer alias, without the column.
SELECTED = [
    "dw.sales s",
    "dw.sales s JOIN (SELECT 1 AS z) u ON true",
    "dw.sales s, (VALUES 1) AS u(z)",
    "dw.sales s CROSS JOIN UNNEST(ARRAY[1]) AS u(z)",
]


@settings(max_examples=400, deadline=None)
@given(
    st.sampled_from(DEEPER),
    st.sampled_from(UNSELECTED),
    st.sampled_from(SELECTED),
    st.sampled_from(["email", "profile"]),
    st.booleans(),
)
def test_a_denied_column_read_by_correlation_is_refused_whatever_is_named_deeper(
    deeper, unselected, selected, column, qualified
):
    named = f"u.{column}" if qualified else column
    with_ = unselected.format(a="u", c=column)
    sql = (
        f"SELECT count(*) FROM dw.users u WHERE EXISTS ({with_}SELECT 1 FROM {selected} "
        f"WHERE {named} IS NOT NULL AND EXISTS (SELECT 1 FROM {deeper.format(a='u', c=column)}))"
    )
    with pytest.raises(Refused):
        guard_sql(sql, TABLES, SCOPE)


@st.composite
def nested(draw, depth: int = 3) -> str:
    """A query of queries whose WITHs, at any level, take names two tables have as well."""
    name = st.sampled_from(["users", "sales", "a", '"USERS"'])
    inner = nested(depth - 1).map("({})".format) if depth else name
    made = draw(st.lists(name, max_size=2, unique_by=lambda n: n.strip('"').lower()))
    with_ = [f"{n} AS ({draw(nested(depth - 1))})" for n in made] if depth else []
    # The engine of the test looks at no query that nothing reads.
    read = [f"{n} AS w{i}" for i, n in enumerate(made)] if depth else []
    read += [f"{draw(st.one_of(name, inner))} AS r{i}" for i in range(draw(st.integers(0, 2)))]
    query = "SELECT 1 AS q" + (" FROM " + " CROSS JOIN ".join(read) if read else "")
    if depth and draw(st.booleans()):
        query += f" WHERE EXISTS ({draw(nested(depth - 1))})"
    if draw(st.booleans()):
        query += f" UNION ALL SELECT 2 AS q FROM {draw(name)}"
    return (f"WITH {', '.join(with_)} " if with_ else "") + query


@settings(max_examples=600, deadline=None)
@given(nested())
def test_a_name_of_no_database_passes_only_where_an_engine_reads_a_query_by_it(sql):
    with duckdb.connect() as engine:  # It holds no table, so what binds reads only queries.
        try:
            engine.execute(f"EXPLAIN {sql}")
            bound = True
        except duckdb.CatalogException, duckdb.BinderException:
            bound = False
    if bound:
        assert guard_sql(sql, TABLES) == set()
    else:
        with pytest.raises(Refused, match="데이터베이스가 없습니다"):
            guard_sql(sql, TABLES)
