"""Import uploaded CSV files as tables, then capture and analyze them like any source.

Stages mirror the analysis pipeline: `prepare`, `import_table` per file in parallel,
`finalize`, `fail`. Parallel imports only return results; `finalize` alone writes
the source, so concurrent imports cannot overwrite each other's status.
"""

import json
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

import boto3
from pydantic import BaseModel

from application.analysis.analysis import Starter, start_run
from application.analysis.analysis_store import AnalysisRepository
from application.analysis.deadlines import START_FAILED
from application.artifacts import ArtifactStore
from application.projects.csv_warehouse import CsvWarehouse, Upload
from application.projects.source_store import (
    CaptureSummary,
    CsvConfig,
    CsvTable,
    Source,
    SourceRepository,
    catalog_key,
    save_catalog,
)
from core.analysis.athena import QueryFailed
from core.sources.csv_files import ctas_sql, lossy_rows_sql, raw_table_ddl

# Who runs each AWS call made here (packages/apps/api/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "CsvImportPipeline": ("api", "worker"),
    "DynamoUploadRepository": ("api", "worker"),
    "InlineCsvImportStarter": ("none",),
    "StepFunctionsCsvImportStarter": ("api",),
}


log = logging.getLogger(__name__)


def glue_database_for(source_id: str) -> str:
    return "knoria_" + source_id.replace("-", "_")


def _prefix(source: Source, area: str, table: str) -> str:
    return f"csv/{source.project_id}/{source.id}/{area}/{table}/"


class ImportResult(BaseModel):
    table_name: str
    status: str
    lossy_rows: dict[str, int] = {}
    error: str = ""


class CsvUploadRepository(Protocol):
    def put(self, upload: Upload) -> None: ...
    def get(self, project_id: str, upload_id: str) -> Upload | None: ...


class InMemoryUploadRepository:
    """The DynamoDB store's stand-in for tests, held to it by test_store_contract.py:
    a stand-in that fails it is wrong, not the store."""

    def __init__(self) -> None:
        self._items: dict[tuple[str, str], Upload] = {}

    def put(self, upload: Upload) -> None:
        self._items[(upload.project_id, upload.id)] = upload

    def get(self, project_id: str, upload_id: str) -> Upload | None:
        return self._items.get((project_id, upload_id))


class DynamoUploadRepository:
    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)

    def put(self, upload: Upload) -> None:
        self._table.put_item(
            Item={
                "PK": f"PROJECT#{upload.project_id}",
                "SK": f"UPLOAD#{upload.id}",
                "upload": upload.model_dump_json(),
            }
        )

    def get(self, project_id: str, upload_id: str) -> Upload | None:
        item = self._table.get_item(
            Key={"PK": f"PROJECT#{project_id}", "SK": f"UPLOAD#{upload_id}"}, ConsistentRead=True
        ).get("Item")
        return Upload.model_validate_json(item["upload"]) if item else None


@dataclass
class CsvImportPipeline:
    sources: SourceRepository
    uploads: CsvUploadRepository
    warehouse: CsvWarehouse
    artifacts: ArtifactStore
    runs: AnalysisRepository
    # What an analysis may scan when its source is set to nothing (start_run).
    default_budget_bytes: int

    def _source(self, event: dict[str, Any]) -> Source:
        source = self.sources.get(event["project_id"], event["source_id"])
        if source is None or not isinstance(source.config, CsvConfig):
            raise LookupError(f"CSV source {event['source_id']} not found")
        return source

    def prepare(self, event: dict[str, Any]) -> dict[str, Any]:
        source = self._source(event)
        self.warehouse.ensure_database(source.config.glue_database, source.project_id)
        return {
            "tables": [
                {**_ids(source), "table_name": t.table_name}
                for t in source.config.tables
                if t.status == "importing"
            ]
        }

    def import_table(self, event: dict[str, Any]) -> dict[str, Any]:
        source = self._source(event)
        table = next(t for t in source.config.tables if t.table_name == event["table_name"])
        try:
            return self._import(source, table).model_dump()
        except (QueryFailed, LookupError, ValueError) as error:
            return ImportResult(
                table_name=table.table_name, status="failed", error=str(error)[:1000]
            ).model_dump()

    def _import(self, source: Source, table: CsvTable) -> ImportResult:
        upload = self.uploads.get(source.project_id, table.upload_id)
        if upload is None:
            raise LookupError("업로드한 파일을 찾을 수 없습니다.")
        database = source.config.glue_database
        run = uuid.uuid4().hex[:8]
        raw_table = f"{table.table_name}__raw_{run}"
        raw_prefix = f"{_prefix(source, 'raw', table.table_name)}{run}/"
        data_prefix = f"{_prefix(source, 'tables', table.table_name)}{run}/"

        self.warehouse.transcode(upload.key, f"{raw_prefix}data.csv", table.encoding)
        self.warehouse.query(
            raw_table_ddl(
                database,
                raw_table,
                table.spec,
                self.warehouse.location(raw_prefix),
                table.delimiter,
            ),
            source.project_id,
        )
        try:
            lossy_sql = lossy_rows_sql(database, raw_table, table.spec)
            lossy: dict[str, int] = {}
            if lossy_sql:
                result = self.warehouse.query(lossy_sql, source.project_id)
                lossy = {
                    name: int(value or 0)
                    for name, value in zip(result.columns, result.rows[0], strict=True)
                    if int(value or 0) > 0
                }
            if lossy:
                # Values that do not fit their type are refused rather than silently nulled.
                detail = ", ".join(f"{name} {count}행" for name, count in lossy.items())
                return ImportResult(
                    table_name=table.table_name,
                    status="failed",
                    lossy_rows=lossy,
                    error=(
                        f"타입으로 변환할 수 없는 값이 있습니다: {detail}. "
                        "타입을 문자열로 바꾸거나 파일을 고쳐 주세요."
                    ),
                )
            self.warehouse.query(
                ctas_sql(
                    database,
                    raw_table,
                    table.table_name,
                    table.spec,
                    self.warehouse.location(data_prefix),
                ),
                source.project_id,
            )
        finally:
            self.warehouse.drop_table(database, raw_table)
            self.warehouse.delete_prefix(raw_prefix)
        return ImportResult(table_name=table.table_name, status="ready")

    def finalize(self, event: dict[str, Any]) -> dict[str, Any]:
        """Record every table's outcome, capture the catalog, and create the analysis run.

        Returns the run's ids so the state machine can start the analysis.
        """
        source = self._source(event)
        results = {r["table_name"]: ImportResult.model_validate(r) for r in event["results"]}
        now = datetime.now(UTC)
        tables = [
            t.model_copy(
                update={
                    "status": results[t.table_name].status,
                    "error": results[t.table_name].error,
                    "lossy_rows": results[t.table_name].lossy_rows,
                    "imported_at": now,
                }
            )
            if t.table_name in results
            else t
            for t in source.config.tables
        ]
        # Failed imports leave no table behind, so the catalog lists only ready ones.
        catalog = self.warehouse.capture(source.config.glue_database)
        key = catalog_key(source.project_id, source.id, catalog.captured_at)
        save_catalog(self.artifacts, key, catalog)
        failed = [t for t in tables if t.status == "failed"]
        updated = source.model_copy(
            update={
                "config": source.config.model_copy(update={"tables": tables}),
                "status": "ready" if catalog.tables else "failed",
                "capture": CaptureSummary(
                    captured_at=catalog.captured_at,
                    table_count=len(catalog.tables),
                    catalog_key=key,
                ),
                "last_error": "; ".join(f"{t.table_name}: {t.error}" for t in failed)[:2000],
                "updated_at": now,
            }
        )
        self.sources.put(updated)
        if not catalog.tables:
            return {"analysis": None}
        run = start_run(self.runs, _Deferred(), updated, self.default_budget_bytes)
        return {"analysis": {"project_id": run.project_id, "run_id": run.id}}

    def fail(self, event: dict[str, Any]) -> dict[str, Any]:
        source = self._source(event)
        cause = (event.get("error") or {}).get("Cause", "")
        tables = [
            t.model_copy(update={"status": "failed", "error": "가져오기가 중단되었습니다."})
            if t.status == "importing"
            else t
            for t in source.config.tables
        ]
        self.sources.put(
            source.model_copy(
                update={
                    "config": source.config.model_copy(update={"tables": tables}),
                    "status": "ready" if source.capture else "failed",
                    "last_error": str(cause)[:2000],
                    "updated_at": datetime.now(UTC),
                }
            )
        )
        # The run finalize made, when the state machine then could not start it: never
        # begun, made at or after finalize wrote the source (its updated_at).
        for run in self.runs.list(source.project_id, source.id):
            unbegun = run.status == "running" and run.stage == "queued"
            if unbegun and run.started_at >= source.updated_at:
                ended = datetime.now(UTC)
                self.runs.put(
                    run.model_copy(
                        update={"status": "failed", "error": START_FAILED, "finished_at": ended}
                    )
                )
        return {"status": "failed"}


class _Deferred:
    """The run record is created here; the state machine starts the execution itself."""

    def start(self, run: Any) -> None:
        pass


def _ids(source: Source) -> dict[str, str]:
    return {"project_id": source.project_id, "source_id": source.id}


class CsvImportStarter(Protocol):
    def start(self, source: Source) -> None: ...


class StepFunctionsCsvImportStarter:
    def __init__(self, state_machine_arn: str) -> None:
        self._arn = state_machine_arn
        self._sfn = boto3.client("stepfunctions")

    def start(self, source: Source) -> None:
        self._sfn.start_execution(
            stateMachineArn=self._arn,
            name=f"{source.id}-{uuid.uuid4().hex[:8]}",
            input=json.dumps(_ids(source)),
        )


class InlineCsvImportStarter:
    """Import, then analyze, in the request. Local development and tests."""

    def __init__(self, pipeline: CsvImportPipeline, analysis: Starter) -> None:
        self._pipeline = pipeline
        self._analysis = analysis

    def start(self, source: Source) -> None:
        ids = _ids(source)
        try:
            items = self._pipeline.prepare(ids)["tables"]
            results = [self._pipeline.import_table(item) for item in items]
            started = self._pipeline.finalize({**ids, "results": results})["analysis"]
        except Exception as error:
            log.exception("start failed")
            self._pipeline.fail({**ids, "error": {"Cause": str(error)}})
            return
        if started:
            run = self._pipeline.runs.get(started["project_id"], started["run_id"])
            self._analysis.start(run)
