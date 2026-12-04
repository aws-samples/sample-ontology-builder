"""Turn a user's answer to a question back into a term of the project's knowledge."""

import json
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

from core.bedrock import SHORT_ANSWER_TOKENS
from core.knowledge.model import MODEL, KnowledgeSnapshot, TermKnowledge, TermRef
from core.prompts import text
from core.query.context import converse_within
from core.query.intent import fitted_catalog
from core.query.spec import AssumedTerm, Clarification, Option
from core.query.told_parts import beside
from core.untrusted import BLOCK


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


def grounded_options(
    clarification: Clarification, snapshot: KnowledgeSnapshot, limit: int = 4
) -> Clarification:
    options = [
        option.model_copy(update={"refers": ground(option.refers, snapshot)})
        for option in clarification.options
    ]
    return clarification.model_copy(update={"options": options[:limit]})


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


def system() -> str:
    return text("query/terms/system")


class TermDraft(BaseModel):
    meaning: str = Field(description="용어의 뜻, 한국어 한 문장")
    refers: list[TermRef] = []
    synonyms: list[str] = Field(default=[], description="사용자가 함께 쓴 다른 이름")


def with_words(meaning: str, said: str) -> str:
    """The term's meaning as read, and the person's own reply beside it when the reading
    left any of it out: a reply says more than the word asked (2026-12-03: "NTM means ...;
    only include signals with a bandwidth ratio under 0.001 and a drift under 1" was read
    as the categories alone, and the answer counted every signal of another class)."""
    meaning, said = meaning.strip(), " ".join(said.split())
    if not said or " ".join(meaning.split()).casefold().find(said.casefold()) >= 0:
        return meaning
    return beside(meaning, said)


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
    response = converse_within(
        client,
        "terms",
        modelId=model_id,
        system=[
            {"text": system()},
            BLOCK,
            {"text": fitted_catalog(snapshot).text},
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
        inferenceConfig={"maxTokens": SHORT_ANSWER_TOKENS},
    )
    blocks = response["output"]["message"]["content"]
    tool = next((b["toolUse"] for b in blocks if "toolUse" in b), None)
    draft = (
        TermDraft.model_validate(tool["input"], context=MODEL) if tool else TermDraft(meaning=text)
    )
    return TermKnowledge(
        term=clarification.term,
        meaning=with_words(draft.meaning, text),
        refers=ground(draft.refers, snapshot),
        synonyms=draft.synonyms,
        source=source,
        added_by=added_by,
        added_at=datetime.now(UTC),
    )
