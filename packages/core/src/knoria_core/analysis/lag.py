"""How far each date of a table's rows is from the dated partition they sit in.

A sales table partitioned by the day it was loaded (base_dt) holds each sale by the day
it was paid (paid_on): a period on paid_on reads the partitions its days can be in.
The distance is measured exactly, never on the profile's sample (a row that arrives
late is a rare row, and a sample's minimum misses it): one aggregate per partitioned
table, over its newest RECENT_PARTITIONS partitions (pruned by the key), every date
column at once. It is measured again at every analysis; a row arriving later than the
window measured can be further away, and the answers that prune by it say so.
"""

import logging
from collections.abc import Callable

from sqlglot import exp

from knoria_core.analysis.athena import QueryFailed, QueryResult
from knoria_core.analysis.profile import TableProfile
from knoria_core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    PartitionLag,
    TableKnowledge,
)
from knoria_core.knowledge.sql import typed
from knoria_core.sqltree import aliased, cast, fragment, render, text_day
from knoria_core.sqltree import column as col
from knoria_core.sqltree import table as table_ref

log = logging.getLogger(__name__)

Query = Callable[[str], QueryResult]


def _day(column: ColumnKnowledge) -> exp.Expr:
    ref = col(None, column.name)
    kind = column.type.lower()
    if kind.startswith("date"):
        return ref
    if kind.startswith("timestamp"):
        return cast(ref, "DATE")
    return text_day(ref)


def dates_of(table: TableKnowledge) -> list[ColumnKnowledge]:
    """A table's own dates, its partition keys apart."""
    return [
        c
        for c in table.columns
        if (c.role == "time" or c.type.lower().startswith(("date", "timestamp")))
        and not c.partition_key
        and c.name not in table.temporal_partition_keys
    ]


def lag_query(table: TableKnowledge, recent: list[str]) -> exp.Select:
    """min, max and count of date(column) - partition day, for each date column, over
    the partitions `recent` (the key's own values, so that the engine prunes by them)."""
    key = next(c for c in table.columns if c.name == table.temporal_partition_keys[0])
    items: list[exp.Expr] = []
    for i, column in enumerate(dates_of(table)):
        diff = fragment("date_diff('day', :p, :d)", p=_day(key), d=_day(column))
        items += [
            aliased(fragment("min(:x)", x=diff), f"lo{i}"),
            aliased(fragment("max(:x)", x=diff), f"hi{i}"),
            aliased(fragment("count(:x)", x=diff), f"n{i}"),
        ]
    kept = exp.In(this=col(None, key.name), expressions=[typed(key.type, v) for v in recent])
    return exp.select(*items).from_(table_ref(table.database, table.name)).where(kept)


def measured(table: TableKnowledge, recent: list[str], row: list) -> dict[str, PartitionLag]:
    """The lags a lag_query's one row says, for the columns that had a date."""
    found = {}
    for i, column in enumerate(dates_of(table)):
        low, high, rows = row[3 * i : 3 * i + 3]
        if rows is not None and int(rows) > 0 and low is not None and high is not None:
            found[column.name] = PartitionLag(
                min_days=int(low),
                max_days=int(high),
                first=recent[0],
                last=recent[-1],
                rows=int(rows),
            )
    return found


def measure_lags(
    snapshot: KnowledgeSnapshot, profiles: dict[str, TableProfile], query: Query
) -> KnowledgeSnapshot:
    """Every partitioned table's date lags, one query each (a snapshot's own dates are
    not events of its day: not measured). A query that fails leaves the table without
    them: its periods read the same partitions as the period, and said so. One the engine turned
    away says so (unverified), for the previous version's lags to be held for it."""
    tables = []
    for table in snapshot.tables:
        pin = profiles[table.id].partition if table.id in profiles else None
        recent = pin.recent if pin else []
        if not (
            table.temporal_partition_keys
            and table.role != "snapshot"
            and recent
            and dates_of(table)
        ):
            tables.append(table)
            continue
        try:
            result = query(render(lag_query(table, recent)))
        except QueryFailed as error:
            log.warning("partition lag of %s not measured: %s", table.id, error)
            if error.transient:
                table = table.model_copy(
                    update={"unverified": {**table.unverified, "partition_lag": str(error)[:300]}}
                )
            tables.append(table)
            continue
        lags = measured(table, recent, list(result.rows[0])) if result.rows else {}
        tables.append(table.model_copy(update={"partition_lag": lags}))
    return snapshot.model_copy(update={"tables": tables})
