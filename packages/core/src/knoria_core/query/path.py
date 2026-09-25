"""What each path that answers a question gives back, and how the question went
through them: the QuerySpec first, then Ontop, then SQL the model writes."""

from collections.abc import Callable
from dataclasses import dataclass

from pydantic import BaseModel

from knoria_core.knowledge.model import KnowledgeSnapshot


class PathAnswer(BaseModel):
    status: str  # answered | not_answerable | failed
    sql: str = ""
    # What the path wrote before the SQL, when it is not the SQL (Ontop's SPARQL).
    source: str = ""
    columns: list[str] = []
    rows: list[list[str | None]] = []
    notes: list[str] = []
    message: str = ""
    tokens: dict[str, int] = {}
    scanned_bytes: int = 0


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


@dataclass(frozen=True)
class Path:
    """A later path: `run(question, snapshot)`, over what its person may see."""

    engine: str
    run: Callable[[str, KnowledgeSnapshot], PathAnswer]
