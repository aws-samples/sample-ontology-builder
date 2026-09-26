"""Whether a counted row's subject has rows in another table: one notion, three uses.

A question keeps only such rows (players with a purchase), breaks the rows down by it
(those with one against those without), or counts one figure over them alone (of this
month's players, those back the next). Each is the same join: the other table's
subjects (and, for "a period later", the periods they have rows in), once each, beside
the counted rows; the subject has rows there when the join finds its key.
"""

from dataclasses import dataclass

from sqlglot import exp

from knoria_core.query.compiler.dates import as_day, bucket, grain_start
from knoria_core.query.compiler.knowledge import (
    newest_day,
    own_conditions,
    table_label,
    tie_or_refuse,
)
from knoria_core.query.compiler.result import CompileError
from knoria_core.query.compiler.rows import Rows
from knoria_core.query.spec import ColumnRef, Condition, Membership, Period, Presence
from knoria_core.sqltree import all_of, fragment, number, select, string, subquery
from knoria_core.sqltree import column as col
from knoria_core.sqltree import table as table_ref

_GRAIN_WORD = {"day": "일", "week": "주", "month": "달"}


@dataclass(frozen=True)
class Elsewhere:
    table: str
    filters: list[Condition]
    present: bool = True
    subject: str | None = None
    # A period later: the other table's date column, the counted row's date, the grain.
    date: str | None = None
    of: ColumnRef | None = None
    grain: str = "month"
    after: int = 1

    @classmethod
    def of_membership(cls, membership: Membership) -> Elsewhere:
        return cls(
            table=membership.table,
            filters=membership.filters,
            present=membership.present,
            subject=membership.subject,
        )

    @classmethod
    def of_presence(cls, presence: Presence) -> Elsewhere:
        return cls(
            table=presence.table,
            filters=presence.filters,
            present=presence.present,
            subject=presence.subject,
            date=presence.date,
            of=presence.of,
            grain=presence.grain,
            after=presence.after,
        )


@dataclass(frozen=True)
class Found:
    """Where the subject has rows: `has` holds for a row whose subject does."""

    has: exp.Expression
    # The subject's table, and "N periods later" when it was asked.
    subject: str
    later: str


def join_elsewhere(
    rows: Rows, elsewhere: Elsewhere, counted: set[str], period: Period | None = None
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
    child, subject, key = tie_or_refuse(
        snapshot, rows.base.id, other.id, elsewhere.subject, counted, "행이 있는지 볼"
    )
    alias = rows.names("h")
    keys: list[exp.Expression] = [exp.alias_(col(None, child), "k")]
    on: list[exp.Expression] = [exp.EQ(this=col(alias, "k"), expression=rows.column(subject, key))]
    later = ""
    if elsewhere.date:
        if elsewhere.of is None:
            raise CompileError("다음 기간을 보려면 이 행의 날짜(of)가 필요합니다.")
        grain = elsewhere.grain
        keys.append(
            exp.alias_(bucket(grain, as_day(other, elsewhere.date, col(None, elsewhere.date))), "p")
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
        later = f" {elsewhere.after}{_GRAIN_WORD[grain]} 뒤에"
    kept = [
        exp.not_(exp.Is(this=col(None, child), expression=exp.Null())),
        *own_conditions(snapshot, other.id, elsewhere.filters, None),
    ]
    subjects = (
        select(*keys).distinct().from_(table_ref(other.database, other.name)).where(all_of(kept))
    )
    rows.join(subquery(subjects, alias), on, "LEFT")
    found = exp.not_(exp.Is(this=col(alias, "k"), expression=exp.Null()))
    return Found(
        has=found if elsewhere.present else exp.Is(this=col(alias, "k"), expression=exp.Null()),
        subject=subject,
        later=later,
    )


def state(present: bool) -> str:
    return "있는" if present else "없는"


def two_groups(found: Found) -> exp.Expression:
    """'있음' or '없음' for each row: whether its subject has rows there."""
    return exp.Case(
        ifs=[exp.If(this=found.has.copy(), true=string("있음"))], default=string("없음")
    )
