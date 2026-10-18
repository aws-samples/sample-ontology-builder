"""A file source's tables chosen from uploads and its import started: the API's (a person's
files, their previewed plans) and an operator's (knoria_ops file-import source), one path.

A JSON upload's tables come from the manifest its preview showed, by revision; every table
of one file is imported together. Each upload is owned by the one source importing it."""

import logging
import uuid
from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field

from application.analysis.deadlines import START_FAILED, failed_import
from application.artifacts import ArtifactStore
from application.projects.csv_import import (
    PREPARED_GONE,
    CsvImportStarter,
    CsvUploadRepository,
    glue_database_for,
    prepared_gone,
)
from application.projects.csv_warehouse import Upload
from application.projects.json_import import manifest_of
from application.projects.source_store import (
    CsvConfig,
    CsvTable,
    FileConfig,
    Source,
    SourceExists,
    SourceRepository,
)
from application.refusals import Refused
from core.sources.csv_files import CsvTableSpec
from core.sources.json_files import JsonImport, JsonManifest
from core.sources.json_sql import validate_spec

log = logging.getLogger(__name__)
MAX_FILE_INPUTS = 128
MAX_FILE_TABLES = 512
MAX_SOURCE_BYTES = 350_000


class JsonSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    table_key: str = Field(pattern=r"^t_[0-9a-f]{24}$")
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class TableChoice(BaseModel):
    """One table to import: an upload's, its spec, and for JSON the previewed table."""

    upload_id: str
    spec: CsvTableSpec
    json_input: JsonSelection | None = None


def upload_of(uploads: CsvUploadRepository, project_id: str, upload_id: str) -> Upload:
    upload = uploads.get(project_id, upload_id)
    if upload is None:
        raise Refused(404, "업로드를 찾을 수 없습니다.")
    return upload


def as_previewed(upload: Upload, manifest: JsonManifest) -> list[TableChoice]:
    """Every table of a prepared JSON upload, as its preview proposes it (an operator's
    choice: no person adjusts names or types)."""
    revision = manifest.revision()
    return [
        TableChoice(
            upload_id=upload.id,
            spec=t.spec,
            json_input=JsonSelection(table_key=t.key, revision=revision),
        )
        for t in manifest.tables
    ]


def csv_tables(
    uploads: CsvUploadRepository, project_id: str, inputs: list[TableChoice], taken: set[str]
) -> list[CsvTable]:
    tables: list[CsvTable] = []
    for item in inputs:
        upload = upload_of(uploads, project_id, item.upload_id)
        if upload.json_status:
            raise Refused(409, "JSON 파일에는 확인한 변환 계획이 필요합니다.")
        if not upload.encoding:
            raise Refused(409, f"{upload.file_name}: 미리보기를 먼저 확인해 주세요.")
        name = item.spec.table_name
        if name in taken:
            raise Refused(409, f"테이블 이름 {name}이(가) 이미 있습니다.")
        taken.add(name)
        tables.append(
            CsvTable(
                table_name=name,
                upload_id=upload.id,
                file_name=upload.file_name,
                spec=item.spec,
                encoding=upload.encoding,
                delimiter=upload.delimiter,
                status="importing",
            )
        )
    return tables


def file_tables(
    uploads: CsvUploadRepository,
    artifacts: ArtifactStore,
    project: str,
    inputs: list[TableChoice],
    taken: set[str],
) -> tuple[list[CsvTable], list[Upload]]:
    tables = []
    json_uploads: dict[str, Upload] = {}
    manifests: dict[str, JsonManifest] = {}
    revisions: dict[str, str] = {}
    selected: dict[str, set[str]] = {}
    all_uploads = {item.upload_id for item in inputs}
    if len(all_uploads) > MAX_FILE_INPUTS:
        raise Refused(422, f"한 번에 파일 {MAX_FILE_INPUTS}개까지 가져올 수 있습니다.")
    for item in inputs:
        if item.json_input is None:
            tables += csv_tables(
                uploads, project, [TableChoice(upload_id=item.upload_id, spec=item.spec)], taken
            )
            continue
        if item.upload_id not in json_uploads:
            found = upload_of(uploads, project, item.upload_id)
            if found.json_status != "ready":
                raise Refused(409, "JSON 파일 준비가 끝나지 않았습니다.")
            if prepared_gone(found, datetime.now(UTC)):
                raise Refused(409, PREPARED_GONE)
            json_uploads[found.id] = found
            manifests[found.id] = manifest_of(artifacts, found)
            revisions[found.id] = manifests[found.id].revision()
        upload = json_uploads[item.upload_id]
        manifest = manifests[upload.id]
        if revisions[upload.id] != item.json_input.revision:
            raise Refused(409, "JSON 미리보기가 변경되었습니다. 다시 확인해 주세요.")
        prepared = next((t for t in manifest.tables if t.key == item.json_input.table_key), None)
        if prepared is None:
            raise Refused(422, "미리보기에 없는 JSON 테이블입니다.")
        try:
            validate_spec(prepared, item.spec)
        except ValueError as error:
            raise Refused(422, str(error)) from error
        if item.spec.table_name in taken:
            raise Refused(409, "테이블 이름이 겹칩니다.")
        taken.add(item.spec.table_name)
        keys = selected.setdefault(upload.id, set())
        if prepared.key in keys:
            raise Refused(422, "같은 JSON 테이블을 두 번 선택했습니다.")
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
            raise Refused(422, "JSON 파일의 하위 테이블을 함께 가져와야 합니다.")
    return tables, list(json_uploads.values())


def start_import(
    sources: SourceRepository, starter: CsvImportStarter, source: Source, *, new: bool = False
) -> Source:
    """`source`, importing, stored and its import started; failed when it cannot start,
    not left importing (every change to it would wait)."""
    if new:
        try:
            sources.put_new(source)
        except SourceExists:
            stored = sources.get(source.project_id, source.id)
            if stored is None:
                raise Refused(404, "소스를 찾을 수 없습니다.") from None
            return stored
    else:
        sources.put(source)
    try:
        starter.start(source)
    except Exception:
        log.exception("csv import failed to start")
        sources.put(failed_import(source, START_FAILED))
        raise
    return sources.get(source.project_id, source.id) or source


def start_file_import(
    sources: SourceRepository,
    starter: CsvImportStarter,
    uploads: CsvUploadRepository,
    source: Source,
    json_uploads: list[Upload],
    *,
    new: bool = False,
) -> Source:
    """A file source's import started, owning each JSON upload it imports first."""
    size = (
        sources.storage_size(source)
        if hasattr(sources, "storage_size")
        else len(source.model_dump_json().encode())
    )
    if size > MAX_SOURCE_BYTES:
        raise Refused(
            413, "파일 소스의 테이블 명세가 저장 상한을 넘었습니다. 더 작은 묶음으로 가져오세요."
        )
    acquired: list[Upload] = []
    try:
        for upload in json_uploads:
            if not uploads.own_json(upload, source.id):
                raise Refused(
                    409, "이 JSON 업로드는 다른 소스에서 사용 중입니다. 새로 업로드하세요."
                )
            if not upload.json_owner:
                acquired.append(upload)
        return start_import(sources, starter, source, new=new)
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


def create_file_source(
    sources: SourceRepository,
    starter: CsvImportStarter,
    uploads: CsvUploadRepository,
    artifacts: ArtifactStore,
    *,
    project_id: str,
    source_id: str,
    name: str,
    choices: list[TableChoice],
    created_by: str,
) -> Source:
    """A new file source of the chosen tables, its import started."""
    if len(choices) > MAX_FILE_TABLES:
        raise Refused(422, f"한 번에 테이블 {MAX_FILE_TABLES}개까지 가져올 수 있습니다.")
    tables, json_uploads = file_tables(uploads, artifacts, project_id, choices, set())
    now = datetime.now(UTC)
    source = Source(
        id=source_id,
        project_id=project_id,
        kind="file_upload",
        name=name,
        config=FileConfig(
            format_version=1,
            glue_database=glue_database_for(source_id),
            tables=tables,
            import_id=uuid.uuid4().hex,
        ),
        status="importing",
        created_at=now,
        updated_at=now,
        created_by=created_by,
    )
    return start_file_import(sources, starter, uploads, source, json_uploads, new=True)


def add_file_tables(
    sources: SourceRepository,
    starter: CsvImportStarter,
    uploads: CsvUploadRepository,
    artifacts: ArtifactStore,
    source: Source,
    config: CsvConfig,
    choices: list[TableChoice],
) -> Source:
    """The chosen tables added to a CSV or file source (a CSV one becomes a file source,
    its ID and Glue database kept), their import started."""
    if len(choices) > MAX_FILE_TABLES:
        raise Refused(422, f"한 번에 테이블 {MAX_FILE_TABLES}개까지 가져올 수 있습니다.")
    if source.status == "importing":
        raise Refused(409, "파일을 가져오는 중입니다. 완료 후 다시 시도하세요.")
    if {item.upload_id for item in choices} & {table.upload_id for table in config.tables}:
        raise Refused(409, "이 소스에 이미 등록한 파일입니다.")
    tables, json_uploads = file_tables(
        uploads, artifacts, source.project_id, choices, {t.table_name for t in config.tables}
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
    return start_file_import(sources, starter, uploads, source, json_uploads)
