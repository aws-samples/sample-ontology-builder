"""Where sources live: settings and status in DynamoDB, captured catalogs as S3 objects.

A capture never overwrites an earlier one; the source points at its latest catalog.
"""

import builtins
import threading
from datetime import datetime
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator, model_validator

from application.artifacts import ArtifactStore
from application.install_names import install_names
from core.sources.athena_glue import AthenaGlueConfig
from core.sources.catalog import Catalog
from core.sources.csv_files import CsvTableSpec
from core.sources.json_files import JsonImport

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py): worker, api,


class CaptureSummary(BaseModel):
    captured_at: datetime
    table_count: int
    catalog_key: str


class ReplacedTable(BaseModel):
    """A table imported again (csv_reimport.py) as it stood: in the warehouse and the
    knowledge until the new one is ready, and as it is kept when that one is not."""

    upload_id: str
    file_name: str
    spec: CsvTableSpec
    encoding: str
    delimiter: str
    imported_at: datetime | None = None


class CsvTable(BaseModel):
    """One uploaded file and the table it became."""

    table_name: str
    upload_id: str
    file_name: str
    spec: CsvTableSpec
    encoding: str
    delimiter: str
    status: Literal["importing", "ready", "failed"]
    # Per column: rows whose value did not convert to the column type.
    lossy_rows: dict[str, int] = {}
    error: str = ""
    imported_at: datetime | None = None
    # Set only by the file API from a completed, immutable preparation manifest.
    json_input: JsonImport | None = None
    # While it is imported again: the table it replaces (ReplacedTable). None otherwise.
    replaces: ReplacedTable | None = Field(default=None, exclude_if=lambda value: value is None)


def as_before(table: CsvTable) -> CsvTable:
    """A table imported again, as it stood before (its `replaces`): the import gone."""
    before = table.replaces
    if before is None:
        return table
    return table.model_copy(
        update={
            **{name: getattr(before, name) for name in ReplacedTable.model_fields},
            "status": "ready",
            "error": "",
            "lossy_rows": {},
            "replaces": None,
        }
    )


class CsvConfig(BaseModel):
    """Files uploaded to Knoria, one table each, in a Glue database of our own account."""

    glue_database: str
    tables: list[CsvTable]


class FileConfig(CsvConfig):
    """CSV and JSON share their owned Parquet tables and reader permissions.

    The required marker distinguishes this config from legacy CSV on stored reads.
    One upload may now have several tables; upload_id groups them.
    """

    format_version: Literal[1]
    revision: int = 0
    import_id: str = ""


class SourceChanged(Exception):
    """A file import or setting was changed after it was read."""


class SourceExists(Exception):
    """A retried connection must read the original source, not overwrite it."""


class WarehouseCopyConfig(BaseModel):
    """A customer's warehouse copied once into our account (sources/warehouse_copy.py):
    its Glue database of our own (kcopy_*), read with our role, no customer role."""

    model_config = ConfigDict(extra="forbid")

    import_id: str
    glue_database: str

    @field_validator("glue_database")
    @classmethod
    def _ours(cls, value: str) -> str:
        prefix = install_names().copy_database_prefix
        if not value.startswith(prefix):
            raise ValueError(f"a copied warehouse's database is one of ours ({prefix}*)")
        return value


class Source(BaseModel):
    _storage_envelope: dict = PrivateAttr(default_factory=dict)
    id: str
    project_id: str
    kind: Literal["athena_glue", "csv_upload", "warehouse_copy", "file_upload"]
    name: str
    # A plain union: each config has fields the others lack, so validation picks the right one.
    config: AthenaGlueConfig | FileConfig | CsvConfig | WarehouseCopyConfig
    status: Literal["ready", "importing", "failed"] = "ready"
    created_at: datetime
    updated_at: datetime
    capture: CaptureSummary | None = None
    # The most recent capture or import failure; the previous catalog stays in use.
    last_error: str = ""
    storage_unavailable: bool = Field(default=False, exclude_if=lambda value: not value)
    # Who connected it (their username, as the app shows people); empty for a source made
    # by an operator, or connected before it was kept.
    created_by: str = ""
    # What one analysis of it may scan; None: the deployment's (Settings.analysis_budget_bytes).
    # Its range is checked where it is set (sources.SourceSettingsInput), not where it is read.
    analysis_budget_bytes: int | None = None
    # Who last changed its settings (their username), and when.
    settings_changed_by: str = ""
    settings_changed_at: datetime | None = None

    @model_validator(mode="after")
    def _file_kind(self) -> Source:
        if (self.kind == "file_upload") != isinstance(self.config, FileConfig):
            raise ValueError("파일 소스 종류와 설정이 맞지 않습니다.")
        if (
            self.kind == "csv_upload"
            and isinstance(self.config, CsvConfig)
            and any(t.json_input is not None for t in self.config.tables)
        ):
            raise ValueError("JSON 테이블은 파일 소스로 저장해야 합니다.")
        return self

    def analysis_budget_or(self, default_bytes: int) -> int:
        """What an analysis of it started now may scan."""
        return default_bytes if self.analysis_budget_bytes is None else self.analysis_budget_bytes


class SourceRepository(Protocol):
    def put(self, source: Source) -> None: ...
    def put_new(self, source: Source) -> None: ...
    def get(self, project_id: str, source_id: str) -> Source | None: ...
    def list(self, project_id: str) -> builtins.list[Source]: ...
    def delete(self, project_id: str, source_id: str) -> None:
        """The source's record gone, a mark of it kept (removed): its files, catalog and
        tables are the caller's."""
        ...

    def removed(self, project_id: str) -> builtins.list[tuple[str, str]]:
        """The sources deleted from the project, by id and kind: the project's erasure
        drops the Glue database an upload of them made."""
        ...


def save_catalog(store: ArtifactStore, key: str, catalog: Catalog) -> None:
    store.put_json(key, catalog.model_dump_json())


def load_catalog(store: ArtifactStore, key: str) -> Catalog:
    return Catalog.model_validate_json(store.get_json(key))


def catalog_key(project_id: str, source_id: str, captured_at: datetime) -> str:
    stamp = captured_at.strftime("%Y%m%dT%H%M%S%fZ")
    return f"projects/{project_id}/sources/{source_id}/catalog/{stamp}.json"


class InMemorySourceRepository:
    """The DynamoDB store's stand-in for tests, held to it by test_store_contract.py:
    a stand-in that fails it is wrong, not the store."""

    def __init__(self) -> None:
        self._items: dict[tuple[str, str], Source] = {}
        self._lock = threading.RLock()
        self._removed: dict[str, dict[str, str]] = {}

    def put(self, source: Source) -> None:
        with self._lock:
            key = (source.project_id, source.id)
            old = self._items.get(key)
            before = old.config.revision if old and isinstance(old.config, FileConfig) else 0
            if isinstance(source.config, FileConfig):
                if source.config.revision != before:
                    raise SourceChanged()
                source.config = source.config.model_copy(update={"revision": before + 1})
            elif before:
                raise SourceChanged()
            self._items[key] = source.model_copy(deep=True)

    def put_new(self, source: Source) -> None:
        with self._lock:
            if (source.project_id, source.id) in self._items:
                raise SourceExists(source.id)
            self.put(source)

    def get(self, project_id: str, source_id: str) -> Source | None:
        with self._lock:
            found = self._items.get((project_id, source_id))
            return found.model_copy(deep=True) if found else None

    def list(self, project_id: str) -> builtins.list[Source]:
        with self._lock:
            return [s.model_copy(deep=True) for (p, _), s in self._items.items() if p == project_id]

    def delete(self, project_id: str, source_id: str) -> None:
        with self._lock:
            gone = self._items.pop((project_id, source_id), None)
            if gone is not None:
                self._removed.setdefault(project_id, {})[source_id] = gone.kind

    def removed(self, project_id: str) -> builtins.list[tuple[str, str]]:
        with self._lock:
            return sorted(self._removed.get(project_id, {}).items())
