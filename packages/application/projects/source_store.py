"""Where sources live: settings and status in DynamoDB, captured catalogs as S3 objects.

A capture never overwrites an earlier one; the source points at its latest catalog.
"""

import builtins
from datetime import datetime
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, field_validator

from application.artifacts import ArtifactStore
from core.sources.athena_glue import AthenaGlueConfig
from core.sources.catalog import Catalog
from core.sources.csv_files import CsvTableSpec

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py): worker, api,


class CaptureSummary(BaseModel):
    captured_at: datetime
    table_count: int
    catalog_key: str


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


class CsvConfig(BaseModel):
    """Files uploaded to Knoria, one table each, in a Glue database of our own account."""

    glue_database: str
    tables: list[CsvTable]


class WarehouseCopyConfig(BaseModel):
    """A customer's warehouse copied once into our account (sources/warehouse_copy.py):
    its Glue database of our own (kcopy_*), read with our role, no customer role."""

    model_config = ConfigDict(extra="forbid")

    import_id: str
    glue_database: str

    @field_validator("glue_database")
    @classmethod
    def _ours(cls, value: str) -> str:
        if not value.startswith("kcopy_"):
            raise ValueError("a copied warehouse's database is one of ours (kcopy_*)")
        return value


class Source(BaseModel):
    id: str
    project_id: str
    kind: Literal["athena_glue", "csv_upload", "warehouse_copy"]
    name: str
    # A plain union: each config has fields the others lack, so validation picks the right one.
    config: AthenaGlueConfig | CsvConfig | WarehouseCopyConfig
    status: Literal["ready", "importing", "failed"] = "ready"
    created_at: datetime
    updated_at: datetime
    capture: CaptureSummary | None = None
    # The most recent capture or import failure; the previous catalog stays in use.
    last_error: str = ""
    # Who connected it (their username, as the app shows people); empty for a source made
    # by an operator, or connected before it was kept.
    created_by: str = ""
    # What one analysis of it may scan; None: the deployment's (Settings.analysis_budget_bytes).
    # Its range is checked where it is set (sources.SourceSettingsInput), not where it is read.
    analysis_budget_bytes: int | None = None
    # Who last changed its settings (their username), and when.
    settings_changed_by: str = ""
    settings_changed_at: datetime | None = None

    def analysis_budget_or(self, default_bytes: int) -> int:
        """What an analysis of it started now may scan."""
        return default_bytes if self.analysis_budget_bytes is None else self.analysis_budget_bytes


class SourceRepository(Protocol):
    def put(self, source: Source) -> None: ...
    def get(self, project_id: str, source_id: str) -> Source | None: ...
    def list(self, project_id: str) -> builtins.list[Source]: ...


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

    def put(self, source: Source) -> None:
        self._items[(source.project_id, source.id)] = source

    def get(self, project_id: str, source_id: str) -> Source | None:
        return self._items.get((project_id, source_id))

    def list(self, project_id: str) -> builtins.list[Source]:
        return [s for (p, _), s in self._items.items() if p == project_id]
