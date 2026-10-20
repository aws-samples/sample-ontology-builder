"""What a question reads besides its spec and the knowledge, pinned (an evaluation's case,
a replay): the day and each table's newest data as they were then.
"""

from datetime import date
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel

from core.knowledge.identifiers import physical_ids
from core.knowledge.model import KnowledgeSnapshot
from core.query.evaluate import NotReadOnly, read_only_tables
from core.query.read import Read

if TYPE_CHECKING:
    from core.query.answer import Answer

Availability = Literal["known", "empty", "unknown"]


class TablePin(BaseModel):
    """A table's newest data as a question read it: its dated partition, its newest day
    (and its oldest), and why its newest day was not measured (too large, no profile says
    its size)."""

    # None is an unavailable bounded read, not an unpartitioned table ({}).
    # Older readers reject None instead of silently dropping the new availability state.
    latest_partition: dict[str, str] | None = {}
    newest_date: str | None = None
    # Its oldest day, measured with the newest: where the data's cover begins. None in a
    # pin kept before it was (the knowledge's then holds).
    earliest_date: str | None = None
    too_large: int | None = None
    unsized: bool = False
    availability: Availability = "unknown"
    availability_as_of: date | None = None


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

    def for_answer(self, answer: Answer, snapshot: KnowledgeSnapshot) -> Pins:
        """Keep execution pins and the negative availability evidence of a refusal.

        No SQL is emitted on refusal. Retain explicit spec dependencies and conservatively
        all measured unavailable pins, including an inherited rule's unqueried source.
        These are a decision's data clock, not a claim that those tables were queried.
        """
        needed = tables_read(answer.sql, snapshot, answer.read)
        if answer.status != "answered":
            if answer.spec is not None:
                from core.query.alike_tables import _read

                needed.update(_read(snapshot, answer.spec, scope_refs=True))
            needed.update(
                table
                for table, pin in self.tables.items()
                if pin.availability_as_of is not None and pin.availability in {"empty", "unknown"}
            )
        return self.only(needed)

    def unmeasured(self) -> dict[str, dict[str, Any]]:
        """As `_newest` says it, for the notes of an answer read with these pins."""
        return {
            t: {"too_large": p.too_large} if p.too_large else {"unsized": True}
            for t, p in self.tables.items()
            if p.too_large or p.unsized
        }


def tables_read(
    sql: str, snapshot: KnowledgeSnapshot | None = None, read: Read | None = None
) -> set[str]:
    """The tables (database.table) `sql` reads; none when there is no SQL to read."""
    try:
        if read is not None:
            return {table.id for table in read.tables}
        physical = read_only_tables(sql) if sql else set()
        known = physical_ids(snapshot) if snapshot is not None else {}
        return {known.get(table.lower(), table) for table in physical}
    except NotReadOnly:
        return set()


def pinned(snapshot: KnowledgeSnapshot, pins: Pins) -> KnowledgeSnapshot:
    """`snapshot` with the pinned tables' newest data exactly as pinned; a table not
    pinned is as the knowledge holds it."""
    pins = pins.model_copy(
        update={
            "tables": {
                snapshot.table_aliases.get(table, table): value
                for table, value in pins.tables.items()
            }
        }
    )
    tables = [
        t.model_copy(
            update={
                "latest_partition": pins.tables[t.id].latest_partition or {},
                "newest_date": pins.tables[t.id].newest_date,
                "earliest_date": pins.tables[t.id].earliest_date or t.earliest_date,
            }
        )
        if t.id in pins.tables
        else t
        for t in snapshot.tables
    ]
    result = snapshot.model_copy(update={"tables": tables})
    result._data_availability = {
        table: {"state": pin.availability, "as_of": pin.availability_as_of.isoformat()}
        for table, pin in pins.tables.items()
        if pin.availability_as_of is not None
    }
    return result
