"""What has become of the questions a definition asked, once it was told more.

A definition that is left open for want of the rows a rule leaves out is read again with them
(application.documents.calculation_readings, tell_rows). What it had asked besides is not answered
by that, and a reading that asks it no more has not said so: of a figure that asked which moves
were trials, and whether the ones called off count, the second question was gone with the first
(2026-12-30 review). Here a model is shown those questions beside the rules with their rows, and
beside what is asked since, and says of each whether one of the rules answers it or it is asked
again (`read`). What is neither is open still.

The rows alone and the rule they are of are shown, none of the document's other words: the questions
were asked with those. An answer stands only where the words it quotes are the rule's, or those of
its rows. A question that is asked again in other words is one question to the person who answers.
"""

import json
from collections.abc import Collection, Sequence
from typing import Any, NamedTuple

from pydantic import BaseModel, Field, ValidationError

from core.documents.given_rules import plain
from core.documents.open_answers import Question
from core.prompts import text
from core.query.context import converse_within
from core.untrusted import BLOCK

TOOL = "record_asked_before"
ANSWER_TOKENS = 4_000


class RuleTold(NamedTuple):
    """A rule with the rows it was read to leave out, as SQL; `quote`: the document's own words of
    it, where those are others."""

    says: str
    quote: str
    rows: str


class _By(BaseModel):
    n: int = Field(description="the number of a rule that answers it")
    quote: str = Field(description="the words of the rule, or of its rows, that do, copied exactly")


class _Became(BaseModel):
    question: int = Field(description="the number of a question in `before`")
    by: list[_By] = Field(default=[], description="the rules that answer it; none does: []")
    same_as: int = Field(
        default=0, description="the number of the question in `now` that asks all of it; none: 0"
    )


class Became(BaseModel):
    questions: list[_Became]


def tool_spec() -> dict[str, Any]:
    schema = Became.model_json_schema()
    schema.pop("title", None)
    return {
        "toolSpec": {
            "name": TOOL,
            "description": "Record what has become of each question that was asked before.",
            "inputSchema": {"json": schema},
        }
    }


def request(
    definition: dict[str, Any],
    rules: Sequence[RuleTold],
    before: Sequence[Question],
    now: Sequence[Question],
    model: str,
) -> dict[str, Any]:
    """The Converse request asking what has become of the questions `before`, each by its number
    from one on, as those of `now` are."""
    asked = definition | {
        "rules": [
            {"n": n, "says": r.says} | ({"quote": r.quote} if r.quote else {}) | {"rows": r.rows}
            for n, r in enumerate(rules, 1)
        ],
        "before": _as_shown(before),
        "now": _as_shown(now),
    }
    return {
        "modelId": model,
        "system": [{"text": text("documents/answers/asked-before")}, BLOCK],
        "messages": [
            {"role": "user", "content": [{"text": json.dumps(asked, ensure_ascii=False)}]},
        ],
        "toolConfig": {"tools": [tool_spec()], "toolChoice": {"tool": {"name": TOOL}}},
        "inferenceConfig": {"maxTokens": ANSWER_TOKENS},
    }


def _as_shown(questions: Sequence[Question]) -> list[dict[str, Any]]:
    return [
        {"n": n, "about": q.name} | ({"asks": q.asks} if q.asks else {})
        for n, q in enumerate(questions, 1)
    ]


def read(client: Any, asked: dict[str, Any]) -> Became | None:
    """What `asked` (`request`) is answered; None where the model did not say."""
    response = converse_within(client, "definitions", **asked)
    blocks = response["output"]["message"]["content"]
    call = next((b["toolUse"] for b in blocks if "toolUse" in b), None)
    if call is None:
        return None
    try:
        return Became.model_validate(call["input"])
    except ValidationError:
        return None


def open_still(said: Became, rules: Sequence[RuleTold], before: int, now: int) -> Collection[int]:
    """The places, from none on, of the questions asked before that are open still: all but each
    that is asked again, or that rules answer by words that are theirs. One a model says two
    things of is open."""
    each: dict[int, list[bool]] = {}
    for one in said.questions:
        words = [_says(rules, by) for by in one.by]
        gone = 0 < one.same_as <= now or (bool(words) and all(words))
        each.setdefault(one.question, []).append(gone)
    return [n for n in range(before) if not (each.get(n + 1) and all(each[n + 1]))]


def _says(rules: Sequence[RuleTold], by: _By) -> bool:
    """Whether the words quoted of a rule are its own, or those of its rows."""
    words = plain(by.quote)
    return (
        bool(words) and 0 < by.n <= len(rules) and any(words in plain(x) for x in rules[by.n - 1])
    )
