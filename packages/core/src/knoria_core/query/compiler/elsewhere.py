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

from knoria_core.knowledge.sql import (
    exclusions,
    inherited_exclusion_conditions,
    newest_partition,
)
from knoria_core.query.compiler.dates import (
    as_day,
    bucket,
    grain_start,
    partitions_within,
    within,
)
from knoria_core.query.compiler.knowledge import (
    date_of,
    newest_day,
    own_conditions,
    table_label,
    tie_or_refuse,
)
from knoria_core.query.compiler.result import CompileError
from knoria_core.query.compiler.rows import Rows
from knoria_core.query.notes import Note, note
from knoria_core.query.spec import Period, RowsIn
from knoria_core.sqltree import all_of, fragment, number, select, string, subquery
from knoria_core.sqltree import column as col
from knoria_core.sqltree import table as table_ref

_GRAIN_WORD = {"day": "일", "week": "주", "month": "달"}


@dataclass(frozen=True)
class Found:
    """Where the subject has rows: `has` holds for a row whose subject does."""

    has: exp.Expression
    # The subject's table, and "N periods later" when it was asked.
    subject: str
    later: Note | str
    # Which of the other table's rows were read: the question's period, or every one.
    said: Note | None = None


def join_elsewhere(
    rows: Rows, elsewhere: RowsIn, counted: set[str], period: Period | None = None
) -> Found:
    """Join the other table's subjects beside the counted rows; `has` tells them apart."""
    snapshot = rows.snapshot
    other = snapshot.table(elsewhere.table)
    newest = newest_day(other)
    if elsewhere.date and period and newest:
        # The period after the question's has no rows yet: nothing could come back.
        after = grain_start(period.start, elsewhere.grain, elsewhere.after)
        if after > newest:
            raise CompileError(
                f"{table_label(snapshot, other.id)}의 데이터가 {newest}까지라, {period.start}~"
                f"{period.end}의 {elsewhere.after}{_GRAIN_WORD[elsewhere.grain]} 뒤({after}~)는 "
                "아직 없습니다. 끝난 기간으로 답하고 그렇다고 말하세요."
            )
    tied = tie_or_refuse(
        snapshot, rows.base.id, other.id, elsewhere.subject, counted, "행이 있는지 볼"
    )
    child = tied.other
    alias = rows.names("h")
    # The other table's rows as that table counts them: its rules, its partitions.
    read = rows.names("x")
    keys: list[exp.Expression] = [exp.alias_(col(read, child), "k")]
    on: list[exp.Expression] = [
        exp.EQ(this=col(alias, "k"), expression=rows.column(tied.table, tied.column))
    ]
    later: Note | str = ""
    if elsewhere.date:
        if elsewhere.of is None:
            raise CompileError("다음 기간을 보려면 이 행의 날짜(of)가 필요합니다.")
        grain = elsewhere.grain
        keys.append(
            exp.alias_(bucket(grain, as_day(other, elsewhere.date, col(read, elsewhere.date))), "p")
        )
        own = elsewhere.of
        mine = as_day(snapshot.table(own.table), own.column, rows.column(own.table, own.column))
        on.append(
            exp.EQ(
                this=col(alias, "p"),
                expression=fragment(
                    "date_add(:g, :n, :d)",
                    g=string(grain),
                    n=number(elsewhere.after),
                    d=bucket(grain, mine),
                ),
            )
        )
        later = note(f"later.{grain}", n=elsewhere.after)
    kept = [
        exp.not_(exp.Is(this=col(read, child), expression=exp.Null())),
        *own_conditions(snapshot, other.id, elsewhere.filters, read),
        *exclusions(snapshot, other, read),
        *inherited_exclusion_conditions(snapshot, other, read, rows.names),
    ]
    said = None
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
        if period and elsewhere.within == "question":
            day = date_of(snapshot, other, period)
            if day:
                kept.append(within(other, read, day, period.start, period.end))
            kept += [
                partitions_within(other, read, key, period.start, period.end)
                for key in other.temporal_partition_keys
                if key != day
            ]
            said = note(
                "rows_in.within",
                other=table_label(snapshot, other.id),
                start=str(period.start),
                end=str(period.end),
            )
        elif other.role == "snapshot" and other.latest_partition:
            kept += newest_partition(other, read)
        elif period:
            said = note("rows_in.ever", other=table_label(snapshot, other.id))
    subjects = (
        select(*keys)
        .distinct()
        .from_(table_ref(other.database, other.name, read))
        .where(all_of(kept))
    )
    rows.join(subquery(subjects, alias), on, "LEFT")
    found = exp.not_(exp.Is(this=col(alias, "k"), expression=exp.Null()))
    return Found(
        has=found if elsewhere.present else exp.Is(this=col(alias, "k"), expression=exp.Null()),
        subject=tied.entity,
        later=later,
        said=said,
    )


def two_groups(found: Found) -> exp.Expression:
    """'있음' or '없음' for each row: whether its subject has rows there."""
    return exp.Case(
        ifs=[exp.If(this=found.has.copy(), true=string("있음"))], default=string("없음")
    )
