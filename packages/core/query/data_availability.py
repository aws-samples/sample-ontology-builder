"""A measured absence of data is not permission to read an unbounded table."""

from collections.abc import Iterable
from typing import Any

from core.analysis.athena import QueryFailed
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.sql import execution_tables
from core.query.evaluate import read_only_tables


class DataUnavailable(QueryFailed):
    def __init__(self, state: str, day: str) -> None:
        self.code = f"data.{state}_at_reference"
        message = (
            "해당 기준일까지 적재된 자료가 없습니다."
            if state == "empty"
            else "해당 기준일까지의 자료 범위를 확인하지 못했습니다."
        )
        super().__init__(f"[{self.code}] {day}: {message}", transient=False)


def ensure_available(snapshot: KnowledgeSnapshot, tables: Iterable[str]) -> None:
    for table in tables:
        availability = snapshot._data_availability.get(table, {})
        if availability.get("state") in {"empty", "unknown"}:
            raise DataUnavailable(availability["state"], availability["as_of"])


def shown_availability(snapshot: KnowledgeSnapshot, table: str) -> dict[str, Any]:
    value = snapshot._data_availability.get(table, {})
    return {"data_availability": value} if value.get("state") in {"empty", "unknown"} else {}


def ensure_sql_available(snapshot: KnowledgeSnapshot, sql: str, source_id: str) -> None:
    if not snapshot._data_availability:
        return
    locations = {
        f"{table.database}.{table.name}".casefold(): table.id
        for table in execution_tables(snapshot).values()
        if table.source_id == source_id
    }
    ensure_available(
        snapshot, (locations.get(table.casefold(), "") for table in read_only_tables(sql))
    )
