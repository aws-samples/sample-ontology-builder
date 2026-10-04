"""What compiling a QuerySpec gives, or why it cannot."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from knoria_core.knowledge.sql import LiteralError, ManyValuesError, NoValueError
from knoria_core.query import refusals
from knoria_core.query.notes import Note, compared_unknown, note

# The columns after an answer's own when it reads periods back (post.py): the first three
# groups those periods alone hold, by name, and how many they are.
LOOKBACK_ONLY = ["lb0", "lb1", "lb2", "lbn"]
# After those, when a snapshot is read along its days over a calendar: how many of the
# calendar's periods each was taken in (sd0..), how many periods there are, the first and
# the last.
PERIODS_READ = ["sdn", "sdf", "sdl"]
# Last, when groups are compared: how many groups had a compared figure of no value known,
# compared with nothing (ruled 2026-10-03).
COMPARED_UNKNOWN = "cmpu"


class CompileError(ValueError):
    """The spec cannot be compiled: a code of query/refusals.py and its values. Said as
    "[code] text", to the person and to a model's retry; `text` the words alone."""

    def __init__(self, code: str, **params: Any) -> None:
        if code not in refusals.KO:
            raise ValueError(f"unknown refusal {code!r}")
        self.code = code
        self.params = params
        self.text = refusals.KO[code].format(**params)
        super().__init__(f"[{code}] {self.text}")


class AmbiguousPath(CompileError):
    """Two chains of joins lead to a table and nothing measured tells them apart: the
    table is reached, but which way is the spec's to say."""


def refused_value(error: LiteralError) -> CompileError:
    """A condition's value that cannot be compared: sent back, not run."""
    if isinstance(error, NoValueError):
        return CompileError("filter.literal_empty", said=str(error))
    if isinstance(error, ManyValuesError):
        return CompileError("filter.literal_many", said=str(error))
    return CompileError("filter.literal_type", said=str(error))


@dataclass
class Taken:
    """A snapshot read along its days over a calendar (post.py), and the moving averages of
    it: (their column among the answer's own, label, periods)."""

    table: str
    grain: str
    averages: list[tuple[int, str, int]] = field(default_factory=list)


@dataclass
class Point:
    """A date picked among another table's rows (a window's anchor, an end of a between):
    `sql` counts whether any row its conditions and rules keep holds it (0 or 1), run on
    `table`'s source; `said` is why the answer cannot be computed when none does
    (point.none). `checked_sql`: the same without the rules the person may not see."""

    table: str
    sql: str
    said: Note
    checked_sql: str = ""


@dataclass
class Compiled:
    sql: str
    base_table: str
    notes: list[Note] = field(default_factory=list)
    # Output column -> code domain id, so results can carry names next to codes.
    code_columns: dict[str, str] = field(default_factory=dict)
    # Output column -> name column selected beside it (as `<column>_name`).
    name_columns: dict[str, str] = field(default_factory=dict)
    # 정의 표 id.per_group: a breakdown by who its rows are shows, beside its value, which
    # identifier it is (d{i}_kind), d{i} -> the other identifier.
    kind_columns: dict[str, str] = field(default_factory=dict)
    # The same query without the row rules the person may not see (empty: none are):
    # what their scope is checked against, the rules being the compiler's own.
    checked_sql: str = ""
    # The columns' names, for a query whose rows are not the spec's breakdown and
    # measures (a funnel's steps): the answer shows them as they are.
    labels: list[str] = field(default_factory=list)
    # A time series longer than an answer keeps its newest periods: a cut one says so.
    newest_kept: bool = False
    # The first period read back, when the rows carry the groups only those periods hold
    # (LOOKBACK_ONLY after the answer's columns).
    lookback_only: str = ""
    # The snapshots read along their days over a calendar, how many periods each was taken
    # in carried after the answer's columns (sd0.., PERIODS_READ).
    taken: list[Taken] = field(default_factory=list)
    # The dates picked among other tables' rows the query reads, each with its check.
    points: list[Point] = field(default_factory=list)
    # The measures compares read, by label, when groups are compared: how many groups were
    # not compared is carried last (COMPARED_UNKNOWN).
    compared: list[str] = field(default_factory=list)


def distinct_points(points: Iterable[Point]) -> list[Point]:
    """Each date picked once, however many parts of a query read it."""
    found: list[Point] = []
    for p in points:
        if not any((p.table, p.said) == (q.table, q.said) for q in found):
            found.append(p)
    return found


def carried(compiled: Compiled) -> list[str]:
    """The columns after the answer's own, which say something beside it."""
    taken = [f"sd{j}" for j in range(len(compiled.taken))]
    return [
        *(LOOKBACK_ONLY if compiled.lookback_only else []),
        *([*taken, *PERIODS_READ] if taken else []),
        *([COMPARED_UNKNOWN] if compiled.compared else []),
    ]


def answer_rows(compiled: Compiled, rows: list[list]) -> tuple[list[list], list[Note]]:
    """The answer's own rows, and what the columns after them say: the groups left out
    because only the periods read back hold them, and when to start to see them; the
    periods a snapshot read along its days was not taken in."""
    width = len(carried(compiled))
    if not width:
        return rows, []
    own = [list(row[:-width]) for row in rows]
    if not rows:
        return own, compared_unknown(compiled.compared, None)
    side = dict(zip(carried(compiled), rows[0][-width:], strict=True))
    said: list[Note] = []
    if compiled.lookback_only:
        count = int(float(side["lbn"] or 0))
        named = [str(side[c]) for c in LOOKBACK_ONLY[:-1] if side[c] is not None]
        if count and named:
            code = "groups.lookback_only" if count <= len(named) else "groups.lookback_only_more"
            said.append(note(code, names=", ".join(named), n=count, start=compiled.lookback_only))
    for j, taken in enumerate(compiled.taken):
        said += _not_taken(taken, own, side, f"sd{j}")
    if compiled.compared:
        said += compared_unknown(compiled.compared, side[COMPARED_UNKNOWN])
    return own, said


def _not_taken(taken: Taken, own: list[list], side: dict, column: str) -> list[Note]:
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
