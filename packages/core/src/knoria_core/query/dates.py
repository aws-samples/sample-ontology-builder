"""A date or time column read as a DATE, however the table writes it: how the newest-data
check reads a table's days, and phase 1 too."""

import re

from sqlglot import exp

from knoria_core.knowledge.model import TableKnowledge
from knoria_core.knowledge.sql import column_type
from knoria_core.sqltree import cast, fragment


def as_day(table: TableKnowledge, column: str, ref: exp.Expression) -> exp.Expression:
    """A date or time column as a DATE, whatever it is written as."""
    kind = column_type(table, column).lower()
    if kind.startswith("date"):
        return ref.copy()
    if kind.startswith("timestamp"):
        return cast(ref, "DATE")
    # Written as text, as 2026-07-01 (a time after it or not) or as 20260701: a value
    # that is neither (a "_" for none) reads as no date.
    if re.fullmatch(r"\d{8}", table.latest_partition.get(column, "")):
        return fragment("try(CAST(date_parse(:r, '%Y%m%d') AS DATE))", r=ref)
    return fragment(
        "coalesce(try(date(substr(CAST(:r AS VARCHAR), 1, 10))), "
        "try(CAST(date_parse(substr(CAST(:r AS VARCHAR), 1, 8), '%Y%m%d') AS DATE)))",
        r=ref,
    )
