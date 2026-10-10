"""Prepare an uploaded JSON file once, with its whole schema and immutable data.

The API queues this operation; the worker owns the streaming work. Imports read the
manifest accepted by the user, not whatever a later upload or preview now contains.
"""

import io
import logging
import tempfile
import uuid
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, BinaryIO, Protocol

from application.artifacts import ArtifactStore
from application.projects.csv_import import CsvUploadRepository
from application.projects.csv_warehouse import JsonWarehouse, Upload
from core.sources.json_files import JsonLimits, JsonManifest, prepare_json
from core.sources.json_types import JsonFormatError

log = logging.getLogger(__name__)
PREPARE_DEADLINE = timedelta(minutes=20)


class JsonPreparer(Protocol):
    def start(self, project_id: str, upload_id: str, token: str) -> None: ...


def queued(upload: Upload) -> Upload:
    return upload.model_copy(
        update={
            "json_status": "queued",
            "json_token": uuid.uuid4().hex,
            "json_started_at": datetime.now(UTC),
            "json_error": "",
        }
    )


def expired(upload: Upload, now: datetime) -> bool:
    return (
        upload.json_status in {"queued", "preparing"}
        and upload.json_started_at is not None
        and now - upload.json_started_at > PREPARE_DEADLINE
    )


class _Tee(io.RawIOBase):
    def __init__(self, source: BinaryIO, copy: BinaryIO):
        self.source = source
        self.copy = copy

    def read(self, size=-1):
        data = self.source.read(size)
        self.copy.write(data)
        return data

    def readable(self):
        return True

    def readinto(self, buffer):
        data = self.read(len(buffer))
        buffer[: len(data)] = data
        return len(data)


@dataclass
class JsonPreparation:
    uploads: CsvUploadRepository
    warehouse: JsonWarehouse
    artifacts: ArtifactStore
    project_open: Callable[[str], bool]
    limits: JsonLimits = field(default_factory=JsonLimits)
    delete_manifest: Callable[[str], object] | None = None

    def start(self, project_id: str, upload_id: str, token: str) -> None:
        self.run({"project_id": project_id, "upload_id": upload_id, "token": token})

    def run(self, event: dict[str, Any]) -> dict[str, str]:
        project, upload_id, token = event["project_id"], event["upload_id"], event["token"]
        if not self.project_open(project):
            return {"status": "skipped"}
        upload = self.uploads.start_json(project, upload_id, token)
        if upload is None:
            return {"status": "skipped"}
        prefix = f"json-prepared/{project}/{upload_id}/{token}/"
        manifest_key = f"projects/{project}/file-imports/{upload_id}/{token}.json"
        kept = False
        try:
            version = self.warehouse.object_version(upload.key)
            if version.size > self.limits.bytes:
                raise JsonFormatError("파일 크기가 상한을 넘었습니다.")
            files: dict[str, BinaryIO] = {}
            # Anonymous temporary files are reclaimed even if Lambda kills the process.
            # Input + output are bounded below its 4 GiB temporary storage.
            with tempfile.TemporaryFile() as original, ExitStack() as opened:

                def write(table: str, data: bytes) -> None:
                    if table not in files:
                        files[table] = opened.enter_context(tempfile.TemporaryFile())
                    files[table].write(data)

                with self.warehouse.open_object(upload.key, version) as source:
                    manifest = prepare_json(
                        _Tee(source, original),
                        upload.file_name,
                        upload.id,
                        write,
                        limits=self.limits,
                    )
                if not self.project_open(project):
                    return {"status": "skipped"}
                for table in manifest.tables:
                    if table.key not in files:
                        files[table.key] = opened.enter_context(tempfile.TemporaryFile())
                    files[table.key].seek(0)
                    self.warehouse.put_file(f"{prefix}{table.key}/data.jsonl", files[table.key])
                original.seek(0)
                self.warehouse.put_file(f"{prefix}original/input", original)
            self.artifacts.put_json(manifest_key, manifest.model_dump_json())
            if not self.project_open(project):
                return {"status": "skipped"}
            done = upload.model_copy(
                update={
                    "json_status": "ready",
                    "json_manifest_key": manifest_key,
                    "json_prefix": prefix,
                    "size": version.size,
                    "json_source_version": version.version_id,
                    "json_source_etag": version.etag,
                    "json_error": "",
                }
            )
            kept = self.uploads.finish_json(done)
            return {"status": "ready" if kept else "skipped"}
        except Exception as error:
            # Parser errors contain structure/codes, never source values. Other errors
            # are not serialized from SDK messages into the user's preview or logs.
            message = (
                str(error)
                if isinstance(error, JsonFormatError)
                else "JSON 파일 준비에 실패했습니다."
            )
            log.warning("json.prepare_failed type=%s", type(error).__name__)
            if self.project_open(project):
                self.uploads.finish_json(
                    upload.model_copy(update={"json_status": "failed", "json_error": message})
                )
            return {"status": "failed"}
        finally:
            if not kept:
                try:
                    self.warehouse.delete_prefix(prefix)
                finally:
                    (self.delete_manifest or self.artifacts.delete)(manifest_key)


def manifest_of(artifacts: ArtifactStore, upload: Upload) -> JsonManifest:
    if upload.json_status != "ready" or not upload.json_manifest_key:
        raise ValueError("JSON 파일 준비가 끝나지 않았습니다.")
    return JsonManifest.model_validate_json(artifacts.get_json(upload.json_manifest_key))
