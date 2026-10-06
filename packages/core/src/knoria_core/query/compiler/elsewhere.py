"""Whether a counted row's subject has rows in another table (spec.RowsIn): one notion,
three uses.

A question keeps only such rows (players with a purchase), breaks the rows down by it
(those with one against those without), or counts one figure over them alone (of this
month's players, those back the next). Each is the same join: the other table's
subjects (and, for "a period later", the periods they have rows in), once each, beside
the counted rows; the subject has rows there when the join finds its key.
"""

from dataclasses import dataclass
from datetime import timedelta

from sqlglot import exp

from knoria_core.knowledge.days import newest_day
from knoria_core.knowledge.labels import labelled
from knoria_core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from knoria_core.knowledge.row_identity import who
from knoria_core.knowledge.sql import (
    PartitionRead,
    exclusions,
    inherited_exclusion_conditions,
    newest_partition,
    partition_pin,
)
from knoria_core.query.compiler.dates import (
    bucket,
    grain_start,
    partitions_within,
    within,
)
from knoria_core.query.compiler.knowledge import (
    date_of,
    may_be_empty,
    own_conditions,
    table_label,
    tie_or_refuse,
)
from knoria_core.query.compiler.result import CompileError
from knoria_core.query.compiler.rows import Rows
from knoria_core.query.dates import as_day
from knoria_core.query.notes import Note, note
from knoria_core.query.spec import Period, RowsIn
from knoria_core.query.subjects import own_rows_ask_nothing
from knoria_core.sqltree import all_of, fragment, number, select, string, subquery
from knoria_core.sqltree import column as col
from knoria_core.sqltree import table as table_ref

# The grain of the period after, as phase 1 tells the model of it.
_GRAIN_WORD = {"day": "일", "week": "주", "month": "달"}


@dataclass(frozen=True)
class Found:
    """Where the subject has rows: `has` holds for a row whose subject does (or, asked
    without, does not); `known` for a row that has a subject at all. A row whose key is
    empty is neither with rows nor without them."""

    has: exp.Expression
    known: exp.Expression
    # The subject's table, and "N periods later" when it was asked.
    subject: str
    later: Note | str
    # Which of the other table's rows were read: the question's period, or every one.
    said: Note | None = None
    # The other table's partitions read by the range of the period on another date.
    pruned: Note | None = None
    # The rows of no subject, left out of those without rows there (and of a breakdown).
    unknown: Note | None = None


def join_elsewhere(
    rows: Rows,
    elsewhere: RowsIn,
    counted: set[str],
    period: Period | None = None,
    along: frozenset[str] = frozenset(),
) -> Found:
    """Join the other table's subjects beside the counted rows; `has` tells them apart.
    `along`: the other table's columns the question's time buckets group by (a question
    along its partition key reads every partition of it)."""
    snapshot = rows.snapshot
    other = snapshot.table(elsewhere.table)
    newest = newest_day(other)
    if elsewhere.date and period and newest:
        # The period after the question's has no rows yet: nothing could come back.
        after = grain_start(period.start, elsewhere.grain, elsewhere.after)
        if after > newest:
            # Said to the model's retry: answer the period that has ended, and say so.
            raise CompileError(
                "rows_in.not_yet",
                table=other.id,
                table_label=table_label(snapshot, other.id),
                newest=str(newest),
                hint=f", {period.start}~{period.end}의 {elsewhere.after}"
                f"{_GRAIN_WORD[elsewhere.grain]} 뒤({after}~)는 아직 없습니다. 끝난 기간으로 "
                "답하고 그렇다고 말하세요.",
            )
    tied = tie_or_refuse(
        snapshot, rows.base.id, other.id, elsewhere.subject, counted, "행이 있는지 볼"
    )
    dated = (
        bool(elsewhere.date) or elsewhere.start_days is not None or elsewhere.end_days is not None
    )
    if own_rows_ask_nothing(rows.base.id, other.id, tied.entity, dated):
        # Refused so by both compilers (subjects.own_rows_ask_nothing): the plan's words.
        raise CompileError("rows_in.tie", table=other.id, subject=tied.entity)
    child = tied.other
    alias = rows.names("h")
    # The other table's rows as that table counts them: its rules, its partitions.
    read = rows.names("x")
    # Each side's subjects as who they are (row_identity.who): the other reference where an
    # identifier holds its placeholder, never the placeholder as one subject.
    theirs = who(other, child, lambda c: col(read, c))
    keys: list[exp.Expression] = [exp.alias_(theirs, "k")]
    mine = who(snapshot.table(tied.table), tied.column, lambda c: rows.column(tied.table, c))
    on: list[exp.Expression] = [exp.EQ(this=col(alias, "k"), expression=mine)]
    later: Note | str = ""
    if elsewhere.date:
        if elsewhere.of is None:
            raise CompileError(
                "rows_in.of", table=other.id, table_label=table_label(snapshot, other.id)
            )
        grain = elsewhere.grain
        keys.append(
            exp.alias_(bucket(grain, as_day(other, elsewhere.date, col(read, elsewhere.date))), "p")
        )
        own = elsewhere.of
        day = as_day(snapshot.table(own.table), own.column, rows.column(own.table, own.column))
        on.append(
            exp.EQ(
                this=col(alias, "p"),
                expression=fragment(
                    "date_add(:g, :n, :d)",
                    g=string(grain),
                    n=number(elsewhere.after),
                    d=bucket(grain, day),
                ),
            )
        )
        later = note(f"later.{grain}", n=elsewhere.after)
    kept = [
        exp.not_(exp.Is(this=theirs.copy(), expression=exp.Null())),
        *own_conditions(snapshot, other.id, elsewhere.filters, read),
        *exclusions(snapshot, other, read),
        *inherited_exclusion_conditions(snapshot, other, read, rows.names),
    ]
    said = pruned = None
    if elsewhere.date and period and newest:
        # The periods after the question's the data holds only in part: fewer come back.
        last = grain_start(period.end, elsewhere.grain, elsewhere.after + 1) - timedelta(days=1)
        if newest < last:
            said = note(
                "rows_in.partial",
                other=table_label(snapshot, other.id),
                end=str(last),
                newest=str(newest),
            )
    if not elsewhere.date:
        named = table_label(snapshot, other.id)
        if elsewhere.within == "ever":
            # Every row, a snapshot's every day too, whatever the question's period.
            if period or (other.role == "snapshot" and other.latest_partition):
                said = note("rows_in.ever", other=named)
        elif period:
            day = date_of(snapshot, other, period)
            dated = [within(other, read, day, period.start, period.end)] if day else []
            parts = [k for k in other.temporal_partition_keys if k != day]
            reads = {
                k: partition_pin(other, k, [day] if day else [], (period.start, period.end))
                for k in parts
            }
            dated += [
                partitions_within(other, read, k, r.start, r.end)
                for k, r in reads.items()
                if r.start is not None and r.end is not None
            ]
            kept += dated
            lagging = [n for r in reads.values() for n in pruned_by(snapshot, other, r)]
            pruned = lagging[0] if lagging else None
            said = (
                note("rows_in.within", other=named, start=str(period.start), end=str(period.end))
                if dated
                else note("rows_in.undated", other=named)
            )
        elif other.latest_partition and not set(other.temporal_partition_keys) & along:
            # No period: the question's own scope, the newest partition, as it is said.
            kept += newest_partition(other, read)
            if other.role != "snapshot":
                latest = ", ".join(f"{k}={v}" for k, v in other.latest_partition.items())
                said = note("rows_in.latest", other=named, latest=latest)
    subjects = (
        select(*keys)
        .distinct()
        .from_(table_ref(other.database, other.name, read))
        .where(all_of(kept))
    )
    rows.join(subquery(subjects, alias), on, "LEFT")
    found = exp.not_(exp.Is(this=col(alias, "k"), expression=exp.Null()))
    known = exp.not_(exp.Is(this=mine.copy(), expression=exp.Null()))
    unknown = None
    if may_be_empty(snapshot.table(tied.table), tied.column):
        unknown = note(
            "rows_in.no_subject",
            column=labelled(snapshot, tied.table, tied.column),
            other=table_label(snapshot, other.id),
        )
    lacks = all_of([exp.Is(this=col(alias, "k"), expression=exp.Null()), known.copy()])
    return Found(
        has=found if elsewhere.present else lacks,
        known=known,
        subject=tied.entity,
        later=later,
        said=said,
        pruned=pruned,
        unknown=unknown,
    )


def pruned_by(
    snapshot: KnowledgeSnapshot, table: TableKnowledge, read: PartitionRead
) -> list[Note]:
    """What the partitions a period on another date read say (knowledge.sql.partition_pin):
    widened by a measured lag, every one read, or (a snapshot's date not measured) that a
    row loaded late can be missed. Said once for the whole answer (compile_spec gathers
    them)."""
    named = table_label(snapshot, table.id)
    # The figure of the period's last days may still change (knowledge.sql.late_days).
    late = [note("period.late_rows", table=named, n=read.late)] if read.late else []
    if read.note == "period.partition_lag":
        return [note(read.note, table=named, before=read.before, after=read.after), *late]
    if read.note == "period.lag_unmeasured":
        return [note(read.note, table=named)]
    if read.note == "period.partition_other":
        return [note(read.note, tables=named)]
    return late


def one_partition_note(notes: list[Note]) -> list[Note]:
    """The notes with every period.partition_other said once, naming each table once."""
    said = [n for n in notes if n.code == "period.partition_other"]
    if len(said) < 2:
        return notes
    tables = ", ".join(dict.fromkeys(t for n in said for t in n.params["tables"].split(", ")))
    first = notes.index(said[0])
    rest = [n for n in notes if n.code != "period.partition_other"]
    return [*rest[:first], note("period.partition_other", tables=tables), *rest[first:]]


def two_groups(found: Found) -> exp.Expression:
    """'있음' or '없음' for each row: whether its subject has rows there."""
    return exp.Case(
        ifs=[exp.If(this=found.has.copy(), true=string("있음"))], default=string("없음")
    )
