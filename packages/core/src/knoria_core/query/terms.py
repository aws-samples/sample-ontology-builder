"""Turn a user's answer to a question back into a term of the project's knowledge."""

import json
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

from knoria_core.knowledge.model import KnowledgeSnapshot, TermKnowledge, TermRef
from knoria_core.query.intent import catalog
from knoria_core.query.spec import AssumedTerm, Clarification, Option


def ground(refs: list[TermRef], snapshot: KnowledgeSnapshot) -> list[TermRef]:
    """Only references to tables and columns the knowledge has: a term cannot invent one."""
    tables = {t.id: {c.name for c in t.columns} for t in snapshot.tables}
    kept = []
    for ref in refs:
        if ref.table is not None and ref.table not in tables:
            continue
        if ref.column is not None and (ref.table is None or ref.column not in tables[ref.table]):
            continue
        kept.append(ref)
    return kept


def grounded_options(clarification: Clarification, snapshot: KnowledgeSnapshot) -> Clarification:
    options = [
        option.model_copy(update={"refers": ground(option.refers, snapshot)})
        for option in clarification.options
    ]
    return clarification.model_copy(update={"options": options[:4]})


def term_from_assumption(
    assumed: AssumedTerm, snapshot: KnowledgeSnapshot, *, source: str, added_by: str
) -> TermKnowledge:
    return TermKnowledge(
        term=assumed.term,
        meaning=assumed.meaning,
        refers=ground(assumed.refers, snapshot),
        source=source,
        added_by=added_by,
        added_at=datetime.now(UTC),
    )


def term_from_option(
    clarification: Clarification, option: Option, *, source: str, added_by: str
) -> TermKnowledge:
    return TermKnowledge(
        term=clarification.term,
        meaning=option.meaning or " ".join(p for p in (option.label, option.description) if p),
        refers=option.refers,
        source=source,
        added_by=added_by,
        added_at=datetime.now(UTC),
    )


SYSTEM = """A user of a data warehouse defined one of their own words. Record it through
the `record_term` tool: its meaning in one Korean sentence, and what it refers to in the
catalog (tables as database.table, columns, values). Use only what the catalog has; if
the user's words name nothing in it, leave refers empty and keep the meaning."""


class TermDraft(BaseModel):
    meaning: str = Field(description="용어의 뜻, 한국어 한 문장")
    refers: list[TermRef] = []
    synonyms: list[str] = Field(default=[], description="사용자가 함께 쓴 다른 이름")


def term_from_text(
    clarification: Clarification,
    text: str,
    snapshot: KnowledgeSnapshot,
    client: Any,
    model_id: str,
    *,
    source: str,
    added_by: str,
) -> TermKnowledge:
    schema = TermDraft.model_json_schema()
    schema.pop("title", None)
    payload = {"term": clarification.term, "asked": clarification.question, "answer": text}
    response = client.converse(
        modelId=model_id,
        system=[
            {"text": SYSTEM},
            {"text": "CATALOG " + json.dumps(catalog(snapshot), ensure_ascii=False)},
            {"cachePoint": {"type": "default"}},
        ],
        messages=[{"role": "user", "content": [{"text": json.dumps(payload, ensure_ascii=False)}]}],
        toolConfig={
            "tools": [
                {
                    "toolSpec": {
                        "name": "record_term",
                        "description": "Record the user's definition of the term.",
                        "inputSchema": {"json": schema},
                    }
                }
            ],
            "toolChoice": {"tool": {"name": "record_term"}},
        },
        inferenceConfig={"maxTokens": 2000},
    )
    blocks = response["output"]["message"]["content"]
    tool = next((b["toolUse"] for b in blocks if "toolUse" in b), None)
    draft = TermDraft.model_validate(tool["input"]) if tool else TermDraft(meaning=text)
    return TermKnowledge(
        term=clarification.term,
        meaning=draft.meaning,
        refers=ground(draft.refers, snapshot),
        synonyms=draft.synonyms,
        source=source,
        added_by=added_by,
        added_at=datetime.now(UTC),
    )


def with_term(snapshot: KnowledgeSnapshot, term: TermKnowledge) -> KnowledgeSnapshot:
    """The snapshot with this term added, or replacing an earlier one of the same word."""
    others = [t for t in snapshot.terms if t.term.casefold() != term.term.casefold()]
    return snapshot.model_copy(update={"terms": [*others, term]})
