"""CSV and JSON in one file source. Preparation, previews and imports stay project scoped."""

import uuid
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from application.analysis.deadlines import failed_import
from application.projects.access import Role, require, require_whole_data
from application.projects.csv_import import import_errors
from application.projects.csv_warehouse import PREVIEW_BYTES, Upload
from application.projects.file_sources import (
    JsonSelection,
    TableChoice,
    add_file_tables,
    create_file_source,
    upload_of,
)
from application.projects.json_import import (
    JsonPreparer,
    begin_preparation,
    expired,
    manifest_of,
)
from application.projects.json_links import annotated_catalog
from application.projects.source_store import (
    CaptureSummary,
    CsvConfig,
    FileConfig,
    Source,
    SourceChanged,
    catalog_key,
    save_catalog,
)
from core.source_context.model import UploadOrigin, digest
from core.sources.csv_files import CsvTableSpec
from core.sources.json_files import is_json
from knoria_api import csv_sources as csv
from knoria_api import source_context
from knoria_api.auth import CurrentPrincipal
from knoria_api.projects import Repository as ProjectRepo
from knoria_api.sources import Artifacts, Sources

router = APIRouter(prefix="/projects/{project_id}", tags=["files"])


class FileTableInput(csv.TableInput):
    json_input: JsonSelection | None = None


class FileSourceInput(BaseModel):
    name: csv.Name
    tables: list[FileTableInput] = Field(min_length=1, max_length=512)
    context_draft_id: str | None = Field(default=None, max_length=160)


class FileDescriptor(UploadOrigin):
    name: csv.FileName


class FileUploadRequest(BaseModel):
    files: list[csv.FileName | FileDescriptor] = Field(min_length=1, max_length=128)


class FileTablesInput(BaseModel):
    tables: list[FileTableInput] = Field(min_length=1, max_length=512)


class FileTablePreview(BaseModel):
    spec: CsvTableSpec
    rows: list[list[str | None]]
    row_count: int | None = None
    parent_key: str | None = None
    json_input: JsonSelection | None = None


class FilePreview(BaseModel):
    upload_id: str
    file_name: str
    status: Literal["queued", "preparing", "ready", "failed"]
    format: Literal["csv", "json"]
    size: int
    tables: list[FileTablePreview] = []
    encoding: str = ""
    delimiter: str = ""
    error: str = ""


def enabled(request: Request) -> None:
    if not request.app.state.file_uploads:
        raise HTTPException(409, "파일 업로드 기능이 아직 활성화되지 않았습니다.")


@router.post("/file-uploads", status_code=201)
def create_uploads(
    request: Request,
    project_id: str,
    body: FileUploadRequest,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    uploads: csv.Uploads,
    warehouse: csv.Warehouse,
) -> csv.UploadTickets:
    enabled(request)
    tickets = csv.create_uploads(
        project_id,
        csv.UploadRequest(
            files=[file if isinstance(file, str) else file.name for file in body.files]
        ),
        principal,
        projects,
        uploads,
        warehouse,
    )
    for file, ticket in zip(body.files, tickets.uploads, strict=True):
        if isinstance(file, FileDescriptor):
            request.app.state.source_context_records.put_origin(
                project_id,
                ticket.upload_id,
                UploadOrigin.model_validate(file.model_dump(exclude={"name"})),
            )
    return tickets


def _json_preview(upload: Upload, artifacts: Artifacts) -> FilePreview:
    preview = FilePreview(
        upload_id=upload.id,
        file_name=upload.file_name,
        status=upload.json_status or "failed",
        format="json",
        size=upload.size,
        error=upload.json_error,
    )
    if upload.json_status == "ready":
        manifest = manifest_of(artifacts, upload)
        revision = manifest.revision()
        preview.tables = [
            FileTablePreview(
                # Its columns' JSON paths cut to SOURCE_NAME_CHARS in the manifest already.
                spec=t.spec,
                rows=t.samples,
                row_count=t.rows,
                parent_key=t.parent,
                json_input=JsonSelection(table_key=t.key, revision=revision),
            )
            for t in manifest.tables
        ]
    return preview


@router.post("/file-uploads/{upload_id}/preview")
def prepare_upload(
    request: Request,
    project_id: str,
    upload_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    uploads: csv.Uploads,
    warehouse: csv.Warehouse,
    artifacts: Artifacts,
) -> FilePreview:
    enabled(request)
    require(projects, project_id, principal.sub, Role.EDITOR)
    upload = upload_of(uploads, project_id, upload_id)
    if upload.json_status in {"queued", "preparing", "ready"}:
        return _json_preview(upload, artifacts)
    size = warehouse.size_of(upload.key)
    if not size:
        raise HTTPException(409, "파일이 아직 업로드되지 않았습니다.")
    if size > request.app.state.csv_max_file_bytes:
        raise HTTPException(413, "파일이 업로드 크기 상한을 넘었습니다.")
    if not is_json(upload.file_name, warehouse.head_bytes(upload.key, min(size, PREVIEW_BYTES))):
        found = csv.preview_upload(
            request, project_id, upload_id, principal, projects, uploads, warehouse
        )
        return FilePreview(
            upload_id=upload_id,
            file_name=upload.file_name,
            status="ready",
            format="csv",
            size=found.size,
            encoding=found.encoding,
            delimiter=found.delimiter,
            tables=[
                FileTablePreview(spec=found.spec, rows=[[v for v in row] for row in found.rows])
            ],
        )
    preparer: JsonPreparer | None = request.app.state.json_preparer
    if preparer is None:
        raise HTTPException(503, "JSON 파일 준비 작업이 설정되지 않았습니다.")
    begin_preparation(uploads, preparer, upload, size)
    return _json_preview(upload_of(uploads, project_id, upload_id), artifacts)


@router.get("/file-uploads/{upload_id}/preview")
def read_preview(
    project_id: str,
    upload_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    uploads: csv.Uploads,
    artifacts: Artifacts,
) -> FilePreview:
    require(projects, project_id, principal.sub, Role.EDITOR)
    upload = upload_of(uploads, project_id, upload_id)
    if not upload.json_status:
        raise HTTPException(409, "파일 미리보기를 먼저 요청하세요.")
    if expired(upload, datetime.now(UTC)):
        uploads.finish_json(
            upload.model_copy(
                update={
                    "json_status": "failed",
                    "json_error": "JSON 파일 준비 시간이 지났습니다. 다시 시도해 주세요.",
                }
            )
        )
        upload = upload_of(uploads, project_id, upload_id)
    return _json_preview(upload, artifacts)


def _choices(inputs: list[FileTableInput]) -> list[TableChoice]:
    return [TableChoice.model_validate(item.model_dump()) for item in inputs]


@router.post("/file-sources", status_code=201)
def create_source(
    request: Request,
    project_id: str,
    body: FileSourceInput,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    sources: Sources,
    uploads: csv.Uploads,
    artifacts: Artifacts,
    starter: csv.ImportStarter,
    _: csv.Warehouse,
) -> Source:
    enabled(request)
    require(projects, project_id, principal.sub, Role.EDITOR)
    source_id = "source-" + uuid.uuid4().hex[:12]
    if body.context_draft_id:
        require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
        source_context.enabled(request)
        draft, existing = source_context.service(request).reserve_connection(
            project_id,
            body.context_draft_id,
            digest(body.model_dump(mode="json", exclude={"context_draft_id"})),
        )
        if existing:
            if existing.status == "ready":
                request.app.state.source_context.capture_ready(existing)
            return existing
        source_id = draft.source_id
    return create_file_source(
        sources,
        starter,
        uploads,
        artifacts,
        project_id=project_id,
        source_id=source_id,
        name=body.name,
        choices=_choices(body.tables),
        created_by=principal.username,
    )


@router.post("/sources/{source_id}/file-tables", status_code=202)
def add_tables(
    request: Request,
    project_id: str,
    source_id: str,
    body: FileTablesInput,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    sources: Sources,
    uploads: csv.Uploads,
    artifacts: Artifacts,
    starter: csv.ImportStarter,
) -> Source:
    enabled(request)
    require(projects, project_id, principal.sub, Role.EDITOR)
    source, config = csv._csv_source(sources, project_id, source_id)
    return add_file_tables(
        sources, starter, uploads, artifacts, source, config, _choices(body.tables)
    )


@router.post("/sources/{source_id}/file-tables/retry", status_code=202)
def retry(
    request: Request,
    project_id: str,
    source_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    sources: Sources,
    starter: csv.ImportStarter,
    warehouse: csv.Warehouse,
) -> Source:
    enabled(request)
    return csv.retry_tables(project_id, source_id, principal, projects, sources, starter, warehouse)


@router.delete("/sources/{source_id}/files/{upload_id}")
def delete_file(
    request: Request,
    project_id: str,
    source_id: str,
    upload_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    sources: Sources,
    uploads: csv.Uploads,
    artifacts: Artifacts,
    warehouse: csv.Warehouse,
) -> Source:
    require(projects, project_id, principal.sub, Role.EDITOR)
    source, config = csv._csv_source(sources, project_id, source_id)
    if source.status == "importing":
        raise HTTPException(409, "파일을 가져오는 중입니다. 완료 후 다시 시도하세요.")
    removed = [t for t in config.tables if t.upload_id == upload_id]
    if not removed:
        raise HTTPException(404, "이 소스에 파일이 없습니다.")
    if isinstance(config, FileConfig):
        source = source.model_copy(
            update={
                "status": "importing",
                "updated_at": datetime.now(UTC),
                "config": config.model_copy(
                    update={
                        "import_id": "delete-" + uuid.uuid4().hex,
                        "tables": [
                            t.model_copy(update={"status": "importing"})
                            if t.upload_id == upload_id
                            else t
                            for t in config.tables
                        ],
                    }
                ),
            }
        )
        sources.put(source)
        assert isinstance(source.config, CsvConfig)
        config = source.config
    try:
        for table in removed:
            warehouse.drop_table(config.glue_database, table.table_name)
            warehouse.delete_prefix(f"csv/{project_id}/{source_id}/tables/{table.table_name}/")
        catalog = annotated_catalog(
            warehouse.capture(config.glue_database),
            [table for table in config.tables if table.upload_id != upload_id],
            artifacts,
        )
        key = catalog_key(project_id, source_id, catalog.captured_at)
        save_catalog(artifacts, key, catalog)
        upload = uploads.get(project_id, upload_id)
        if upload and upload.json_owner == source_id:
            for prefix in {t.json_input.prepared_prefix for t in removed if t.json_input}:
                warehouse.delete_prefix(prefix)
            purge: Callable[[str], None] = request.app.state.json_manifest_delete
            for manifest in {t.json_input.manifest_key for t in removed if t.json_input}:
                purge(manifest)
            warehouse.delete_prefix(f"uploads/{project_id}/{upload_id}/")
            uploads.put(
                upload.model_copy(
                    update={
                        "json_status": "failed",
                        "json_error": "파일이 삭제되었습니다. 새로 업로드하세요.",
                        "json_manifest_key": "",
                        "json_prefix": "",
                    }
                )
            )
        remaining = [t for t in config.tables if t.upload_id != upload_id]
        updated = source.model_copy(
            update={
                "status": "ready",
                "config": config.model_copy(update={"tables": remaining}),
                "last_error": import_errors(remaining),
                "capture": CaptureSummary(
                    captured_at=catalog.captured_at,
                    table_count=len(catalog.tables),
                    catalog_key=key,
                ),
                "updated_at": datetime.now(UTC),
            }
        )
        sources.put(updated)
        return updated
    except Exception as error:
        # Retain the file and its cleanup references until every owned object is gone,
        # so retrying deletion can finish after an S3 or DynamoDB failure.
        current = sources.get(project_id, source_id)
        if current is not None and (
            not isinstance(config, FileConfig)
            or (
                isinstance(current.config, FileConfig)
                and current.config.import_id == config.import_id
            )
        ):
            with suppress(SourceChanged):
                sources.put(
                    failed_import(
                        current, "파일 삭제를 완료하지 못했습니다. 삭제를 다시 시도하세요."
                    )
                )
        raise HTTPException(
            503, "파일 삭제를 완료하지 못했습니다. 삭제를 다시 시도하세요."
        ) from error
