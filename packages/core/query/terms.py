"""Turn a user's answer to a question back into a term of the project's knowledge."""

import json
import logging
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field, ValidationError, field_validator

from core.bedrock import READING_ANSWER_TOKENS, SHORT_ANSWER_TOKENS
from core.knowledge.identifiers import canonical_tables, written_ids
from core.knowledge.model import MODEL, Assumption, KnowledgeSnapshot, TermKnowledge, TermRef
from core.prompts import text
from core.query import chosen_relationship, offered_options
from core.query.context import converse_within
from core.query.execution_trace import start_span
from core.query.held import HeldDefinition, definition_of, held_id, held_in, with_references
from core.query.intent import fitted_catalog
from core.query.plan.held import minted
from core.query.proposals import offered, proposes
from core.query.spec import (
    AssumedTerm,
    Clarification,
    Condition,
    ConditionTree,
    Expression,
    Option,
)
from core.query.told_parts import beside, compact_reply, newest_reply, numbers
from core.untrusted import BLOCK

log = logging.getLogger(__name__)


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
    assumed: AssumedTerm,
    snapshot: KnowledgeSnapshot,
    *,
    source: str,
    added_by: str,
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
    """A picked option read as the term. A proposal picked (proposes) is this analysis's
    assumption: its label, as offered, what the person agreed to. A document's formula
    picked (Option.held) is held as the person's definition of their word (_picked_held)."""
    return TermKnowledge(
        term=clarification.term,
        meaning=offered_options.means(option),
        refers=option.refers,
        source=source,
        added_by=added_by,
        added_at=datetime.now(UTC),
        assumption=(
            Assumption(offered=offered(clarification), agreed=option.label)
            if proposes(clarification)
            else None
        ),
        held=_picked_held(option, clarification.term, source),
        documents=option.documents,
    )


def _picked_held(option: Option, term: str, source: str) -> dict[str, Any] | None:
    """The definition an option's document formula is minted into (Option.held), as the
    conversation's once picked: its id this conversation's of the person's word (held_id),
    held by their term as a definition they gave is. One that no longer reads, none."""
    if option.held is None:
        return None
    try:
        found = HeldDefinition.model_validate(option.held)
    except ValidationError:
        return None
    mine = found.model_copy(update={"id": held_id(source, term), "term": term})
    return mine.model_dump(mode="json")


def system() -> str:
    return text("query/terms/system")


def held_rule() -> str:
    """The lines a reply asked for its definition's structure is read by too (HeldDraft)."""
    return "\n" + text("query/terms/held")


_STRUCTURE = ("table", "figure", "condition")


def _draft(kind: type[TermDraft], given: Any, said: str) -> TermDraft:
    """The model's draft read as `kind`, each field of it that does not validate left out,
    never the run ended for it (BIRD-Interact museum_4, 2026-12-11: synonyms written as one
    text, no list, failed the run with no answer): a structure, no definition held (as of a
    reply asked none); refers, synonyms or agreed, as if not written (agreed so, the
    proposals offered are read as ones they took none of, never applied as their
    assumption); a meaning, the reply's own `said` (as of a reply the model wrote no draft
    of). The reply reaches the answer only as the term it is read into, in its own words
    (with_words, told_parts.reply_of): it is read into one whatever its draft. What was
    left out is logged by its fields' names and kept in the run's trace (a failed span
    `terms.draft`)."""
    record, finish = start_span("terms.draft", draft=kind.__name__)
    fields = given if isinstance(given, dict) else {}
    try:
        draft = kind.model_validate(fields, context=MODEL)
    except ValidationError as error:
        unread = sorted({str(e["loc"][0]) for e in error.errors() if e["loc"]})
        rest = {k: v for k, v in fields.items() if k not in unread}
        if set(unread) & set(_STRUCTURE):
            kind, rest = TermDraft, {k: v for k, v in rest.items() if k not in _STRUCTURE}
        if "meaning" in unread:
            rest["meaning"] = said
        draft = kind.model_validate(rest, context=MODEL)
        record["unread"] = unread
        log.warning("terms.draft_unread draft=%s fields=%s", record["draft"], ",".join(unread))
        finish(error)
        return draft
    finish(None)
    return draft


class TermDraft(BaseModel):
    meaning: str = Field(description="용어의 뜻 한 문장, 사용자가 그 뜻을 말한 언어로")
    refers: list[TermRef] = []
    synonyms: list[str] = Field(default=[], description="사용자가 함께 쓴 다른 이름")
    agreed: str = Field(
        default="",
        description=(
            "되물음이 구체적인 값을 제안했고(offered의 선택지, 또는 질문 속의 예) 사용자가 그중 "
            "하나에 동의했을 때만: 동의한 그 제안을 빠짐없이 구체적으로(값마다의 수 등), "
            "제안에 적힌 대로. 사용자가 제 값을 정했거나, 정하는 것을 맡기거나 모른다고 "
            "했으면 비움"
        ),
    )

    @field_validator("synonyms", mode="before")
    @classmethod
    def _one_name(cls, value: Any) -> Any:
        """A name written alone, not in a list, is one synonym, never split: a name may hold
        a comma (BIRD-Interact museum_4: 'Conservation Budget Crisis')."""
        return [value] if isinstance(value, str) else value


class HeldDraft(TermDraft):
    """A draft that may also write the definition as a structure (query/held.py), asked
    only of a reply that writes a number or a word asked as a computed figure or a
    condition: every other term call is as it was."""

    table: str | None = Field(
        default=None,
        description="figure·condition을 행마다 계산하는 카탈로그 테이블(database.table)",
    )
    figure: Expression | None = Field(
        default=None,
        description="정의가 행마다 계산하는 수(점수·지수·가중합)일 때 그 식: 카탈로그의 컬럼과 "
        "사용자가 쓴 숫자만",
    )
    condition: Condition | ConditionTree | None = Field(
        default=None,
        description="정의가 어떤 행을 남기는지(기준값·조건)일 때 그 조건: 카탈로그의 컬럼과 "
        "사용자가 쓴 숫자만",
    )


def holds_structure(clarification: Clarification, text: str) -> bool:
    """Whether a reply is asked for its definition's structure too: it writes a number, or
    its word was asked as a computed figure or as a condition (Clarification.reads_as). By
    its shape and what was asked, never by its words."""
    return bool(numbers(text)) or clarification.reads_as in ("computed", "condition")


def with_words(meaning: str, said: str, took: Sequence[tuple[int, str]] = ()) -> str:
    """The term's meaning as read, and the person's own reply beside it when the reading
    left any of it out: a reply says more than the word asked (2026-12-03: "NTM means ...;
    only include signals with a bandwidth ratio under 0.001 and a drift under 1" was read
    as the categories alone, and the answer counted every signal of another class). The options
    offered that it `took` are said out before it: of itself it may say only which."""
    meaning, said = meaning.strip(), compact_reply(said)
    if not said or (not took and compact_reply(meaning) == said):
        return meaning
    return beside(meaning or (said if took else ""), said, took)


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
    clicked = offered_options.named(clarification, text)
    if clicked is not None:
        # An option's name and no more says no more than a click on it.
        option = clarification.options[clicked]
        return term_from_option(clarification, option, source=source, added_by=added_by)
    # The definitions this conversation holds already: a new one may refer to them.
    others = held_in(snapshot)
    structured = holds_structure(clarification, text)
    draft_type = HeldDraft if structured else TermDraft
    schema = draft_type.model_json_schema()
    schema.pop("title", None)
    if structured and others:
        schema = with_references(schema)
    # What was offered to take: proposals of a value, or relationships, one of these or none; else
    # the options of an ordinary question, one or several of them.
    shown = offered(clarification)
    routes = chosen_relationship.offered(clarification)
    options = offered_options.shown(clarification)
    if routes:
        schema["properties"]["agreed"]["enum"] = ["", *routes]
    payload: dict[str, Any] = {
        "term": clarification.term,
        "asked": clarification.question,
        **({"offered": to_take} if (to_take := shown or routes or options) else {}),
        "answer": text,
        **(
            {
                "held": [
                    {"id": d.id, "term": d.term, "kind": d.kind}
                    for d in others.values()
                    # Its classes and the rows of each are a question's to write, not a word's,
                    # as is what the many rows of one thing come to.
                    if d.kind != "classes" and d.id == definition_of(d.id) and not d.of_things()
                ]
            }
            if structured and others
            else {}
        ),
    }
    response = converse_within(
        client,
        "terms",
        modelId=model_id,
        system=[
            {"text": system() + (held_rule() if structured else "")},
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
        # A structure is longer than a sentence: room for it only when it is asked.
        inferenceConfig={"maxTokens": READING_ANSWER_TOKENS if structured else SHORT_ANSWER_TOKENS},
    )
    blocks = response["output"]["message"]["content"]
    tool = next((b["toolUse"] for b in blocks if "toolUse" in b), None)
    draft = _draft(draft_type, tool["input"], text) if tool else TermDraft(meaning=text)
    # A table the model names as its source does is that table, by the id the knowledge has it by.
    draft = canonical_tables(draft, written_ids(snapshot))
    held = (
        minted(
            snapshot,
            term=clarification.term,
            source=source,
            words=compact_reply(text),
            table=draft.table,
            figure=draft.figure,
            condition=draft.condition,
            others=others,
        )
        if isinstance(draft, HeldDraft)
        else None
    )
    # A reply to a proposal: what was offered, and the one agreed to, if any (a reply that
    # leaves the choice back agrees to none, and nothing is applied from it).
    agreed, meaning = draft.agreed.strip(), draft.meaning
    took: list[tuple[int, Option]] = []
    if routes:
        # A relationship taken is what the person means, in its own name (relationship_taken):
        # no proposal of a value, nor a definition of the word it was asked of.
        way = chosen_relationship.named(clarification, agreed)
        if way is not None:
            meaning, held = clarification.options[way].meaning, None
        agreed = ""
    else:
        took = offered_options.taken(clarification, agreed)
        if options:
            agreed = ""  # An option taken is what the person means, no proposal of a value.
    refers: list[TermRef] = []
    for ref in (*(ref for _, option in took for ref in option.refers), *draft.refers):
        if ref not in refers:
            refers.append(ref)
    theirs = [(place, offered_options.means(option)) for place, option in took]
    return TermKnowledge(
        term=clarification.term,
        meaning=with_words(meaning, text, theirs),
        refers=ground(refers, snapshot),
        synonyms=draft.synonyms,
        source=source,
        added_by=added_by,
        added_at=datetime.now(UTC),
        assumption=Assumption(offered=shown, agreed=agreed) if agreed or shown else None,
        held=held.model_dump(mode="json") if held is not None else None,
        # Read with what was asked: a reply of "yes" is read as the sentence it says yes to.
        documents=clarification.documents_shown(),
    )


def option_taken(clarification: Clarification, meaning: str) -> int | None:
    """Which of the options a question back offers a reply in words took, by the `meaning` kept of
    it: one of them alone, as it was offered."""
    took = newest_reply(meaning).took
    if len(took) != 1:
        return None
    [(place, means)] = took
    there = clarification.options[place - 1 : place]
    return place - 1 if [offered_options.means(o) for o in there] == [means] else None


def relationship_taken(clarification: Clarification, said: str, meaning: str) -> int | None:
    """Which of the relationships a question back offers a reply in words, `said`, took: the one
    its words name, else the one it was read as (term_from_text), by the `meaning` kept of it."""
    way = chosen_relationship.named(clarification, said)
    if way is not None:
        return way
    read = (
        place
        for place, option in enumerate(clarification.options)
        if option.join_path is not None and with_words(option.meaning, said) == meaning
    )
    return next(read, None)
