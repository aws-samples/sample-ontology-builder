import pytest
import sqlglot

from knoria_core.analysis.interpret import Filter
from knoria_core.knowledge.model import ColumnKnowledge, TableKnowledge
from knoria_core.knowledge.sql import LiteralError, condition_sql, typed_literal

TABLE = TableKnowledge(
    id="dw.user",
    source_id="s",
    database="dw",
    name="user",
    columns=[
        ColumnKnowledge(name="active_flag", type="bigint"),
        ColumnKnowledge(name="yn", type="string"),
        ColumnKnowledge(name="dt", type="date"),
    ],
)


def test_literals_follow_the_column_type():
    assert condition_sql(TABLE, "active_flag", "=", "1") == '"active_flag" = 1'
    assert condition_sql(TABLE, "yn", "in", ["Y", "N"]) == "\"yn\" IN ('Y', 'N')"
    assert condition_sql(TABLE, "dt", ">=", "2026-09-01") == "\"dt\" >= DATE '2026-09-01'"
    sqlglot.parse_one(
        f"SELECT 1 FROM t WHERE {condition_sql(TABLE, 'active_flag', 'in', ['1', '2'])}",
        dialect="trino",
    )


def test_values_that_do_not_fit_are_refused_not_coerced():
    with pytest.raises(LiteralError):
        typed_literal("bigint", "Y")
    with pytest.raises(LiteralError):
        typed_literal("boolean", "1")
    assert Filter(column="active_flag", op="=", value="1")  # a filter is still representable


def test_metric_sql_types_filters_and_pins_the_newest_partition():
    from datetime import UTC, datetime

    from knoria_core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
    from knoria_core.knowledge.sql import metric_sql

    table = TABLE.model_copy(update={"latest_partition": {"dt": "2026-07-29"}})
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[table],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )
    metric = MetricKnowledge(
        id="dw.user.au",
        name="au",
        label="AU",
        table="dw.user",
        aggregation="count",
        target_column=None,
        time_column="dt",
        filters=[Filter(column="active_flag", op="=", value="1")],
    )

    sql = metric_sql(snapshot, metric)

    assert sql == (
        'SELECT count(*) AS value FROM "dw"."user" '
        'WHERE "active_flag" = 1 AND "dt" = DATE \'2026-07-29\''
    )
    sqlglot.parse_one(sql, dialect="trino")


def test_row_keys_are_counted_and_only_counted_keys_reach_ontop():
    from datetime import UTC, datetime

    from knoria_core.analysis.athena import QueryResult
    from knoria_core.knowledge.model import KnowledgeSnapshot
    from knoria_core.knowledge.ontop import db_metadata
    from knoria_core.knowledge.verify import verify_keys

    events = TABLE.model_copy(
        update={
            "id": "dw.events",
            "name": "events",
            "grain_columns": ["active_flag"],
            "temporal_partition_keys": ["dt"],
            "latest_partition": {"dt": "2026-07-29"},
        }
    )
    users = TABLE.model_copy(update={"grain_columns": ["yn"]})
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[events, users],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )
    asked: list[str] = []

    def query(sql):
        asked.append(sql)
        # events: unique within the day; user: yn repeats.
        return QueryResult(["n", "d"], [["10", "10" if "events" in sql else "2"]], 0)

    verified = verify_keys(snapshot, query)
    events_k, users_k = verified.tables
    assert (events_k.key_columns, events_k.key_verified) == (["dt", "active_flag"], True)
    assert (users_k.key_columns, users_k.key_verified) == (["yn"], False)
    assert any("\"dt\" = DATE '2026-07-29'" in sql for sql in asked)
    relations = db_metadata(verified)["relations"]
    assert relations[0]["uniqueConstraints"][0]["determinants"] == ['"dt"', '"active_flag"']
    assert relations[1]["uniqueConstraints"] == []


def test_a_repeating_grain_is_completed_with_another_identifier():
    from datetime import UTC, datetime

    from knoria_core.analysis.athena import QueryResult
    from knoria_core.knowledge.model import KnowledgeSnapshot
    from knoria_core.knowledge.verify import verify_keys

    lines = TABLE.model_copy(
        update={
            "columns": [
                ColumnKnowledge(name="line_id", type="string", role="identifier"),
                ColumnKnowledge(name="payment_id", type="string", role="identifier"),
            ],
            "grain_columns": ["line_id"],
        }
    )
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[lines],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )

    def query(sql):
        return QueryResult(["n", "d"], [["10", "10" if "payment_id" in sql else "7"]], 0)

    [table] = verify_keys(snapshot, query).tables
    assert (table.key_columns, table.key_verified) == (["line_id", "payment_id"], True)


def test_a_ratio_metric_divides_two_metrics_each_with_its_own_filters():
    from datetime import UTC, datetime

    from knoria_core.analysis.interpret import Filter
    from knoria_core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
    from knoria_core.knowledge.sql import metric_sql

    revenue = MetricKnowledge(
        id="dw.users.revenue",
        name="revenue",
        label="매출",
        table=TABLE.id,
        aggregation="count",
        target_column=None,
        filters=[Filter(column="yn", op="=", value="Y")],
        time_column=None,
    )
    payers = revenue.model_copy(update={"id": "dw.users.payers", "name": "payers", "filters": []})
    arppu = revenue.model_copy(
        update={"id": "dw.users.arppu", "name": "arppu", "divide_by": "dw.users.payers"}
    )
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[TABLE],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[revenue, payers, arppu],
    )
    sql = metric_sql(snapshot, arppu)
    assert "CAST(count(CASE WHEN" in sql and "/ nullif(count(*), 0)" in sql
