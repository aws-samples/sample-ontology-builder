"""The knowledge steward: a conversation that grows the knowledge.

A person says how something should be read ("이탈 유저는 CHURN이면서 표준 유저이고
제외 유저가 아니다"). The steward does not write that down as said: it reads what the
knowledge already holds (a rule may already apply to every figure, a metric may already
say it another way), checks the words against the data (a condition that counts no one
is a question, not a fact), says what it found, and when the person agrees proposes the
smallest set of changes. It sees what documents said and what waits for review too,
so it can point to a waiting change, combine several, or withdraw a duplicate. The
changes are checked like any edit; nothing here changes the knowledge until a person
applies them.

This module holds what does not depend on where the steward runs: its instructions, the
knowledge it starts from, and looking up, measuring and proposing over a snapshot.
"""

import json
import logging
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any

from pydantic import BaseModel, Field, model_validator

from core.analysis.athena import QueryFailed, QueryResult
from core.knowledge.edit import ModelChange
from core.knowledge.model import KnowledgeSnapshot
from core.prompts import text
from core.query.intent import catalog
from core.query.plan import PlanBug, PlanRefusal, answer_rows, compile_plan
from core.query.spec import Condition, ConditionTree, Dimension, Measure, Period, QuerySpec
from core.untrusted import BLOCK

log = logging.getLogger(__name__)

MAX_ROWS = 20


def system() -> str:
    return text("knowledge/steward/system")


class LookUp(BaseModel):
    kind: str = Field(
        description="table | metric | term | concept | code_list | code_set | document | change"
    )
    id: str = Field(
        description="database.table, a metric id, a term, a concept name, a code list id, "
        "a code set id, a document id or a change set id"
    )


class MeasureInput(BaseModel):
    """What to count, in the terms of the query path: measures, groupings, conditions."""

    measures: list[Measure] = Field(min_length=1)
    dimensions: list[Dimension] = []
    filters: list[Condition] = []
    period: Period | None = None


class Proposal(BaseModel):
    summary: str = Field(
        description="One or two sentences in the response language explaining this change."
    )
    changes: list[ModelChange] = []
    applies: list[str] = Field(
        default=[], description="ids of waiting change sets to apply as they are, with it"
    )
    replaces: list[str] = Field(
        default=[], description="ids of waiting change sets this takes the place of (withdrawn)"
    )

    @model_validator(mode="after")
    def _does_something(self) -> Proposal:
        if not (self.changes or self.applies or self.replaces):
            raise ValueError("changes, applies or replaces must name something")
        if set(self.applies) & set(self.replaces):
            raise ValueError("a change set cannot be both applied and replaced")
        return self


class Choice(BaseModel):
    label: str = Field(description="짧은 선택지 (1~6 단어)")
    description: str = Field(default="", description="이 선택이 무엇을 뜻하는지 한 문장")


class Question(BaseModel):
    """Something the person decides: options to pick, or their own words."""

    question: str = Field(description="한국어 질문 한 문장")
    header: str = Field(default="", description="질문을 가리키는 짧은 이름 (12자 이내)")
    options: list[Choice] = Field(min_length=2, max_length=4)
    multiple: bool = Field(default=False, description="여러 개를 고를 수 있는지")


class Check(BaseModel):
    """A measurement the steward made, for the person to see."""

    label: str
    sql: str = ""
    columns: list[str] = []
    rows: list[list[str | None]] = []
    error: str = ""


def look_up(snapshot: KnowledgeSnapshot, request: LookUp) -> dict[str, Any]:
    """The full record of one thing, or what exists when it is not found."""
    kind, key = request.kind, request.id
    if kind == "table":
        for table in snapshot.tables:
            if table.id == key:
                return table.model_dump(mode="json")
        return {"error": f"없는 테이블 {key}", "tables": [t.id for t in snapshot.tables]}
    if kind == "metric":
        for metric in snapshot.metrics:
            if metric.id == key:
                return metric.model_dump(mode="json")
        return {"error": f"없는 지표 {key}"}
    if kind == "term":
        for term in snapshot.terms:
            if term.term == key:
                return term.model_dump(mode="json")
        return {"error": f"없는 용어 {key}", "terms": [t.term for t in snapshot.terms]}
    if kind == "concept":
        for concept in snapshot.concepts:
            if concept.name == key:
                return concept.model_dump(mode="json")
        return {"error": f"없는 개념 {key}", "concepts": [c.name for c in snapshot.concepts]}
    if kind == "code_list":
        for domain in snapshot.code_domains:
            if domain.id == key:
                return domain.model_dump(mode="json")
        return {"error": f"없는 코드 목록 {key}"}
    if kind == "code_set":
        for code_set in snapshot.code_sets:
            if code_set.id == key:
                return code_set.model_dump(mode="json")
        return {"error": f"없는 코드 묶음 {key}", "code_sets": [s.id for s in snapshot.code_sets]}
    return {"error": f"알 수 없는 종류 {kind}"}


def measure(
    snapshot: KnowledgeSnapshot, request: MeasureInput, run_sql: Callable[[str, str], QueryResult]
) -> Check:
    spec = QuerySpec(
        answerable=True,
        measures=request.measures,
        dimensions=request.dimensions,
        filters=list[Condition | ConditionTree](request.filters),
        period=request.period,
    )
    label = " · ".join(m.label for m in request.measures)
    try:
        compiled = compile_plan(snapshot, spec)
    except PlanRefusal as error:
        return Check(label=label, error=f"[{error.code}] {error.text}")
    except PlanBug as error:
        log.error("steward: the plan's mistake on a measurement: %s", error)
        return Check(label=label, error=f"[{error.code}] {error.text}")
    try:
        from core.query.row_policy import certified_sql

        result = run_sql(
            compiled.base_table, certified_sql(snapshot, compiled.sql, compiled.base_table)
        )
    except QueryFailed as error:
        return Check(label=label, sql=compiled.sql, error=str(error))
    own, _ = answer_rows(compiled, result.rows)
    side = len(compiled.carried)
    columns = result.columns[: len(result.columns) - side]
    # The compiler names output columns d0.., m0..; the person sees what they were called.
    named = [d.label for d in request.dimensions] + [m.label for m in request.measures]
    return Check(
        label=label,
        sql=compiled.sql,
        columns=named if len(named) == len(columns) else columns,
        rows=[[None if v is None else str(v) for v in row] for row in own[:MAX_ROWS]],
    )


def stamped(raw: dict[str, Any], author: str, source: str) -> dict[str, Any]:
    """A term the model proposes is the person's, taught in this conversation."""
    changes = []
    for change in raw.get("changes", []):
        if isinstance(change, dict) and change.get("kind") == "term.add":
            term = dict(change.get("term") or {})
            term.update(source=source, added_by=author, added_at=datetime.now(UTC).isoformat())
            change = {**change, "term": term}
        changes.append(change)
    return {**raw, "changes": changes}


def context_of(
    snapshot: KnowledgeSnapshot, today: date, response_language: str | None = None
) -> list[dict[str, Any]]:
    """The knowledge as the steward starts from it: the catalog, every metric's
    definition, and what is left out of each table's figures. Cached per version. Past
    the target it is cut as a question's catalog is (trim.fit); past the model's budget
    it is not sent (ContextTooLarge)."""
    from core.query import context, trim

    def render(shown: KnowledgeSnapshot, taken: frozenset[str]) -> str:
        definitions = [
            {
                "id": m.id,
                "aggregation": m.aggregation,
                "target": m.target_column,
                "filters": [f.model_dump(mode="json") for f in m.filters],
                "time": m.time_column,
                **(
                    {
                        "display_words": {
                            "language": response_language,
                            "label": form.label,
                            "synonyms": form.synonyms,
                        }
                    }
                    if response_language and (form := m.i18n.get(response_language))
                    else {}
                ),
            }
            for m in shown.metrics
            if m.status == "valid"
        ]
        exclusions = {
            t.id: {c.name: c.excludes_rows_when for c in t.columns if c.excludes_rows_when}
            for t in shown.tables
            if any(c.excludes_rows_when for c in t.columns)
        }
        knowledge = {
            **catalog(shown, alike_grouped="alike" in taken),
            "base_language": snapshot.base_language,
            "metric_definitions": definitions,
            "excluded_from_every_figure": exclusions,
        }
        return "KNOWLEDGE " + json.dumps(knowledge, ensure_ascii=False)

    around = system() + BLOCK["text"]
    text = trim.fit("steward", snapshot, render, around).text
    tokens = context.estimated_tokens(around + text)
    if tokens > context.CONTEXT_BUDGET:
        raise context.ContextTooLarge("steward", tokens, context.CONTEXT_BUDGET)
    return [
        {"text": system()},
        BLOCK,
        {"text": text},
        {"cachePoint": {"type": "default"}},
        {"text": f"오늘은 {today.isoformat()}입니다. 지식 버전 v{snapshot.version}."},
    ]
