"""What an answer read (answer.read): the tables, the columns their rows were matched on,
the rules that left rows out and the partitions each table was read within.

Read off the SQL as the person may see it, the one shown to them (a rule they may not
see is applied and not named, nor the table only it reads), by the firewall's own
reading of it, and off the notes the path said it with. The labels are the knowledge's
when the answer was read: a later version does not rename what an answer read.
"""

import logging
from collections.abc import Iterable
from typing import Literal

from pydantic import BaseModel

from core.knowledge.identifiers import column_parts, on_source, physical_ids
from core.knowledge.labels import labelled, table_label
from core.knowledge.model import KnowledgeSnapshot
from core.query.firewall import Refused, reads, source_columns
from core.query.notes import Note
from core.query.ratios import Counted, ratios
from core.query.sql_reads import Condition

log = logging.getLogger(__name__)

# How a period's partitions were chosen, as the answer says it (knowledge.sql's
# partition_pin); none of these: the question's period itself.
PERIOD_CODES = frozenset(
    {
        "period.whole",
        "period.latest",
        "period.lag_unmeasured",
        "period.partition_lag",
        "period.partition_other",
        # The plan's basis: partitions read by a date's measured lag.
        "scan.lag",
    }
)


class ReadTable(BaseModel):
    id: str  # database.table
    label: str


class ReadJoin(BaseModel):
    """Two columns (database.table.column) rows were matched on: child and parent as the
    knowledge's join (`join`) has them, else as the SQL wrote them (`join` "")."""

    child: str
    parent: str
    join: str = ""


class ReadRule(BaseModel):
    """A rule that left rows out. `hidden`: one the person may not see, applied and not
    named (no table, column or value)."""

    how: Literal["excluded", "inherited", "hidden"]
    table: str = ""
    table_label: str = ""
    column: str = ""
    column_label: str = ""
    # excluded: the value its rows hold; inherited: the parent's rule as the note says it.
    value: str = ""


class ReadPeriod(BaseModel):
    """The partitions of a table read, from `start` to `end` as the SQL keeps them (None:
    not kept on that side, every partition when both are); `how`, the note code they
    were chosen with ("" the question's period)."""

    table: str
    key: str
    start: str | None = None
    end: str | None = None
    how: str = ""


class ReadFilter(BaseModel):
    """A condition the rows read were kept by (the question's: `country_cd in (KR, JP)`),
    of a column the person may see, with the literals the SQL shown to them compares it
    with. The partitions (periods), the rules (rules), a join's own conditions and a
    metric's own (its definition) are said where they belong, not here."""

    table: str
    column: str
    column_label: str
    op: str  # = <> > >= < <= in "not in" like "not like" between "is null" "is not null"
    values: list[str] = []


class ReadCounted(BaseModel):
    """One side of a ratio as its SQL counts it (query/ratios.py), with the knowledge's
    labels: the aggregate, the column, the tables its rows are read from, the rows it alone
    keeps (as the SQL writes them), or the SQL itself when it is none of these."""

    aggregation: str = ""
    column: str = ""
    column_label: str = ""
    tables: list[ReadTable] = []
    # The table its rows are driven from: "every Y" is counted only when it is Y's table.
    rows_from: ReadTable | None = None
    condition: str = ""
    sql: str = ""


class ReadRatio(BaseModel):
    """An answer column that is a division, and what it divides by: "X인 Y의 비율" over
    every Y or over a part of them is said here, whatever the question's words."""

    # The SQL's alias (m0): for matching, never shown. `position`: its place among the
    # answer's columns, whose label the reader sees (None: recorded before it was kept).
    column: str
    position: int | None = None
    numerator: ReadCounted
    denominator: ReadCounted


class Read(BaseModel):
    knowledge_version: int
    tables: list[ReadTable]
    joins: list[ReadJoin] = []
    # False: a join's columns are computed in the query, and are not among `joins`.
    joins_complete: bool = True
    # None: the path says nothing of its rules (SQL a model wrote): not recorded, which
    # is not "none were applied".
    rules: list[ReadRule] | None = None
    periods: list[ReadPeriod] = []
    filters: list[ReadFilter] = []
    ratios: list[ReadRatio] = []


def answer_read(
    snapshot: KnowledgeSnapshot,
    sql: str,
    notes: Iterable[Note] | None,
    *,
    source_id: str | None = None,
) -> Read | None:
    """What `sql` (the SQL shown to the person) read, over `snapshot` (the knowledge as
    they may see it); `notes`, what the path said of it (None: it says nothing of its
    rules). None when the firewall does not read it (never an answer's SQL: it ran)."""
    if source_id is not None:
        snapshot = on_source(snapshot, source_id)
    keys = {f"{t.id}.{k.lower()}" for t in snapshot.tables for k in t.temporal_partition_keys}
    try:
        found = reads(sql, source_columns(snapshot), ranged=keys, conditioned=True)
    except Refused as refused:
        log.warning("answer.read_unread reason=%s", type(refused).__name__)
        return None
    said = list(notes) if notes is not None else []
    return Read(
        knowledge_version=snapshot.version,
        tables=[ReadTable(id=t, label=table_label(snapshot, t)) for t in sorted(found.tables)],
        joins=[_join(snapshot, a, b) for a, b in found.joins],
        joins_complete=found.joins_complete,
        rules=None if notes is None else _rules(said),
        periods=[
            _period(snapshot, column, start, end, said)
            for column, (start, end) in sorted(found.ranges.items())
        ],
        filters=_filters(snapshot, found.conditions, keys),
        ratios=[
            ReadRatio(
                column=r.column,
                position=r.position,
                numerator=_counted(snapshot, r.numerator),
                denominator=_counted(snapshot, r.denominator),
            )
            for r in ratios(sql)
        ],
    )


def _counted(snapshot: KnowledgeSnapshot, counted: Counted) -> ReadCounted:
    """With the knowledge's labels, for the tables it holds (a name the SQL makes up, a
    CTE's, is said as it is)."""
    known = physical_ids(snapshot)
    table, name = column_parts(counted.column)
    held = known.get(table.lower())

    def table_of(name: str) -> ReadTable:
        found = known.get(name.lower())
        return (
            ReadTable(id=found, label=table_label(snapshot, found))
            if found
            else ReadTable(id=name, label=name)
        )

    return ReadCounted(
        aggregation=counted.aggregation,
        column=f"{held}.{name}" if held else counted.column,
        column_label=labelled(snapshot, held, name) if held else name,
        tables=[table_of(t) for t in counted.tables],
        rows_from=table_of(counted.rows_from) if counted.rows_from else None,
        condition=counted.condition,
        sql=counted.sql,
    )


def _filters(
    snapshot: KnowledgeSnapshot, conditions: Iterable[Condition], keys: set[str]
) -> list[ReadFilter]:
    ruled = {
        f"{t.id}.{c.name}".lower()
        for t in snapshot.tables
        for c in t.columns
        if c.excludes_rows_when
    }
    joined = {
        f"{j.parent_table}.{column}".lower()
        for j in snapshot.joins
        for column, _ in j.parent_conditions
    }
    defined = {
        (f"{m.table}.{f.column}".lower(), f.op, tuple(_values(f.value)))
        for m in snapshot.metrics
        for f in m.filters
    }
    found = []
    for column, op, values in conditions:
        if column in keys or column in ruled or column in joined:
            continue
        if (column, op, tuple(values)) in defined:
            continue
        table, name = column_parts(column)
        found.append(
            ReadFilter(
                table=table,
                column=name,
                column_label=labelled(snapshot, table, name),
                op=op,
                values=list(values),
            )
        )
    return found


def _join(snapshot: KnowledgeSnapshot, a: str, b: str) -> ReadJoin:
    for join in snapshot.joins:
        for child, parent in join.pairs:
            pair = (f"{join.child_table}.{child}".lower(), f"{join.parent_table}.{parent}".lower())
            if pair in {(a.lower(), b.lower()), (b.lower(), a.lower())}:
                return ReadJoin(child=pair[0], parent=pair[1], join=join.id)
    return ReadJoin(child=a, parent=b)


def _rules(notes: list[Note]) -> list[ReadRule]:
    found: list[ReadRule] = []
    for n in notes:
        params = {k: v for k, v in n.params.items() if isinstance(v, str)}
        if n.code == "rows.excluded":
            rule = ReadRule(
                how="excluded",
                table=params.get("table_id", ""),
                column=params.get("column_id", ""),
                column_label=params.get("column", ""),
                value=params.get("value", ""),
            )
        elif n.code == "rows.inherited":
            rule = ReadRule(
                how="inherited",
                table=params.get("table_id", ""),
                table_label=params.get("table", ""),
                value=params.get("rule", ""),
            )
        elif n.code == "rows.hidden_rule":
            rule = ReadRule(how="hidden")
        else:
            continue
        if rule not in found:
            found.append(rule)
    return found


def _period(
    snapshot: KnowledgeSnapshot, column: str, start: str | None, end: str | None, notes: list[Note]
) -> ReadPeriod:
    table, key = column_parts(column)
    label = table_label(snapshot, table)
    how = ""
    for n in notes:
        if n.code not in PERIOD_CODES:
            continue
        named = n.params.get("table"), n.params.get("tables")
        if named == (None, None) and not how:
            how = n.code  # said of the question's whole read (period.whole, period.latest)
        elif label in (named[0], *(str(named[1] or "").split(", "))):
            how = n.code
            break
    return ReadPeriod(table=table, key=key, start=start, end=end, how=how)


def _values(value: object) -> list[str]:
    return [str(v) for v in value] if isinstance(value, list) else [str(value)]
