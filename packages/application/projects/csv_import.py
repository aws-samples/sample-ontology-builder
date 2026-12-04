"""Import uploaded CSV files as tables, then capture and analyze them like any source.

Stages mirror the analysis pipeline: `prepare`, `import_table` per file in parallel,
`finalize`, `fail`. Parallel imports only return results; `finalize` alone writes
the source, so concurrent imports cannot overwrite each other's status.
"""

import hashlib
import logging
import threading
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from pydantic import BaseModel

from application.analysis.analysis import Deferred, Starter, start_run
from application.analysis.analysis_store import AnalysisRepository
from application.analysis.deadlines import START_FAILED
from application.artifacts import ArtifactStore
from application.install_names import install_names
from application.knowledge.column_types import ColumnTypes
from application.projects.csv_warehouse import CsvWarehouse, Upload
from application.projects.json_links import annotated_catalog
from application.projects.source_store import (
    CaptureSummary,
    CsvConfig,
    CsvTable,
    FileConfig,
    Source,
    SourceChanged,
    SourceRepository,
    as_before,
    catalog_key,
    save_catalog,
)
from core.analysis.athena import QueryFailed
from core.sources import json_sql
from core.sources.catalog import Table
from core.sources.csv_files import (
    CsvTableSpec,
    Decimals,
    as_text,
    ctas_sql,
    decimal_shape_sql,
    decimal_types,
    groups_thousands,
    held_type,
    leading_zero_rows_sql,
    lossy_rows_sql,
    raw_table_ddl,
    retyped,
)
from core.sources.json_files import JsonManifest

log = logging.getLogger(__name__)
TYPES_NOT_FOLLOWED = (
    "새 컬럼 타입을 지식에 반영하지 못했습니다. 다시 가져오기를 한 번 더 실행해 주세요."
)
# json-prepared/ expires 7 days after it is written (data-stack.ts), as uploads/ does. An
# import or retry reads it; neither starts after 6 days, so the lifecycle cannot take
# the data from under one (an empty location would read as an empty table).
PREPARED_USABLE = timedelta(days=6)
PREPARED_GONE = "준비한 JSON 데이터의 보존 기간이 지났습니다. 파일을 삭제하고 새로 업로드하세요."


def import_errors(tables: Iterable[CsvTable]) -> str:
    """The failures of the tables still present, shared by import and successful deletion."""
    return "; ".join(
        f"{table.table_name}: {table.error}" for table in tables if table.status == "failed"
    )[:2000]


def prepared_gone(upload: Upload, now: datetime) -> bool:
    """Whether a ready JSON upload's prepared data is past the days an import may read it,
    measured from when its preparation was queued (before any of it was written)."""
    return upload.json_started_at is None or now - upload.json_started_at > PREPARED_USABLE


def glue_database_for(source_id: str) -> str:
    """A CSV or file source's Glue database, under this install's prefix."""
    return install_names().csv_database_prefix + source_id.replace("-", "_")


def _prefix(source: Source, area: str, table: str) -> str:
    return f"csv/{source.project_id}/{source.id}/{area}/{table}/"


class ImportResult(BaseModel):
    table_name: str
    status: str
    lossy_rows: dict[str, int] = {}
    error: str = ""
    # Number columns imported as text: every value they would lose was a code with a
    # leading zero (core.sources.csv_files.leading_zero_rows_sql).
    text_columns: list[str] = []
    # Decimal columns imported as doubles: a value further down writes an exponent
    # (core.sources.csv_files.decimal_types).
    double_columns: list[str] = []


class CsvUploadRepository(Protocol):
    def put(self, upload: Upload) -> None: ...
    def get(self, project_id: str, upload_id: str) -> Upload | None: ...
    def claim_json(self, upload: Upload) -> bool: ...
    def start_json(self, project_id: str, upload_id: str, token: str) -> Upload | None: ...
    def finish_json(self, upload: Upload) -> bool: ...
    def own_json(self, upload: Upload, source_id: str) -> bool: ...
    def release_json(self, upload: Upload, source_id: str) -> None: ...


class InMemoryUploadRepository:
    """The DynamoDB store's stand-in for tests, held to it by test_store_contract.py:
    a stand-in that fails it is wrong, not the store."""

    def __init__(self) -> None:
        self._items: dict[tuple[str, str], Upload] = {}
        self._lock = threading.RLock()

    def put(self, upload: Upload) -> None:
        with self._lock:
            self._items[(upload.project_id, upload.id)] = upload.model_copy(deep=True)

    def get(self, project_id: str, upload_id: str) -> Upload | None:
        with self._lock:
            found = self._items.get((project_id, upload_id))
            return found.model_copy(deep=True) if found else None

    def claim_json(self, upload: Upload) -> bool:
        with self._lock:
            found = self.get(upload.project_id, upload.id)
            if found is None or found.json_status in {"queued", "preparing", "ready"}:
                return False
            self.put(upload)
            return True

    def start_json(self, project_id: str, upload_id: str, token: str) -> Upload | None:
        with self._lock:
            found = self.get(project_id, upload_id)
            if found is None or found.json_status != "queued" or found.json_token != token:
                return None
            found.json_status = "preparing"
            self.put(found)
            return found

    def finish_json(self, upload: Upload) -> bool:
        with self._lock:
            found = self.get(upload.project_id, upload.id)
            if found is None or found.json_token != upload.json_token:
                return False
            if found.json_status not in {"queued", "preparing"}:
                return False
            self.put(upload)
            return True

    def own_json(self, upload: Upload, source_id: str) -> bool:
        with self._lock:
            found = self.get(upload.project_id, upload.id)
            if (
                found is None
                or found.json_status != "ready"
                or found.json_token != upload.json_token
            ):
                return False
            if found.json_owner and found.json_owner != source_id:
                return False
            self.put(found.model_copy(update={"json_owner": source_id}))
            return True

    def release_json(self, upload: Upload, source_id: str) -> None:
        with self._lock:
            found = self.get(upload.project_id, upload.id)
            if found is not None and found.json_owner == source_id:
                self.put(found.model_copy(update={"json_owner": ""}))


@dataclass
class CsvImportPipeline:
    sources: SourceRepository
    uploads: CsvUploadRepository
    warehouse: CsvWarehouse
    artifacts: ArtifactStore
    runs: AnalysisRepository
    # What an analysis may scan when its source is set to nothing (start_run).
    default_budget_bytes: int
    context_ready: Callable[[Source], str | None] | None = None
    context_pin: Callable[..., Any] | None = None
    # A re-import's column types made the knowledge's (csv_reimport.py); none given, the
    # knowledge keeps the types it had.
    column_types: ColumnTypes | None = None

    def _source(self, event: dict[str, Any]) -> Source:
        source = self.sources.get(event["project_id"], event["source_id"])
        if source is None or not isinstance(source.config, CsvConfig):
            raise LookupError(f"CSV source {event['source_id']} not found")
        if (
            isinstance(source.config, FileConfig)
            and event.get("import_id") != source.config.import_id
        ):
            raise SourceChanged()
        return source

    def prepare(self, event: dict[str, Any]) -> dict[str, Any]:
        source = self._source(event)
        self.warehouse.ensure_database(source.config.glue_database, source.project_id)
        return {
            "tables": [
                {**source_ids(source), "table_name": t.table_name}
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
        if table.json_input is not None:
            return self._import_json(source, table)
        upload = self.uploads.get(source.project_id, table.upload_id)
        if upload is None:
            raise LookupError("업로드한 파일을 찾을 수 없습니다.")
        database = source.config.glue_database
        run = uuid.uuid4().hex[:8]
        raw_table = f"{table.table_name}__raw_{run}"
        raw_prefix = f"{_prefix(source, 'raw', table.table_name)}{run}/"
        data_prefix = f"{_prefix(source, 'tables', table.table_name)}{run}/"
        if isinstance(source.config, FileConfig):
            data_prefix = self._file_output(source, table)
            if self._existing_file_table(source, table, data_prefix):
                return ImportResult(table_name=table.table_name, status="ready")
        # Imported again: made beside the table it replaces, which questions read until
        # the new one is whole and takes its place (CsvWarehouse.replace_table).
        target = f"{table.table_name}__next_{run}" if table.replaces else table.table_name
        old = ""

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
            grouped = groups_thousands(table.delimiter)
            spec, decimals = self._decimals(database, raw_table, table.spec, grouped, source)
            measured = [
                c.name
                for c, was in zip(spec.columns, table.spec.columns, strict=True)
                if c.type != was.type
            ]
            lossy = self._counts(
                lossy_rows_sql(database, raw_table, spec, grouped=grouped, decimals=decimals),
                source,
            )
            codes: list[str] = []
            if lossy:
                zeros = self._counts(leading_zero_rows_sql(database, raw_table, spec), source)
                codes = sorted(name for name, count in lossy.items() if zeros.get(name) == count)
                spec = as_text(spec, codes)
                lossy = {name: count for name, count in lossy.items() if name not in codes}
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
                    target,
                    spec,
                    self.warehouse.location(data_prefix),
                    grouped=grouped,
                    decimals=decimals,
                ),
                source.project_id,
            )
            if table.replaces:
                old = self.warehouse.replace_table(database, table.table_name, target)
        except Exception:
            if table.replaces:
                # The table it replaces stays as it was: only what this import made goes,
                # and its files only when the table does not read them (a replacement
                # that went through, its answer lost).
                self.warehouse.drop_table(database, target)
                if not self._may_read(source, table.table_name, data_prefix):
                    self.warehouse.delete_prefix(data_prefix)
            elif isinstance(source.config, FileConfig):
                self.warehouse.delete_prefix(data_prefix)
            raise
        finally:
            self.warehouse.drop_table(database, raw_table)
            self.warehouse.delete_prefix(raw_prefix)
        if table.replaces:
            # The new files are the table's now: from here nothing undoes the change.
            self.warehouse.drop_table(database, target)
            self._replaced_files(source, table, old, data_prefix)
        kinds = {c.name: c.type for c in spec.columns}
        return ImportResult(
            table_name=table.table_name,
            status="ready",
            text_columns=sorted({*codes, *(n for n in measured if kinds[n] == "string")}),
            double_columns=[n for n in measured if kinds[n] == "double"],
        )

    def _may_read(self, source: Source, name: str, prefix: str) -> bool:
        """Whether table `name` reads the files under `prefix`, or the catalog cannot say."""
        try:
            tables = self.warehouse.capture(source.config.glue_database).tables
        except Exception:
            return True
        where = self.warehouse.location(prefix).rstrip("/")
        return any(t.name == name and t.location.rstrip("/") == where for t in tables)

    def _replaced_files(self, source: Source, table: CsvTable, old: str, data_prefix: str) -> None:
        """The files of the table an import replaced: gone when the new ones were read from
        the same kept file (they are its copy); read from a file uploaded again, kept in the
        table's folder (removed with the table), the one copy left of the file they were."""
        assert table.replaces is not None
        own = self.warehouse.location(_prefix(source, "tables", table.table_name))
        old = old.rstrip("/") + "/"
        if table.replaces.upload_id != table.upload_id or not old.startswith(own):
            return
        if old == self.warehouse.location(data_prefix):
            return
        try:
            self.warehouse.delete_prefix(old.removeprefix(self.warehouse.location("")))
        except Exception:
            # The new table is whole and read; the old files stay, gone with the table.
            log.exception("csv_import.replaced_files_kept %s", table.table_name)

    def _decimals(
        self, database: str, raw_table: str, spec: CsvTableSpec, grouped: bool, source: Source
    ) -> tuple[CsvTableSpec, Decimals]:
        """The spec as the whole file's numbers fit it, and each decimal column's precision
        and scale (core.sources.csv_files.decimal_types)."""
        sql = decimal_shape_sql(database, raw_table, spec, grouped=grouped)
        if not sql:
            return spec, {}
        result = self.warehouse.query(sql, source.project_id)
        row = result.rows[0] if result.rows else []
        return decimal_types(spec, dict(zip(result.columns, row, strict=False)))

    def _counts(self, sql: str | None, source: Source) -> dict[str, int]:
        """The per-column counts of one count_if row, the nonzero ones."""
        if not sql:
            return {}
        result = self.warehouse.query(sql, source.project_id)
        return {
            name: int(value or 0)
            for name, value in zip(result.columns, result.rows[0], strict=True)
            if int(value or 0) > 0
        }

    def _import_json(self, source: Source, table: CsvTable) -> ImportResult:
        assert table.json_input is not None
        manifest = JsonManifest.model_validate_json(
            self.artifacts.get_json(table.json_input.manifest_key)
        )
        if manifest.revision() != table.json_input.revision:
            raise ValueError("JSON 변환 계획이 미리보기와 다릅니다.")
        prepared = next((t for t in manifest.tables if t.key == table.json_input.table_key), None)
        if prepared is None:
            raise ValueError("JSON 변환 테이블이 없습니다.")
        json_sql.validate_spec(prepared, table.spec)
        database = source.config.glue_database
        attempt = uuid.uuid4().hex[:8]
        raw_table = f"{table.table_name}__raw_{attempt}"
        location = self.warehouse.location(f"{table.json_input.prepared_prefix}{prepared.key}/")
        output = self._file_output(source, table)
        # A repeated delivery after a successful CTAS adopts only its own completed table.
        if self._existing_file_table(source, table, output):
            return ImportResult(table_name=table.table_name, status="ready")
        upload = self.uploads.get(source.project_id, table.upload_id)
        if upload is None:
            raise LookupError("업로드한 파일을 찾을 수 없습니다.")
        data = f"{table.json_input.prepared_prefix}{prepared.key}/data.jsonl"
        if prepared_gone(upload, datetime.now(UTC)) or self.warehouse.size_of(data) is None:
            raise ValueError(PREPARED_GONE)
        self.warehouse.query(
            json_sql.raw_ddl(database, raw_table, prepared, location), source.project_id
        )
        try:
            sql = json_sql.lossy_sql(database, raw_table, prepared, table.spec)
            lossy = {}
            if sql:
                result = self.warehouse.query(sql, source.project_id)
                if result.rows:
                    lossy = {
                        name: int(value or 0)
                        for name, value in zip(result.columns, result.rows[0], strict=True)
                        if int(value or 0)
                    }
            if lossy:
                return ImportResult(
                    table_name=table.table_name,
                    status="failed",
                    lossy_rows=lossy,
                    error="선택한 타입으로 값이 보존되지 않습니다. 컬럼 타입을 확인해 주세요.",
                )
            self.warehouse.query(
                json_sql.ctas(
                    database, raw_table, prepared, table.spec, self.warehouse.location(output)
                ),
                source.project_id,
            )
        except Exception:
            self.warehouse.delete_prefix(output)
            raise
        finally:
            self.warehouse.drop_table(database, raw_table)
        return ImportResult(table_name=table.table_name, status="ready")

    def _file_output(self, source: Source, table: CsvTable) -> str:
        shape = hashlib.sha256(table.spec.model_dump_json().encode()).hexdigest()[:16]
        content = table.json_input.revision[:16] if table.json_input else table.upload_id
        return f"{_prefix(source, 'tables', table.table_name)}{content}-{shape}/"

    def _existing_file_table(self, source: Source, table: CsvTable, output: str) -> bool:
        existing = next(
            (
                t
                for t in self.warehouse.capture(source.config.glue_database).tables
                if t.name == table.table_name
            ),
            None,
        )
        if existing is None:
            return False
        if existing.location.rstrip("/") != self.warehouse.location(output).rstrip("/"):
            if table.replaces:
                return False  # the table this import replaces
            raise ValueError("같은 이름의 다른 테이블이 이미 있습니다.")
        return True

    def finalize(self, event: dict[str, Any]) -> dict[str, Any]:
        """Record every table's outcome, capture the catalog, and create the analysis run.

        Returns the run's ids so the state machine can start the analysis.
        """
        source = self._source(event)
        if isinstance(source.config, FileConfig) and source.status != "importing":
            return {"analysis": None}
        results = {r["table_name"]: ImportResult.model_validate(r) for r in event["results"]}
        now = datetime.now(UTC)
        if any(t.replaces for t in source.config.tables):
            try:
                self.sources.put(self._reimported(source, results, now))
            except SourceChanged:
                if event.get("_retry", 0) >= 3:
                    raise
                return self.finalize({**event, "_retry": event.get("_retry", 0) + 1})
            # The same tables and columns, known as they were: no analysis.
            return {"analysis": None}
        tables = [
            t.model_copy(
                update={
                    "status": results[t.table_name].status,
                    "error": results[t.table_name].error,
                    "lossy_rows": results[t.table_name].lossy_rows,
                    "spec": retyped(
                        as_text(t.spec, results[t.table_name].text_columns),
                        dict.fromkeys(results[t.table_name].double_columns, "double"),
                    ),
                    "imported_at": now,
                }
            )
            if t.table_name in results
            else t
            for t in source.config.tables
        ]
        if isinstance(source.config, FileConfig):
            failed_uploads = {
                t.upload_id for t in tables if t.status == "failed" and t.table_name in results
            }
            for index, table in enumerate(tables):
                if table.upload_id in failed_uploads and table.table_name in results:
                    if table.status == "ready":
                        self.warehouse.drop_table(source.config.glue_database, table.table_name)
                        self.warehouse.delete_prefix(_prefix(source, "tables", table.table_name))
                    tables[index] = table.model_copy(
                        update={
                            "status": "failed",
                            "error": table.error
                            or "같은 파일의 다른 테이블을 가져오지 못했습니다.",
                        }
                    )
        # Failed imports leave no table behind, so the catalog lists only ready ones.
        catalog = annotated_catalog(
            self.warehouse.capture(source.config.glue_database), tables, self.artifacts
        )
        key = catalog_key(source.project_id, source.id, catalog.captured_at)
        save_catalog(self.artifacts, key, catalog)
        updated = source.model_copy(
            update={
                "config": source.config.model_copy(update={"tables": tables}),
                "status": "ready" if catalog.tables else "failed",
                "capture": CaptureSummary(
                    captured_at=catalog.captured_at,
                    table_count=len(catalog.tables),
                    catalog_key=key,
                ),
                "last_error": import_errors(tables),
                "updated_at": now,
            }
        )
        try:
            self.sources.put(updated)
        except SourceChanged:
            if event.get("_retry", 0) >= 3:
                raise
            return self.finalize({**event, "_retry": event.get("_retry", 0) + 1})
        if not catalog.tables:
            return {"analysis": None}
        if self.context_ready and (draft := self.context_ready(updated)):
            return {"analysis": None, "context_draft_id": draft}
        run = start_run(
            self.runs,
            Deferred(),
            updated,
            self.default_budget_bytes,
            pin_context=self.context_pin,
        )
        return {"analysis": {"project_id": run.project_id, "run_id": run.id}}

    def _reimported(
        self,
        source: Source,
        results: dict[str, ImportResult],
        now: datetime,
        cause: str = "",
    ) -> Source:
        """A re-import's source as the warehouse now holds its tables (`results`: those the
        import gave; none when it stopped part way), its catalog captured again and the
        knowledge's column types made the catalog's (ColumnTypes)."""
        database = source.config.glue_database
        try:
            captured = self.warehouse.capture(database)
        except Exception:
            if results:
                raise
            # Stopped, and the warehouse unread: each table as the record had it.
            log.exception("csv_import.reimport_capture_failed %s", source.id)
            captured = None
        held = {t.name: t for t in captured.tables} if captured else {}
        tables: list[CsvTable] = []
        errors: list[str] = []
        for table in source.config.tables:
            if table.replaces is None:
                tables.append(table)
                continue
            settled, error = _settled(
                table, results.get(table.table_name), held.get(table.table_name), now
            )
            tables.append(settled)
            errors += [error] if error else []
        update: dict[str, Any] = {}
        if captured is not None:
            catalog = annotated_catalog(captured, tables, self.artifacts)
            key = catalog_key(source.project_id, source.id, catalog.captured_at)
            save_catalog(self.artifacts, key, catalog)
            update["capture"] = CaptureSummary(
                captured_at=catalog.captured_at, table_count=len(catalog.tables), catalog_key=key
            )
            if self.column_types:
                try:
                    self.column_types.follow(source.project_id, source.id, catalog)
                except Exception:
                    log.exception("csv_import.retype_failed %s", source.id)
                    errors.append(TYPES_NOT_FOLLOWED)
        return source.model_copy(
            update={
                **update,
                "config": source.config.model_copy(update={"tables": tables}),
                "status": "ready" if source.capture or captured else "failed",
                "last_error": "; ".join(e for e in [import_errors(tables), *errors, cause] if e)[
                    :2000
                ],
                "updated_at": now,
            }
        )

    def fail(self, event: dict[str, Any]) -> dict[str, Any]:
        source = self._source(event)
        cause = (event.get("error") or {}).get("Cause", "")
        if any(t.replaces for t in source.config.tables):
            # A table imported again is there either way: the old one, or the new one.
            self.sources.put(self._reimported(source, {}, datetime.now(UTC), str(cause)))
            return {"status": "failed"}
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


def _settled(
    table: CsvTable, result: ImportResult | None, held: Table | None, now: datetime
) -> tuple[CsvTable, str]:
    """A table imported again, as it now stands, and what to say of it: the new one when
    its import made it (`result` ready; none given, when the warehouse's columns are no
    longer the old ones' types), else the one it replaced, kept as it was."""
    before = table.replaces
    assert before is not None
    kinds = {c.name: kind for c in held.columns if (kind := held_type(c.type))} if held else {}
    if result is not None:
        made = result.status == "ready"
    else:
        made = any(kinds.get(c.name, c.type) != c.type for c in before.spec.columns)
    if made:
        spec = (
            retyped(
                as_text(table.spec, result.text_columns),
                dict.fromkeys(result.double_columns, "double"),
            )
            if result is not None
            else retyped(table.spec, kinds)
        )
        settled = table.model_copy(
            update={
                "spec": spec,
                "imported_at": now,
                "status": "ready",
                "error": "",
                "lossy_rows": {},
                "replaces": None,
            }
        )
        return settled, ""
    why = result.error if result is not None else "가져오기가 중단되었습니다."
    said = f"{table.table_name}: 다시 가져오지 못해 이전 테이블을 그대로 둡니다. {why}"
    return as_before(table), said


def source_ids(source: Source) -> dict[str, str]:
    """What names a CSV source in an import stage's event (its state machine's input too)."""
    return {
        "project_id": source.project_id,
        "source_id": source.id,
        "import_id": source.config.import_id if isinstance(source.config, FileConfig) else "",
    }


class CsvImportStarter(Protocol):
    def start(self, source: Source) -> None: ...


class InlineCsvImportStarter:
    """Import, then analyze, in the request. Local development and tests."""

    def __init__(self, pipeline: CsvImportPipeline, analysis: Starter) -> None:
        self._pipeline = pipeline
        self._analysis = analysis

    def start(self, source: Source) -> None:
        ids = source_ids(source)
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
