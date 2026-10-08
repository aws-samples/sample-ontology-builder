"""A source's catalog, reached in its warehouse: its databases listed, its tables captured
(adapters.warehouse.source_catalog, adapters.execution.source_catalog)."""

from typing import Protocol

from core.sources.athena_glue import AthenaGlueAccess, AthenaGlueConfig
from core.sources.catalog import Catalog


class AthenaGlueConnector(Protocol):
    def list_databases(self, access: AthenaGlueAccess, project_id: str) -> list[str]: ...
    def capture(self, config: AthenaGlueConfig, project_id: str) -> Catalog: ...
