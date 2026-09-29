"""A path's catalog cut toward TARGET_TOKENS when the knowledge it renders is past it.

Below the target the catalog is rendered as it always was, byte for byte. Past it, the
kinds of detail are taken out one at a time, in TRIM_ORDER, until the prompt is within
the target; one still past it is sent as it is then (the model's window is the hard
line, context.CONTEXT_BUDGET), and said so. Every cut is logged, and an answer written
over a cut catalog carries the note catalog.trimmed.

Each kind is taken out of the knowledge the prompt shows, never out of what the answer
is compiled and checked against: a value not shown is still a value.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass

from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query.context import estimated_tokens

log = logging.getLogger(__name__)

# The prompt size a path's catalog is cut toward: where a cold question's cost and time
# grew past what the paths take today (question_context_scale.md). Not a limit.
TARGET_TOKENS = 200_000
# Sample values of columns whose values name no category (an id, a time, an amount):
# rarely what a question filters by.
_VALUELESS_ROLES = {"identifier", "time", "measure"}
# A code list past this many codes keeps its first ones.
CODES_KEPT = 40


def _values_of_non_categories(snapshot: KnowledgeSnapshot) -> KnowledgeSnapshot:
    return snapshot.model_copy(
        update={
            "tables": [
                t.model_copy(
                    update={
                        "columns": [
                            c.model_copy(update={"values": []}) if c.role in _VALUELESS_ROLES else c
                            for c in t.columns
                        ]
                    }
                )
                for t in snapshot.tables
            ]
        }
    )


def _code_lists_capped(snapshot: KnowledgeSnapshot) -> KnowledgeSnapshot:
    return snapshot.model_copy(
        update={
            "code_domains": [
                d.model_copy(update={"values": dict(list(d.values.items())[:CODES_KEPT])})
                for d in snapshot.code_domains
            ]
        }
    )


def _column_synonyms(snapshot: KnowledgeSnapshot) -> KnowledgeSnapshot:
    return snapshot.model_copy(
        update={
            "tables": [
                t.model_copy(
                    update={"columns": [c.model_copy(update={"synonyms": []}) for c in t.columns]}
                )
                for t in snapshot.tables
            ]
        }
    )


# kind -> how it is taken out of the knowledge shown; a kind with none (alike) is one the
# path's renderer leaves out itself, told by the kinds taken.
_TAKEN: dict[str, Callable[[KnowledgeSnapshot], KnowledgeSnapshot] | None] = {
    "values.non_category": _values_of_non_categories,
    "alike": None,
    "code_lists.capped": _code_lists_capped,
    "column_synonyms": _column_synonyms,
}
TRIM_ORDER = tuple(_TAKEN)


@dataclass(frozen=True)
class Fitted:
    """The catalog text a path sends, and what was taken out to fit it."""

    text: str
    dropped: tuple[str, ...] = ()


def fit(
    path: str,
    snapshot: KnowledgeSnapshot,
    render: Callable[[KnowledgeSnapshot, frozenset[str]], str],
    around: str,
    kinds: tuple[str, ...] = TRIM_ORDER,
) -> Fitted:
    """`render(snapshot, taken)`: the path's catalog text with the kinds `taken` out;
    `around`: the rest of its prompt (system, tools), counted with it."""
    text = render(snapshot, frozenset())
    before = estimated_tokens(around + text)
    if before <= TARGET_TOKENS:
        return Fitted(text)
    shown, taken = snapshot, ()
    size = before
    for kind in kinds:
        step = _TAKEN[kind]
        if step is not None:
            shown = step(shown)
        taken = (*taken, kind)
        text = render(shown, frozenset(taken))
        size = estimated_tokens(around + text)
        if size <= TARGET_TOKENS:
            break
    log.warning(
        "context.trimmed path=%s from=%d to=%d dropped=[%s]%s",
        path,
        before,
        size,
        ",".join(taken),
        " over_target" if size > TARGET_TOKENS else "",
    )
    return Fitted(text, taken)
