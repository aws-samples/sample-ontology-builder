"""Two columns of the same row compared (compiler_semantics.ko.txt, cond.columns): an
origin and a destination that differ, a day sent before the day received, a column of the row
with one an N:1 join reaches; their SQL run on DuckDB as Trino runs it and counted alike by
the interpreter (tests/oracle), a row of no value on either side in no comparison, and two
columns of different kinds refused by code."""

import sys
from datetime import date, datetime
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


# One arrival, written as many warehouses do: a day due, the moment it came, and the same
# as texts of two forms, one of them measured by its samples and one not.
ARRIVALS = table(
    "net.arrivals",
    [
        column("arrival_id", "string", "identifier"),
        column("due_on", "date", "time"),
        column("came_at", "timestamp", "time"),
        column("due_text", "string", "time", values=["20260704", "20260705"]),
        column("came_text", "string", "time", values=["2026-07-04", "2026-07-06"]),
        column("scan_text", "string", "time", values=["2026-07-04 21:30:00"]),
        column("scan_code", "string", "time", values=["20260704213000"]),
        column("note_day", "string", "time"),
    ],
    key_columns=["arrival_id"],
    key_verified=True,
)
CAME = {
    "net.arrivals": [
        # In time: due the 4th, come that evening.
        ("a1", D("2026-07-04"), datetime(2026, 7, 4, 21, 30), "20260704", "2026-07-04",
         "2026-07-04 21:30:00", "20260704213000", "20260704"),
        # Late: two days after.
        ("a2", D("2026-07-04"), datetime(2026, 7, 6, 0, 0), "20260704", "2026-07-06",
         "2026-07-06 00:00:00", "20260706000000", "2026-07-06"),
        # A day before it was due.
        ("a3", D("2026-07-05"), datetime(2026, 7, 4, 9, 0), "20260705", "2026-07-04",
         "2026-07-04 09:00:00", "20260704090000", "20260704"),
        # No arrival yet.
        ("a4", D("2026-07-05"), None, "20260705", None, None, None, None),
    ],
}  # fmt: skip


@pytest.mark.parametrize(
    ("left", "right", "said"),
    [
        ("came_at", "due_on", True),  # a time and a day
        ("came_at", "due_text", True),  # a time and a text day
        ("scan_text", "due_on", True),  # a text time and a day
        ("scan_code", "due_text", True),  # a text time and a text day, two forms
        ("came_text", "due_on", False),  # a text day and a day
        ("came_text", "due_text", False),  # text days of two forms
        ("note_day", "due_text", False),  # one of a form not measured
    ],
)
def test_a_time_with_a_day_and_days_written_in_two_ways_are_compared_by_their_days(
    left, right, said
):
    known = snapshot([ARRIVALS], [])

    def days(op: str, a: str, b: str) -> tuple[int, list]:
        asked = spec(
            measures=[{"table": "net.arrivals", "aggregation": "count", "label": "n"}],
            filters=[columns(a, op, b, "net.arrivals")],
        )
        asked.filters[0].columns.column.table = "net.arrivals"
        planned = compile_plan(known, asked, today_is=T)
        got, _ = answer_rows(planned, _ran(loaded(known, CAME), planned.sql))
        counted = differ(known, asked, CAME)
        assert counted.kind == "match", (counted.kind, counted.detail)
        return got[0][0], [n.params for n in planned.notes if n.code == "condition.by_day"]

    # a1 came on the day it was due, a2 after it, a3 before it; a4 has not come.
    kept = [(op, days(op, left, right)[0]) for op in ("=", ">", "<", ">=", "<=", "!=")]
    assert kept == [("=", 1), (">", 1), ("<", 1), (">=", 2), ("<=", 2), ("!=", 2)]
    assert days("<", right, left)[0] == 1  # either side the time's
    named = [{"time": f"arrivals.{left}", "day": f"arrivals.{right}"}]
    assert days(">", left, right)[1] == (named if said else [])
    assert days("<", right, left)[1] == (named if said else [])


def test_a_time_compared_with_a_day_is_said_wherever_the_comparison_is_written():
    """A row's number, its label or a figure's own condition reads the time as its day too."""
    known = snapshot([ARRIVALS], [])
    late = columns("came_at", ">", "due_on", "net.arrivals")
    late["columns"]["column"]["table"] = "net.arrivals"
    one = {"table": "net.arrivals", "label": "late"}
    number = {"case": {"branches": [{"when": late, "then": {"number": 1}}]}}
    labels = {"branches": [{"when": late, "label": "late"}], "otherwise": "in time"}
    arrivals = {**one, "aggregation": "count"}
    for asked in (
        spec(measures=[{**one, "aggregation": "sum", "expression": number}]),
        spec(measures=[{**arrivals, "filters": [late]}]),
        spec(measures=[arrivals], dimensions=[{**one, "labels": labels}]),
    ):
        said = [n.params for n in compile_plan(known, asked, today_is=T).notes]
        assert {"time": "arrivals.came_at", "day": "arrivals.due_on"} in said


@pytest.mark.parametrize(
    ("left", "right"), [("scan_text", "came_at"), ("scan_text", "scan_code"), ("came_at", "note")]
)
def test_two_times_written_in_two_ways_and_a_time_with_a_plain_text_are_refused(left, right):
    note = column("note", "string", "other")
    known = snapshot([ARRIVALS.model_copy(update={"columns": [*ARRIVALS.columns, note]})], [])
    asked = spec(
        measures=[{"table": "net.arrivals", "aggregation": "count", "label": "n"}],
        filters=[columns(left, ">", right, "net.arrivals")],
    )
    asked.filters[0].columns.column.table = "net.arrivals"
    with pytest.raises(PlanRefusal) as found:
        compile_plan(known, asked, today_is=T)
    assert found.value.code == "compare.unlike"
    rows = {"net.arrivals": [(*r, "x") for r in CAME["net.arrivals"]]}
    assert differ(known, asked, rows).kind == "refused_both"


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
