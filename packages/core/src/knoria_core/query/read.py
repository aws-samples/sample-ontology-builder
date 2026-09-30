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

from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query.compiler.knowledge import table_label
from knoria_core.query.firewall import Refused, reads, source_columns
from knoria_core.query.notes import Note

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


def answer_read(snapshot: KnowledgeSnapshot, sql: str, notes: Iterable[Note] | None) -> Read | None:
    """What `sql` (the SQL shown to the person) read, over `snapshot` (the knowledge as
    they may see it); `notes`, what the path said of it (None: it says nothing of its
    rules). None when the firewall does not read it (never an answer's SQL: it ran)."""
    keys = {f"{t.id}.{k.lower()}" for t in snapshot.tables for k in t.temporal_partition_keys}
    try:
        found = reads(sql, source_columns(snapshot), ranged=keys)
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
    )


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
    table, key = column.rsplit(".", 1)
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
