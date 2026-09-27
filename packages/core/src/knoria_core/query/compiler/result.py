"""What compiling a QuerySpec gives, or why it cannot."""

from dataclasses import dataclass, field

from knoria_core.knowledge.sql import LiteralError, NoValueError
from knoria_core.query.notes import Note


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
