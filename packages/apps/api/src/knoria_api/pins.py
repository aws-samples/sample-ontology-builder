"""What a question reads besides its spec and the knowledge, pinned (an evaluation's case,
a replay): the day and each table's newest data as they were then.
"""

from datetime import date
from typing import Any

from pydantic import BaseModel

from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query.evaluate import NotReadOnly, read_only_tables


class TablePin(BaseModel):
    """A table's newest data as a question read it: its dated partition, its newest day,
    and why its newest day was not measured (too large, no profile says its size)."""

    latest_partition: dict[str, str] = {}
    newest_date: str | None = None
    too_large: int | None = None
    unsized: bool = False


class Pins(BaseModel):
    """The data clock a question was answered on: the day relative dates count from, and
    the newest data of each table it read. Kept with an evaluation's case, a replay reads
    exactly these."""

    today: date
    tables: dict[str, TablePin] = {}

    def only(self, tables: set[str]) -> Pins:
        return self.model_copy(
            update={"tables": {t: p for t, p in self.tables.items() if t in tables}}
        )

    def unmeasured(self) -> dict[str, dict[str, Any]]:
        """As `_newest` says it, for the notes of an answer read with these pins."""
        return {
            t: {"too_large": p.too_large} if p.too_large else {"unsized": True}
            for t, p in self.tables.items()
            if p.too_large or p.unsized
        }


def tables_read(sql: str) -> set[str]:
    """The tables (database.table) `sql` reads; none when there is no SQL to read."""
    try:
        return read_only_tables(sql) if sql else set()
    except NotReadOnly:
        return set()


def pinned(snapshot: KnowledgeSnapshot, pins: Pins) -> KnowledgeSnapshot:
    """`snapshot` with the pinned tables' newest data exactly as pinned; a table not
    pinned is as the knowledge holds it."""
    tables = [
        t.model_copy(
            update={
                "latest_partition": pins.tables[t.id].latest_partition,
                "newest_date": pins.tables[t.id].newest_date,
            }
        )
        if t.id in pins.tables
        else t
        for t in snapshot.tables
    ]
    return snapshot.model_copy(update={"tables": tables})
