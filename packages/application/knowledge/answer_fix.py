"""Fixing the knowledge from an answer (BRIEF U5): the person says what kind of thing is
wrong, and Claude fills the form of that kind from the answer's question, its QuerySpec
and the knowledge it used. What it fills is only chosen, never made up: each item it
names is one of the candidates it is shown, by its key (m1, t1, w1, k1), read back here
to the id. A choice outside them is dropped, so the form is left for the person.

The result is the changes of an ordinary change set, reviewed with their impact like any
edit (knoria_api/knowledge_impact `focus`: the question fixed from is read first)."""

import json
import logging
import re
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from application.questions.question_store import Question
from core import prompts
from core.analysis.interpret import Filter, FilterOp
from core.bedrock import READING_ANSWER_TOKENS
from core.knowledge.edit import (
    Change,
    ConceptUpdate,
    EditError,
    MeaningLink,
    MetricUpdate,
    TermAdd,
    TermUpdate,
    apply_changes,
    minted,
)
from core.knowledge.model import KnowledgeSnapshot, Language, TableKnowledge, TermKnowledge, TermRef
from core.query.tooluse import decoded

log = logging.getLogger(__name__)

# The API asks the model (packages/adapters/tests/aws_sites.py).
RUNS_AS = {"draft_fix": ("api",)}

Kind = Literal["term", "synonym", "metric", "rule", "meaning"]
KINDS: tuple[Kind, ...] = ("term", "synonym", "metric", "rule", "meaning")
Aggregation = Literal[
    "sum", "count", "count_distinct", "avg", "min", "max", "median", "p90", "p95", "p99"
]
# Of each table shown: its columns, and of each column at most this many values seen.
SHOWN_VALUES = 20
# Metrics shown beside the answer's own: the others of the tables it read.
MORE_METRICS = 30
# Tables shown beside those the answer read: those joined to them, then those a column of
# which the person's words name (rating), at most this many.
MORE_TABLES = 12
TOOL = "record_fix"


class Candidates(BaseModel):
    """What Claude may choose from, by key, and the ids each key stands for."""

    metrics: dict[str, str] = {}  # m1 -> metric id
    tables: dict[str, str] = {}  # t1 -> table id
    terms: dict[str, str] = {}  # w1 -> term
    concepts: dict[str, str] = {}  # k1 -> concept name
    shown: dict[str, Any] = {}


class Fill(BaseModel):
    """Claude's choices: each a key it was shown, or words it reads from the question."""

    said: str = Field(
        default="",
        description="고치는 사람에게 한두 문장: 무엇을 채웠고 무엇을 확인할지, 질문의 언어로",
    )
    kind_instead: Kind | None = Field(
        default=None, description="이 종류로는 고칠 것이 없고 다른 종류가 맞을 때만: 그 종류"
    )
    metric: str = Field(default="", description="고칠 지표의 키(m1…)")
    aggregation: Aggregation | None = None
    table: str = Field(default="", description="컬럼이 있는 테이블의 키(t1…)")
    column: str = Field(default="", description="그 테이블의 컬럼 이름, 보여 준 것 중에서")
    op: FilterOp | None = None
    values: list[str] = Field(default=[], description="보여 준 값 중에서; 없으면 질문의 말 그대로")
    divide_by: str = Field(default="", description="분모 지표의 키(m1…)")
    target: str = Field(default="", description="다른 이름을 붙일 항목의 키(m1/w1/k1…)")
    words: list[str] = Field(default=[], description="같은 뜻의 다른 이름들")
    term: str = Field(default="", description="새 용어(질문에 나온 말)")
    meaning: str = Field(default="", description="용어의 뜻 한두 문장")
    items: list[str] = Field(default=[], description="같은 뜻으로 묶을 항목의 키들")
    name: str = Field(default="", description="묶음의 대표 이름")


class FixDraft(BaseModel):
    kind: Kind
    changes: list[Change] = []
    said: str = ""
    # Why what Claude filled was not kept: the knowledge refuses it (EditError's words).
    refused: str = ""
    # The kind Claude says fits instead, when this one has nothing to fix.
    suggested: Kind | None = None
    # What it had read of the documents (document:<id>, collection:<id>:<import>), whose words
    # its own may be in: sent back with them (ChangeInput.read_with).
    read_with: list[str] = []


def _tables_of(snapshot: KnowledgeSnapshot, question: Question) -> list[TableKnowledge]:
    """The tables the answer read: its metrics' and the tables its SQL names."""
    answer = question.answer
    ids: list[str] = []
    by_metric = {m.id: m.table for m in snapshot.metrics}
    for measure in answer.spec.measures if answer and answer.spec else []:
        if measure.metric in by_metric:
            ids.append(by_metric[measure.metric])
    sql = (answer.sql if answer else "").lower()
    for table in snapshot.tables:
        if f"{table.database}.{table.name}".lower() in sql:
            ids.append(table.id)
    known = {t.id: t for t in snapshot.tables}
    return [known[i] for i in dict.fromkeys(ids) if i in known]


def _more_tables(
    snapshot: KnowledgeSnapshot, read: list[TableKnowledge], note: str
) -> list[TableKnowledge]:
    """Tables beside those the answer read, for a fix whose column is elsewhere (a family
    film is one rated G or PG: the rating is the film's, the answer read its genre link):
    first those a column of which the person's words name, then those joined to the read
    ones, at most MORE_TABLES."""
    ids = {t.id for t in read}
    said = {w.casefold() for w in re.findall(r"[\w가-힣]+", note) if len(w) >= 3}
    named = [
        t
        for t in snapshot.tables
        if t.id not in ids
        and any(
            c.name.casefold() in said or (c.label and c.label.casefold() in said) for c in t.columns
        )
    ]
    joined = {
        other
        for j in snapshot.joins
        for one, other in ((j.child_table, j.parent_table), (j.parent_table, j.child_table))
        if one in ids and other not in ids
    }
    near = [t for t in snapshot.tables if t.id in joined and t not in named]
    return [*named, *near][:MORE_TABLES]


def candidates(snapshot: KnowledgeSnapshot, question: Question, note: str = "") -> Candidates:
    """The answer's metrics, then the other metrics of its tables; its tables with their
    columns and values seen, and the tables beside them a fix may need (_more_tables);
    the words and concepts that name them."""
    answer = question.answer
    tables = _tables_of(snapshot, question)
    read = {t.id for t in tables}
    tables += _more_tables(snapshot, tables, note)
    used = [m.metric for m in (answer.spec.measures if answer and answer.spec else []) if m.metric]
    metrics = [m for m in snapshot.metrics if m.id in used]
    metrics += [m for m in snapshot.metrics if m.table in read and m.id not in used][:MORE_METRICS]
    found = Candidates()
    for n, m in enumerate(metrics, 1):
        found.metrics[f"m{n}"] = m.id
    for n, t in enumerate(tables, 1):
        found.tables[f"t{n}"] = t.id
    shown_tables = {t.id for t in tables}
    terms = [
        w for w in snapshot.terms if not w.refers or any(r.table in shown_tables for r in w.refers)
    ]
    for n, w in enumerate(terms, 1):
        found.terms[f"w{n}"] = w.term
    concepts = [c for c in snapshot.concepts if any(b.table in shown_tables for b in c.bindings)]
    for n, c in enumerate(concepts, 1):
        found.concepts[f"k{n}"] = c.name
    key_of = {v: k for k, v in found.tables.items()}
    by_id = {m.id: m for m in metrics}
    found.shown = {
        "metrics": {
            k: {
                "label": by_id[i].label,
                "synonyms": by_id[i].synonyms,
                "aggregation": by_id[i].aggregation,
                "table": key_of.get(by_id[i].table, ""),
                "column": by_id[i].target_column,
                "filters": [f.model_dump() for f in by_id[i].filters],
                "used_by_answer": i in used,
            }
            for k, i in found.metrics.items()
        },
        "tables": {
            k: {
                "label": t.label or t.name,
                "columns": [
                    {
                        "name": c.name,
                        "label": c.label,
                        "type": c.type,
                        "role": c.role,
                        **({"values": c.values[:SHOWN_VALUES]} if c.values else {}),
                    }
                    for c in t.columns
                ],
            }
            for k, t in zip(found.tables, tables, strict=True)
        },
        "terms": {k: next(w.meaning for w in terms if w.term == v) for k, v in found.terms.items()},
        "concepts": {
            k: next(c.label for c in concepts if c.name == v) for k, v in found.concepts.items()
        },
    }
    return found


def _keyed(value: Any, keys: dict[str, str]) -> Any:
    """`value` with every id among the candidates written as its key (an id the model saw
    is one it could copy into a choice; a key is the only name it chooses by)."""
    if isinstance(value, str):
        return keys.get(value, value)
    if isinstance(value, list):
        return [_keyed(v, keys) for v in value]
    if isinstance(value, dict):
        return {k: _keyed(v, keys) for k, v in value.items()}
    return value


def _context(
    question: Question,
    found: Candidates,
    kind: Kind,
    note: str,
    base: str = "ko",
    screen: str | None = None,
) -> str:
    from core.knowledge.forms import question_language
    from core.query.asked_words import READER, reader_payload

    answer = question.answer
    keys = {i: k for k, i in [*found.metrics.items(), *found.tables.items()]}
    # Said to the person in the language they wrote the note in; with no note, the
    # screen's (else the question's).
    said = (
        question_language(note, base)
        if note.strip()
        else screen or question_language(question.question, base)
    )
    reading = READER.set(said)
    try:
        language = reader_payload()
    finally:
        READER.reset(reading)
    return json.dumps(
        {
            "kind": kind,
            "question": question.question,
            "note": note,
            **language,
            "answer": {
                "message": (answer.message if answer else "")[:2000],
                "spec": _keyed(answer.spec.model_dump(mode="json", exclude_none=True), keys)
                if answer and answer.spec
                else None,
                "columns": answer.columns if answer else [],
                "rows": (answer.rows[:5] if answer else []),
            },
            "candidates": found.shown,
        },
        ensure_ascii=False,
    )


def _column(snapshot: KnowledgeSnapshot, found: Candidates, fill: Fill) -> tuple[str, str]:
    """The table id and column the fill names, if both are among the candidates."""
    table_id = found.tables.get(fill.table, "")
    if not table_id or not fill.column:
        return "", ""
    table = snapshot.table(table_id)
    return (
        (table_id, fill.column) if any(c.name == fill.column for c in table.columns) else ("", "")
    )


def changes_of(
    snapshot: KnowledgeSnapshot, found: Candidates, kind: Kind, fill: Fill, now: Any, by: str
) -> list[Change]:
    """The changes `fill` means for `kind`, each id read back from its key; none when what
    it names is not among the candidates (the person fills the form)."""
    metric_id = found.metrics.get(fill.metric, "")
    metric = next((m for m in snapshot.metrics if m.id == metric_id), None)
    table_id, column = _column(snapshot, found, fill)
    if kind == "rule" and metric and column and fill.op:
        if table_id != metric.table:
            return []
        value: str | list[str] = (
            fill.values if fill.op in {"in", "not in"} else (fill.values[0] if fill.values else "")
        )
        condition = Filter(column=column, op=fill.op, value=value)
        return [MetricUpdate(metric=metric.id, filters=[*metric.filters, condition])]
    if kind == "metric" and metric:
        update: dict[str, Any] = {}
        if fill.aggregation and fill.aggregation != metric.aggregation:
            update["aggregation"] = fill.aggregation
        if column and table_id == metric.table and column != metric.target_column:
            update["target_column"] = column
        if fill.divide_by in found.metrics and found.metrics[fill.divide_by] != metric.id:
            update["divide_by"] = found.metrics[fill.divide_by]
        return [MetricUpdate(metric=metric.id, **update)] if update else []
    if kind == "term" and fill.term.strip() and fill.meaning.strip():
        refers = (
            [TermRef(table=table_id, column=column, values=fill.values)]
            if table_id and column
            else ([TermRef(table=table_id)] if table_id else [])
        )
        return [
            TermAdd(
                term=TermKnowledge(
                    term=fill.term.strip(),
                    meaning=fill.meaning.strip(),
                    refers=refers,
                    source="",
                    added_by="",
                    added_at=now,
                )
            )
        ]
    words = [w.strip() for w in fill.words if w.strip()]
    if kind == "synonym" and words:
        if fill.target in found.metrics:
            target = next(m for m in snapshot.metrics if m.id == found.metrics[fill.target])
            more = [w for w in words if w not in target.synonyms]
            return (
                [MetricUpdate(metric=target.id, synonyms=[*target.synonyms, *more])] if more else []
            )
        if fill.target in found.terms:
            word = next(w for w in snapshot.terms if w.term == found.terms[fill.target])
            more = [w for w in words if w not in word.synonyms]
            return [TermUpdate(term=word.term, synonyms=[*word.synonyms, *more])] if more else []
        if fill.target in found.concepts:
            concept = next(c for c in snapshot.concepts if c.name == found.concepts[fill.target])
            more = [w for w in words if w not in concept.synonyms]
            return (
                [ConceptUpdate(concept=concept.name, synonyms=[*concept.synonyms, *more])]
                if more
                else []
            )
        return []
    if kind == "meaning":
        metrics = [found.metrics[k] for k in fill.items if k in found.metrics]
        terms = [found.terms[k] for k in fill.items if k in found.terms]
        concepts = [found.concepts[k] for k in fill.items if k in found.concepts]
        if len(metrics) + len(terms) + len(concepts) < 2 or not fill.name.strip():
            return []
        return [
            MeaningLink(
                meaning="new",
                labels={_language(snapshot): fill.name.strip()},
                metrics=metrics,
                terms=terms,
                concepts=concepts,
                evidence=[fill.said.strip() or fill.name.strip()],
                decided_by=by,
                decided_at=now,
            )
        ]
    return []


def _language(snapshot: KnowledgeSnapshot) -> Language:
    said = snapshot.base_language
    return said if said in ("ko", "en", "ja") else "ko"  # type: ignore[return-value]


def system() -> str:
    return prompts.text("knowledge/fix/system")


def draft_fix(
    snapshot: KnowledgeSnapshot,
    question: Question,
    kind: Kind,
    note: str,
    client: Any,
    model_id: str,
    *,
    now: Any,
    by: str,
    language: str | None = None,
    read: list[str] | None = None,
) -> FixDraft:
    """The form of `kind` filled from the answer; empty changes when Claude chose nothing
    the knowledge holds (the person fills it). `read`: what the answer's conversation and the
    knowledge say of the documents (QuestionRunner.read_by)."""
    found = candidates(snapshot, question, note)
    schema = Fill.model_json_schema()
    schema.pop("title", None)
    response = client.converse(
        modelId=model_id,
        system=[{"text": system()}],
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "text": _context(
                            question, found, kind, note, snapshot.base_language, language
                        )
                    }
                ],
            }
        ],
        toolConfig={
            "tools": [
                {
                    "toolSpec": {
                        "name": TOOL,
                        "description": "Record how the form of this kind is filled.",
                        "inputSchema": {"json": schema},
                    }
                }
            ],
            "toolChoice": {"tool": {"name": TOOL}},
        },
        inferenceConfig={"maxTokens": READING_ANSWER_TOKENS},
    )
    blocks = response["output"]["message"]["content"]
    tool = next((b["toolUse"] for b in blocks if "toolUse" in b), None)
    try:
        fill = Fill.model_validate(decoded(tool["input"]) if tool else {})
    except ValidationError:
        log.warning("fix.fill_refused kind=%s", kind)
        return FixDraft(kind=kind)
    changes = changes_of(snapshot, found, kind, fill, now, by)
    try:
        # As the server will record it (a new meaning's id minted) when it is sent.
        apply_changes(snapshot, minted(snapshot, changes, by=by, at=now))
    except EditError as error:
        # Filled as the knowledge cannot take it: the person fills the form, told why.
        return FixDraft(
            kind=kind,
            said=fill.said.strip()[:400],
            refused=str(error)[:400],
            read_with=read or [],
        )
    instead = fill.kind_instead if fill.kind_instead != kind and not changes else None
    return FixDraft(
        kind=kind,
        changes=changes,
        said=fill.said.strip()[:400],
        suggested=instead,
        read_with=read or [],
    )
