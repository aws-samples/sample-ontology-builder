"""Two columns of the same row compared (COMPILER-DESIGN.md definition table cond.columns): an
origin and a destination that differ, a day sent before the day received, a column of the row
with one an N:1 join reaches; their SQL run on DuckDB as Trino runs it and counted alike by
the interpreter (tests/oracle), a row of no value on either side in no comparison, and two
columns of different kinds refused by code."""

import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from core.query.plan import PlanRefusal, answer_rows, compile_plan
from core.query.plan.bound import BoundCompared
from core.query.plan.nodes import Filter, read_paths, walk
from core.query.spec import ConditionTree, QuerySpec, condition_columns, tree_shape

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import differ
from test_query_semantics import _ran, column, join, loaded, snapshot, table

T = date(2026, 7, 31)
FLOWS = table(
    "net.flows",
    [
        column("flow_id", "string", "identifier"),
        column("origin", "string", "code", values=["KR", "US", "DE"]),
        column("destination", "string", "code", values=["KR", "US", "DE"]),
        column("sent_on", "date", "time"),
        column("received_on", "date", "time"),
        column("volume", "bigint", "measure"),
        column("quota", "decimal(8,2)", "measure"),
        column("site_id", "string", "identifier"),
    ],
    key_columns=["flow_id"],
    key_verified=True,
)
SITES = table(
    "net.sites",
    [
        column("site_id", "string", "identifier"),
        column("home", "string", "code", values=["KR", "US", "DE"]),
    ],
    role="dimension",
    key_columns=["site_id"],
    key_verified=True,
)
KNOWN = snapshot([FLOWS, SITES], [join("net.flows", "net.sites", ("site_id", "site_id"))])
D = date.fromisoformat
ROWS = {
    "net.flows": [
        ("f1", "KR", "US", D("2026-07-01"), D("2026-07-02"), 30, Decimal("20.00"), "s1"),
        ("f2", "KR", "KR", D("2026-07-03"), D("2026-07-03"), 10, Decimal("10.00"), "s1"),
        ("f3", "US", None, D("2026-07-04"), None, 50, Decimal("60.50"), "s2"),
        ("f4", "DE", "US", D("2026-07-06"), D("2026-07-05"), 5, None, "s2"),
        ("f5", "US", "US", D("2026-07-07"), D("2026-07-09"), 70, Decimal("69.99"), "s3"),
    ],
    "net.sites": [("s1", "KR"), ("s2", "DE"), ("s3", "KR")],
}


def ref(name: str, table_id: str = "net.flows") -> dict:
    return {"table": table_id, "column": name}


def columns(left: str, op: str, right: str, right_table: str = "net.flows") -> dict:
    return {"columns": {"column": ref(left), "op": op, "other": ref(right, right_table)}}


def count(**extra: object) -> dict:
    return {"table": "net.flows", "aggregation": "count", "label": "n", **extra}


def spec(**fields: object) -> QuerySpec:
    return QuerySpec.model_validate({"answerable": True, **fields})


def answered(s: QuerySpec):
    """The answer, and that the interpreter counts it alike from the spec."""
    planned = compile_plan(KNOWN, s, today_is=T)
    got, _ = answer_rows(planned, _ran(loaded(KNOWN, ROWS), planned.sql))
    counted = differ(KNOWN, s, ROWS)
    assert counted.kind == "match", (counted.kind, counted.detail)
    return planned, [tuple(r) for r in got]


def refused(s: QuerySpec) -> str:
    with pytest.raises(PlanRefusal) as found:
        compile_plan(KNOWN, s, today_is=T)
    return found.value.code


def test_an_origin_and_a_destination_that_differ_keep_the_rows_of_two_values_unlike():
    planned, rows = answered(
        spec(measures=[count()], filters=[columns("origin", "!=", "destination")])
    )
    assert rows == [(2,)]  # f1 KR->US, f4 DE->US; f2, f5 alike; f3 has no destination
    assert '"origin" <> ' in planned.sql or "origin <> " in planned.sql.replace('"', "")
    same = answered(spec(measures=[count()], filters=[columns("origin", "=", "destination")]))
    assert same[1] == [(2,)]  # f2, f5


def test_a_row_of_no_value_on_either_side_is_in_no_comparison_but_in_a_complement():
    unlike = answered(
        spec(
            measures=[count()],
            filters=[{"none_of": [columns("origin", "=", "destination")]}],
        )
    )
    # f1, f4 differ; f3 of no destination holds no comparison, so it is in the complement.
    assert unlike[1] == [(3,)]


def test_days_and_numbers_of_the_row_are_compared_by_their_kind():
    late = answered(spec(measures=[count()], filters=[columns("received_on", "<", "sent_on")]))
    assert late[1] == [(1,)]  # f4 received before it was sent
    # A whole number with a decimal one: f1 30 > 20, f5 70 > 69.99; f4 has no quota.
    over = answered(spec(measures=[count()], filters=[columns("volume", ">", "quota")]))
    assert over[1] == [(2,)]
    at_most = answered(spec(measures=[count()], filters=[columns("volume", "<=", "quota")]))
    assert at_most[1] == [(2,)]  # f2 10 <= 10, f3 50 <= 60.50


def test_a_column_an_n_to_1_join_reaches_is_compared_on_the_same_row():
    planned, rows = answered(
        spec(measures=[count()], filters=[columns("origin", "!=", "home", "net.sites")])
    )
    # Homes: f1, f2 KR (s1), f3, f4 DE (s2), f5 KR (s3): f1 KR=KR, f2 KR=KR, f3 US!=DE,
    # f4 DE=DE, f5 US!=KR.
    assert rows == [(2,)]
    assert "JOIN" in planned.sql.upper()


def test_two_columns_compared_beside_and_inside_other_conditions_and_by_group():
    either = answered(
        spec(
            measures=[count()],
            filters=[
                {
                    "any_of": [
                        columns("origin", "!=", "destination"),
                        {"table": "net.flows", "column": "volume", "op": ">", "value": "60"},
                    ]
                }
            ],
        )
    )
    assert either[1] == [(3,)]  # f1, f4 differ; f5 over 60
    by_origin = answered(
        spec(
            measures=[count()],
            dimensions=[{"table": "net.flows", "column": "origin", "label": "origin"}],
            filters=[columns("origin", "!=", "destination")],
        )
    )
    assert sorted(by_origin[1]) == [("DE", 1), ("KR", 1)]
    own = answered(spec(measures=[count(filters=[columns("received_on", ">", "sent_on")])]))
    assert own[1] == [(2,)]  # f1, f5


def test_a_case_s_branch_may_compare_two_columns():
    s = spec(
        measures=[
            {
                "table": "net.flows",
                "aggregation": "sum",
                "label": "crossing volume",
                "expression": {
                    "case": {
                        "branches": [
                            {
                                "when": columns("origin", "!=", "destination"),
                                "then": {"column": ref("volume")},
                            }
                        ],
                        "otherwise": {"number": 0},
                    }
                },
            }
        ]
    )
    _, rows = answered(s)
    assert [float(v) for (v,) in rows] == [35.0]  # f1 30 + f4 5


def test_two_columns_of_different_kinds_are_refused_by_code():
    assert refused(spec(measures=[count()], filters=[columns("origin", "!=", "volume")])) == (
        "compare.unlike"
    )
    assert refused(spec(measures=[count()], filters=[columns("sent_on", "=", "origin")])) == (
        "compare.unlike"
    )
    unlike = differ(
        KNOWN, spec(measures=[count()], filters=[columns("origin", "!=", "volume")]), ROWS
    )
    # The interpreter refuses it by the same code.
    assert (unlike.kind, unlike.detail) == ("refused_both", "compare.unlike")


def test_a_column_not_in_the_catalog_or_no_join_reaches_is_refused_as_a_filter_s_is():
    assert refused(spec(measures=[count()], filters=[columns("origin", "!=", "nowhere")]))
    no_way = spec(
        measures=[{"table": "net.sites", "aggregation": "count", "label": "n"}],
        filters=[
            {
                "columns": {
                    "column": ref("home", "net.sites"),
                    "op": "!=",
                    "other": ref("origin"),
                }
            }
        ],
    )
    assert refused(no_way)


def test_the_leaf_is_one_node_its_columns_listed_and_its_place_read():
    leaf = ConditionTree.model_validate(columns("origin", "!=", "destination"))
    assert tree_shape(leaf) == (1, 0)
    assert condition_columns(leaf) == [("net.flows", "origin"), ("net.flows", "destination")]
    with pytest.raises(ValidationError):
        ConditionTree.model_validate(
            {**columns("origin", "!=", "destination"), "any_of": [columns("a", "=", "b")]}
        )
    with pytest.raises(ValidationError):
        ConditionTree.model_validate(
            {"columns": {"column": ref("origin"), "op": "like", "other": ref("destination")}}
        )
    planned = compile_plan(
        KNOWN,
        spec(measures=[count()], filters=[columns("origin", "!=", "destination")]),
        today_is=T,
    )
    filters = [n for n in walk(planned.plan) if isinstance(n, Filter)]
    compared = [n for n in filters if isinstance(n.predicate, BoundCompared)]
    assert len(compared) == 1 and compared[0].predicate.written == "columns"
    assert "filters[0].columns" in set(read_paths(compared[0]))
    assert any("origin" in n.text and "destination" in n.text for n in planned.notes)
