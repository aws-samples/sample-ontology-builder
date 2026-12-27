"""A word asked back that a document's definition may be, said in other words.

A question back asks what a word means, or how it is computed, when nothing the knowledge
holds defines it (computed_terms, assumed_words, a later path's undefined). The documents'
definitions are joined to a question by their words alone (definition_choice: the word or
a form of it said in the question), so a word said otherwise ("adjusted output" for a
document's "Weather-Normalized Output (WNO)") was asked back though a document defines it,
and the person had to say again what the document says. The user's rule (2026-12-09, R2):
ask what would change the answer, never what a document, the knowledge or an earlier
answer defines; confirming once that a document's definition is the one meant is fine.

Before such a question back is said, one model request reads which definition its word
may be, of those held (snapshot._document_definitions, as for_questions and scoped leave
them: each word of a document as its newest analysis read it, of what the person's view
holds) that a question saying their word is read with (definition_choice.read_as_term),
none whose word the question says (read in already, or asked which definition) or a
person's term defines, each listed by its word, document and meaning on one line. Past
MOST_CANDIDATES of them nothing is read: the question back is asked as before. The model
names one listed definition or none; anything else is none. Where the word is the name of a
class a definition puts rows in ("Watch" of a document's risk level), what is listed and
offered is that class, and picked the word is its rows, never the whole of the classes.

A definition found by its meaning is a guess, never applied: the question back offers it
to confirm, its document, word and meaning (and formula) shown in the sentence, so a reply
in words can say yes from the sentence alone, then asks what it asked before. Picked
(definition_choice.definition_option), the word's term is the document's definition as a
question saying its word is read with it, a formula held as the person's definition
(terms.term_from_option); answered in words, the reply is read with that sentence
(terms.term_from_text). None named, the model failing (meant.read_failed), or nothing to
read: the question back as it was, word for word.

Of a question back asking several words (Clarification.also), only its own word is read: a
reply in words gives each other word the whole reply, read by no model
(question_terms.also_answered), so a "yes" would define none of them; and it offers no
option, as no question back asking several does (computed_terms._together).
"""

import json
import logging
import re
from collections.abc import Mapping, Sequence
from typing import Any

from core.bedrock import SHORT_ANSWER_TOKENS, tokens_of
from core.knowledge.document_definitions import DocumentDefinition, canonical, concept_names
from core.knowledge.model import KnowledgeSnapshot
from core.prompts import text
from core.query.asked_words import READER, asked
from core.query.assumed_words import known_words
from core.query.context import converse_within
from core.query.definition_choice import (
    class_named,
    defined_words,
    definition_option,
    prose_of,
    read_as_term,
    said_by_name,
)
from core.query.held import HeldDefinition
from core.query.spec import Clarification, Option
from core.untrusted import BLOCK

log = logging.getLogger(__name__)

# The most definitions one reading lists (each a line of about _LINE characters, some 6k
# tokens in all): past them, the question back is asked as before, nothing read.
MOST_CANDIDATES = 100
# A definition's meaning as listed, at most so many characters.
_LINE = 160
# A definition's meaning as shown to confirm, at most so many characters.
_SHOWN = 600
TOOL = "record_meant"
# A listed definition's id (D0, D1, ...): this request's own alias, read back here only.
_ID = re.compile(r"D(0|[1-9][0-9]*)")
# Where a meaning shown already ends a sentence.
_STOPS = tuple(".!?\u3002\uff01\uff1f\u2026")


def system() -> str:
    return text("query/meant-definitions/system")


def asks_meaning(asking: Clarification) -> bool:
    """Whether a question back asks what its word means or how it is computed (kind term,
    read as a stored value, a computed figure or a condition) and nothing of the code's
    beside it (a number in a unit, rows outside a default, a relationship or a year)."""
    return (
        asking.kind == "term"
        and asking.reads_as in ("stored", "computed", "condition")
        and bool(asking.term.strip())
        and asking.unit is None
        and asking.outside is None
        and not any(o.join_path is not None or o.year is not None for o in asking.options)
    )


def candidates(snapshot: KnowledgeSnapshot, question: str) -> list[DocumentDefinition]:
    """The definitions a word of `question` asked back may be (module doc), each once: those
    held that a question saying their word is read with, none whose word (by any form of
    it) the question says or a person's term defines."""
    held: list[DocumentDefinition] = getattr(snapshot, "_document_definitions", None) or []
    canon, names = canonical(snapshot), concept_names(snapshot)
    defined = defined_words(snapshot)
    found: dict[tuple[str, str, str], DocumentDefinition] = {}
    for d in held:
        if not d.word.strip() or not d.meaning.strip() or not read_as_term(d) or d.of_another:
            continue
        if canon(d.word) in defined:
            continue
        if said_by_name(snapshot, d, question, names=names) is not None:
            continue
        found.setdefault((d.document_id, canon(d.word), prose_of(d)), d)
    return list(found.values())


def _line(words: str, most: int) -> str:
    flat = " ".join(words.split())
    return flat if len(flat) <= most else flat[: most - 1] + "…"


def request(
    question: str,
    asking: Clarification,
    listed: Sequence[DocumentDefinition],
    model_id: str,
    classes: Mapping[int, HeldDefinition] | None = None,
) -> dict[str, Any]:
    """The model request reading which listed definition the question back's word is: the
    list in the system prompt (one project's, most questions alike: cached), the question,
    the word and what it is read as in the message. `classes`: of those listed (by their
    place), the one class the word names (class_named): listed as that class, its meaning as
    long as it is shown."""
    rows = []
    for i, d in enumerate(listed):
        one = (classes or {}).get(i)
        word, most = (d.word, _LINE) if one is None else (one.term, _SHOWN)
        rows.append([f"D{i}", word, d.document_name or d.document_id, _line(d.meaning, most)])
    asked_of = {"question": question, "word": asking.term.strip(), "reads_as": asking.reads_as}
    return dict(
        modelId=model_id,
        system=[
            {"text": system()},
            BLOCK,
            {"text": "DEFINITIONS " + json.dumps(rows, ensure_ascii=False)},
            {"cachePoint": {"type": "default"}},
        ],
        messages=[
            {"role": "user", "content": [{"text": json.dumps(asked_of, ensure_ascii=False)}]}
        ],
        toolConfig={
            "tools": [
                {
                    "toolSpec": {
                        "name": TOOL,
                        "description": "The listed definition the word asked names, or none.",
                        "inputSchema": {
                            "json": {
                                "type": "object",
                                "properties": {
                                    "definition": {
                                        "type": "string",
                                        "description": (
                                            "The id of the definition the word names in this "
                                            'question, or "" when none does'
                                        ),
                                    }
                                },
                                "required": ["definition"],
                            }
                        },
                    }
                }
            ],
            "toolChoice": {"tool": {"name": TOOL}},
        },
        inferenceConfig={"maxTokens": SHORT_ANSWER_TOKENS},
    )


def picked(response: Mapping[str, Any], count: int) -> int | None:
    """The listed definition (its place in the list) a model's answer names: one call of the
    tool, naming an id of the `count` listed. Anything else names none."""
    blocks = response.get("output", {}).get("message", {}).get("content", [])
    uses = [b["toolUse"] for b in blocks if isinstance(b, dict) and "toolUse" in b]
    if len(uses) != 1 or not isinstance(uses[0], dict) or uses[0].get("name") != TOOL:
        return None
    given = uses[0].get("input")
    named = given.get("definition") if isinstance(given, dict) else None
    found = _ID.fullmatch(named) if isinstance(named, str) else None
    index = int(found.group(1)) if found else -1
    return index if 0 <= index < count else None


def read_meant(
    client: Any,
    model_id: str,
    question: str,
    asking: Clarification,
    listed: Sequence[DocumentDefinition],
    classes: Mapping[int, HeldDefinition] | None = None,
) -> tuple[int | None, dict[str, int]]:
    """Which of `listed` the question back's word names (picked), and the tokens spent."""
    asked_of = request(question, asking, listed, model_id, classes)
    response = converse_within(client, "meant", **asked_of)
    return picked(response, len(listed)), tokens_of(response.get("usage", {}))


def _flat(words: str) -> str:
    return " ".join(words.casefold().split())


def _closed(words: str, language: str) -> str:
    return words if words.endswith(_STOPS) else words + ("。" if language == "ja" else ".")


def to_confirm(
    snapshot: KnowledgeSnapshot,
    asking: Clarification,
    d: DocumentDefinition,
    rows: HeldDefinition | None = None,
) -> Clarification:
    """The question back offering `d` to confirm: its sentence the document's definition
    shown whole (its formula as written beside a meaning that does not write it), then the
    question as it was asked; of one word, `d` its first option and the others after it (one
    that is `d`, once); of several, no option. `rows`: those of the class of it the word
    names, offered in its place."""
    documents = list(dict.fromkeys([*asking.documents, d.document_id]))
    if said_by_name(snapshot, d, asking.question) is not None:
        # The question tells of it already (one its writer looked at again, second_look):
        # offered beside it, and not told a second time.
        options = [] if asking.also else _offered(snapshot, asking, d, rows)
        return asking.model_copy(update={"documents": documents, "options": options})
    language = READER.get()
    shown = _closed(_line(d.meaning, _SHOWN), language)
    if d.formula and _flat(d.formula) not in _flat(d.meaning):
        shown += " " + asked("meant_formula", options="", formula=" ".join(d.formula.split()))
    sentence = asked(
        "meant",
        options="",
        word=asking.term.strip(),
        document=d.document_name or d.document_id,
        definition=d.word if rows is None else rows.term,
        meaning=shown,
    )
    if asking.also:
        continuation = asked("meant_together", options="", word=asking.term.strip())
        question = f"{sentence} {continuation} {asking.question}"
        if any(term.reads_as == "computed" for term in asking.also):
            question += " " + asked("formula_inputs", options="")
        return asking.model_copy(update={"question": question, "documents": documents})
    question = f"{sentence} {asked('meant_otherwise', options='', question=asking.question)}"
    return asking.model_copy(
        update={
            "question": question,
            "options": _offered(snapshot, asking, d, rows),
            "documents": documents,
        }
    )


def _offered(
    snapshot: KnowledgeSnapshot,
    asking: Clarification,
    d: DocumentDefinition,
    rows: HeldDefinition | None,
) -> list[Option]:
    """The definition as the first choice of a question back, the others after it."""
    option = definition_option(snapshot, d, rows)
    return [option, *(o for o in asking.options if o.meaning != option.meaning)]


def meant_asked(
    snapshot: KnowledgeSnapshot,
    question: str,
    asking: Clarification,
    *,
    client: Any,
    model_id: str,
    answered: Sequence[Mapping[str, Any]] | None = None,
) -> tuple[Clarification, dict[str, int]]:
    """The question back with the document's definition its word may be offered to confirm
    (module doc), and the tokens its reading spent. `asking` as it is when it asks nothing a
    definition may be (asks_meaning), of a word the knowledge names or the person answered
    (`answered`) already, when no definition or more than MOST_CANDIDATES may be one, when
    the model names none, or fails."""
    if client is None or not asks_meaning(asking):
        return asking, {}
    told = {str(g.get("term", "")).strip().casefold() for g in answered or ()}
    if asking.term.strip().casefold() in known_words(snapshot) | told:
        return asking, {}
    listed = candidates(snapshot, question)
    if not listed:
        return asking, {}
    if len(listed) > MOST_CANDIDATES:
        log.info("meant.over_cap candidates=%d most=%d", len(listed), MOST_CANDIDATES)
        return asking, {}
    found = ((i, class_named(snapshot, d, asking.term)) for i, d in enumerate(listed))
    classes = {i: rows for i, rows in found if rows is not None}
    try:
        index, tokens = read_meant(client, model_id, question, asking, listed, classes)
    except Exception as error:  # a help: the question back is asked as it was
        log.warning("meant.read_failed error=%s", type(error).__name__)
        return asking, {}
    log.info("meant.read candidates=%d picked=%s", len(listed), index is not None)
    if index is None:
        return asking, tokens
    return to_confirm(snapshot, asking, listed[index], classes.get(index)), tokens
