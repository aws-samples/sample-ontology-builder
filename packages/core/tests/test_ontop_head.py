"""An Ontop answer's columns are the SPARQL's variables, made as Ontop's head makes each
from its native SQL's columns (query/ontop_head.py). Run on DuckDB as Trino runs it."""

import sys
from pathlib import Path

import duckdb
import pytest

from knoria_core.query.ontop_head import Unread, parse, projected

sys.path.insert(0, str(Path(__file__).parent))
from trino_duckdb import to_duckdb


def _rows(head: str, native: str) -> list[tuple]:
    query = projected(head, native)
    return duckdb.connect().sql(to_duckdb(query.sql(dialect="trino"))).fetchall()


# item_type_share as Ontop wrote it (2026-10-06): three variables over six native columns,
# the share's value bound only where its condition holds.
SHARE = (
    "ans1(item_type, total_amount, share)\n"
    "CONSTRUCT [item_type, total_amount, share] [total_amount/RDF(DOUBLE PRECISIONToVARCHAR"
    "(sum2),xsd:double), item_type/RDF(item_type1m98,xsd:string), share/RDF(v3,IF_ELSE_NULL("
    'AND4(IS_NOT_NULL(v2),IS_NOT_NULL(sum3),IS_NOT_NULL(v0),OR2(STRICT_EQ2(v2,"0"^^BIGINT),'
    'STRICT_EQ2(v2,"1"^^BIGINT))),CASE5_UNORDERED(STRICT_EQ2(v2,"0"^^BIGINT),xsd:double,'
    'STRICT_EQ2(v2,"1"^^BIGINT),xsd:double,NULL)))]\n'
    "   NATIVE [item_type1m98, sum2, sum3, v0, v2, v3]"
)
SHARE_SQL = (
    "SELECT * FROM (VALUES ('A', 30.0, 30.0, 100.0, 0, 0.3), ('B', 70.0, 70.0, 100.0, 1, 0.7),"
    " ('C', 5.0, 5.0, 100.0, 2, 0.05)) AS t (item_type1m98, sum2, sum3, v0, v2, v3)"
)


def test_the_answer_s_columns_are_the_sparql_s_variables_in_its_order():
    """Six native columns, three variables: each named as the SPARQL names it, in its
    order, the columns that only decide a value's binding left out."""
    query = projected(SHARE, SHARE_SQL)
    assert [c.alias for c in query.expressions] == ["item_type", "total_amount", "share"]
    got = [(t, float(a), None if s is None else float(s)) for t, a, s in _rows(SHARE, SHARE_SQL)]
    assert sorted(got) == [("A", 30.0, 0.3), ("B", 70.0, 0.7), ("C", 5.0, None)]


def test_a_value_whose_datatype_is_null_is_unbound():
    """RDF(v, IF_ELSE_NULL(c, type)): v where c holds, else no value (a NULL), as Ontop
    leaves the variable unbound; a type from a CASE whose default is NULL, likewise."""
    head = (
        "ans1(ratio)\n"
        "CONSTRUCT [ratio] [ratio/RDF(v0,IF_ELSE_NULL(AND2(NOT(NUM_NON_STRICT_EQ("
        'v2,"0.0"^^BIGINT)),IS_NOT_NULL(v2)),xsd:decimal))]\n   NATIVE [v0, v2]'
    )
    sql = "SELECT * FROM (VALUES (0.5, 2), (9.0, 0), (1.0, NULL)) AS t (v0, v2)"
    assert [None if v is None else float(v) for (v,) in _rows(head, sql)] == [0.5, None, None]


def test_a_cast_to_text_is_left_out_and_another_is_kept():
    """BIGINTToVARCHAR is how Ontop writes a literal: the value keeps its type. A double
    to BIGINT inside a condition is a cast of the value."""
    head = (
        "ans1(n, whole)\n"
        "CONSTRUCT [n, whole] [n/RDF(BIGINTToVARCHAR(v0),xsd:integer), whole/RDF(v1,IF_ELSE_NULL("
        'NUM_NON_STRICT_EQ(DOUBLE PRECISIONToBIGINT(v1),"2"^^BIGINT),xsd:double))]\n'
        "   NATIVE [v0, v1]"
    )
    sql = "SELECT * FROM (VALUES (7, 2.0), (8, 3.0)) AS t (v0, v1)"
    assert [(n, None if w is None else float(w)) for n, w in _rows(head, sql)] == [
        (7, 2.0),
        (8, None),
    ]


def test_a_type_name_with_its_own_parentheses_is_one_name():
    """DECIMAL(38, 18)ToVARCHAR(COALESCE2(avg1, 0)): the name is all before the last
    parenthesis, the arguments inside it."""
    head = (
        "ans1(m)\n"
        'CONSTRUCT [m] [m/RDF(DECIMAL(38, 18)ToVARCHAR(COALESCE2(avg1,"0"^^BIGINT)),'
        "IF_THEN_ELSE(IS_NOT_NULL(avg1),xsd:decimal,xsd:integer))]\n   NATIVE [avg1]"
    )
    sql = "SELECT * FROM (VALUES (CAST(1.5 AS DECIMAL(38, 18))), (NULL)) AS t (avg1)"
    assert [float(v) for (v,) in _rows(head, sql)] == [1.5, 0.0]


def test_a_variable_bound_to_a_constant_or_several_columns_is_not_shown():
    """players_2plus/"0"^^xsd:integer (repeat_buyer_ratio): Ontop proved its value from the
    mapping, and no native column holds it. A value over two columns is no one column's.
    Neither is shown: the path passes the question on (2026-10-07: 3 stored runs had a
    constant, none matching its gold; none had several columns)."""
    constant = (
        'ans1(g, k)\nCONSTRUCT [g, k] [k/"0"^^xsd:integer, g/RDF(g1,xsd:string)]\n   NATIVE [g1]'
    )
    with pytest.raises(Unread, match="k: a constant"):
        projected(constant, "SELECT 'x' AS g1")
    several = (
        "ans1(m)\nCONSTRUCT [m] [m/RDF(BIGINTToVARCHAR(COALESCE2(a,b)),xsd:integer)]\n"
        "   NATIVE [a, b]"
    )
    with pytest.raises(Unread, match="m: its value reads 2 native columns"):
        projected(several, "SELECT 1 AS a, 2 AS b")
    # A value of no column under an RDF term is a constant too.
    typed = 'ans1(k)\nCONSTRUCT [k] [k/RDF("0"^^BIGINT,xsd:integer)]\n   NATIVE [v0]'
    with pytest.raises(Unread, match="reads 0 native columns"):
        projected(typed, "SELECT 1 AS v0")


def test_a_type_chosen_by_a_code_binds_where_the_code_is_one_named():
    """RDF(v0, RDF_TYPE{2=xsd:string}(v3)): a value is bound where its type code is 2."""
    head = (
        "ans1(band, n)\n"
        "CONSTRUCT [band, n] [n/RDF(BIGINTToVARCHAR(v1),xsd:integer), band/RDF(v0,RDF_TYPE"
        "{2=xsd:string}(v3))]\n   NATIVE [v0, v1, v3]"
    )
    sql = "SELECT * FROM (VALUES ('< 50', 3, 2), ('?', 1, 9)) AS t (v0, v1, v3)"
    assert _rows(head, sql) == [("< 50", 3), (None, 1)]


def test_a_variable_with_no_term_is_the_native_column_of_its_name():
    head = "ans1(t, n)\nCONSTRUCT [t, n] [t/RDF(t1,xsd:string)]\n   NATIVE [t1, n]"
    assert parse(head).terms.keys() == {"t"}
    assert _rows(head, "SELECT 'a' AS t1, 4 AS n") == [("a", 4)]


def test_a_head_using_what_is_not_read_here_is_unread():
    """A function this module does not read, two NATIVE nodes, a variable of neither, no
    variable: Unread, and the path passes the question on rather than show the native
    columns by position."""
    unread = [
        "ans1(x)\nCONSTRUCT [x] [x/RDF(SOMEFN(v0),xsd:string)]\n NATIVE [v0]",
        "ans1(x)\nUNION\n NATIVE [a]\n NATIVE [b]",
        "ans1(x)\nCONSTRUCT [x] []\n NATIVE [v0]",
        "ans1()\nCONSTRUCT [] []\n NATIVE [v0]",
        "ans1(x)\nCONSTRUCT x\n NATIVE [v0]",
    ]
    for head in unread:
        with pytest.raises(Unread):
            projected(head, "SELECT 1 AS v0")
