"""A time column's moment, as the analysis read it (interpret.ColumnMeaning.time_sense):
the row's own bookkeeping (when it was written, changed or loaded) is never a business
date, and a column of an entity's last activity is read as of its newest day."""

from core.knowledge.model import TableKnowledge


def record_keeping(table: TableKnowledge, name: str | None) -> bool:
    """Whether the table's column `name` is the row's own bookkeeping clock."""
    return name is not None and any(
        c.name == name and c.time_sense == "record_keeping" for c in table.columns
    )


def last_activity(table: TableKnowledge, name: str | None) -> bool:
    """Whether the table's column `name` is the last time the row's entity was active."""
    return name is not None and any(
        c.name == name and c.time_sense == "last_activity" for c in table.columns
    )
