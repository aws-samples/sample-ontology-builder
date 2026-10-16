"""Run a catalog sample in the source worker; the API never assumes a customer role."""

from adapters.execution import lambdas
from application.projects.source_store import Source
from application.projects.table_samples import SampleQuery, TableSample
from core.analysis.athena import QueryFailed


def worker_samples(function_name: str) -> SampleQuery:
    def sample(source: Source, database: str, table: str, sql: str) -> TableSample:
        body = lambdas.call(
            function_name,
            {
                "action": "source_sample",
                "project_id": source.project_id,
                "source_id": source.id,
                "database": database,
                "table": table,
                "sql": sql,
            },
            read_timeout=60,
        )
        if "failed" in body:
            raise QueryFailed(
                body["failed"],
                scanned_bytes=body.get("scanned_bytes", 0),
                billing_known=body.get("billing_known", False),
            )
        return TableSample.model_validate(body)

    return sample
