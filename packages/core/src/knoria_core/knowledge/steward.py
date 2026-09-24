"""The knowledge steward: a conversation that turns what a person says into knowledge.

A person says how something should be read ("이탈 유저는 CHURN이면서 표준 유저이고
제외 유저가 아니다"). The steward does not write that down as said: it reads what the
knowledge already holds (a rule may already apply to every figure, a metric may already
say it another way), checks the words against the data (a condition that counts no one
is a question, not a fact), says what it found, and when the person agrees proposes the
smallest set of changes. The changes are checked like any edit and wait for review;
nothing here changes the knowledge.

The model has three tools: look something up, measure it, propose changes.
"""

import json
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from knoria_core.analysis.athena import QueryFailed, QueryResult
from knoria_core.knowledge.edit import Change, EditError, apply_changes
from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query.compile import CompileError, compile_spec
from knoria_core.query.intent import catalog
from knoria_core.query.spec import Condition, Dimension, Measure, Period, QuerySpec

MAX_ROUNDS = 8
MAX_ROWS = 20

SYSTEM = """You are the steward of this project's knowledge: the tables, their columns and
code values, metrics, rules that leave rows out of every figure, words its people defined
(terms) and concepts. People come to you to correct or add to it, in Korean.

How you work:
- First read what the knowledge already says about what they mention, with `look_up`. Say
  when something they ask for is already there (for example an exclusion that already
  applies to every figure of the table) or conflicts with something that is.
- When they name columns, values or a condition, check it against the data with `measure`
  before agreeing: count the rows, see which values a column holds, compare with and
  without a condition. A condition that counts no one, or values that do not exist, is a
  question to ask, not a fact to record. Say what you measured and the numbers.
- Ask when it is unclear what they mean or which of several readings they want. Keep to
  one or two questions at a time.
- When you and the person agree, call `propose` with the smallest set of changes that
  says it: prefer updating an existing metric or term over adding a near-duplicate; a
  word people use goes in a term that refers to the table, columns and values; a figure
  goes in a metric. Only name tables, columns and values that exist. Then say in one or
  two sentences what the proposal does. Proposing changes nothing: the person accepts it,
  and an editor applies it.
- Answer in Korean, briefly and plainly. Use the labels people see (결제금액), with the
  column in parentheses when it helps (payment_amount). Do not show SQL unless asked.
"""


class LookUp(BaseModel):
    kind: str = Field(description="table | metric | term | concept | code_list")
    id: str = Field(
        description="database.table, a metric id, a term, a concept name, or a code list id"
    )


class MeasureInput(BaseModel):
    """What to count, in the terms of the query path: measures, groupings, conditions."""

    measures: list[Measure] = Field(min_length=1)
    dimensions: list[Dimension] = []
    filters: list[Condition] = []
    period: Period | None = None


class Proposal(BaseModel):
    summary: str = Field(description="한국어 한두 문장: 이 변경이 무엇을 하는지")
    changes: list[Change] = Field(min_length=1)


class Check(BaseModel):
    """A measurement the steward made, for the person to see."""

    label: str
    sql: str = ""
    columns: list[str] = []
    rows: list[list[str | None]] = []
    error: str = ""


class StewardTurn(BaseModel):
    """What one turn of the conversation produced."""

    text: str
    checks: list[Check] = []
    proposal: Proposal | None = None
    # The model's side of the turn, to continue from next time.
    transcript: list[dict[str, Any]]
    tokens: dict[str, int] = {}


def _tool(name: str, description: str, model: type[BaseModel]) -> dict[str, Any]:
    schema = model.model_json_schema()
    schema.pop("title", None)
    return {"toolSpec": {"name": name, "description": description, "inputSchema": {"json": schema}}}


TOOLS = [
    _tool("look_up", "Read what the knowledge holds about one thing, in full.", LookUp),
    _tool(
        "measure",
        "Run a measurement over the data through the query compiler: a published metric "
        "or an ad-hoc aggregate, optionally grouped and filtered. Rules that leave rows out "
        "of a table's figures apply as they do for every answer. Returns up to 20 rows.",
        MeasureInput,
    ),
    _tool(
        "propose",
        "Propose changes to the knowledge once the person agrees. For term.add, leave "
        "source, added_by and added_at empty: they are filled in.",
        Proposal,
    ),
]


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
    return {"error": f"알 수 없는 종류 {kind}"}


def measure(
    snapshot: KnowledgeSnapshot, request: MeasureInput, run_sql: Callable[[str, str], QueryResult]
) -> Check:
    spec = QuerySpec(
        answerable=True,
        measures=request.measures,
        dimensions=request.dimensions,
        filters=request.filters,
        period=request.period,
    )
    label = " · ".join(m.label for m in request.measures)
    try:
        compiled = compile_spec(snapshot, spec)
    except CompileError as error:
        return Check(label=label, error=str(error))
    try:
        result = run_sql(compiled.base_table, compiled.sql)
    except QueryFailed as error:
        return Check(label=label, sql=compiled.sql, error=str(error))
    # The compiler names output columns d0.., m0..; the person sees what they were called.
    named = [d.label for d in request.dimensions] + [m.label for m in request.measures]
    return Check(
        label=label,
        sql=compiled.sql,
        columns=named if len(named) == len(result.columns) else result.columns,
        rows=[[None if v is None else str(v) for v in row] for row in result.rows[:MAX_ROWS]],
    )


def _stamped(raw: dict[str, Any], author: str, source: str) -> dict[str, Any]:
    """A term the model proposes is the person's, taught in this conversation."""
    changes = []
    for change in raw.get("changes", []):
        if isinstance(change, dict) and change.get("kind") == "term.add":
            term = dict(change.get("term") or {})
            term.update(source=source, added_by=author, added_at=datetime.now(UTC).isoformat())
            change = {**change, "term": term}
        changes.append(change)
    return {**raw, "changes": changes}


def context_of(snapshot: KnowledgeSnapshot, today: date) -> list[dict[str, Any]]:
    """The knowledge as the steward starts from it: the catalog, every metric's
    definition, and what is left out of each table's figures. Cached per version."""
    definitions = [
        {
            "id": m.id,
            "aggregation": m.aggregation,
            "target": m.target_column,
            "filters": [f.model_dump(mode="json") for f in m.filters],
            "time": m.time_column,
        }
        for m in snapshot.metrics
        if m.status == "valid"
    ]
    exclusions = {
        t.id: {c.name: c.excludes_rows_when for c in t.columns if c.excludes_rows_when}
        for t in snapshot.tables
        if any(c.excludes_rows_when for c in t.columns)
    }
    knowledge = {
        **catalog(snapshot),
        "metric_definitions": definitions,
        "excluded_from_every_figure": exclusions,
    }
    return [
        {"text": SYSTEM},
        {"text": "KNOWLEDGE " + json.dumps(knowledge, ensure_ascii=False)},
        {"cachePoint": {"type": "default"}},
        {"text": f"오늘은 {today.isoformat()}입니다. 지식 버전 v{snapshot.version}."},
    ]


def converse(
    snapshot: KnowledgeSnapshot,
    transcript: list[dict[str, Any]],
    message: str,
    *,
    client: Any,
    model_id: str,
    run_sql: Callable[[str, str], QueryResult],
    today: date,
    author: str,
    source: str,
) -> StewardTurn:
    """One turn: the person's `message` after the conversation so far, answered with
    whatever looking up and measuring it takes."""
    messages = [*transcript, {"role": "user", "content": [{"text": message}]}]
    system = context_of(snapshot, today)
    checks: list[Check] = []
    proposal: Proposal | None = None
    tokens = {"input": 0, "cached": 0, "output": 0}
    for _ in range(MAX_ROUNDS):
        response = client.converse(
            modelId=model_id,
            system=system,
            messages=messages,
            toolConfig={"tools": TOOLS},
            inferenceConfig={"maxTokens": 4000},
        )
        usage = response.get("usage", {})
        tokens["input"] += usage.get("inputTokens", 0)
        tokens["cached"] += usage.get("cacheReadInputTokens", 0)
        tokens["output"] += usage.get("outputTokens", 0)
        reply = response["output"]["message"]
        messages.append(reply)
        uses = [b["toolUse"] for b in reply["content"] if "toolUse" in b]
        if response.get("stopReason") != "tool_use" or not uses:
            text = "\n".join(b["text"] for b in reply["content"] if "text" in b).strip()
            return StewardTurn(
                text=text,
                checks=checks,
                proposal=proposal,
                transcript=messages,
                tokens=tokens,
            )
        results = []
        for use in uses:
            content, failed = _run_tool(use, snapshot, run_sql, author, source)
            if isinstance(content, Check):
                checks.append(content)
                failed = bool(content.error)
                content = content.model_dump(exclude={"label"})
            if isinstance(content, Proposal):
                proposal = content
                content = {"ok": "제안을 기록했습니다. 사람이 받아들이면 대기 변경이 됩니다."}
            results.append(
                {
                    "toolResult": {
                        "toolUseId": use["toolUseId"],
                        "content": [{"json": content}],
                        **({"status": "error"} if failed else {}),
                    }
                }
            )
        # Every result of one reply goes back in one message.
        messages.append({"role": "user", "content": results})
    return StewardTurn(
        text="확인할 것이 많아 여기서 멈췄습니다. 무엇을 먼저 볼지 알려 주세요.",
        checks=checks,
        proposal=proposal,
        transcript=messages,
        tokens=tokens,
    )


def _run_tool(
    use: dict[str, Any],
    snapshot: KnowledgeSnapshot,
    run_sql: Callable[[str, str], QueryResult],
    author: str,
    source: str,
) -> tuple[Any, bool]:
    """A tool's result and whether it failed; a failure goes back for the model to fix."""
    name, raw = use["name"], use.get("input") or {}
    try:
        if name == "look_up":
            found = look_up(snapshot, LookUp.model_validate(raw))
            return found, "error" in found
        if name == "measure":
            return measure(snapshot, MeasureInput.model_validate(raw), run_sql), False
        if name == "propose":
            proposal = Proposal.model_validate(_stamped(raw, author, source))
            apply_changes(snapshot, proposal.changes)  # checked like any edit
            return proposal, False
    except (ValidationError, EditError) as error:
        return {"error": str(error)[:2000]}, True
    return {"error": f"알 수 없는 도구 {name}"}, True
