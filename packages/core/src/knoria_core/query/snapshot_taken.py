"""What a snapshot read along its days over a calendar leaves empty: the periods it was not
taken in, said from the counts the query carries after the answer's columns, never as a
caveat said whether or not a period is missing. One reading for both compilers: phase 1
(compiler/post.py) and the plan (plan/lower.py) count the periods; each answer_rows reads
the counts here (derived step 1, 2026-10-03: said up front, the plan's caveat told of a
gap there was none of in 21 of 21 specs).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from knoria_core.query.notes import Note, note

# After the answer's own columns (and the groups read back alone), for the snapshots read
# along their days: how many of the calendar's periods each was taken in (sd0..), how
# many periods there are, the first and the last.
PERIODS_READ = ("sdn", "sdf", "sdl")


def taken_columns(count: int) -> tuple[str, ...]:
    """The columns carried for `count` snapshots read along their days."""
    return (*(f"sd{j}" for j in range(count)), *PERIODS_READ) if count else ()


@dataclass(frozen=True)
class Taken:
    """A snapshot read along its days over a calendar, and the moving averages of it:
    (their column among the answer's own, label, periods)."""

    table: str
    grain: str
    averages: tuple[tuple[int, str, int], ...] = ()


def not_taken(taken: Taken, own: list[list[Any]], side: dict[str, Any], column: str) -> list[Note]:
    """What a snapshot's periods without one leave empty: every moving average of it that
    has no window of periods all taken, else that its periods without one are empty."""
    total, days = int(float(side["sdn"] or 0)), int(float(side[column] or 0))
    if days >= total:
        return []
    read = {
        "table": taken.table,
        "start": str(side["sdf"])[:10],
        "end": str(side["sdl"])[:10],
        "all": note(f"periods.{taken.grain}", n=total),
        "taken": note(f"periods.{taken.grain}", n=days),
    }
    empty = [
        note(
            "empty.snapshot_average",
            measure=label,
            window=note(f"periods.{taken.grain}", n=periods),
            **read,
        )
        for at, label, periods in taken.averages
        if all(row[at] is None for row in own)
    ]
    return empty or [note("empty.snapshot_days", **read)]


def said_of(taken: Sequence[Taken], own: list[list[Any]], side: dict[str, Any]) -> list[Note]:
    """What every snapshot read along its days says, from one row's carried counts."""
    return [n for j, t in enumerate(taken) for n in not_taken(t, own, side, f"sd{j}")]
