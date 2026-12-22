"""A path's catalog cut toward TARGET_TOKENS when the knowledge it renders is past it.

Below the target the catalog is rendered as it always was, byte for byte. Past it, the
kinds of detail are taken out one at a time, in TRIM_ORDER, until the prompt is within
the target; a query still past it is refused before a model call. The knowledge editor
retains its separate model-context budget. Every cut is logged, and an answer written
over a cut catalog carries the note catalog.trimmed.

Each kind is taken out of the knowledge the prompt shows, never out of what the answer
is compiled and checked against: a value not shown is still a value.
"""

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from core.knowledge.model import KnowledgeSnapshot
from core.query.context import ContextTooLarge, estimated_tokens
from core.query.execution_policy import policy
from core.query.linking import restricted

log = logging.getLogger(__name__)

# The prompt size a path's catalog is cut toward: where a cold question's cost and time
# grew past what the paths take today (question_context_scale.md).
TARGET_TOKENS = 200_000
# Sample values of columns whose values name no category (an id, a time, an amount):
# rarely what a question filters by.
# Past the target an id's values go too, which the intent catalog keeps (VALUELESS_ROLES).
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


# kind -> how it is taken out of the knowledge shown; a kind with none (findings, alike) is one
# the path's renderer leaves out itself, told by the kinds taken. "findings": only a catalog
# that shows them has them to take (direct.fitted_catalog).
FINDINGS = "findings"
_TAKEN: dict[str, Callable[[KnowledgeSnapshot], KnowledgeSnapshot] | None] = {
    "values.non_category": _values_of_non_categories,
    "alike": None,
    FINDINGS: None,
    "code_lists.capped": _code_lists_capped,
    "column_synonyms": _column_synonyms,
}
TRIM_ORDER = tuple(k for k in _TAKEN if k != FINDINGS)


@dataclass(frozen=True)
class Fitted:
    """The catalog text a path sends, and what was taken out to fit it. Linked (the
    question's tables chosen, query/linking.py): `text` is one line of every table,
    cached like any catalog, and `detail` the chosen tables in full, after the cache
    point (it is the question's)."""

    text: str
    dropped: tuple[str, ...] = ()
    detail: str = ""
    # The knowledge the text renders, for the trace of what its writer was given
    # (knowledge_use); None: a text made by hand.
    shown: KnowledgeSnapshot | None = field(default=None, compare=False, repr=False)

    @property
    def linked(self) -> bool:
        return bool(self.detail)

    def blocks(self) -> list[dict[str, Any]]:
        """Same text and order, with a second boundary after the selected detail."""
        from core.query.cache_blocks import separate

        text, detail = self.text, self.detail
        dynamic = ""
        if policy().cache == "stable":
            if detail:
                detail, dynamic = separate(detail)
            else:
                text, dynamic = separate(text)
        return [
            {"text": text},
            {"cachePoint": {"type": "default"}},
            *([{"text": detail}] if detail else []),
            *(
                [{"cachePoint": {"type": "default"}}]
                if self.detail and policy().cache != "baseline"
                else []
            ),
            *([{"text": dynamic}] if dynamic else []),
        ]


# Said before the chosen tables, so that a question needing another is not answered from
# the wrong one.
_LINKED = (
    "LINKED: selected schemas and relevant definitions for this question. "
    "TABLES above names every available table. Detail, terms and code values may be "
    "partial. If a required field, code meaning or resource is missing, identify it "
    "and say answerable false; never substitute another resource or invent a value. "
    "All execution is validated against the full approved knowledge.\n"
)


def fit(
    path: str,
    snapshot: KnowledgeSnapshot,
    render: Callable[[KnowledgeSnapshot, frozenset[str]], str],
    around: str,
    kinds: tuple[str, ...] = TRIM_ORDER,
) -> Fitted:
    """`render(snapshot, taken)`: the path's catalog text with the kinds `taken` out;
    `around`: the rest of its prompt (system, tools), counted with it. A snapshot linked
    for its question (snapshot._linked) is sent as every table's line and the chosen
    tables in full, those cut as any catalog when past the target."""
    linked = snapshot._linked
    if linked is not None:
        return _fit_linked(path, snapshot, linked, render, around, kinds)
    text = render(snapshot, frozenset())
    before = estimated_tokens(around + text)
    if before <= TARGET_TOKENS:
        return Fitted(text, shown=snapshot)
    shown = snapshot
    taken: tuple[str, ...] = ()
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
    if size > TARGET_TOKENS and path in {"intent", "direct", "sparql"}:
        raise ContextTooLarge(path, size, TARGET_TOKENS)
    return Fitted(text, taken, shown=shown)


def _fit_linked(
    path: str,
    snapshot: KnowledgeSnapshot,
    linked: Any,
    render: Callable[[KnowledgeSnapshot, frozenset[str]], str],
    around: str,
    kinds: tuple[str, ...],
) -> Fitted:
    # A retry's linking is fitted toward its own, lower budget (replanning.within_budget):
    # what its prompt holds beside the catalog has room under the hard limit.
    target = linked.budget or TARGET_TOKENS
    tier = "TABLES " + json.dumps(linked.tier0, ensure_ascii=False)
    from core.query.prompt_knowledge import detail as selected_detail

    # Lean linking (Linked.whole): the tables found to be about the question whole, the
    # rest by their keys and the columns asked for, from the start.
    whole = getattr(linked, "whole", frozenset())
    shown = (
        selected_detail(
            snapshot,
            linked.tables,
            linked.question,
            compact=bool(whole),
            seeds=linked.seeds,
            found=linked.found,
            whole=whole,
        )
        if linked.question
        else restricted(snapshot, linked.tables)
    )
    taken: tuple[str, ...] = ("relevant_detail",) if linked.question else ()
    detail = _LINKED + render(shown, frozenset())
    repair = (
        (
            "PREVIOUS_PLAN_FAILURES " + json.dumps(list(linked.repair)) + "\n"
            "Correct these failures using the approved definitions and copy rules; do not "
            "repeat the same plan or infer new joins or customer scope.\n"
        )
        if linked.repair
        else ""
    )
    detail = repair + detail
    size = estimated_tokens(around + tier + detail)
    for kind in kinds if size > target else ():
        step = _TAKEN[kind]
        if step is not None:
            shown = step(shown)
        taken = (*taken, kind)
        detail = repair + _LINKED + render(shown, frozenset(taken))
        size = estimated_tokens(around + tier + detail)
        if size <= target:
            break
    if size > target and linked.question:
        shown = selected_detail(
            snapshot,
            linked.tables,
            linked.question,
            compact=True,
            seeds=linked.seeds,
            found=linked.found,
        )
        # Compact detail starts from the original snapshot. Keep the previous cuts,
        # rather than restoring values and synonyms already recorded as removed.
        for kind in taken:
            if (step := _TAKEN.get(kind)) is not None:
                shown = step(shown)
        taken = (*taken, "column_details")
        detail = repair + _LINKED + render(shown, frozenset(taken))
        size = estimated_tokens(around + tier + detail)
    log.info(
        "context.linked path=%s tables=%d of=%d to=%d dropped=[%s]%s",
        path,
        len(linked.tables),
        len(snapshot.tables),
        size,
        ",".join(taken),
        " over_target" if size > target else "",
    )
    if size > target and path in {"intent", "direct", "sparql"}:
        raise ContextTooLarge(path, size, target)
    return Fitted(tier, taken, detail, shown)
