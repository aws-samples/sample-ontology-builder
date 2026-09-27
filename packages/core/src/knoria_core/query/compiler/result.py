"""What compiling a QuerySpec gives, or why it cannot."""

from dataclasses import dataclass, field

from knoria_core.knowledge.sql import LiteralError, NoValueError
from knoria_core.query.notes import Note, note

# The columns after an answer's own when it reads periods back (post.py): the first three
# groups those periods alone hold, by name, and how many they are.
LOOKBACK_ONLY = ["lb0", "lb1", "lb2", "lbn"]


class CompileError(ValueError):
    """The spec cannot be compiled; the message says why, for the user."""


def refused_value(error: LiteralError) -> CompileError:
    """A condition's value that cannot be compared: sent back, not run."""
    if isinstance(error, NoValueError):
        return CompileError(f"조건에 값이 없습니다(빈 목록): {error}. 값을 하나 이상 주세요.")
    return CompileError(f"조건 값이 컬럼의 타입에 맞지 않습니다: {error}")


@dataclass
class Compiled:
    sql: str
    base_table: str
    notes: list[Note] = field(default_factory=list)
    # Output column -> code domain id, so results can carry names next to codes.
    code_columns: dict[str, str] = field(default_factory=dict)
    # Output column -> name column selected beside it (as `<column>_name`).
    name_columns: dict[str, str] = field(default_factory=dict)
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


def answer_rows(compiled: Compiled, rows: list[list]) -> tuple[list[list], list[Note]]:
    """The answer's own rows, and what the columns after them say: the groups left out
    because only the periods read back hold them, and when to start to see them."""
    if not compiled.lookback_only:
        return rows, []
    width = len(LOOKBACK_ONLY)
    own = [list(row[:-width]) for row in rows]
    if not rows:
        return own, []
    *first, many = rows[0][-width:]
    count = int(float(many or 0))
    named = [str(v) for v in first if v is not None]
    if not count or not named:
        return own, []
    code = "groups.lookback_only" if count <= len(named) else "groups.lookback_only_more"
    return own, [note(code, names=", ".join(named), n=count, start=compiled.lookback_only)]
