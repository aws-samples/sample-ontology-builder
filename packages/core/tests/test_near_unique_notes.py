"""A near-unique parent (one of a thousand customer keys held twice) joined on any path:
the figure is what its SQL computes, and the answer says the repeated keys
(join.parent_repeats), whether the plan wrote the SQL or a model did (Direct).
Synthetic tables only."""

import sys
from datetime import date
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_link_purchasing import linked
from test_query import FakeModel
from test_query_semantics import _ran

from core.analysis.athena import QueryResult
from core.knowledge.assemble import assemble
from core.query.answer import answer
from core.query.direct import answer_directly
from core.query.path import Path as AnswerPath
from core.query.spec import Dimension, Measure, QuerySpec

TODAY = date(2026, 10, 24)
SQL = (
    "SELECT c.region, SUM(o.amount) AS amount FROM tpch.orders o "
    "JOIN tpch.customers c ON o.customer_id=c.customer_id GROUP BY c.region"
)


def shop(duplicates: int):
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        "CREATE TABLE tpch.customers AS SELECT 'K' || i AS customer_id, "
        "'Customer ' || i AS customer_name, 'north' AS region FROM range(1000) t(i)"
    )
    for _ in range(duplicates):
        db.execute("INSERT INTO tpch.customers VALUES ('K0', 'Customer 0', 'north')")
    db.execute(
        "CREATE TABLE tpch.orders AS SELECT 'O' || i AS order_id, "
        "'K' || i AS customer_id, 10 AS amount FROM range(3) t(i)"
    )
    measured, profiles, catalog = linked(
        db, {("orders", "customer_id"): "Foreign key to customers.customer_id"}
    )
    known = assemble(
        project_id="p",
        version=1,
        source_id="s",
        run_id="r",
        catalog=catalog,
        profiles={f"{p.database}.{p.table}": p for p in profiles},
        relationships=measured.relationships,
        interpretations={},
        dictionary_rows=measured.dictionary_rows,
    )

    def run_sql(table_id, sql, *rest):
        rows = [[None if v is None else str(v) for v in row] for row in _ran(db, sql)]
        return QueryResult(["region", "amount"], rows, 0)

    return known, run_sql


def by_plan(known, run_sql):
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="tpch.orders", aggregation="sum", column="amount", label="금액")],
        dimensions=[Dimension(table="tpch.customers", column="region", label="지역")],
    )
    return answer(
        "고객 지역별 주문 금액",
        known,
        client=FakeModel(spec.model_dump(mode="json")),
        model_id="fake",
        run_sql=run_sql,
        today=TODAY,
    )


def by_direct(known, run_sql):
    def direct(q, snapshot, periods):
        return answer_directly(
            q,
            snapshot,
            client=FakeModel({"answerable": True, "sql": SQL}),
            model_id="fake",
            run_sql=run_sql,
            today=TODAY,
            periods=periods,
        )

    refused = QuerySpec(answerable=False, unsupported="재집계", reason="표현 못 함")
    return answer(
        "고객 지역별 주문 금액",
        known,
        client=FakeModel(refused.model_dump(mode="json")),
        model_id="fake",
        run_sql=run_sql,
        today=TODAY,
        later=[AnswerPath("direct", direct)],
    )


@pytest.mark.parametrize("path", [by_plan, by_direct], ids=["plan", "direct"])
def test_a_near_unique_join_is_said_on_every_path(path):
    known, run_sql = shop(duplicates=1)
    [join] = known.joins
    assert (join.parent_unique, join.parent_repeats) == (False, 1)
    got = path(known, run_sql)
    assert got.status == "answered" and got.rows == [["north", "40"]]
    said = [n for n in got.notes if n.code == "join.parent_repeats"]
    assert [n.params for n in said] == [{"table": "customers", "keys": 1}]


@pytest.mark.parametrize("path", [by_plan, by_direct], ids=["plan", "direct"])
def test_a_unique_parent_says_nothing(path):
    known, run_sql = shop(duplicates=0)
    got = path(known, run_sql)
    assert got.rows == [["north", "30"]]
    assert not [n for n in got.notes if n.code == "join.parent_repeats"]
