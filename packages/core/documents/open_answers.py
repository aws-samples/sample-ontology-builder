"""What a definition leaves open, looked for in what else the documents say.

How a figure is computed is read from its own words, the rules that bear on it and the
definitions its words name (core.query.document_calculation). What that leaves open is often
said all the same, in a sentence none of those is: a grade is "from 40 to 60 percent", and of
what stands in the heading over the table; a shift is "less the breaks", and a page on the time
clock says which of its marks those are. Here a model is shown the questions with the
statements the definition was not read with, and says which of them answers which, with the words
that do (`read`). The definition is then read once more with those beside it, as with any other,
and is held as any other is, by two readings that compute one thing.

Nothing is decided here. A pick stands only where the words it quotes stand in the statement; a
question nothing answers, or two statements answer otherwise, is asked of the definition's owner
as before, and so is everything else that definition asks: with one thing left open there is no
number.

A project may have hundreds of documents, and what one call is shown is bounded (`Pool`): all
that they say where it fits, one text for every definition of all of them; else the definition's
own document, and those statements of the others that are nearest to the words of the questions.
How many were not shown is told of.
"""

import json
from collections.abc import Collection, Sequence
from functools import cached_property
from itertools import groupby
from typing import Any, NamedTuple

from pydantic import BaseModel, Field, ValidationError

from core.documents.given_rules import plain
from core.documents.meant_statements import words_of
from core.documents.model import DocumentStatement
from core.prompts import text
from core.query.context import converse_within
from core.query.linking import Bm25
from core.untrusted import BLOCK

TOOL = "record_answers"
ANSWER_TOKENS = 6_000
# How long what the documents say may be, as it is shown, for all of it to be; and how many of
# the nearest statements are where it is not, of the definition's own document and of the others.
SHOWN_CHARS = 90_000
NEAREST = 120
# The most of a statement's words that are shown.
SAID_CHARS = 600


class Said(NamedTuple):
    """A statement of a document, `of` its name."""

    document_id: str
    of: str
    statement: DocumentStatement


class Question(NamedTuple):
    """What a definition leaves open: its name, and what its owner would be asked."""

    name: str
    asks: str

    def said(self) -> str:
        return f"{self.name}: {self.asks}" if self.asks else self.name


class Picked(NamedTuple):
    """A statement that answers a question, and its words that do."""

    said: Said
    quote: str


class _Pick(BaseModel):
    n: int = Field(description="the number of a statement that answers it")
    quote: str = Field(description="the words of that statement that answer it, copied exactly")


class _Answer(BaseModel):
    question: int = Field(description="the question's number")
    by: list[_Pick] = Field(default=[], description="the statements that answer it; none does: []")
    agree: bool = Field(
        default=True,
        description="false where two of them answer it otherwise and both cannot hold",
    )


class Answers(BaseModel):
    answers: list[_Answer]


class Shown(NamedTuple):
    """What a call is shown, numbered from one on: what is shown whatever is asked (`always`),
    those chosen by what is asked, and how many of all there are that it is not."""

    always: list[Said]
    nearest: list[Said]
    left: int

    def each(self) -> list[Said]:
        return [*self.always, *self.nearest]


class Pool:
    """What the documents of a project say, in one order for all of them; `own`: the one whose
    definitions are asked about. Its words are read once for all of those."""

    def __init__(self, said: Sequence[Said], own: str):
        self.document = own
        self.own = [s for s in said if s.document_id == own]
        self.others = [s for s in said if s.document_id != own]
        self.name = self.own[0].of if self.own else ""
        self.whole = [*said] if _fits(said) else self.own if _fits(self.own) else []

    @cached_property
    def _words_of_own(self) -> Bm25:
        return _index(self.own)

    @cached_property
    def _words_of_others(self) -> Bm25:
        return _index(self.others)

    def shown(self, asked: str) -> Shown:
        """What one call is given: all that is said where it fits, one text for whatever any of
        the documents asks; else the definition's own document, or those of it nearest to the
        words `asked`, and those nearest to them of the others."""
        count = len(self.own) + len(self.others)
        if len(self.whole) == count:
            return Shown(self.whole, [], 0)
        near = [] if self.whole else _nearest(self.own, self._words_of_own, asked)
        near += _nearest(self.others, self._words_of_others, asked)
        return Shown(self.whole, near, count - len(self.whole) - len(near))


def _fits(said: Sequence[Said]) -> bool:
    return len(json.dumps(_by_document(said, 1), ensure_ascii=False)) <= SHOWN_CHARS


def _index(among: Sequence[Said]) -> Bm25:
    return Bm25(
        {
            str(at): words_of(f"{s.statement.term}\n{_words(s)}\n{s.statement.evidence.quote}")
            for at, s in enumerate(among)
        }
    )


def _nearest(among: Sequence[Said], index: Bm25, asked: str) -> list[Said]:
    """Those of them that say most of what is asked, a word few of them say counting for more."""
    best = [int(at) for at, _ in index.ranked(sorted(set(words_of(asked))))[:NEAREST]]
    return [among[at] for at in sorted(best)]


def _words(said: Said) -> str:
    return said.statement.text.strip()[:SAID_CHARS]


def _by_document(said: Sequence[Said], first: int) -> list[dict[str, Any]]:
    """Statements as they are shown, numbered from `first`, those of a document together."""
    numbered = enumerate(said, first)
    return [
        {"document": of, "statements": [_as_shown(n, s) for n, s in those]}
        for (_, of), those in groupby(numbered, lambda x: (x[1].document_id, x[1].of))
    ]


def _as_shown(n: int, said: Said) -> dict[str, Any]:
    words, quote = _words(said), said.statement.evidence.quote.strip()[:SAID_CHARS]
    return (
        {"n": n}
        | ({"word": word} if (word := said.statement.term.strip()) else {})
        | {"says": words}
        | ({"quote": quote} if plain(quote) != plain(words) else {})
    )


def tool_spec() -> dict[str, Any]:
    schema = Answers.model_json_schema()
    schema.pop("title", None)
    return {
        "toolSpec": {
            "name": TOOL,
            "description": "Record which statements answer each open question of the definition.",
            "inputSchema": {"json": schema},
        }
    }


def request(
    definition: dict[str, Any],
    questions: Sequence[Question],
    given: Collection[int],
    of: Shown,
    model: str,
) -> dict[str, Any]:
    """The Converse request asking which of the statements shown answer what is open, but those
    `given`. What is shown whatever is asked stands before the definition."""
    said = {"documents": _by_document(of.always, 1)}
    asked = definition | {
        "questions": [
            {"n": n, "about": q.name} | ({"asks": q.asks} if q.asks else {})
            for n, q in enumerate(questions, 1)
        ],
        "given": sorted(given),
    }
    if of.nearest:
        asked["documents"] = _by_document(of.nearest, len(of.always) + 1)
    return {
        "modelId": model,
        "system": [
            {"text": text("documents/answers/system")},
            BLOCK,
            {"text": json.dumps(said, ensure_ascii=False)},
            {"cachePoint": {"type": "default"}},
        ],
        "messages": [
            {"role": "user", "content": [{"text": json.dumps(asked, ensure_ascii=False)}]},
        ],
        "toolConfig": {"tools": [tool_spec()], "toolChoice": {"tool": {"name": TOOL}}},
        "inferenceConfig": {"maxTokens": ANSWER_TOKENS},
    }


def read(
    client: Any, asked: dict[str, Any], questions: int, given: Collection[int], of: Shown
) -> list[list[Picked] | None] | None:
    """What `asked` (`request`) is answered: of each question the statements that answer it, none
    where nothing does, and None where two of them answer it otherwise. None where the model did
    not say."""
    response = converse_within(client, "definitions", **asked)
    blocks = response["output"]["message"]["content"]
    call = next((b["toolUse"] for b in blocks if "toolUse" in b), None)
    if call is None:
        return None
    try:
        answers = Answers.model_validate(call["input"]).answers
    except ValidationError:
        return None
    return held_to_statements(answers, questions, given, of.each())


def held_to_statements(
    answers: Sequence[_Answer], questions: int, given: Collection[int], among: Sequence[Said]
) -> list[list[Picked] | None]:
    """The picks of each question that stand: of a statement shown that the definition was not
    read with, whose own words are those quoted. One that does not stand answers nothing, and the
    question is open with it: what else was picked was to settle it together with that."""
    found: list[list[Picked] | None] = [[] for _ in range(questions)]
    said: dict[int, list[_Answer]] = {}
    for answer in answers:
        said.setdefault(answer.question, []).append(answer)
    for n in range(1, questions + 1):
        picks = {(p.n, p.quote) for a in said.get(n, []) for p in a.by}
        if not all(a.agree for a in said.get(n, [])):
            found[n - 1] = None
            continue
        stand = [
            Picked(among[at - 1], quote)
            for at, quote in sorted(picks)
            if 0 < at <= len(among) and at not in given and _stands(quote, among[at - 1])
        ]
        found[n - 1] = stand if len(stand) == len(picks) else []
    return found


def _stands(quote: str, said: Said) -> bool:
    words = plain(quote)
    return bool(words) and any(
        words in plain(x) for x in (said.statement.text, said.statement.evidence.quote)
    )
