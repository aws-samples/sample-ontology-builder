"""What each path that answers a question gives back, and how the question went
through them: the QuerySpec first, then Ontop, then SQL the model writes."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Self

from pydantic import BaseModel, model_validator

from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query.read import Read


class PathAnswer(BaseModel):
    status: str  # answered | not_answerable | failed
    sql: str = ""
    # What the path wrote before the SQL, when it is not the SQL (Ontop's SPARQL).
    source: str = ""
    columns: list[str] = []
    # Each column's type as the engine said it (QueryResult.types); "" at a position: that
    # column's not known; empty: none known. The screen shows what is not known as text.
    column_types: list[str] = []
    rows: list[list[str | None]] = []
    notes: list[str] = []
    message: str = ""
    tokens: dict[str, int] = {}
    scanned_bytes: int = 0
    # What it read (read.py), when it answered; None: not recorded.
    read: Read | None = None

    @model_validator(mode="after")
    def _types_parallel(self) -> Self:
        parallel_types(self.columns, self.column_types)
        return self


def parallel_types(columns: list[str], column_types: list[str]) -> None:
    """Column types are not known (none) or one for each column, in its place: a list of
    another length would say a column's type of another column."""
    if column_types and len(column_types) != len(columns):
        raise ValueError(f"column_types has {len(column_types)} types for {len(columns)} columns")


def types_for(columns: list[str], types: tuple[str, ...] | list[str]) -> list[str]:
    """The engine's types of a result's columns, as they are: none when it said none, or
    not one for each column."""
    return list(types) if len(types) == len(columns) else []


class Fallthrough(BaseModel):
    """A path that did not answer, and why: what the QuerySpec should learn next."""

    engine: str  # queryspec | ontop | direct
    # The kind of reason, to group by: a shape the spec cannot say, a compile or run
    # failure, figures that came back empty, a path that said it cannot answer.
    kind: str
    reason: str
    # The shape the model named when the spec could not say it.
    shape: str = ""
    sql: str = ""
    # A doubt's difference (query/review.py), the question's words for it and, for a
    # condition, the column it is on: what the answer's gate reads of a doubt.
    difference: str = ""
    stated: str = ""
    column: str = ""


@dataclass(frozen=True)
class Path:
    """A later path: `run(question, snapshot)`, over what its person may see."""

    engine: str
    run: Callable[[str, KnowledgeSnapshot], PathAnswer]
