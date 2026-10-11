"""CSV and JSON in one file source. Preparation, previews and imports stay project scoped."""

import uuid
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from application.analysis.deadlines import failed_import
from application.projects.access import Role, require, require_whole_data
from application.projects.csv_import import PREPARED_GONE, glue_database_for, prepared_gone
from application.projects.csv_warehouse import PREVIEW_BYTES, Upload
from application.projects.json_import import JsonPreparer, expired, manifest_of, queued
from application.projects.json_links import annotated_catalog
from application.projects.source_store import (
    CaptureSummary,
    CsvConfig,
    CsvTable,
    FileConfig,
    Source,
    SourceChanged,
    catalog_key,
    save_catalog,
)
from core.source_context.model import UploadOrigin, digest
from core.sources.csv_files import CsvTableSpec
from core.sources.json_files import JsonImport, JsonManifest, is_json
from core.sources.json_sql import validate_spec
from knoria_api import csv_sources as csv
from knoria_api import source_context
from knoria_api.auth import CurrentPrincipal
from knoria_api.projects import Repository as ProjectRepo
from knoria_api.sources import Artifacts, Sources

router = APIRouter(prefix="/projects/{project_id}", tags=["files"])
MAX_FILE_INPUTS = 128
MAX_SOURCE_BYTES = 350_000


class JsonSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    table_key: str = Field(pattern=r"^t_[0-9a-f]{24}$")
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")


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
    upload = csv._upload_or_404(uploads, project_id, upload_id)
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
    pending = queued(upload.model_copy(update={"size": size}))
    if uploads.claim_json(pending):
        try:
            preparer.start(project_id, upload_id, pending.json_token)
        except Exception:
            uploads.finish_json(
                pending.model_copy(
                    update={
                        "json_status": "failed",
                        "json_error": "JSON 파일 준비를 시작하지 못했습니다.",
                    }
                )
            )
    return _json_preview(csv._upload_or_404(uploads, project_id, upload_id), artifacts)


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
    upload = csv._upload_or_404(uploads, project_id, upload_id)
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
        upload = csv._upload_or_404(uploads, project_id, upload_id)
    return _json_preview(upload, artifacts)


def _tables(
    uploads: csv.Uploads,
    artifacts: Artifacts,
    project: str,
    inputs: list[FileTableInput],
    taken: set[str],
) -> tuple[list[CsvTable], list[Upload]]:
    tables = []
    json_uploads: dict[str, Upload] = {}
    manifests: dict[str, JsonManifest] = {}
    revisions: dict[str, str] = {}
    selected: dict[str, set[str]] = {}
    all_uploads = {item.upload_id for item in inputs}
    if len(all_uploads) > MAX_FILE_INPUTS:
        raise HTTPException(422, f"한 번에 파일 {MAX_FILE_INPUTS}개까지 가져올 수 있습니다.")
    for item in inputs:
        if item.json_input is None:
            tables += csv._tables(
                uploads, project, [csv.TableInput(upload_id=item.upload_id, spec=item.spec)], taken
            )
            continue
        if item.upload_id not in json_uploads:
            found = csv._upload_or_404(uploads, project, item.upload_id)
            if found.json_status != "ready":
                raise HTTPException(409, "JSON 파일 준비가 끝나지 않았습니다.")
            if prepared_gone(found, datetime.now(UTC)):
                raise HTTPException(409, PREPARED_GONE)
            json_uploads[found.id] = found
            manifests[found.id] = manifest_of(artifacts, found)
            revisions[found.id] = manifests[found.id].revision()
        upload = json_uploads[item.upload_id]
        manifest = manifests[upload.id]
        if revisions[upload.id] != item.json_input.revision:
            raise HTTPException(409, "JSON 미리보기가 변경되었습니다. 다시 확인해 주세요.")
        prepared = next((t for t in manifest.tables if t.key == item.json_input.table_key), None)
        if prepared is None:
            raise HTTPException(422, "미리보기에 없는 JSON 테이블입니다.")
        try:
            validate_spec(prepared, item.spec)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        if item.spec.table_name in taken:
            raise HTTPException(409, "테이블 이름이 겹칩니다.")
        taken.add(item.spec.table_name)
        keys = selected.setdefault(upload.id, set())
        if prepared.key in keys:
            raise HTTPException(422, "같은 JSON 테이블을 두 번 선택했습니다.")
        keys.add(prepared.key)
        json_uploads[upload.id] = upload
        tables.append(
            CsvTable(
                table_name=item.spec.table_name,
                upload_id=upload.id,
                file_name=upload.file_name,
                # The immutable manifest retains original paths. Avoid repeating long
                # JSON paths in the source's DynamoDB item for every output column.
                spec=item.spec.model_copy(
                    update={
                        "columns": [
                            c.model_copy(update={"source_name": ""}) for c in item.spec.columns
                        ],
                    }
                ),
                encoding="utf-8",
                delimiter="",
                status="importing",
                json_input=JsonImport(
                    table_key=prepared.key,
                    revision=revisions[upload.id],
                    manifest_key=upload.json_manifest_key,
                    prepared_prefix=upload.json_prefix,
                ),
            )
        )
    for upload_id, keys in selected.items():
        manifest = manifests[upload_id]
        if keys != {t.key for t in manifest.tables}:
            raise HTTPException(422, "JSON 파일의 하위 테이블을 함께 가져와야 합니다.")
    return tables, list(json_uploads.values())


def _start(
    sources: Sources,
    starter: csv.ImportStarter,
    uploads: csv.Uploads,
    source: Source,
    json_uploads: list[Upload],
    *,
    new: bool = False,
) -> Source:
    if len(source.model_dump_json().encode()) > MAX_SOURCE_BYTES:
        raise HTTPException(
            413, "파일 소스의 테이블 명세가 저장 상한을 넘었습니다. 더 작은 묶음으로 가져오세요."
        )
    acquired: list[Upload] = []
    try:
        for upload in json_uploads:
            if not uploads.own_json(upload, source.id):
                raise HTTPException(
                    409, "이 JSON 업로드는 다른 소스에서 사용 중입니다. 새로 업로드하세요."
                )
            if not upload.json_owner:
                acquired.append(upload)
        return csv._start(sources, starter, source, new=new)
    except Exception:
        # A created source owns its originals even when starting its import failed.
        stored = sources.get(source.project_id, source.id)
        for upload in acquired:
            if (
                stored is None
                or not isinstance(stored.config, CsvConfig)
                or not any(t.upload_id == upload.id for t in stored.config.tables)
            ):
                uploads.release_json(upload, source.id)
        raise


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
    tables, json_uploads = _tables(uploads, artifacts, project_id, body.tables, set())
    now = datetime.now(UTC)
    source = Source(
        id=source_id,
        project_id=project_id,
        kind="file_upload",
        name=body.name,
        config=FileConfig(
            format_version=1,
            glue_database=glue_database_for(source_id),
            tables=tables,
            import_id=uuid.uuid4().hex,
        ),
        status="importing",
        created_at=now,
        updated_at=now,
        created_by=principal.username,
    )
    return _start(sources, starter, uploads, source, json_uploads, new=True)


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
    if source.status == "importing":
        raise HTTPException(409, "파일을 가져오는 중입니다. 완료 후 다시 시도하세요.")
    if {item.upload_id for item in body.tables} & {table.upload_id for table in config.tables}:
        raise HTTPException(409, "이 소스에 이미 등록한 파일입니다.")
    tables, json_uploads = _tables(
        uploads, artifacts, project_id, body.tables, {t.table_name for t in config.tables}
    )
    source = source.model_copy(
        update={
            "kind": "file_upload",
            "status": "importing",
            "updated_at": datetime.now(UTC),
            "config": FileConfig(
                format_version=1,
                glue_database=config.glue_database,
                tables=[*config.tables, *tables],
                revision=config.revision if isinstance(config, FileConfig) else 0,
                import_id=uuid.uuid4().hex,
            ),
        }
    )
    return _start(sources, starter, uploads, source, json_uploads)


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
        updated = source.model_copy(
            update={
                "status": "ready",
                "config": config.model_copy(
                    update={
                        "tables": [t for t in config.tables if t.upload_id != upload_id],
                    }
                ),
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
