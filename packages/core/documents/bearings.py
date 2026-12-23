"""Which of the things a document defines each of its rules bears on, read once with it.

A business document says how a figure is computed in more places than the figure's own
sentence: which day puts a row in a month, which rows never count, that a second scan moves
nothing, what a group of none shows. The analysis keeps each as a statement, most of them of
no word (of five businesses' documents, 49 statements of 71: 2026-12-24), and nothing said
which figure each is for. A short document is given to a question whole, and read right; of a
handbook of many figures a question was given the rules that happen to stand near the word it
says (core.documents.given_rules), and lost the ones said once for all of them, pages before.

Here a model is asked, of every rule and fact, which of the things the document defines a
person would compute, place or show otherwise without it (`read`). Each rule is answered by its
number; one left unanswered is asked once more, and kept as unread after. It decides nothing of
the data and approves nothing: a question is given the document's own statements as before, and
this says only which of them belong together. That one definition is built on another whose name
it says is read by code (given_rules.computed_with), no model asked.
"""

import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from core.documents.model import DocumentStatement
from core.documents.pages import Converse
from core.prompts import text
from core.untrusted import BLOCK

PROMPT_VERSION = "documents-bearings-1"
TOOL = "record_bearings"
ANSWER_TOKENS = 12_000
# The rules one call answers, and the things defined it answers them of.
RULES_AT_ONCE = 80
DEFINED_AT_ONCE = 120
# The calls one document makes: a book past them has the rules of its first ones read.
MOST_CALLS = 12
# The most of a statement's words the reader is shown.
SAID_CHARS = 600

# What of the computing a rule says (prompts/documents/bearings/system.md).
Role = Literal[
    "counts", "once", "date", "belongs", "missing", "empty", "computes", "shown", "holds"
]
# The kinds of statement a question asks for by a word, and those that bear on them.
DEFINING = frozenset({"definition", "metric", "rule"})
BEARING = frozenset({"rule", "fact"})


class Bearing(BaseModel):
    """What one statement bears on: the statements defining those things, or every one."""

    statement: str
    on: list[str] = []
    every: bool = Field(default=False, exclude_if=lambda v: not v)
    role: Role | None = Field(default=None, exclude_if=lambda v: v is None)


class DocumentBearings(BaseModel):
    """What the statements of a document's analysis bear on, kept beside it."""

    project_id: str
    document_id: str
    analysis_version: int
    model: str
    prompt_version: str = PROMPT_VERSION
    created_at: datetime
    # Every rule and fact read, one of no bearing among them (`on` empty): known to be of
    # nothing the document defines, never merely not said to be.
    bearings: list[Bearing] = []
    # The rules no reading placed: read again by the next run.
    unread: list[str] = Field(default=[], exclude_if=lambda v: not v)


class SaidOf(BaseModel):
    """A rule's answer."""

    n: int = Field(description="the number of the rule")
    on: list[int] = Field(default=[], description="the numbers of `defines` it bears on")
    every: bool = Field(
        default=False, description="true when it bears on everything the document defines"
    )
    role: Role | None = Field(default=None, description="what of the computing it says")


class Answer(BaseModel):
    rules: list[SaidOf] = []


class BearingsFailed(RuntimeError):
    pass


# A part of the document put to one call: the places of the things defined, and of the rules.
Part = tuple[list[int], list[int]]


def defined(statements: Sequence[DocumentStatement]) -> list[int]:
    """The places of the statements that define a word: what a rule bears on."""
    return [i for i, s in enumerate(statements) if s.kind in DEFINING and s.term.strip()]


def parts_of(statements: Sequence[DocumentStatement]) -> list[Part]:
    """What each call is asked, none for a document defining nothing or stating no rule."""
    of = defined(statements)
    rules = [i for i, s in enumerate(statements) if s.kind in BEARING]
    if not of or not rules:
        return []
    return [
        (of[a : a + DEFINED_AT_ONCE], rules[b : b + RULES_AT_ONCE])
        for b in range(0, len(rules), RULES_AT_ONCE)
        for a in range(0, len(of), DEFINED_AT_ONCE)
    ]


def request(
    statements: Sequence[DocumentStatement],
    sections: Mapping[int, str],
    part: Part,
    model: str,
) -> dict[str, Any]:
    """The Converse request asking what the rules of `part` bear on. `sections`: the heading
    each segment stands under."""
    of, rules = part
    headings = dict.fromkeys(h for i in sorted(sections) if (h := sections[i].strip()))
    said = {
        "sections": list(headings),
        "defines": [
            {"n": i + 1, "name": s.term.strip(), "in": _under(s, sections), "says": _words(s)}
            for i, s in ((i, statements[i]) for i in of)
        ],
        "rules": [
            {"n": i + 1, "in": _under(s, sections), "says": _words(s)}
            for i, s in ((i, statements[i]) for i in rules)
        ],
    }
    schema = Answer.model_json_schema()
    schema.pop("title", None)
    return {
        "modelId": model,
        "system": [{"text": text("documents/bearings/system")}, BLOCK],
        "messages": [
            {"role": "user", "content": [{"text": json.dumps(said, ensure_ascii=False)}]},
        ],
        "toolConfig": {
            "tools": [
                {
                    "toolSpec": {
                        "name": TOOL,
                        "description": "Record what each rule of the document bears on.",
                        "inputSchema": {"json": schema},
                    }
                }
            ],
            "toolChoice": {"tool": {"name": TOOL}},
        },
        "inferenceConfig": {"maxTokens": ANSWER_TOKENS},
    }


def _under(said: DocumentStatement, sections: Mapping[int, str]) -> str:
    return sections.get(said.evidence.segment, "").strip()


def _words(said: DocumentStatement) -> str:
    words = (
        said.text
        if not said.formula or said.formula in said.text
        else (f"{said.text} ({said.formula})")
    )
    return words[:SAID_CHARS]


def _asked(
    statements: Sequence[DocumentStatement],
    sections: Mapping[int, str],
    part: Part,
    converse: Converse,
    model: str,
) -> dict[int, SaidOf]:
    """The answers of one part, by the rule's place: the rules left out asked once more, by
    themselves. A number that is no rule's of the part, or no defined thing's, is dropped."""
    of, rules = part
    found: dict[int, SaidOf] = {}
    error = ""
    for _ in range(2):
        left = [i for i in rules if i not in found]
        if not left:
            break
        response = converse(**request(statements, sections, (of, left), model))
        for block in response["output"]["message"]["content"]:
            if "toolUse" not in block:
                continue
            try:
                answer = Answer.model_validate(block["toolUse"]["input"])
            except ValidationError as invalid:
                error = str(invalid)[:300]
                continue
            for one in answer.rules:
                place = one.n - 1
                if place not in left:
                    continue
                on = [n for n in dict.fromkeys(one.on) if n - 1 in of and n != one.n]
                before = found.get(place)
                if before is not None:
                    on = list(dict.fromkeys([*before.on, *on]))
                every = one.every or (before is not None and before.every)
                role = one.role or (before.role if before is not None else None)
                found[place] = SaidOf(n=one.n, on=[] if every else on, every=every, role=role)
    if not found:
        raise BearingsFailed(f"what the rules bear on was not said: {error or 'no tool call'}")
    return found


def read(
    statements: Sequence[DocumentStatement],
    sections: Mapping[int, str],
    converse: Converse,
    model: str,
    *,
    at_once: Callable[[Callable[[Part], Any], Iterable[Part]], Iterable[Any]] = map,
    failed: Callable[[Exception], None] = lambda _: None,
) -> tuple[list[Bearing], list[str]]:
    """What each rule and fact of `statements` bears on, and the ids of the rules no reading
    placed. `at_once`: runs the calls (a pool's map); `failed`: told of a call that did not
    answer, whose rules are unread."""
    asked = parts_of(statements)

    def one(part: Part) -> dict[int, SaidOf] | None:
        try:
            return _asked(statements, sections, part, converse, model)
        except Exception as error:
            failed(error)
            return None

    answers: dict[int, list[SaidOf]] = {}
    missed: set[int] = set()
    kept, late = asked[:MOST_CALLS], asked[MOST_CALLS:]
    for part, found in zip(kept, at_once(one, kept), strict=True):
        for place in part[1]:
            if found is None or place not in found:
                missed.add(place)
            else:
                answers.setdefault(place, []).append(found[place])
    missed |= {place for part in late for place in part[1]}
    bearings = []
    for place in sorted(answers):
        if place in missed:
            # Read of some of the things defined alone: what it is of among the others is
            # not known, and what is known of it would read as all it is of.
            continue
        every = any(a.every for a in answers[place])
        on = dict.fromkeys(n - 1 for a in answers[place] for n in a.on)
        bearings.append(
            Bearing(
                statement=statements[place].id,
                on=[] if every else [statements[i].id for i in on],
                every=every,
                role=next((a.role for a in answers[place] if a.role), None),
            )
        )
    unread = [statements[i].id for i in sorted(missed) if statements[i].kind == "rule"]
    return bearings, unread
