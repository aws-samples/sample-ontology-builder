"""A native expression may guard the same value against NULL many times."""

import sys

import duckdb
import pytest
import sqlglot

from core.query.firewall import DataScope, Refused, guard_sql
from core.query.ontop_averages import without_filled_averages
from core.query.ontop_depth import TooDeep, shallower

TOTAL = 'SUM(CAST(s."units" AS DECIMAL(18, 3)))'
PRESENT = f"{TOTAL} IS NOT NULL"
NONZERO = f"NOT ({TOTAL} = CAST(0 AS DECIMAL(18, 3)))"
CHECK = f"({PRESENT} AND {NONZERO})"
PLAIN = "SELECT (AVG(?v) AS ?a) WHERE { ?row <urn:x:units> ?v }"


def guarded(test, value):
    return f"CASE WHEN {test} THEN {value} ELSE NULL END"


def test_a_repeated_condition_is_known_only_in_the_same_then_branch():
    # The first two guards decide which rows are safe to divide. In particular,
    # the second may still be false when the first is true.
    amount = f"1 / {TOTAL}"
    for test in [PRESENT, NONZERO, PRESENT, NONZERO, PRESENT]:
        amount = guarded(test, amount)
    native = f'SELECT s.team, {amount} AS "ratio" FROM stock s GROUP BY 1 ORDER BY 1'
    read, _ = shallower(native)
    assert read.count("CASE WHEN") == 2
    with duckdb.connect(config={"threads": 1}) as db:
        db.execute("CREATE TABLE stock (team INTEGER, units INTEGER)")
        db.execute("INSERT INTO stock VALUES (1, NULL), (2, 0), (3, -1), (4, 1), (4, 3)")
        expected = [(1, None), (2, None), (3, -1), (4, 0.25)]
        assert db.execute(native).fetchall() == db.execute(read).fetchall() == expected


def test_only_a_parser_overflow_can_change_a_readable_query():
    value = guarded(CHECK, guarded(CHECK, TOTAL))
    native = f'SELECT {value} AS "quantity" FROM stock s'
    assert without_filled_averages(PLAIN, native, None) == (native, None)


def test_repair_of_a_deep_query_still_applies_empty_average_and_ordering_rules():
    value = 'COALESCE(AVG(s."units"), 0)'
    for _ in range(160):
        value = guarded(CHECK, value)
    native = f'SELECT {value} AS "ratio" FROM stock s ORDER BY COALESCE(AVG(s."units"), 0)'
    limit = sys.getrecursionlimit()
    read, _ = without_filled_averages(PLAIN, native, None)
    assert sys.getrecursionlimit() == limit
    assert read.count("CASE WHEN") == 1
    assert "COALESCE" not in read
    assert (
        sqlglot.parse_one(read, read="trino").args["order"].expressions[0].args.get("nulls_first")
        is False
    )


def test_quoted_keywords_are_values():
    value = """'END ELSE NULL CASE WHEN "odd" THEN'"""
    native = "SELECT " + guarded(CHECK, guarded(CHECK, value)) + " FROM stock s"
    read, _ = shallower(native)
    assert value in read


@pytest.mark.parametrize(
    "expression",
    [
        guarded(PRESENT, "CAST(" + guarded(PRESENT, TOTAL) + " AS DOUBLE)"),
        guarded(PRESENT, "(SELECT " + guarded(PRESENT, TOTAL) + " FROM stock s)"),
        guarded(PRESENT, guarded(NONZERO, TOTAL)),
        guarded(PRESENT, guarded(PRESENT, TOTAL).replace("ELSE NULL", "ELSE 0")),
        guarded(
            PRESENT, guarded(PRESENT, TOTAL).replace("ELSE NULL", "WHEN TRUE THEN 7 ELSE NULL")
        ),
        f"CASE WHEN {PRESENT} THEN 1 ELSE {guarded(PRESENT, TOTAL)} END",
        guarded("RANDOM() > 0.5", guarded("RANDOM() > 0.5", TOTAL)),
        guarded("s.units = ?", guarded("s.units = ?", TOTAL)),
        guarded(PRESENT, guarded(PRESENT, "1 /* comment */")),
        guarded(PRESENT, guarded(PRESENT, "1")) + "; SELECT 3",
        guarded(PRESENT, guarded(PRESENT, "1")) + " FROM (",
        guarded(PRESENT, guarded(PRESENT, "1"))[:-3],
    ],
)
def test_never_guess_a_condition_or_its_scope(expression):
    with pytest.raises(TooDeep):
        shallower("SELECT " + expression)


@pytest.mark.parametrize(
    "condition",
    [
        "s.status = 'open'",
        "SUM(units) IS NOT NULL",
        "SUM(s.units) = SUM(b.units)",
        "SUM(s.units) = 17",
        "SUM(s.units) = '0'",
        "SUM(s.units) = RANDOM()",
        "SUM(s.units) OVER (PARTITION BY s.team) IS NOT NULL",
        "SUM(s.units) IS NOT NULL AND s.owner = 0",
        "SUM(s.units) IS NOT NULL AND 'x' IS NULL",
        "SUM(s.units) IS NOT NULL AND EXISTS (SELECT 1 FROM bidders)",
        "SUM(CAST(s.units AS DOUBLE)) IS NOT NULL",
    ],
)
def test_repeating_a_test_is_not_sufficient_to_remove_it(condition):
    sql = "SELECT " + guarded(condition, guarded(condition, "1")) + " FROM stock s"
    with pytest.raises(TooDeep):
        shallower(sql)


def test_same_named_columns_in_join_conditions_and_retained_guards_stay_protected():
    tables = {"dw.stock": {"id", "units", "posted"}, "dw.records": {"id", "units", "rating"}}
    first = 'SUM(s."units") IS NOT NULL'
    second = 'SUM(b."units") IS NOT NULL'
    # Both columns called units occur only in conditions. The repeated one
    # belongs to a different table than the intervening, also necessary test.
    guarded_value = guarded(first, guarded(second, guarded(first, "MAX(b.rating)")))
    original = (
        f"SELECT {guarded_value} AS best FROM dw.stock s LEFT JOIN dw.records b "
        "ON s.id = b.id WHERE s.posted = 1 HAVING COUNT(*) > 0 ORDER BY best"
    )
    reduced, _ = shallower(original)
    assert reduced.count("CASE WHEN") == 2
    for sql in (original, reduced):
        assert guard_sql(sql, tables) == set(tables)
        for name, columns in tables.items():
            with pytest.raises(Refused):
                guard_sql(sql, tables, DataScope(tables=frozenset({name})))
            for column in columns:
                scope = DataScope(denied_columns=frozenset({f"{name}.{column}"}))
                with pytest.raises(Refused):
                    guard_sql(sql, tables, scope)
