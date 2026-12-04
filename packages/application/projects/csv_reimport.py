"""A CSV source's tables imported again from their files with today's inference, under the
same table and column names, so the knowledge built on them stays theirs.

A table imported before the exact numbers (core.sources.csv_files.infer_type) holds a
number written with a point as a double; read again, it is the decimal the file writes.
Only those columns change (csv_files.reimported_spec): a table whose columns read
otherwise is refused and kept as it is. The import makes the new table beside the old one,
which questions read until the new one replaces it in one catalog change; a failure keeps
the old one (csv_import.CsvImportPipeline). Its finish captures the catalog and makes the
knowledge's column types the warehouse's, with no analysis (knowledge/column_types.py).

A table's kept upload expires (uploads/ lasts 7 days, data-stack.ts): its file uploaded
again and previewed is read instead (`uploads`, by table name).
"""

from typing import Literal

from pydantic import BaseModel

from application.projects.csv_import import CsvUploadRepository
from application.projects.csv_warehouse import PREVIEW_BYTES, CsvWarehouse, Upload
from application.projects.file_sources import upload_of
from application.projects.source_store import CsvConfig, CsvTable, ReplacedTable
from application.refusals import Refused
from core.sources.csv_files import (
    ColumnType,
    CsvFormatError,
    CsvPreview,
    CsvTableSpec,
    HeaderChanged,
    preview,
    reimported_spec,
)

FILE_GONE = (
    "처음 올린 파일의 보존 기간(7일)이 지나 다시 읽을 수 없습니다. "
    "같은 파일을 다시 올려 미리보기한 뒤, 그 업로드로 다시 가져오세요."
)
JSON_KEPT = "JSON 파일의 숫자는 지금도 double로 가져오므로 바뀌는 것이 없습니다."
NOT_READY = "가져오지 못한 테이블입니다. '다시 시도'로 가져오세요."


class ReimportTable(BaseModel):
    """What a re-import does with one table."""

    table_name: str
    # reimporting: imported again; unchanged: nothing of it would change; refused: kept
    # as it is, for `reason`.
    outcome: Literal["reimporting", "unchanged", "refused"]
    reason: str = ""
    # The columns it changes, and the type each is imported as (the import may still
    # keep a column a double, when a value further down writes an exponent).
    columns: dict[str, ColumnType] = {}


def _file(
    uploads: CsvUploadRepository, project_id: str, table: CsvTable, again: str | None
) -> Upload | None:
    """The upload to read `table` from: the one given for it, checked as an import checks
    it, or its own (None when no longer kept)."""
    if again is None:
        return uploads.get(project_id, table.upload_id)
    upload = upload_of(uploads, project_id, again)
    if upload.json_status:
        raise Refused(
            409, f"{table.table_name}: JSON 파일로는 CSV 테이블을 다시 가져올 수 없습니다."
        )
    if not upload.encoding:
        raise Refused(409, f"{upload.file_name}: 미리보기를 먼저 확인해 주세요.")
    return upload


def _planned(
    table: CsvTable,
    project_id: str,
    uploads: CsvUploadRepository,
    warehouse: CsvWarehouse,
    again: str | None,
) -> ReimportTable | tuple[Upload, CsvPreview, CsvTableSpec]:
    """`table`'s file read again (its upload, its preview today, its spec as re-imported),
    or why it is kept as it is."""

    def kept(outcome: Literal["unchanged", "refused"], reason: str) -> ReimportTable:
        return ReimportTable(table_name=table.table_name, outcome=outcome, reason=reason)

    if table.json_input is not None:
        return kept("unchanged", JSON_KEPT)
    if table.status != "ready":
        return kept("refused", NOT_READY)
    upload = _file(uploads, project_id, table, again)
    if upload is None or not warehouse.size_of(upload.key):
        return kept("refused", FILE_GONE)
    try:
        fresh = preview(warehouse.head_bytes(upload.key, PREVIEW_BYTES), upload.file_name)
        return upload, fresh, reimported_spec(table.spec, fresh.spec)
    except (CsvFormatError, HeaderChanged) as error:
        return kept("refused", str(error))


def reimport_plan(
    config: CsvConfig,
    project_id: str,
    uploads: CsvUploadRepository,
    warehouse: CsvWarehouse,
    again: dict[str, str],
) -> tuple[list[CsvTable], list[ReimportTable]]:
    """The source's tables as the re-import sets them (each one imported again importing,
    with the table it replaces), and what it does with each."""
    names = {t.table_name for t in config.tables}
    if unknown := sorted(set(again) - names):
        raise Refused(422, f"이 소스에 없는 테이블입니다: {', '.join(unknown)}")
    tables: list[CsvTable] = []
    said: list[ReimportTable] = []
    for table in config.tables:
        name = table.table_name
        planned = _planned(table, project_id, uploads, warehouse, again.get(name))
        if isinstance(planned, ReimportTable):
            tables.append(table)
            said.append(planned)
            continue
        upload, fresh, spec = planned
        changed = {
            c.name: c.type
            for c, was in zip(spec.columns, table.spec.columns, strict=True)
            if c.type != was.type
        }
        if not changed:
            tables.append(table)
            said.append(ReimportTable(table_name=name, outcome="unchanged"))
            continue
        tables.append(
            table.model_copy(
                update={
                    "upload_id": upload.id,
                    "file_name": upload.file_name,
                    "encoding": fresh.encoding,
                    "delimiter": fresh.delimiter,
                    "spec": spec,
                    "status": "importing",
                    "error": "",
                    "lossy_rows": {},
                    "replaces": ReplacedTable(
                        upload_id=table.upload_id,
                        file_name=table.file_name,
                        spec=table.spec,
                        encoding=table.encoding,
                        delimiter=table.delimiter,
                        imported_at=table.imported_at,
                    ),
                }
            )
        )
        said.append(ReimportTable(table_name=name, outcome="reimporting", columns=changed))
    return tables, said
