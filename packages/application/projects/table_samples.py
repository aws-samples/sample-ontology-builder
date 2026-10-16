"""Small, read-only SQL queries over a single table in a source's captured catalog."""

import json
import time
from typing import Protocol

from pydantic import BaseModel

from application.analysis.analysis import QueryFactory
from application.artifacts import ArtifactStore
from application.projects.source_store import Source, load_catalog
from core.query.firewall import Refused, guard_sql
from core.query.row_cap import at_most
from core.sources.catalog import Catalog

SAMPLE_ROWS = 100
SAMPLE_SCAN_BYTES = 100 * 1024**2
SAMPLE_TIMEOUT_S = 20


class TableSample(BaseModel):
    sql: str
    columns: list[str]
    rows: list[list[str | None]]
    types: list[str]
    truncated: bool
    scanned_bytes: int
    billing_known: bool
    elapsed_ms: int


class SampleQuery(Protocol):
    def __call__(self, source: Source, database: str, table: str, sql: str) -> TableSample: ...


def sample_sql(catalog: Catalog, database: str, table: str, sql: str) -> str:
    selected = next((t for t in catalog.tables if t.database == database and t.name == table), None)
    if selected is None:
        raise Refused("선택한 테이블이 이 소스의 카탈로그에 없습니다.")
    identity = f"{database}.{table}"
    columns = {identity: {c.name for c in [*selected.columns, *selected.partition_keys]}}
    if guard_sql(sql, columns) != {identity}:
        raise Refused("샘플 SQL은 선택한 테이블 하나를 조회해야 합니다.")
    bounded = at_most(sql, SAMPLE_ROWS + 1)
    guard_sql(bounded, columns)
    return bounded


def local_samples(artifacts: ArtifactStore, query_factory: QueryFactory) -> SampleQuery:
    def sample(source: Source, database: str, table: str, sql: str) -> TableSample:
        if source.capture is None:
            raise Refused("테이블 정보를 먼저 가져와 주세요.")
        bounded = sample_sql(
            load_catalog(artifacts, source.capture.catalog_key), database, table, sql
        )
        started = time.monotonic()
        result = query_factory(source, lambda _: None, SAMPLE_SCAN_BYTES)(bounded)
        rows = result.rows[:SAMPLE_ROWS]
        if len(json.dumps(rows, ensure_ascii=False).encode()) > 2_000_000:
            raise Refused("샘플 결과가 너무 큽니다. 조회할 컬럼이나 행 수를 줄여 주세요.")
        return TableSample(
            sql=bounded,
            columns=result.columns,
            rows=rows,
            types=list(result.types),
            truncated=result.truncated or len(result.rows) > SAMPLE_ROWS,
            scanned_bytes=result.scanned_bytes,
            billing_known=result.billing_known,
            elapsed_ms=round((time.monotonic() - started) * 1000),
        )

    return sample
