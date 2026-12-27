"""The numbers of a column's values that the texts given say in words.

A query reading a column's values as numbers is held to the numbers it was given
(value_mappings; 2026-12-05 ruling: a scale no one gave is asked, never assumed), and one is
found given where a text writes its figure beside the value or the column. A document often
writes neither: "counts as a quarter of an adult" gives 0.25, "taken off the total" -1, and
of what a code means, never of the code. Such a query was sent back for a number no one gave,
the writing after it lost ten to seventeen seconds and often the right figure (2026-12-25:
of ten such stops in 270 turns of business questions, eight were of numbers the documents
say in words, and two of an ordering, which reads no value as a number).

So before a number is held to be no one's, one model request reads the texts for it. For each
value and its number (Unsourced.missing) it names the text that gives the value a number,
copies the words that do, and says which number they give. The code believes no number the
model finds reasonable: a reading is given only by words found in the very text named, as they
stand, and only where the number read out of them is the query's ("half-day" beside "at two
thirds of the day rate" gives no 0.5). A text may give one value a number for each of its uses
("on counts as 1, off as 0, so one with it is multiplied by 1.5 and one without by 1"): the
model says them all, never which one the query must have meant (a person's own answer, held to
the first of the two alone, was taken for a number no one gave). Units give theirs themselves:
of a weight kept in grams or kilograms, a text that asks for kilograms gives a gram its 0.001
("how many kilograms were moved?" was refused, its 0.001 a number no one gave). An order of
the values (low, medium, high read as 1, 5, 10) is given by no text, and is asked as before.
Each reading is asked about once a question (told_parts), on whichever path; a request that
fails gives none.
"""

import json
import logging
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

from core.bedrock import SHORT_ANSWER_TOKENS, tokens_of
from core.knowledge.model import KnowledgeSnapshot
from core.prompts import text
from core.query.context import converse_within
from core.query.value_mappings import (
    NumberRead,
    Unsourced,
    column_names,
    column_words,
    value_meanings,
)
from core.untrusted import BLOCK

log = logging.getLogger(__name__)

TOOL = "record_given"
# The most characters of the texts one request reads, the question's own first.
MOST_CHARACTERS = 40_000
# How near the number read must be to the query's, as a share of it: a third is written 0.33
# or 0.3333, and a gram is 0.001 of a kilogram but no more than 0.000001 of a tonne.
_NEAR = 0.02

# Reads the readings not known yet of some mappings against the texts given.
type Reader = Callable[[Sequence[Unsourced], Sequence[str]], dict[NumberRead, bool]]


def system() -> str:
    return text("query/given-numbers/system")


def _asked(
    unsourced: Iterable[Unsourced], snapshot: KnowledgeSnapshot | None
) -> dict[NumberRead, dict[str, Any]]:
    """Each reading no text writes in figures, once, as the model is asked about it: its
    column (and what the catalog calls it), its value and what that means, or the values
    listed where it is every other one's, and its number."""
    found: dict[NumberRead, dict[str, Any]] = {}
    for u in unsourced:
        names, means = column_names(u.mapping, snapshot), value_meanings(u.mapping, snapshot)
        for number in u.missing:
            for reading in u.mapping.readings(number):
                _, value, _ = reading
                said = {"column": ", ".join(sorted(names))} if names else {}
                if value:
                    said |= {"value": value} | ({"means": means[value]} if value in means else {})
                else:
                    said |= {"value": None, "listed": dict(u.mapping.pairs)}
                found.setdefault(reading, said | {"as": number})
    return found


def _texts(given: Sequence[str]) -> list[str]:
    """The texts one request reads: each once, in the order given, to MOST_CHARACTERS."""
    kept, size = [], 0
    for words in dict.fromkeys(" ".join(t.split()) for t in given):
        if not words or size + len(words) > MOST_CHARACTERS:
            continue
        kept.append(words)
        size += len(words)
    return kept


def request(
    asked: Sequence[Mapping[str, Any]], texts: Sequence[str], model_id: str
) -> dict[str, Any]:
    """The model request reading which of `asked` the texts give."""
    body = {
        "readings": [{"id": f"N{i}", **one} for i, one in enumerate(asked)],
        "texts": [[f"T{i}", words] for i, words in enumerate(texts)],
    }
    words = {"type": "string"}
    given = {
        "type": "object",
        "properties": {
            "id": words | {"description": "The reading's id"},
            "text": words | {"description": 'The id of the text that gives it a number, or ""'},
            "words": words | {"description": 'The words of that text which do, as written, or ""'},
            "numbers": {
                "type": "array",
                "items": {"type": "number"},
                "description": "The number those words give the value, or each of several",
            },
        },
        "required": ["id", "text", "words", "numbers"],
    }
    return dict(
        modelId=model_id,
        system=[{"text": system()}, BLOCK],
        messages=[{"role": "user", "content": [{"text": json.dumps(body, ensure_ascii=False)}]}],
        toolConfig={
            "tools": [
                {
                    "toolSpec": {
                        "name": TOOL,
                        "description": "What number the texts give each reading, in what words.",
                        "inputSchema": {
                            "json": {
                                "type": "object",
                                "properties": {"given": {"type": "array", "items": given}},
                                "required": ["given"],
                            }
                        },
                    }
                }
            ],
            "toolChoice": {"tool": {"name": TOOL}},
        },
        inferenceConfig={"maxTokens": SHORT_ANSWER_TOKENS},
    )


def given_in(
    response: Mapping[str, Any], numbers: Sequence[float], texts: Sequence[str]
) -> set[int]:
    """The places of the readings (each one's number in `numbers`) a model's answer finds
    given: named with a text listed, words that text holds as they stand, and the reading's
    own number as what they give, or as one of several they do ("a member counts as 1, so
    their fee is multiplied by 0.8"). Anything else gives none."""
    blocks = response.get("output", {}).get("message", {}).get("content", [])
    uses = [b["toolUse"] for b in blocks if isinstance(b, dict) and "toolUse" in b]
    if len(uses) != 1 or not isinstance(uses[0], dict) or uses[0].get("name") != TOOL:
        return set()
    body = uses[0].get("input")
    found = body.get("given") if isinstance(body, dict) else None
    ids = {f"N{i}": i for i in range(len(numbers))}
    held = {f"T{i}": words.casefold() for i, words in enumerate(texts)}
    return {
        place
        for one in (found if isinstance(found, list) else [])
        if isinstance(one, dict)
        and (place := ids.get(str(one.get("id")))) is not None
        and (said := " ".join(str(one.get("words", "")).split()).casefold())
        and said in held.get(str(one.get("text")), "")
        and any(_is(read, numbers[place]) for read in _listed(one.get("numbers")))
    }


def _listed(value: object) -> list[object]:
    return value if isinstance(value, list) else [value]


def _is(read: object, number: float) -> bool:
    """Whether what was read out of the words is the query's number."""
    return (
        isinstance(read, int | float)
        and not isinstance(read, bool)
        and math.isclose(read, number, rel_tol=_NEAR)
    )


def reader(
    client: Any,
    model_id: str,
    snapshot: KnowledgeSnapshot | None,
    spend: Callable[[dict[str, int]], None],
) -> Reader:
    """What tells of some readings whether the texts give them, by one request of
    `model_id`, its tokens told to `spend`."""

    def read(unsourced: Sequence[Unsourced], given: Sequence[str]) -> dict[NumberRead, bool]:
        asked = _asked(unsourced, snapshot)
        texts = _texts([*given, *(w for u in unsourced for w in column_words(u.mapping, snapshot))])
        if not asked or not texts:
            return dict.fromkeys(asked, False)
        try:
            response = converse_within(
                client, "given_numbers", **request(list(asked.values()), texts, model_id)
            )
        except Exception as error:  # a help: the numbers are held to be no one's, as before
            log.warning("given_numbers.read_failed error=%s", type(error).__name__)
            return dict.fromkeys(asked, False)
        spend(tokens_of(response.get("usage", {})))
        found = given_in(response, [number for _, _, number in asked], texts)
        log.info("given_numbers.read asked=%d given=%d", len(asked), len(found))
        return {reading: place in found for place, reading in enumerate(asked)}

    return read
