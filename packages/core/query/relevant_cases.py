"""Which of the confirmed cases found for a question it can use: one bounded model reading
before any of them is shown to its writers.

A case is found for a question by its words and its meaning (application/questions/
verified_examples: words merged with meaning past a cosine, every case of a small project
kept), and found is not relevant: in the 2026-12-10 retrieval check an unrelated Korean
question's nearest case was nearer by meaning (0.60) than a right English-to-Korean pair
(0.53), and a case of the same table is no case of the same calculation (a month-end
balance for each day's balance added up over a month). A case whose condition reads a word
otherwise than the question's definitions in hand would be copied against them.

So the cases left after the search and the checks (verified_examples.excluded) are read in
one request beside the question: for each, whether it offers a business topic or a
calculation pattern this request can use, conflicting with none of the definitions and
conditions in hand. Each is listed (`Candidate`) by its question, what it computes in
code's words, its spec as its writer wrote it (worked_examples.shown) or, of an SQL example
alone, its SQL, the metrics it computes by id with how the knowledge computes each now
(`metric_said`: its aggregation, conditions, what its number is in time), the definitions
it was read with, and the code's evidence of its metrics: those the question's knowledge
search found (none ran: None), those whose name the question says (`named_metrics`, by the
knowledge's own names). A metric found or named is strong evidence, never a requirement:
an aggregate of columns, a compound calculation names none. Another period or value
alone leaves a case usable (the same revenue for another month). A state read at a moment
stays that state summed or ranked across what holds it then, and is another calculation
added up over a period's days: words that leave open which axis they add it up along are
read unclear (the 2026-12-10 review), and the case is left out.

The model answers each case usable, unrelated, conflicts or unclear, with a short reason.
Only a case read usable is shown; any other verdict, a case it said nothing of, or said two
verdicts of, is left out, its verdict the reason in the question's trace. The reading
failing (relevant.read_failed) or late: none shown (verified_examples). Its words are the
project's data: they go to the question's own model, a Claude model, never elsewhere.
"""

import json
import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from core.bedrock import SHORT_ANSWER_TOKENS, tokens_of
from core.knowledge.document_definitions import concept_names, said_at
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
from core.knowledge.name_collisions import names_of
from core.prompts import text
from core.query.context import converse_within
from core.query.definition_choice import document_terms
from core.query.held import is_session
from core.untrusted import BLOCK

log = logging.getLogger(__name__)

TOOL = "record_relevant"
VERDICTS = ("usable", "unrelated", "conflicts", "unclear")
# The most cases one reading lists, and the longest one listed (its words as sent): one
# past it is left out unread, never cut (a spec or a condition read in half).
MOST_LISTED = 6
LISTED_CHARS = 6000
# The question's definitions in hand as listed: at most so many, each meaning so long.
MOST_IN_HAND = 12
_MEANING = 300
# A reason as it is kept, at most so many characters.
_WHY = 160
# A listed case's id (C0, C1, ...): this request's own alias, read back here only.
_ID = re.compile(r"C(0|[1-9][0-9]*)")


def system() -> str:
    return text("query/relevant-cases/system")


@dataclass(frozen=True)
class Candidate:
    """A case as its reading lists it (module doc). `metrics`: each it computes by id, as
    metric_said says it; `definitions`: each {"word", "meaning", "source"}; `found`: its
    metrics the question's knowledge search found (None: none ran); `named`: its metrics
    whose name the question says."""

    question: str
    computes: str
    spec: Mapping[str, Any] | None
    sql: str
    metrics: Mapping[str, Mapping[str, Any]]
    definitions: Sequence[Mapping[str, str]] = ()
    found: Sequence[str] | None = None
    named: Sequence[str] = ()

    def payload(self, at: int) -> dict[str, Any]:
        return {
            "id": f"C{at}",
            "question": self.question,
            "computes": self.computes,
            **({"spec": dict(self.spec)} if self.spec is not None else {"sql": self.sql}),
            "metrics": {i: dict(m) for i, m in self.metrics.items()},
            "definitions": [dict(d) for d in self.definitions],
            "metric_evidence": {
                "found": None if self.found is None else list(self.found),
                "named": list(self.named),
            },
        }

    def size(self) -> int:
        """Its length as it is sent."""
        return len(json.dumps(self.payload(0), ensure_ascii=False))


@dataclass(frozen=True)
class Reading:
    """What a reading said of each case listed, in their order: its verdict (None: none, or
    two different ones) and its reason; and the tokens it spent."""

    verdicts: tuple[str | None, ...]
    why: tuple[str, ...]
    tokens: dict[str, int] = field(default_factory=dict)


def _cut(words: str, most: int) -> str:
    flat = " ".join(words.split())
    return flat if len(flat) <= most else flat[: most - 1] + "…"


def metric_said(metric: MetricKnowledge) -> dict[str, Any]:
    """A metric as a reading of cases is given it: its label, how the knowledge computes it
    now (its aggregation of its column over its table, its conditions, the metric it is
    divided by), what its number is in time where that was measured (an event counted in a
    period, a state at a moment: a month's sum is no balance at its end), its description."""
    said: dict[str, Any] = {
        "label": metric.label or metric.name,
        "computes": f"{metric.aggregation}({metric.target_column or '*'})",
        "table": metric.table,
    }
    if metric.filters:
        said["where"] = [
            f"{f.column} {f.op} {f.value if isinstance(f.value, str) else list(f.value)}"
            for f in metric.filters
        ]
    if metric.divide_by:
        said["divided_by"] = metric.divide_by
    if metric.time_semantics not in (None, "unknown"):
        said["in_time"] = metric.time_semantics
    if metric.description.strip():
        said["description"] = _cut(metric.description, _MEANING)
    return said


def in_hand(snapshot: KnowledgeSnapshot, question: str) -> list[dict[str, str]]:
    """What the question's words are defined as now, as its writer is given them: its
    conversation's definitions (session terms), the documents' it is read with for the
    words it says (definition_choice.document_terms), and the knowledge's terms it says
    (said_at); each word once, in that order, at most MOST_IN_HAND, its meaning cut to
    _MEANING characters."""
    names = concept_names(snapshot)
    said = [
        *((t, "conversation") for t in snapshot.terms if is_session(t)),
        *((t, "document") for t in document_terms(snapshot, question)),
        *(
            (t, "knowledge")
            for t in snapshot.terms
            if not is_session(t)
            and any(
                said_at(snapshot, w, question, names=names) is not None
                for w in [t.term, *t.synonyms]
            )
        ),
    ]
    found: dict[str, dict[str, str]] = {}
    for t, source in said:
        key = t.term.strip().casefold()
        if key and key not in found and t.meaning.strip():
            found[key] = {"word": t.term, "meaning": _cut(t.meaning, _MEANING), "source": source}
    return list(found.values())[:MOST_IN_HAND]


def named_metrics(snapshot: KnowledgeSnapshot, question: str) -> frozenset[str]:
    """The valid metrics whose name (its label, the alias its label ends with, a synonym:
    names_of) the question says as a word of its own, exactly: what it asks for by the
    knowledge's own names, code's evidence beside a case's metrics."""
    names = concept_names(snapshot)
    return frozenset(
        m.id
        for m in snapshot.metrics
        if m.status == "valid"
        and any(
            said_at(snapshot, n, question, exact=True, names=names) is not None for n in names_of(m)
        )
    )


def request(
    question: str,
    held: Sequence[Mapping[str, str]],
    listed: Sequence[Candidate],
    model_id: str,
) -> dict[str, Any]:
    """The model request reading each listed case against the question and the definitions
    it has in hand (`held`): the task in the system prompt, the rest in the message."""
    asked = {
        "question": question,
        "in_hand": [dict(d) for d in held],
        "cases": [c.payload(i) for i, c in enumerate(listed)],
    }
    one = {
        "type": "object",
        "properties": {
            "id": {"type": "string", "description": "A listed case's id"},
            "why": {"type": "string", "description": "Why, in one short sentence"},
            "verdict": {"type": "string", "enum": list(VERDICTS)},
        },
        "required": ["id", "why", "verdict"],
    }
    return dict(
        modelId=model_id,
        system=[{"text": system()}, BLOCK, {"cachePoint": {"type": "default"}}],
        messages=[{"role": "user", "content": [{"text": json.dumps(asked, ensure_ascii=False)}]}],
        toolConfig={
            "tools": [
                {
                    "toolSpec": {
                        "name": TOOL,
                        "description": "Each listed case's verdict for this question.",
                        "inputSchema": {
                            "json": {
                                "type": "object",
                                "properties": {"cases": {"type": "array", "items": one}},
                                "required": ["cases"],
                            }
                        },
                    }
                }
            ],
            "toolChoice": {"tool": {"name": TOOL}},
        },
        inferenceConfig={"maxTokens": SHORT_ANSWER_TOKENS},
    )


def verdicts(
    response: Mapping[str, Any], count: int
) -> tuple[tuple[str | None, ...], tuple[str, ...]]:
    """Each of the `count` listed cases' verdict and reason, as a model's answer says them:
    one call of the tool, each case by its id. A case it says nothing of, or two different
    verdicts of, has none (None); anything else said is none of any case."""
    unsaid: tuple[tuple[str | None, ...], tuple[str, ...]] = ((None,) * count, ("",) * count)
    blocks = response.get("output", {}).get("message", {}).get("content", [])
    uses = [b["toolUse"] for b in blocks if isinstance(b, dict) and "toolUse" in b]
    if len(uses) != 1 or not isinstance(uses[0], dict) or uses[0].get("name") != TOOL:
        return unsaid
    given = uses[0].get("input")
    cases = given.get("cases") if isinstance(given, dict) else None
    if not isinstance(cases, list):
        return unsaid
    said: dict[int, tuple[str, str]] = {}
    twice: set[int] = set()
    for one in cases:
        named = one.get("id") if isinstance(one, dict) else None
        found = _ID.fullmatch(named) if isinstance(named, str) else None
        at = int(found.group(1)) if found else -1
        verdict = one.get("verdict") if isinstance(one, dict) else None
        if not 0 <= at < count or verdict not in VERDICTS:
            continue
        why = one.get("why")
        if at in said and said[at][0] != verdict:
            twice.add(at)
        said.setdefault(at, (verdict, _cut(why, _WHY) if isinstance(why, str) else ""))
    return (
        tuple(None if i in twice or i not in said else said[i][0] for i in range(count)),
        tuple(said[i][1] if i in said else "" for i in range(count)),
    )


def read_relevant(
    client: Any,
    model_id: str,
    question: str,
    held: Sequence[Mapping[str, str]],
    listed: Sequence[Candidate],
) -> Reading:
    """Each of `listed`'s verdict for `question` (verdicts), and the tokens spent."""
    response = converse_within(client, "relevant", **request(question, held, listed, model_id))
    found, why = verdicts(response, len(listed))
    counted = {str(v): found.count(v) for v in (*VERDICTS, None) if found.count(v)}
    log.info("relevant.read listed=%d %s", len(listed), json.dumps(counted))
    return Reading(found, why, tokens_of(response.get("usage", {})))
