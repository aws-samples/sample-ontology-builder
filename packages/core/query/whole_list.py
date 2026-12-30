"""A table that lists every registered thing it is broken down by, where a document has it so.

A table is made of the rows a question counts, so a branch that no row names has none in it. A
document of the business may have it listed all the same, and say what is written there ("a
report by branch lists every branch: one with nothing is left empty, not written as 0"). The
document's analysis reads such a rule as one of which groups a table shows (documents/bearings,
role empty: GivenRule.groups), and the writer of the spec is given it among some hundreds of
others. Of 18 answers to business questions that such a rule was of, the writer listed every
one (Dimension.fill) in 11 and left the rule out, saying nothing, in 7 (2026-12-27).

So the code looks for it. Once a spec broken down by things has run, and such a rule is given,
one short request reads whether one of them holds for this table and what it has written for a
thing with nothing (`read_listing`): the question, what the table is by, what it shows, and
those rules alone. A rule is of tables by one thing, and a question may ask only for those that
had something ("which branches had a complaint"), so which holds is read, never matched by
words. Where one does the code writes it (`every_listed`): each breakdown asked of every
registered thing, its figures left empty where the rule has them so (Dimension.blank), the
spec otherwise as it was, and run again. The answer names the document (document.whole_list).

The rules may have fewer than all that are registered listed ("every gallery that was lit that
week"), and the words by which they do are read with them (Listing.only). A table of all of them
is then not what they say: a thing they leave out would stand there with nothing. Of the eight
businesses tried two had such a rule, and each of the ten tables listed whole by it had one or two
lines too many (2026-12-28). So where one with nothing would be shown, or is shown by a writer
that asked for every one itself, the question is a later path's, which is given the rule
(RuleUnheld).

The answer stays as it was where no such rule is given or none holds, where the request or the
second query fails, where the plan makes no such list, and where the list adds no row or more
than are shown. A writer that asked for every one itself is held to what the rule has written
for one with nothing.
A follow-up that keeps such a breakdown keeps what it shows (`kept_empty`); its writer is never
shown the mark, which is the code's (`as_written`).
"""

import json
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from core.analysis.athena import QueryResult
from core.bedrock import SHORT_ANSWER_TOKENS, tokens_of
from core.knowledge.model import KnowledgeSnapshot
from core.prompts import text
from core.query.context import converse_within
from core.query.document_names import letters
from core.query.notes import Note, note
from core.query.rules_unheld import RuleUnheld
from core.query.spec import Dimension, QuerySpec
from core.query.spec_result import zero
from core.untrusted import BLOCK

log = logging.getLogger(__name__)

# The most rules one request reads, of those the question reaches first (given_rules): a
# document has one or a few.
MOST_RULES = 20
TOOL = "record_listing"


@dataclass(frozen=True)
class Listing:
    """The rule a table lists every one by (documents.evidence.GivenRule), whether it has the
    figures of one with nothing left empty, not written as 0, and the rule that has fewer than all
    that are registered listed, itself or another of those given: none, where all of them are."""

    rule: Mapping[str, Any]
    blank: bool
    only: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class Whole[Ready]:
    """An answer listing every one: its spec, what ran, the rows, what is said of them, and
    the rule it is listed by."""

    spec: QuerySpec
    ready: Ready
    rows: QueryResult
    said: list[Note]
    ruled: Note


def system() -> str:
    return text("query/whole-list/system")


def listing_rules(snapshot: KnowledgeSnapshot) -> list[Mapping[str, Any]]:
    """What the documents say of which groups a table shows, of the rules given the question."""
    return [r for r in snapshot._document_rules if getattr(r, "groups", False)][:MOST_RULES]


def request(
    question: str,
    told: Sequence[Mapping[str, Any]],
    by: Sequence[str],
    columns: Sequence[str],
    rules: Sequence[Mapping[str, Any]],
    model_id: str,
) -> dict[str, Any]:
    """The model request reading whether a table `by` things lists every one of them."""
    numbered = [
        {"number": n, "says": r.get("says", ""), "document": r.get("document", "")}
        for n, r in enumerate(rules, 1)
    ]
    asked = {
        "question": question,
        **({"told": list(told)} if told else {}),
        "by": list(by),
        "columns": list(columns),
        "rules": numbered,
    }
    fields = {
        "lists": {"type": "string", "enum": ["every", "counted"]},
        "rule": {"type": "integer"},
        "only": {"type": "array", "items": {"type": "string"}},
        "nothing": {"type": "string", "enum": ["blank", "zero", "unsaid"]},
    }
    tool = {
        "name": TOOL,
        "description": "Whether the table lists every one.",
        "inputSchema": {"json": {"type": "object", "properties": fields, "required": [*fields]}},
    }
    return dict(
        modelId=model_id,
        system=[{"text": system()}, BLOCK],
        messages=[{"role": "user", "content": [{"text": json.dumps(asked, ensure_ascii=False)}]}],
        toolConfig={"tools": [{"toolSpec": tool}], "toolChoice": {"tool": {"name": TOOL}}},
        inferenceConfig={"maxTokens": SHORT_ANSWER_TOKENS},
    )


def listing_of(response: Mapping[str, Any], rules: Sequence[Mapping[str, Any]]) -> Listing | None:
    """What a model's answer reads: one call of the tool naming a rule of those given that
    the table lists every one by. Anything else is none."""
    blocks = response.get("output", {}).get("message", {}).get("content", [])
    uses = [b["toolUse"] for b in blocks if isinstance(b, dict) and "toolUse" in b]
    given = uses[0].get("input") if len(uses) == 1 and uses[0].get("name") == TOOL else None
    if not isinstance(given, dict) or given.get("lists") != "every":
        return None
    number, only = given.get("rule"), given.get("only")
    if not isinstance(number, int) or not 1 <= number <= len(rules):
        return None
    if not isinstance(only, list) or not all(isinstance(words, str) for words in only):
        return None
    rule, words = rules[number - 1], [w for w in map(letters, only) if w]
    # The one of them those words are of, or the one it goes by where they are told otherwise.
    some = next((r for r in rules if words and words[0] in letters(r.get("says", ""))), rule)
    return Listing(rule, given.get("nothing") == "blank", some if words else None)


def read_listing(
    client: Any,
    model_id: str,
    question: str,
    told: Sequence[Mapping[str, Any]] | None,
    by: Sequence[str],
    columns: Sequence[str],
    rules: Sequence[Mapping[str, Any]],
) -> tuple[Listing | None, dict[str, int]]:
    """The rule the table lists every one by (listing_of), and the tokens spent. None where
    the request fails: the answer stands as it was."""
    try:
        response = converse_within(
            client, "listing", **request(question, told or (), by, columns, rules, model_id)
        )
    except Exception as error:
        log.warning("listing.read_failed error=%s", type(error).__name__)
        return None, {}
    found = listing_of(response, rules)
    log.info(
        "listing.read rules=%d every=%s blank=%s some=%s",
        len(rules),
        found is not None,
        found is not None and found.blank,
        found is not None and found.only is not None,
    )
    return found, tokens_of(response.get("usage", {}))


def every_listed[Ready](
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    rows: QueryResult,
    *,
    read: Callable[[list[Mapping[str, Any]]], Listing | None],
    compiled: Callable[[QuerySpec], Ready | None],
    run: Callable[[Ready], tuple[QueryResult, list[Note]] | None],
) -> Whole[Ready] | None:
    """The answer of `spec`, whose rows are `rows`, with every one of the things it is broken
    down by, None where it stands (module doc). `read`: the rule it is listed by; `compiled`:
    a spec made ready to run, None where the plan does not make it; `run`: its rows and what
    is said of them, None where it did not run. Raises RuleUnheld where the rules have fewer
    than all of them listed, and one with nothing is or would be."""
    if not of_things(spec) or not rows.rows or len(rows.rows) > spec.limit:
        return None
    asked = any(d.fill for d in spec.dimensions)
    nothing = _with_nothing(rows.rows, len(spec.measures))
    if asked and not nothing:
        return None
    if not (rules := listing_rules(snapshot)) or compiled(whole(spec)) is None:
        return None
    if (listing := read(rules)) is None:
        return None
    if asked and listing.only is not None:
        raise _of_some(listing.only)
    if asked and not (listing.blank and any(nothing)):
        return None
    every = whole(spec, blank=listing.blank)
    if (ready := compiled(every)) is None or (ran := run(ready)) is None:
        return None
    found, said = ran
    if not asked and not len(rows.rows) < len(found.rows) <= spec.limit:
        return None
    if listing.only is not None:
        raise _of_some(listing.only)
    log.info("listing.applied rows=%d of=%d", len(rows.rows), len(found.rows))
    by = ", ".join(d.label for d in every.dimensions if d.fill)
    ruled = note("document.whole_list", breakdown=by, document=listing.rule.get("document", ""))
    return Whole(every, ready, found, said, ruled)


def of_things(spec: QuerySpec) -> bool:
    """Whether a spec's answer is a table of figures by things that a rule of which are listed
    may be of: by no time bucket (a calendar's), not its first rows alone, and not one the
    code has left the figures of one with nothing empty in already."""
    by = spec.dimensions
    if not by or not spec.measures or spec.top is not None or spec.offset:
        return False
    return not any(d.time_grain is not None or d.blank for d in by)


def whole(spec: QuerySpec, blank: bool = False) -> QuerySpec:
    """`spec` with every one of the things each breakdown is by, or of those its writer asked
    every one of; the figures of one with nothing left empty where `blank`."""
    asked = any(d.fill for d in spec.dimensions)

    def every(d: Dimension) -> Dimension:
        return d if asked and not d.fill else d.model_copy(update={"fill": True, "blank": blank})

    return spec.model_copy(update={"dimensions": [every(d) for d in spec.dimensions]})


def _of_some(rule: Mapping[str, Any]) -> RuleUnheld:
    return RuleUnheld("only some of them are listed", str(rule.get("says", "")))


def _with_nothing(rows: Sequence[Sequence[Any]], figures: int) -> list[list[Any]]:
    """The figures (each after what the table is by) of the rows that show a thing with nothing:
    those of them written as 0, none being of any other value."""
    shown = ([v for v in row[-figures:] if v is not None] for row in rows)
    return [values for values in shown if all(zero(v) for v in values)]


def kept_empty(spec: QuerySpec, previous: QuerySpec | None) -> QuerySpec:
    """A follow-up's spec with the figures of one with nothing left empty where the answer
    before it has them so and it asks every one of the same things."""
    if previous is None or not any(d.blank for d in previous.dimensions):
        return spec
    before = {(d.table, d.column) for d in previous.dimensions if d.blank}
    kept = [
        d.model_copy(update={"blank": True})
        if d.fill and d.time_grain is None and (d.table, d.column) in before
        else d
        for d in spec.dimensions
    ]
    return spec if kept == spec.dimensions else spec.model_copy(update={"dimensions": kept})


def as_written(spec: QuerySpec) -> QuerySpec:
    """`spec` as its writer is shown it: without the marks that are the code's, this one and that
    of what is left out of the list (query/roster_kinds.py)."""
    if not any(d.blank or d.unlisted for d in spec.dimensions):
        return spec
    plain = {"blank": False, "unlisted": None}
    shown = [d.model_copy(update=plain) if d.blank or d.unlisted else d for d in spec.dimensions]
    return spec.model_copy(update={"dimensions": shown})
