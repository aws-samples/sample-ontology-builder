"""A join into a daily snapshot parent, through the Ontop mapping: aligned by date, a row
meets its own day's parent row; not aligned, the parent's newest day. Never every day.

The parent here holds a user on three days, their country changing each day: a join that
met every day would count each sale three times. The oracle is the W3C reading of the
mapping (tests/r2rml.py) against SQL written by hand.
"""

import sqlglot
from r2rml import materialize
from test_query_semantics import column, join, loaded, table
from test_query_semantics import snapshot as snapshot_of

from knoria_core.knowledge.ontop import db_metadata
from knoria_core.knowledge.ontop_rows import (
    NEWEST,
    day_columns,
    expand,
    newest_relation_name,
    relation_schema,
)
from knoria_core.knowledge.rdf import column_property, join_property, mapping_graph

DAYS = ["2026-07-27", "2026-07-28", "2026-07-29"]
NEWEST_DAY = DAYS[-1]

DAILY = table(
    "dw.daily_users",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("guid", "string", "identifier"),
        column("country_cd", "string", "code"),
    ],
    role="snapshot",
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": NEWEST_DAY},
    grain_columns=["guid"],
    key_columns=["base_dt", "guid"],
    key_verified=True,
)
SALES = table(
    "dw.sales",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("txn_id", "string", "identifier"),
        column("guid", "string", "identifier"),
        column("amt", "double", "measure"),
    ],
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": NEWEST_DAY},
    grain_columns=["txn_id"],
    key_columns=["base_dt", "txn_id"],
    key_verified=True,
)
REFUNDS = table(
    "dw.refunds",
    [
        column("refund_id", "string", "identifier"),
        column("guid", "string", "identifier"),
        column("amt", "double", "measure"),
    ],
    grain_columns=["refund_id"],
    key_columns=["refund_id"],
    key_verified=True,
)
# Measured aligned: a sale meets its own day's user row.
SALES_USER = join("dw.sales", "dw.daily_users", ("guid", "guid")).model_copy(
    update={"aligned_on": ("base_dt", "base_dt")}
)
# Not aligned: a refund meets the user as they are on the newest day.
REFUND_USER = join("dw.refunds", "dw.daily_users", ("guid", "guid"))
SNAPSHOT = snapshot_of([DAILY, SALES, REFUNDS], [SALES_USER, REFUND_USER])
ROWS = {
    "dw.daily_users": [
        ("2026-07-27", "u1", "JP"),
        ("2026-07-28", "u1", "KR"),
        ("2026-07-29", "u1", "US"),
        ("2026-07-27", "u2", "KR"),
        ("2026-07-28", "u2", "KR"),
        ("2026-07-29", "u2", "KR"),
    ],
    "dw.sales": [
        ("2026-07-27", "s1", "u1", 1.0),
        ("2026-07-28", "s2", "u1", 10.0),
        ("2026-07-29", "s3", "u1", 100.0),
        ("2026-07-29", "s4", "u2", 1000.0),
    ],
    "dw.refunds": [("r1", "u1", 5.0), ("r2", "u2", 50.0)],
}


def _p(table_id: str, name: str) -> str:
    return f"<{column_property(SNAPSHOT, table_id, name)}>"


def _sparql(query: str) -> list[tuple]:
    graph = materialize(loaded(SNAPSHOT, ROWS), SNAPSHOT, mapping_graph(SNAPSHOT))
    return sorted(tuple(v.toPython() for v in row) for row in graph.query(query))


def _duck(sql: str) -> list[tuple]:
    [duck] = sqlglot.transpile(sql, read="trino", write="duckdb")
    return sorted(loaded(SNAPSHOT, ROWS).sql(duck).fetchall())


def test_a_sale_meets_its_own_days_user_row():
    by_hand = _duck(
        """SELECT u.country_cd, sum(s.amt) FROM dw.sales s JOIN dw.daily_users u
        ON u.guid = s.guid AND u.base_dt = s.base_dt GROUP BY 1"""
    )
    country = _p("dw.daily_users", "country_cd")
    through_graph = _sparql(
        f"SELECT ?c (SUM(?a) AS ?s) WHERE {{ ?r {_p('dw.sales', 'amt')} ?a . "
        f"?r <{join_property(SNAPSHOT, SALES_USER.id)}> ?u . ?u {country} ?c }} GROUP BY ?c"
    )
    assert by_hand == [("JP", 1.0), ("KR", 1010.0), ("US", 100.0)]
    assert through_graph == by_hand


def test_a_join_only_to_a_daily_parent_counts_each_row_once():
    """Read for the join alone (a sale with a user), the three days of its user do not
    make three sales of one."""
    [[through_graph]] = _sparql(
        f"SELECT (SUM(?a) AS ?s) WHERE {{ ?r {_p('dw.sales', 'amt')} ?a . "
        f"?r <{join_property(SNAPSHOT, SALES_USER.id)}> ?u }}"
    )
    [[refunds]] = _sparql(
        f"SELECT (SUM(?a) AS ?s) WHERE {{ ?r {_p('dw.refunds', 'amt')} ?a . "
        f"?r <{join_property(SNAPSHOT, REFUND_USER.id)}> ?u }}"
    )
    assert (through_graph, refunds) == (1111.0, 55.0)


def test_a_refund_meets_the_user_on_the_newest_day():
    by_hand = _duck(
        f"""SELECT u.country_cd, sum(r.amt) FROM dw.refunds r JOIN dw.daily_users u
        ON u.guid = r.guid AND u.base_dt = '{NEWEST_DAY}' GROUP BY 1"""
    )
    country = _p("dw.daily_users", "country_cd")
    through_graph = _sparql(
        f"SELECT ?c (SUM(?a) AS ?s) WHERE {{ ?r {_p('dw.refunds', 'amt')} ?a . "
        f"?r <{join_property(SNAPSHOT, REFUND_USER.id)}> ?u . ?u {country} ?c }} GROUP BY ?c"
    )
    assert by_hand == [("KR", 50.0), ("US", 5.0)]
    assert through_graph == by_hand


def test_the_newest_day_is_the_one_the_knowledge_says_now():
    """The newest partition moves after publishing (the runner measures it hourly): the
    view reads it at question time, not as the mapping was written."""
    later = SNAPSHOT.model_copy(
        update={
            "tables": [
                t.model_copy(update={"latest_partition": {"base_dt": "2026-07-28"}})
                if t.id == DAILY.id
                else t
                for t in SNAPSHOT.tables
            ]
        }
    )
    relation = f'"{relation_schema(SNAPSHOT)}"."{newest_relation_name(DAILY)}"'
    sql = f'SELECT r1."country_cd" AS "c" FROM {relation} r1 WHERE r1."guid" = \'u1\''
    assert _duck(expand(sql, SNAPSHOT).sql) == [("US",)]
    assert _duck(expand(sql, later).sql) == [("KR",)]


def test_ontop_is_told_the_aligned_days_and_the_newest_relation():
    relations = {r["name"][1]: r for r in db_metadata(SNAPSHOT)["relations"]}
    days = {f'"{n}"' for t in (SALES, DAILY) for n, _ in day_columns(SNAPSHOT, t)}
    sales_columns = {c["name"] for c in relations['"dw__sales"']["columns"]}
    daily_columns = {c["name"] for c in relations['"dw__daily_users"']["columns"]}
    assert days <= sales_columns | daily_columns
    assert f'"dw__daily_users{NEWEST}"' in relations
    # Only a parent some join meets on its newest day has one.
    assert f'"dw__sales{NEWEST}"' not in relations
    # A key within one day is no key of the table: no join key declared on the parent.
    [row] = relations['"dw__daily_users"']["uniqueConstraints"]
    assert row["isPrimaryKey"]


def test_the_compiler_answers_the_same_questions_the_same():
    """The third reading: the compiler's SQL for the four questions, run in DuckDB, over
    the three days (a period, as a question without one reads the newest day)."""
    from datetime import date

    from test_query_semantics import run

    from knoria_core.knowledge.model import MetricKnowledge
    from knoria_core.query.spec import Dimension, Measure, Period, QuerySpec

    sales = MetricKnowledge(
        id="dw.sales.amt",
        name="amt",
        label="매출",
        table="dw.sales",
        aggregation="sum",
        target_column="amt",
        time_column="base_dt",
    )
    refunds = sales.model_copy(update={"id": "dw.refunds.amt", "table": "dw.refunds"})
    refunds = refunds.model_copy(update={"time_column": None, "label": "환불"})
    known = SNAPSHOT.model_copy(update={"metrics": [sales, refunds]})
    days = Period(start=date(2026, 7, 27), end=date(2026, 7, 29))
    country = [Dimension(table="dw.daily_users", column="country_cd", label="국가")]

    def answer(metric, **extra):
        spec = QuerySpec(answerable=True, measures=[Measure(metric=metric, label="m")], **extra)
        return sorted(run(known, spec, ROWS), key=str)

    assert answer(sales.id, period=days, dimensions=country) == [
        ("JP", 1.0),
        ("KR", 1010.0),
        ("US", 100.0),
    ]
    assert answer(sales.id, period=days) == [(1111.0,)]
    assert answer(refunds.id, dimensions=country) == [("KR", 50.0), ("US", 5.0)]
    assert answer(refunds.id) == [(55.0,)]


def test_a_join_whose_days_are_not_written_alike_is_not_mapped_and_says_so(caplog):
    """A DATE child day against a parent partition written 20260729 would meet no row:
    the join is left out of the mapping, the metadata and the vocabulary, with its code."""
    from knoria_core.query.sparql import vocabulary

    dated = SALES.model_copy(
        update={
            "columns": [
                c.model_copy(update={"type": "date"}) if c.name == "base_dt" else c
                for c in SALES.columns
            ]
        }
    )
    compact = DAILY.model_copy(update={"latest_partition": {"base_dt": "20260729"}})
    unlike = snapshot_of([compact, dated, REFUNDS], [SALES_USER, REFUND_USER])
    with caplog.at_level("WARNING", logger="knoria_core.knowledge.ontop_rows"):
        mapping = mapping_graph(unlike).serialize(format="turtle")
        words = vocabulary(unlike)
    assert str(join_property(unlike, SALES_USER.id)) not in mapping
    assert str(join_property(unlike, REFUND_USER.id)) in mapping
    sales = next(t for t in words["tables"] if t["table"] == "dw.sales")
    assert "joins" not in sales
    assert any(f"join.day_form join={SALES_USER.id}" in r.getMessage() for r in caplog.records)
    assert not day_columns(unlike, dated)
