"""Direct SQL publishes unknown roles even when its output looks like a metric."""

from datetime import UTC, date, datetime

from core.analysis.athena import QueryResult
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.direct import WrittenSql, answer_directly


def test_direct_sql_does_not_infer_roles_from_sum_alias_or_numeric_values(monkeypatch):
    known = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime(2026, 11, 7, tzinfo=UTC),
        tables=[
            TableKnowledge(
                id="dw.sales",
                source_id="source",
                database="dw",
                name="sales",
                description="",
                columns=[
                    ColumnKnowledge(name="amount", type="bigint", description=""),
                ],
            )
        ],
        joins=[],
        metrics=[],
        concepts=[],
        code_domains=[],
        analysis_runs=[],
    )
    sql = 'SELECT SUM(amount) AS "Sales" FROM dw.sales'
    model_calls, queries = [], []

    def written(*args, **kwargs):
        model_calls.append(args)
        return WrittenSql(answerable=True, sql=sql, reason="Sales"), {}

    def run(*args):
        queries.append(args)
        return QueryResult(["Sales"], [["1234"]], 0, types=("bigint",))

    monkeypatch.setattr("core.query.direct.write_sql", written)
    found = answer_directly(
        "Sales",
        known,
        client=None,
        model_id="test",
        run_sql=run,
        today=date(2026, 11, 7),
    )
    assert found.status == "answered"
    assert found.column_schema.model_dump(mode="json") == {
        "version": 1,
        "columns": [{"role": "unknown"}],
    }
    assert found.rows == [["1234"]] and len(model_calls) == len(queries) == 1
