"""Confirmed answers shown to the QuerySpec writer as worked examples: how a question like
this one was computed and approved, never this question's answer.

An example is a person's confirmed case (application/questions/verified_examples.py): its
question, its spec as its writer wrote it (`shown`: the computation alone, none of the
words its writer reasoned in, none of what the code placed after it, a default filter, a
family's members, a defined concept's rows) and the values its own question gave
(`parameters`). Its days are as that writer wrote them: a relative period its kind ("last
month", found again from this question's day), a stated one its days and quote.

The examples go to the writer's request alone (intent.written), in a block of their own
with its rule, only when there are some: without, the request is as it was, byte for
byte. They are read when the first request is written (`showing` holds how to read them:
a case is picked by a search and a model's reading, application/questions/
verified_examples), so a question answered before its writer is asked reads none.
Nothing of them is what this question was given: the values a written condition may be
said by are the question's, the person's replies and the knowledge's (untold_values, read
from the question's payload, which holds no example), so a value copied from an example
is sent back as one no one gave.
"""

import hashlib
import json
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from core.knowledge.model import KnowledgeSnapshot, TermKnowledge
from core.prompts import text
from core.query.held import is_session
from core.query.kept_units import as_written
from core.query.spec import Condition, QuerySpec
from core.query.whole_list import as_written as listed_as_written

# Of a written spec, what is no computation: the words its writer reasoned in, a question
# back, its parts, and what the code places after it is written (its schema leaves those
# out: near, combined, defaulted, counted_once), or never reads of a confirmed answer.
UNSHOWN = frozenset(
    {
        "answerable",
        "reason",
        "said",
        "chat",
        "unsupported",
        "refused_for",
        "lacks",
        "clarify",
        "parts",
        "assumed_terms",
        "near",
        "combined",
        "defaulted",
        "counted_once",
    }
)


@dataclass(frozen=True)
class WorkedExample:
    question: str
    spec: dict[str, Any]
    parameters: tuple[dict[str, Any], ...]

    def payload(self) -> dict[str, Any]:
        return {
            "question": self.question,
            "spec": self.spec,
            **({"parameters": list(self.parameters)} if self.parameters else {}),
        }

    def size(self) -> int:
        """Its length as it is sent."""
        return len(json.dumps(self.payload(), ensure_ascii=False))


def _placed(condition: Any) -> bool:
    """A condition the code placed for a concept a person defined (defined_concepts)."""
    return isinstance(condition, Condition) and condition.defined is not None


def shown(written: QuerySpec) -> dict[str, Any]:
    """The computation of a spec as its writer wrote it: its fields as written, the ones
    that are no computation left out (UNSHOWN), a defined concept's placed rows, the units
    code gives its figures in and what it marks of a table that lists every one too."""
    own = [c for c in written.filters if not _placed(c)]
    spec = listed_as_written(as_written(written.model_copy(update={"filters": own})))
    return spec.model_dump(mode="json", exclude_defaults=True, exclude=set(UNSHOWN))


def parameters(written: QuerySpec) -> tuple[dict[str, Any], ...]:
    """The values its own question gave, each where the spec holds it: a condition's
    value, the period (its days and quote, or its kind relative to the day), how many of
    the top. A metric's own numbers are the metric's, never one of them."""
    found: list[dict[str, Any]] = []
    for at, condition in enumerate(written.filters):
        if isinstance(condition, Condition) and not _placed(condition) and condition.value:
            found.append({"at": f"filters[{at}].value", "value": condition.value})
    if written.period is not None:
        found.append(
            {
                "at": "period",
                "value": written.period.model_dump(
                    mode="json", exclude_defaults=True, include={"start", "end", "quote"}
                ),
            }
        )
    if written.period_relative is not None:
        found.append(
            {
                "at": "period_relative",
                "value": written.period_relative.model_dump(mode="json", exclude_defaults=True),
            }
        )
    if written.top is not None:
        found.append({"at": "top.n", "value": written.top.n})
    return tuple(found)


def example(question: str, written: QuerySpec) -> WorkedExample:
    return WorkedExample(question, shown(written), parameters(written))


def _digest(term: TermKnowledge) -> str:
    """Of what a conversation's definition says, not of where or by whom it was said: two
    conversations defining a word alike hold one definition."""
    said = term.model_dump(mode="json", exclude={"source", "added_by", "added_at"})
    canonical = json.dumps(said, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def conversation_definitions(snapshot: KnowledgeSnapshot) -> dict[str, str]:
    """The definitions of the conversation an answer is read in (its session terms,
    held.is_session), each word's digest: what it may have read beside the project's
    knowledge, which no other conversation holds unless it defines each word alike."""
    return {t.term.strip().casefold(): _digest(t) for t in snapshot.terms if is_session(t)}


_SHOWN: ContextVar[Callable[[], Sequence[WorkedExample]]] = ContextVar(
    "worked_examples", default=lambda: ()
)


@contextmanager
def showing(examples: Callable[[], Sequence[WorkedExample]]) -> Iterator[None]:
    """The writer's requests in this context carry what `examples` reads, read when the
    first of them is written (payload; its caller reads them once)."""
    token = _SHOWN.set(examples)
    try:
        yield
    finally:
        _SHOWN.reset(token)


def payload() -> dict[str, Any]:
    """The examples' block of the writer's request, with its rule; none without examples."""
    examples = tuple(_SHOWN.get()())
    if not examples:
        return {}
    return {
        "worked_examples": {
            "examples": [e.payload() for e in examples],
            "rule": text("query/intent/worked-examples"),
        }
    }
