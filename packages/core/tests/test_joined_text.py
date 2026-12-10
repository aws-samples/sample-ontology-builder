"""What each output of a query a path wrote joins its values into one text by, read off
what it wrote (query/joined_text.py): the SQL's join and its separator (a string, CHR of a
code point, those concatenated), JSON or an array told as such, a stored column or a text
computed otherwise never claimed; a QuerySpec's list measure by its separator, every
other output not joined. Synthetic SQL only."""

import pytest

from core.query.joined_text import in_spec, in_sql
from core.query.spec import Dimension, Measure, QuerySpec


@pytest.mark.parametrize(
    ("written", "separator"),
    [
        ("ARRAY_JOIN(ARRAY_SORT(ARRAY_AGG(DISTINCT a.id)), ', ')", ", "),
        ("array_join(array_agg(a.id ORDER BY a.id), '; ', 'none')", "; "),
        ("LISTAGG(a.id, ' | ') WITHIN GROUP (ORDER BY a.id)", " | "),
        ("concat_ws('、', array_agg(a.id))", "、"),
        # What leaves the values' shape as it is, around the join: looked through.
        ("COALESCE(ARRAY_JOIN(ARRAY_AGG(a.id), ','), '')", ","),
        ("TRIM(CAST(ARRAY_JOIN(ARRAY_AGG(a.id), ', ') AS VARCHAR))", ", "),
        # A separator holding a quote or a backslash, as Trino writes it.
        ("ARRAY_JOIN(ARRAY_AGG(a.id), ''', ''')", "', '"),
        ("ARRAY_JOIN(ARRAY_AGG(a.id), '\\')", "\\"),
        # CHR of a code point (a Trino string reads no backslash escape), and texts
        # concatenated: a tab, a line break, a mark and a space; nothing between.
        ("ARRAY_JOIN(ARRAY_AGG(a.id), CHR(9))", "\t"),
        ("ARRAY_JOIN(ARRAY_AGG(a.id), chr(59))", ";"),
        ("ARRAY_JOIN(ARRAY_AGG(a.id), ',' || CHR(10))", ",\n"),
        ("ARRAY_JOIN(ARRAY_AGG(a.id), CONCAT(';', ' '))", "; "),
        ("ARRAY_JOIN(ARRAY_AGG(a.id), '')", ""),
    ],
)
def test_a_join_of_values_is_read_with_the_separator_it_writes(written, separator):
    sql = f'SELECT a.showcase AS "Showcase", {written} AS "Artifact IDs" FROM db.a a GROUP BY 1'
    assert in_sql(sql) == {"artifact ids": separator}


@pytest.mark.parametrize(
    "written",
    [
        "CAST(ARRAY_AGG(a.id) AS JSON)",
        "COALESCE(CAST(ARRAY_AGG(a.id) AS JSON), CAST(ARRAY[] AS JSON))",
        "json_format(CAST(ARRAY_AGG(a.id) AS JSON))",
        "ARRAY_AGG(a.id)",
        "ARRAY_SORT(ARRAY_AGG(DISTINCT a.id))",
        "CAST(MAP(ARRAY['id'], ARRAY[CAST(MAX(a.id) AS JSON)]) AS JSON)",
        "CAST(ARRAY_AGG(a.id) AS ARRAY(VARCHAR))",
    ],
)
def test_values_written_as_json_or_an_array_are_told_as_no_join(written):
    sql = f'SELECT a.showcase AS "Showcase", {written} AS "Artifact IDs" FROM db.a a GROUP BY 1'
    assert in_sql(sql) == {"artifact ids": None}


@pytest.mark.parametrize(
    "written",
    [
        # A stored column may hold text joined already: nothing is claimed of it.
        "MAX(a.tags)",
        "a.tags",
        # A join whose separator is not written out as a text.
        "ARRAY_JOIN(ARRAY_AGG(a.id), a.sep)",
        "ARRAY_JOIN(ARRAY_AGG(a.id), CHR(a.code))",
        "ARRAY_JOIN(ARRAY_AGG(a.id), ',' || a.sep)",
        "ARRAY_JOIN(ARRAY_AGG(a.id), CHR(1114112))",
        # A text computed otherwise.
        "reduce(ARRAY_AGG(a.id), '', (s, v) -> s || v || ',', s -> s)",
        "a.first || ', ' || a.last",
    ],
)
def test_an_output_the_sql_does_not_tell_the_joining_of_is_left_out(written):
    sql = f'SELECT a.showcase AS "Showcase", {written} AS "Artifact IDs" FROM db.a a GROUP BY 1'
    assert in_sql(sql) == {}


def test_an_output_selected_from_a_cte_or_a_subquery_is_read_where_it_is_computed():
    cte = (
        "WITH per AS (SELECT a.showcase, ARRAY_JOIN(ARRAY_AGG(a.id), '; ') AS ids "
        "FROM db.a a GROUP BY 1) "
        'SELECT p.showcase AS "Showcase", p.ids AS "Artifact IDs" FROM per p'
    )
    assert in_sql(cte) == {"artifact ids": "; "}
    # Ontop's translation of a GROUP_CONCAT: the join inside, a COALESCE around it.
    ontop = (
        'SELECT COALESCE("ontop"."str", \'\') AS "plant_names" FROM (SELECT '
        'ARRAY_JOIN(ARRAY_AGG(r4."name"), \', \') AS "str" FROM db.p r4) AS ontop'
    )
    assert in_sql(ontop) == {"plant_names": ", "}
    unnamed = (
        "SELECT showcase, ids FROM (SELECT a.showcase, CAST(ARRAY_AGG(a.id) AS JSON) AS ids "
        "FROM db.a a GROUP BY 1)"
    )
    assert in_sql(unnamed) == {"ids": None}
    # Two sources, a column named without its table: not guessed.
    two = (
        "SELECT ids FROM (SELECT ARRAY_JOIN(ARRAY_AGG(id), ', ') AS ids FROM db.a) x "
        "CROSS JOIN db.b"
    )
    assert in_sql(two) == {}


def test_sql_that_does_not_parse_or_is_no_one_select_tells_nothing():
    assert in_sql("SELECT FROM WHERE") == {}
    union = (
        "SELECT ARRAY_JOIN(ARRAY_AGG(id), ', ') AS ids FROM db.a "
        "UNION ALL SELECT ARRAY_JOIN(ARRAY_AGG(id), '; ') AS ids FROM db.b"
    )
    assert in_sql(union) == {}
    assert in_sql("SELECT * FROM db.a") == {}


def test_a_spec_s_list_measure_joins_by_its_separator_and_nothing_else_does():
    spec = QuerySpec(
        answerable=True,
        dimensions=[Dimension(table="dw.orders", column="status", label="Status")],
        measures=[
            Measure(table="dw.orders", aggregation="list", column="user_id", label="Users"),
            Measure(
                table="dw.orders",
                aggregation="list",
                column="user_id",
                separator="; ",
                label="사용자들",
            ),
            Measure(table="dw.orders", aggregation="count", label="Orders"),
        ],
    )
    assert in_spec(spec) == {"status": None, "users": ", ", "사용자들": "; ", "orders": None}
