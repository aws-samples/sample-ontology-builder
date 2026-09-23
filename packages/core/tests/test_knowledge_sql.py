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
