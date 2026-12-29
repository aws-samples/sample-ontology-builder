"""Only a proven preserved Ontop output links a recount to its projection decision."""

import hashlib
import json
from datetime import UTC, datetime

import pytest

from core.analysis.athena import QueryResult
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.answer import Answer, _sql_to_the_data
from core.query.column_schema import ColumnRole, ColumnSchema
from core.query.execution_trace import Trace, tracing
from core.query.notes import note
from core.query.read import Read, ReadFilter, ReadTable

SCHEMA = ColumnSchema(columns=(ColumnRole(role="measure"),))
SQL = (
    "SELECT COUNT(DISTINCT vendor_id) AS n FROM shop.orders WHERE order_date >= "
    "CAST('2026-04-22 00:00:00' AS TIMESTAMP) AND order_date < "
    "CAST('2026-10-23 00:00:00' AS TIMESTAMP)"
)
SOURCE = "SELECT (COUNT(DISTINCT ?vendor) AS ?n) WHERE { ?vendor a :Vendor }"
KNOWN = KnowledgeSnapshot(
    project_id="p",
    version=7,
    created_at=datetime.now(UTC),
    analysis_runs=[],
    joins=[],
    concepts=[],
    code_domains=[],
    metrics=[],
    tables=[
        TableKnowledge(
            id="shop.orders",
            source_id="s",
            database="shop",
            name="orders",
            newest_date="2025-09-21",
            earliest_date="2011-04-16",
            columns=[
                ColumnKnowledge(name="vendor_id", type="string", role="identifier"),
                ColumnKnowledge(name="order_date", type="date", role="time"),
            ],
        )
    ],
)


def original(**updates):
    fields = {
        "question": "활성 공급사",
        "status": "answered",
        "engine": "ontop",
        "knowledge_version": 7,
        "source": SOURCE,
        "sql": SQL,
        "columns": ["n"],
        "column_types": ["bigint"],
        "column_schema": SCHEMA,
        "rows": [["0"]],
        "read": Read(
            knowledge_version=7,
            tables=[ReadTable(id="shop.orders", label="orders")],
            filters=[
                ReadFilter(
                    table="shop.orders",
                    column="order_date",
                    column_label="주문일",
                    op=">=",
                    values=["2026-04-22 00:00:00"],
                ),
                ReadFilter(
                    table="shop.orders",
                    column="order_date",
                    column_label="주문일",
                    op="<",
                    values=["2026-10-23 00:00:00"],
                ),
            ],
        ),
    }
    return Answer(**(fields | updates))


def recount(given, columns=None):
    calls = []

    def run(table, sql):
        calls.append((table, sql))
        return QueryResult(columns or ["n"], [["79"]], 0)

    trace = Trace({"case": "recount"})
    with tracing(trace):
        counted = _sql_to_the_data(
            KNOWN, {"run_sql": run}, given, note("period.no_data", newest="2025-09-21")
        )
    return counted, calls, trace.payload()


def test_the_preserved_ontop_layout_records_only_hashes_linking_original_and_recount_sql():
    counted, calls, trace = recount(original())
    assert counted is not None and counted.column_schema == SCHEMA
    assert calls == [("shop.orders", counted.sql)]
    assert counted.rows == [["79"]] and "2025-09-22" in counted.sql
    [event] = trace["spans"]
    assert event["kind"] == "answer.columns.recount"
    assert event["status"] == "completed"
    assert event["producer"] == "ontop"
    assert event["knowledge_version"] == 7
    assert event["reason"] == "date_literals_shifted"
    assert event["source_sha256"] == hashlib.sha256(SOURCE.encode()).hexdigest()
    assert event["old_sql_sha256"] == hashlib.sha256(SQL.encode()).hexdigest()
    assert event["new_sql_sha256"] == hashlib.sha256(counted.sql.encode()).hexdigest()
    assert event["columns_preserved"] is event["schema_preserved"] is True
    assert SQL not in json.dumps(trace) and SOURCE not in json.dumps(trace)


def test_sql_that_ran_with_more_than_it_shows_is_run_so_again():
    """A default filter its asker may not read (query/withheld_defaults)."""
    given = original()
    given._ran = SQL.replace("WHERE", "WHERE vendor_id = 'v1' AND")
    assert given._ran != SQL
    counted, calls, _ = recount(given)
    assert counted is not None and calls == [("shop.orders", counted.ran)]
    assert counted.ran.replace("vendor_id = 'v1' AND ", "") == counted.sql
    assert "vendor_id = 'v1'" not in counted.sql and "2025-09-22" in counted.sql


@pytest.mark.parametrize(
    ("updates", "columns"),
    [
        ({}, ["renamed"]),
        ({"column_schema": None}, ["n"]),
        ({"column_schema": {"version": 99}}, ["n"]),
        ({"engine": "direct"}, ["n"]),
    ],
)
def test_no_projection_chain_is_claimed_without_matching_columns_valid_schema_and_ontop(
    updates, columns
):
    counted, calls, trace = recount(original(**updates), columns)
    assert counted is not None and len(calls) == 1
    assert not trace["spans"]
    if columns != ["n"] or "column_schema" in updates:
        assert counted.column_schema is None
