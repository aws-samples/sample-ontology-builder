"""The physical catalog of a source: what capture produces and analysis consumes."""

from datetime import datetime

from pydantic import BaseModel


class Column(BaseModel):
    name: str
    type: str
    description: str = ""


class Table(BaseModel):
    database: str
    name: str
    description: str = ""
    table_type: str = ""
    location: str = ""
    # How its files are written, from the storage descriptor ("parquet", "orc", "text",
    # "json", ...; "" when the catalog does not say).
    storage_format: str = ""
    columns: list[Column]
    partition_keys: list[Column] = []

    @property
    def qualified_name(self) -> str:
        return f"{self.database}.{self.name}"


class Catalog(BaseModel):
    captured_at: datetime
    databases: list[str]
    tables: list[Table]
