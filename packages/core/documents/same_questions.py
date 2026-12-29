"""Which questions that a document's definitions leave open ask the same.

What a definition leaves open is looked for by itself among all that the documents say
(core.documents.open_answers). A rule that holds for every figure is asked about by every one of
them, each in words of its own, and what settles it is found for some of them only: of 328
statements the one that did was named for 9 of the 16 definitions that asked it (2026-12-29).
Here a model is shown the questions alone, those nothing was found for beside those something
was, and says which ask the same (`read`). What was found for the one is then found for the
other.

Nothing new is said to be an answer: what is shared stood already as one of the same question.
Whether it settles the definition is told as ever, by reading it once more.
"""

import json
from collections.abc import Sequence
from typing import Any, NamedTuple

from pydantic import BaseModel, Field, ValidationError

from core.documents.open_answers import SAID_CHARS, Picked, Question
from core.prompts import text
from core.query.context import converse_within
from core.untrusted import BLOCK

TOOL = "record_same_questions"
SAME_TOKENS = 3_000
# How many questions one call is shown that nothing was found for, how many answers, and of each
# answer how many of the questions it was found for.
MOST_OPEN = 60
MOST_ANSWERED = 40
MOST_ALIKE = 4


class Asked(NamedTuple):
    """A question of a definition, by its word."""

    word: str
    question: Question


class Answered(NamedTuple):
    """What was found to answer a question, and each that it was found for."""

    picked: list[Picked]
    asked: list[Asked]


class _Same(BaseModel):
    open: int = Field(description="the number of an open question")
    answered: int = Field(description="the number of the answered one that asks the same")


class SameQuestions(BaseModel):
    same: list[_Same]


def answered_by(each: Sequence[tuple[Asked, Sequence[Picked]]]) -> list[Answered]:
    """The answers found, each once with the questions it was found for."""
    found: dict[tuple[tuple[str, str], ...], Answered] = {}
    for asked, picked in each:
        by = tuple(sorted({(p.said.document_id, p.said.statement.id) for p in picked}))
        found.setdefault(by, Answered([*picked], [])).asked.append(asked)
    return [*found.values()][:MOST_ANSWERED]


def tool_spec() -> dict[str, Any]:
    schema = SameQuestions.model_json_schema()
    schema.pop("title", None)
    return {
        "toolSpec": {
            "name": TOOL,
            "description": "Record which open questions ask the same as an answered one.",
            "inputSchema": {"json": schema},
        }
    }


def request(
    document: str, opened: Sequence[Asked], answered: Sequence[Answered], model: str
) -> dict[str, Any]:
    """The Converse request asking which of the questions `opened` ask what one that is answered
    asks, each by its number from one on."""
    asked = {
        "document": document,
        "answered": [
            {
                "n": n,
                "asked": [_as_shown(a) for a in one.asked[:MOST_ALIKE]],
                "by": [_as_said(p) for p in one.picked],
            }
            for n, one in enumerate(answered, 1)
        ],
        "open": [{"n": n} | _as_shown(a) for n, a in enumerate(opened, 1)],
    }
    return {
        "modelId": model,
        "system": [{"text": text("documents/answers/same")}, BLOCK],
        "messages": [
            {"role": "user", "content": [{"text": json.dumps(asked, ensure_ascii=False)}]},
        ],
        "toolConfig": {"tools": [tool_spec()], "toolChoice": {"tool": {"name": TOOL}}},
        "inferenceConfig": {"maxTokens": SAME_TOKENS},
    }


def _as_shown(asked: Asked) -> dict[str, Any]:
    word, q = asked
    return {"of": word, "about": q.name} | ({"asks": q.asks} if q.asks else {})


def _as_said(picked: Picked) -> dict[str, Any]:
    s = picked.said.statement
    word = {"word": s.term.strip()} if s.term.strip() else {}
    return word | {"says": s.text.strip()[:SAID_CHARS]}


def read(
    client: Any, asked: dict[str, Any], opened: int, answered: int
) -> list[tuple[int, int]] | None:
    """What `asked` (`request`) is answered: which open question asks the same as which answered
    one, by their numbers. None where the model did not say."""
    response = converse_within(client, "definitions", **asked)
    blocks = response["output"]["message"]["content"]
    call = next((b["toolUse"] for b in blocks if "toolUse" in b), None)
    if call is None:
        return None
    try:
        same = SameQuestions.model_validate(call["input"]).same
    except ValidationError:
        return None
    each = {(s.open, s.answered) for s in same}
    return sorted((o, a) for o, a in each if 0 < o <= opened and 0 < a <= answered)
