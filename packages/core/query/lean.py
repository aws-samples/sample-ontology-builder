"""Later paths asked for less (settings.lean_paths; off until it is measured).

A question the QuerySpec does not answer is asked of every later path, and one its linked
tables did not answer is asked of all of them once more, over twice the tables. Three
parts of that are spent for nothing, and the code can tell before they are, each by what
it holds itself, never by a path's words:

- Ontop asked for a value SPARQL does not have (a list, an object, values joined in an
  order: asked_outputs.unwritten_forms). It is refused once its SPARQL is written; here it
  is not asked, and why is said all the same (`askable`).
- Every path asked again over wider tables when what none of them had was a way to
  compute, the data all there. More tables may still add a simpler way to the same figure:
  a metric defined for it, a table that holds it counted. A simple way is the QuerySpec's
  to say, so it alone is asked again (replanning.Repair.simpler), and what it says is
  taken only when it reads something the first asking did not show it (`simpler`).
- The whole question asked again so that SQL that did not run is written once more (a
  production question of 2026-12-03: 69 s, then 85 s that ended in SQL over the same
  three tables). The SQL alone is written again instead, told what the engine said, while
  the engine says something it had not said before (`fresh`).

For the second, a path that writes its own query records why it refuses by kind, as the
QuerySpec does (QuerySpec.refused_for, lacks). And each is told to call its tool for the
query, not held to the tool's schema as it writes (chosen_call). Both only where this is
on: off, every request is what it was."""

import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, Field

from core.query.asked_outputs import (
    UNWRITTEN_FORM,
    AskedOutput,
    unwritten_forms,
    unwritten_said,
)
from core.query.execution_trace import mark
from core.query.path import Fallthrough, Path

# How many writings a SQL that does not run is given: the first and one more, and where
# lean, one after that when the engine said something new of the second.
WRITINGS = 2
WRITINGS_LEAN = 3


class RefusedFields(BaseModel):
    """Why a path that writes its own query refuses, by kind (in its tool only when lean)."""

    refused_for: Literal["", "data", "shape"] = Field(
        default="",
        description=(
            "answerable이 false이고 undefined가 비어 있을 때 그 이유의 종류: data=질문에 필요한 "
            "값·테이블·조인이 보이는 카탈로그(어휘)에 없음, shape=필요한 값은 모두 보이지만 이 "
            "질의 언어로는 그 계산을 쓸 수 없음. 그 밖에는 비움"
        ),
    )
    lacks: list[str] = Field(
        default=[],
        description=(
            "refused_for=data일 때 보이지 않는 것마다 하나씩, 카탈로그가 부를 이름으로: "
            "table.column, 또는 TABLES에 이름만 있고 자세히 보이지 않는 테이블의 이름. 그 밖에는 "
            "비움"
        ),
    )


def with_refused_fields(tool: dict[str, Any]) -> dict[str, Any]:
    """A writer's tool (its toolSpec) with why it refuses, by kind. A copy."""
    spec = tool["toolSpec"]
    schema = dict(spec["inputSchema"]["json"])
    fields = RefusedFields.model_json_schema()
    schema["properties"] = {**schema.get("properties", {}), **fields["properties"]}
    return {"toolSpec": {**spec, "inputSchema": {"json": schema}}}


@dataclass(frozen=True)
class Lean:
    """That a later path is asked lean, and the moment (time.monotonic) past which its SQL
    is not written a third time (None: no such moment)."""

    until: float | None = None

    def in_time(self) -> bool:
        return self.until is None or time.monotonic() < self.until


def askable(
    later: Sequence[Path], outputs: Sequence[AskedOutput]
) -> tuple[list[Path], list[Fallthrough]]:
    """The later paths that can show what the question asks to be shown (`outputs`, as the
    QuerySpec recorded them), and why each of the others is not asked."""
    forms = unwritten_forms(outputs)
    if not forms:
        return list(later), []
    unasked = [p for p in later if p.engine == "ontop"]
    for path in unasked:
        mark("path.unasked", path=path.engine, why=UNWRITTEN_FORM)
    return [p for p in later if p.engine != "ontop"], [
        Fallthrough(
            engine=p.engine,
            kind="not_answerable",
            code=UNWRITTEN_FORM,
            reason=unwritten_said(forms),
        )
        for p in unasked
    ]


# Where in the SQL an engine's words point: of two SQLs failing the same way it differs.
_PLACE = re.compile(r"\bline \d+:\d+:?\s*")


def fresh(heard: list[str], error: str) -> bool:
    """Whether the engine's words of a SQL that did not run (`error`) are ones it had not
    said of this question's SQL before (`heard`, which they are added to)."""
    said = " ".join(_PLACE.sub("", error).split())
    if said in heard:
        return False
    heard.append(said)
    return True


def table_missing(failure: Fallthrough) -> bool:
    """Whether a path that did not answer says, by kind, that what it was shown lacks
    something the question needs. The QuerySpec says it by its kind of refusal. A later
    path does unless it names the computation, or wrote its query and the code refused it
    (its code): neither is short of a table."""
    if failure.kind != "not_answerable":
        return False
    if failure.engine == "queryspec":
        return True
    return failure.refused_for != "shape" and not failure.code


def not_written(failure: Fallthrough) -> bool:
    """Whether a path says the data is all there and the computation is what it cannot say."""
    if failure.engine == "queryspec":
        return failure.kind == "shape"
    return failure.refused_for == "shape" or failure.code == UNWRITTEN_FORM
