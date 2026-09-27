"""What compiling a QuerySpec gives, or why it cannot."""

from dataclasses import dataclass, field

from knoria_core.query.notes import Note


class CompileError(ValueError):
    """The spec cannot be compiled; the message says why, for the user."""


class AmbiguousPath(CompileError):
    """Two chains of joins lead to a table and nothing measured tells them apart: the
    table is reached, but which way is the spec's to say."""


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
