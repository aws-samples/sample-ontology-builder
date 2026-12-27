"""What a snapshot read along its days over a calendar leaves empty: the periods it was not taken
in, said from the counts the query carries after the answer's columns, never as a caveat said
whether or not a period is missing. The plan (plan/lower_calendar.py) counts the periods; its
answer_rows reads the counts here (said up front, a caveat told of gaps where there were none). A
period before the snapshot's first day or after its newest is no period it missed: those are said as
the data's cover (empty.before_earliest, empty.after_newest), not counted here.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlglot import exp

from core.knowledge.days import earliest_day, newest_day
from core.knowledge.model import TableKnowledge
from core.query.notes import Note, note
from core.sqltree import cast, number, string

# After the answer's own columns (and the groups read back alone), for each snapshot read
# along its days: of the calendar's periods within its data (its first day to its
# newest), how many it was taken in (sd), how many there are (sn), the first (sf) and
# the last (sl).
_COUNTS = ("sd", "sn", "sf", "sl")


def taken_columns(count: int) -> tuple[str, ...]:
    """The columns carried for `count` snapshots read along their days."""
    return tuple(f"{c}{j}" for j in range(count) for c in _COUNTS)


def held_days(table: TableKnowledge) -> tuple[date | None, date | None]:
    """The first and the newest day the snapshot holds (None: not known, no bound)."""
    return earliest_day(table), newest_day(table)


def taken_flag(
    bucket: exp.Expression, held: exp.Expression, first: date | None, last: date | None
) -> exp.Expression:
    """Per period of the calendar (`bucket`, a DATE): 1 taken, 0 not, NULL outside the
    snapshot's data (`first`, `last`: the periods its first and newest days are in, each
    compiler's bucket of held_days). `held`: the taken period joined on the bucket, NULL
    where it was not taken."""
    outside = [
        exp.LT(this=bucket.copy(), expression=cast(string(str(first)), "DATE")) if first else None,
        exp.GT(this=bucket.copy(), expression=cast(string(str(last)), "DATE")) if last else None,
    ]
    ifs = [exp.If(this=o, true=exp.Null()) for o in outside if o is not None]
    missing = exp.Is(this=held.copy(), expression=exp.Null())
    return exp.Case(ifs=[*ifs, exp.If(this=missing, true=number(0))], default=number(1))


def taken_counts(flag: exp.Expression, bucket: exp.Expression) -> list[exp.Expression]:
    """The aggregates (each windowed by its compiler over every period read) of a
    snapshot's flags: sd, sn, sf, sl."""
    within = exp.Case(
        ifs=[
            exp.If(
                this=exp.not_(exp.Is(this=flag.copy(), expression=exp.Null())), true=bucket.copy()
            )
        ]
    )
    return [
        exp.Sum(this=flag.copy()),
        exp.Count(this=flag.copy()),
        exp.Min(this=within),
        exp.Max(this=within.copy()),
    ]


@dataclass(frozen=True)
class Taken:
    """A snapshot read along its days over a calendar, and the moving averages of it:
    (their column among the answer's own, label, periods). `asked`: only the days its
    conditions on the parts of the day keep are counted (definition table date.part)."""

    table: str
    grain: str
    averages: tuple[tuple[int, str, int], ...] = ()
    asked: bool = False


def not_taken(taken: Taken, own: list[list[Any]], side: dict[str, Any], j: int) -> list[Note]:
    """What a snapshot's periods without one leave empty: every moving average of it that
    has no window of periods all taken, else that its periods without one are empty."""
    total, days = int(float(side[f"sn{j}"] or 0)), int(float(side[f"sd{j}"] or 0))
    if days >= total:
        return []
    read = {
        "table": taken.table,
        "start": str(side[f"sf{j}"])[:10],
        "end": str(side[f"sl{j}"])[:10],
        "all": note(f"periods.{taken.grain}", n=total),
        "taken": note(f"periods.{taken.grain}", n=days),
    }
    average, some = "empty.snapshot_average", "empty.snapshot_days"
    if taken.asked:
        average, some = "empty.snapshot_asked_average", "empty.snapshot_asked_days"
    empty = [
        note(average, measure=label, window=note(f"periods.{taken.grain}", n=periods), **read)
        for at, label, periods in taken.averages
        if all(row[at] is None for row in own)
    ]
    return empty or [note(some, **read)]


def said_of(taken: Sequence[Taken], own: list[list[Any]], side: dict[str, Any]) -> list[Note]:
    """What every snapshot read along its days says, from one row's carried counts."""
    return [n for j, t in enumerate(taken) for n in not_taken(t, own, side, j)]
