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

A document is read twice at once, for the rule it says once for all of its figures: a reading now
and then places that on the one figure it stands near, and every other is computed without it
("amounts are kept in hundredths": two figures were held a hundred times too big, 2026-12-28).
What either reading places on everything the document defines is of everything. In all else the
first is read as if it were alone.
"""

import json
from collections.abc import Callable, Container, Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any, Literal, NamedTuple

from pydantic import BaseModel, Field, ValidationError

from core.documents.model import DocumentStatement
from core.documents.pages import Converse
from core.prompts import text
from core.untrusted import BLOCK

PROMPT_VERSION = "documents-bearings-2"
TOOL = "record_bearings"
ANSWER_TOKENS = 12_000
# The rules one call answers, and the things defined it answers them of.
RULES_AT_ONCE = 80
DEFINED_AT_ONCE = 120
# The calls one reading of a document makes: a book past them has the rules of its first ones
# read, and the rest never asked; one defining more than the calls hold is asked nothing.
MOST_CALLS = 12
# How often a document is read, all at once.
READINGS = 2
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
    # The rules no reading placed, and what a call that did not answer asked of: read again
    # by the next run, but those past MOST_CALLS.
    unread: list[str] = Field(default=[], exclude_if=lambda v: not v)
    # What the statements were as they were read (application.documents.statement_bearings);
    # kept before it was: not said.
    basis: str = Field(default="", exclude_if=lambda v: not v)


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


def parts_of(
    statements: Sequence[DocumentStatement], known: Container[str] = frozenset()
) -> list[Part]:
    """What each call is asked, none for a document defining nothing or stating no rule: the
    rules in their order, each batch of everything defined, as many batches as MOST_CALLS
    holds whole (of some of the things defined alone a rule is not read). `known`: the ids of
    the statements read before, asked of no more."""
    of = defined(statements)
    rules = [i for i, s in enumerate(statements) if s.kind in BEARING]
    if not of or not rules:
        return []
    things = [of[a : a + DEFINED_AT_ONCE] for a in range(0, len(of), DEFINED_AT_ONCE)]
    within = rules[: MOST_CALLS // len(things) * RULES_AT_ONCE]
    asked = [i for i in within if statements[i].id not in known]
    return [
        (some, asked[b : b + RULES_AT_ONCE])
        for b in range(0, len(asked), RULES_AT_ONCE)
        for some in things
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
    begin: Callable[[], bool],
) -> dict[int, SaidOf]:
    """The answers of one part, by the rule's place: the rules left out asked once more, by
    themselves, while there is time (`begin`). A number that is no rule's of the part, or no
    defined thing's, is dropped."""
    of, rules = part
    found: dict[int, SaidOf] = {}
    error = ""
    for again in (False, True):
        left = [i for i in rules if i not in found]
        if not left or (again and not begin()):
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


class _Reading(NamedTuple):
    """What one reading said of each rule, by its place; the places it was asked of and said
    nothing of; and those of a call that did not answer, for one of the parts at least."""

    said: dict[int, SaidOf]
    silent: set[int]
    unasked: set[int]


def read(
    statements: Sequence[DocumentStatement],
    sections: Mapping[int, str],
    converse: Converse,
    model: str,
    *,
    known: Container[str] = frozenset(),
    at_once: Callable[[Callable[[Part], Any], Iterable[Part]], Iterable[Any]] = map,
    begin: Callable[[], bool] = lambda: True,
    failed: Callable[[Exception], None] = lambda _: None,
    parted: Callable[[str], None] = lambda _: None,
) -> tuple[list[Bearing], list[str]]:
    """What each rule and fact of `statements` bears on, and the ids of those unread: the
    rules no reading placed, and the facts no call answered of. `known`: the ids of those read
    before, neither asked of nor told of again. `at_once`: runs the calls (a pool's map), None
    for one it did not wait for, those of the first reading before the second's; `begin`:
    whether a call may begin now; `failed`: told of one that did not answer; `parted`: told of
    each rule the two readings place apart, by what they part on ("every", "on", "role")."""
    asked = parts_of(statements, known)
    if not asked:
        return [], []

    def one(part: Part) -> dict[int, SaidOf] | None:
        if not begin():
            return None
        try:
            return _asked(statements, sections, part, converse, model, begin)
        except Exception as error:
            failed(error)
            return None

    answers = [*at_once(one, asked * READINGS)]
    of = len(asked)
    readings = [_of_parts(asked, answers[n * of : (n + 1) * of]) for n in range(READINGS)]
    bearings = []
    for place in sorted({place for reading in readings for place in reading.said}):
        each = [reading.said[place] for reading in readings if place in reading.said]
        for what in _apart(each):
            parted(what)
        every = any(a.every for a in each)
        bearings.append(
            Bearing(
                statement=statements[place].id,
                on=[] if every else [statements[n - 1].id for n in each[0].on],
                every=every,
                role=next((a.role for a in each if a.role), None),
            )
        )
    placed = {b.statement for b in bearings}
    unasked = set.intersection(*(reading.unasked for reading in readings))
    unread = [
        s.id
        for i, s in enumerate(statements)
        if (s.kind == "rule" or i in unasked) and s.id not in placed and s.id not in known
    ]
    return bearings, unread


def _of_parts(asked: Sequence[Part], answers: Sequence[dict[int, SaidOf] | None]) -> _Reading:
    """One reading, of the answers of its calls. A rule read of some of the things defined alone
    is none of what it said: what it is of among the others is not known, and what is known of
    it would read as all it is of."""
    each: dict[int, list[SaidOf]] = {}
    silent: set[int] = set()
    unasked: set[int] = set()
    for part, found in zip(asked, answers, strict=True):
        for place in part[1]:
            if found is None:
                unasked.add(place)
            elif place not in found:
                silent.add(place)
            else:
                each.setdefault(place, []).append(found[place])
    said = {
        place: SaidOf(
            n=place + 1,
            on=list(dict.fromkeys(n for a in of for n in a.on)),
            every=any(a.every for a in of),
            role=next((a.role for a in of if a.role), None),
        )
        for place, of in each.items()
        if place not in silent and place not in unasked
    }
    return _Reading(said, silent, unasked)


def _apart(each: Sequence[SaidOf]) -> list[str]:
    """What the readings of one rule part on."""
    ways = {
        "every": {a.every for a in each},
        "on": {frozenset(a.on) for a in each if not a.every},
        "role": {a.role for a in each},
    }
    return [what for what, said in ways.items() if len(said) > 1]
