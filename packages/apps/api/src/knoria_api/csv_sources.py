"""CSV sources: upload files, preview them as tables, import, add and remove tables."""

import re
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from application.knowledge.column_types import ColumnTypes
from application.knowledge.knowledge_store import VersionConflict
from application.projects.access import Role, require
from application.projects.csv_import import (
    CsvImportStarter,
    CsvUploadRepository,
    glue_database_for,
    import_errors,
)
from application.projects.csv_reimport import ReimportTable, reimport_plan
from application.projects.csv_warehouse import PREVIEW_BYTES, CsvWarehouse, Upload
from application.projects.file_sources import (
    MAX_FILE_TABLES,
    TableChoice,
    csv_tables,
    start_import,
    upload_of,
)
from application.projects.source_store import (
    CaptureSummary,
    CsvConfig,
    CsvTable,
    FileConfig,
    Source,
    SourceRepository,
    catalog_key,
    load_catalog,
    save_catalog,
)
from core.sources.csv_files import CsvFormatError, CsvPreview, CsvTableSpec, preview
from core.sources.json_files import is_json, parses_as_json
from knoria_api.auth import CurrentPrincipal
from knoria_api.projects import Repository as ProjectRepo
from knoria_api.source_deletion import busy, removal, suspend_cases
from knoria_api.sources import Artifacts, Sources, source_or_404

MAX_FILES = 20
UPLOAD_URL_TTL_S = 3600

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
FileName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]


class UploadRequest(BaseModel):
    files: list[FileName] = Field(min_length=1, max_length=MAX_FILES)


class UploadTicket(BaseModel):
    upload_id: str
    file_name: str
    url: str


class UploadTickets(BaseModel):
    uploads: list[UploadTicket]


class PreviewResponse(CsvPreview):
    upload_id: str
    file_name: str
    size: int


class TableInput(BaseModel):
    upload_id: str
    spec: CsvTableSpec


class CsvSourceInput(BaseModel):
    name: Name
    tables: list[TableInput] = Field(min_length=1, max_length=MAX_FILES)
    context_draft_id: str | None = Field(default=None, max_length=160)


class TablesInput(BaseModel):
    tables: list[TableInput] = Field(min_length=1, max_length=MAX_FILES)


def _warehouse(request: Request) -> CsvWarehouse:
    warehouse: CsvWarehouse | None = request.app.state.csv_warehouse
    if warehouse is None:
        raise HTTPException(503, "CSV 기능을 쓰려면 KNORIA_DATALAKE_BUCKET 설정이 필요합니다.")
    return warehouse


def _uploads(request: Request) -> CsvUploadRepository:
    kept: CsvUploadRepository = request.app.state.csv_uploads
    return kept


def _starter(request: Request) -> CsvImportStarter:
    kept: CsvImportStarter = request.app.state.csv_import_starter
    return kept


Warehouse = Annotated[CsvWarehouse, Depends(_warehouse)]
Uploads = Annotated[CsvUploadRepository, Depends(_uploads)]
ImportStarter = Annotated[CsvImportStarter, Depends(_starter)]

router = APIRouter(prefix="/projects/{project_id}", tags=["csv"])


def _safe_file_name(name: str) -> str:
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    return re.sub(r"[^\w.\-]+", "_", base)[:200] or "upload.csv"


@router.post("/csv-uploads", status_code=201)
def create_uploads(
    project_id: str,
    body: UploadRequest,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    uploads: Uploads,
    warehouse: Warehouse,
) -> UploadTickets:
    require(projects, project_id, principal.sub, Role.EDITOR)
    tickets = []
    for file_name in body.files:
        upload_id = f"upload-{uuid.uuid4().hex[:12]}"
        upload = Upload(
            id=upload_id,
            project_id=project_id,
            file_name=file_name,
            key=f"uploads/{project_id}/{upload_id}/{_safe_file_name(file_name)}",
            created_by=principal.sub,
            created_at=datetime.now(UTC),
        )
        uploads.put(upload)
        tickets.append(
            UploadTicket(
                upload_id=upload.id,
                file_name=file_name,
                url=warehouse.upload_url(upload.key, UPLOAD_URL_TTL_S),
            )
        )
    return UploadTickets(uploads=tickets)


@router.post("/csv-uploads/{upload_id}/preview")
def preview_upload(
    request: Request,
    project_id: str,
    upload_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    uploads: Uploads,
    warehouse: Warehouse,
) -> PreviewResponse:
    require(projects, project_id, principal.sub, Role.EDITOR)
    upload = upload_of(uploads, project_id, upload_id)
    size = warehouse.size_of(upload.key)
    if not size:
        raise HTTPException(409, "파일이 아직 업로드되지 않았습니다.")
    limit = request.app.state.csv_max_file_bytes
    if size > limit:
        raise HTTPException(
            413, f"파일이 너무 큽니다. 최대 {limit // 1024**2}MB까지 올릴 수 있습니다."
        )
    try:
        sample = warehouse.head_bytes(upload.key, PREVIEW_BYTES)
        if upload.json_status or (
            request.app.state.file_uploads and is_json(upload.file_name, sample)
        ):
            raise HTTPException(422, "JSON 파일은 파일 업로드에서 가져오세요.")
        if parses_as_json(sample):
            # File uploads off: there is nowhere to send it, and a CSV it is not.
            raise HTTPException(422, "JSON 파일은 CSV로 가져올 수 없습니다.")
        result = preview(sample, upload.file_name)
    except CsvFormatError as error:
        raise HTTPException(422, str(error)) from error
    uploads.put(
        upload.model_copy(
            update={"encoding": result.encoding, "delimiter": result.delimiter, "size": size}
        )
    )
    return PreviewResponse(
        **result.model_dump(), upload_id=upload.id, file_name=upload.file_name, size=size
    )


def _tables(
    uploads: CsvUploadRepository, project_id: str, inputs: list[TableInput], taken: set[str]
) -> list[CsvTable]:
    return csv_tables(
        uploads, project_id, [TableChoice.model_validate(i.model_dump()) for i in inputs], taken
    )


@router.post("/csv-sources", status_code=201)
def create_csv_source(
    request: Request,
    project_id: str,
    body: CsvSourceInput,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    sources: Sources,
    uploads: Uploads,
    starter: ImportStarter,
    _: Warehouse,
) -> Source:
    require(projects, project_id, principal.sub, Role.EDITOR)
    source_id = f"source-{uuid.uuid4().hex[:12]}"
    if body.context_draft_id:
        from application.projects.access import require_whole_data
        from core.source_context.model import digest
        from knoria_api.source_context import enabled, service

        require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
        enabled(request)
        draft, existing = service(request).reserve_connection(
            project_id,
            body.context_draft_id,
            digest(body.model_dump(mode="json", exclude={"context_draft_id"})),
        )
        if existing:
            if existing.status == "ready":
                request.app.state.source_context.capture_ready(existing)
            return existing
        source_id = draft.source_id
    now = datetime.now(UTC)
    source = Source(
        id=source_id,
        project_id=project_id,
        kind="csv_upload",
        name=body.name,
        config=CsvConfig(
            glue_database=glue_database_for(source_id),
            tables=_tables(uploads, project_id, body.tables, set()),
        ),
        status="importing",
        created_at=now,
        updated_at=now,
        created_by=principal.username,
    )
    return start_import(sources, starter, source, new=True)


def _csv_source(
    sources: SourceRepository, project_id: str, source_id: str
) -> tuple[Source, CsvConfig]:
    source = source_or_404(sources, project_id, source_id)
    if not isinstance(source.config, CsvConfig):
        raise HTTPException(409, "CSV 소스가 아닙니다.")
    return source, source.config


@router.post("/sources/{source_id}/csv-tables", status_code=202)
def add_tables(
    project_id: str,
    source_id: str,
    body: TablesInput,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    sources: Sources,
    uploads: Uploads,
    starter: ImportStarter,
    _: Warehouse,
) -> Source:
    require(projects, project_id, principal.sub, Role.EDITOR)
    source, config = _csv_source(sources, project_id, source_id)
    if source.status == "importing":
        raise HTTPException(409, "이 소스의 파일을 가져오는 중입니다. 끝난 뒤 다시 시도해 주세요.")
    # A table whose import failed can be tried again under the same name.
    kept = [t for t in config.tables if t.status != "failed"]
    added = _tables(uploads, project_id, body.tables, {t.table_name for t in kept})
    updated = source.model_copy(
        update={
            "config": config.model_copy(update={"tables": kept + added}),
            "status": "importing",
            "updated_at": datetime.now(UTC),
        }
    )
    if isinstance(updated.config, FileConfig):
        updated.config = updated.config.model_copy(update={"import_id": uuid.uuid4().hex})
    return start_import(sources, starter, updated)


@router.post("/sources/{source_id}/csv-tables/retry", status_code=202)
def retry_tables(
    project_id: str,
    source_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    sources: Sources,
    starter: ImportStarter,
    _: Warehouse,
) -> Source:
    """Import again the tables whose import failed, from the files and types they kept."""
    require(projects, project_id, principal.sub, Role.EDITOR)
    source, config = _csv_source(sources, project_id, source_id)
    if source.status == "importing":
        raise HTTPException(409, "이 소스의 파일을 가져오는 중입니다. 끝난 뒤 다시 시도해 주세요.")
    if not any(t.status == "failed" for t in config.tables):
        raise HTTPException(409, "다시 가져올 실패한 파일이 없습니다.")
    tables = [
        t.model_copy(update={"status": "importing", "error": "", "lossy_rows": {}})
        if t.status == "failed"
        else t
        for t in config.tables
    ]
    updated = source.model_copy(
        update={
            "config": config.model_copy(update={"tables": tables}),
            "status": "importing",
            "last_error": "",
            "updated_at": datetime.now(UTC),
        }
    )
    if isinstance(updated.config, FileConfig):
        updated.config = updated.config.model_copy(update={"import_id": uuid.uuid4().hex})
    return start_import(sources, starter, updated)


class ReimportInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # A table's file uploaded again and previewed, by table name: read instead of the
    # table's own upload once that one is past its days (csv_reimport.FILE_GONE).
    uploads: dict[Name, str] = Field(default_factory=dict, max_length=MAX_FILE_TABLES)


class ReimportOut(BaseModel):
    source: Source
    # Whether an import started; none does when no table would change.
    started: bool
    # The knowledge version that made its column types the warehouse's, when nothing was
    # imported but they differed (a re-import whose knowledge was not changed after it).
    knowledge_version: int | None = None
    tables: list[ReimportTable]


@router.post(
    "/sources/{source_id}/csv-tables/reimport",
    status_code=202,
    responses={200: {"model": ReimportOut, "description": "No table would change: none imported"}},
)
def reimport_tables(
    project_id: str,
    source_id: str,
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    sources: Sources,
    uploads: Uploads,
    starter: ImportStarter,
    artifacts: Artifacts,
    warehouse: Warehouse,
    body: ReimportInput | None = None,
) -> ReimportOut:
    """Import the source's tables again from their files with today's types, under the
    same table and column names, keeping their knowledge (csv_reimport.py). 202 when an
    import started, 200 when no table would change."""
    require(projects, project_id, principal.sub, Role.EDITOR)
    source, config = _csv_source(sources, project_id, source_id)
    # An analysis publishing meanwhile would bring back the types it read.
    if running := busy(source, request.app.state.analyses):
        raise HTTPException(409, running)
    tables, said = reimport_plan(
        config, project_id, uploads, warehouse, body.uploads if body else {}
    )
    if not any(t.replaces for t in tables):
        response.status_code = 200
        version = None
        if source.capture is not None:
            try:
                version = column_types(request).follow(
                    project_id, source_id, load_catalog(artifacts, source.capture.catalog_key)
                )
            except VersionConflict as conflict:
                raise HTTPException(
                    409, "지식이 방금 바뀌었습니다. 다시 시도해 주세요."
                ) from conflict
        return ReimportOut(
            source=source,
            started=False,
            knowledge_version=version.version if version else None,
            tables=said,
        )
    updated = source.model_copy(
        update={
            "config": config.model_copy(update={"tables": tables}),
            "status": "importing",
            "last_error": "",
            "updated_at": datetime.now(UTC),
        }
    )
    if isinstance(updated.config, FileConfig):
        updated.config = updated.config.model_copy(update={"import_id": uuid.uuid4().hex})
    return ReimportOut(source=start_import(sources, starter, updated), started=True, tables=said)


def column_types(request: Request) -> ColumnTypes:
    state: Any = request.app.state
    return ColumnTypes(state.knowledge, state.artifacts, state.published)


@router.delete("/sources/{source_id}/csv-tables/{table_name}")
def delete_table(
    project_id: str,
    source_id: str,
    table_name: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    sources: Sources,
    artifacts: Artifacts,
    warehouse: Warehouse,
) -> Source:
    require(projects, project_id, principal.sub, Role.EDITOR)
    source, config = _csv_source(sources, project_id, source_id)
    if source.status == "importing":
        raise HTTPException(409, "이 소스의 파일을 가져오는 중입니다. 끝난 뒤 다시 시도해 주세요.")
    if not any(t.table_name == table_name for t in config.tables):
        raise HTTPException(404, "테이블을 찾을 수 없습니다.")
    if any(t.table_name == table_name and t.json_input for t in config.tables):
        raise HTTPException(409, "JSON 하위 테이블은 원본 파일과 함께 삭제하세요.")
    # The knowledge first, without the table (its joins, metrics, codes): a question never
    # reads a table that is gone. If it cannot be published, nothing is deleted.
    try:
        version = removal(request).remove(
            project_id, source_id, frozenset({(config.glue_database, table_name)})
        )
    except VersionConflict as conflict:
        raise HTTPException(409, "지식이 방금 바뀌었습니다. 다시 시도해 주세요.") from conflict
    if version is not None:
        suspend_cases(request, version)
    warehouse.drop_table(config.glue_database, table_name)
    warehouse.delete_prefix(f"csv/{project_id}/{source_id}/tables/{table_name}/")
    catalog = warehouse.capture(config.glue_database)
    key = catalog_key(project_id, source_id, catalog.captured_at)
    save_catalog(artifacts, key, catalog)
    remaining = [t for t in config.tables if t.table_name != table_name]
    updated = source.model_copy(
        update={
            "config": config.model_copy(update={"tables": remaining}),
            "last_error": import_errors(remaining),
            "capture": CaptureSummary(
                captured_at=catalog.captured_at, table_count=len(catalog.tables), catalog_key=key
            ),
            "updated_at": datetime.now(UTC),
        }
    )
    sources.put(updated)
    return updated
