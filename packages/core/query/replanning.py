"""Server-classified repairs: add missing knowledge, not an unchanged full retry.

A question its linked tables did not answer is linked wider once (question_runner) only
when the failure says the tables shown lack something: a path said what it needs is not
there (answerable false, the LINKED prompt's instruction for a missing field or
resource), or the compiler named a table, column, metric or path it does not know. A
failure of how the question was expressed over the tables it had (its SQL ran and the
review doubted it, its figures came back empty, a model or engine error) is not a gap
in the knowledge: the cascade has already read it again with the doubt and written it
on the later paths (answer.py), so the first answer stands. The widened tables are kept
within the budget (within_budget), the least relevant left out first.
"""

import json
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Any

from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.partitions import confirmed
from core.query.alike_tables import _read
from core.query.catalog_lacks import holding
from core.query.context import ContextTooLarge
from core.query.evaluate import read_only_tables
from core.query.lean import not_written, table_missing

log = logging.getLogger(__name__)

# Refusals saying the knowledge shown lacks what the question names (refusals.PLAN): the
# compiler checks against the whole view, so the model named something it was not shown.
MISSING = frozenset(
    {"table.unknown", "column.unknown", "metric.unknown", "path.none", "across.unreachable"}
)
# A path saying it cannot answer from the tables it was shown (answer.py, _ran's kinds).
SAID_MISSING = "not_answerable"
# A path's SQL that ran and was doubted, or read nothing (answer.py's kinds), and review
# refusals (refusals.REVIEW): the expression's failure, read again on the same tables.
EXPRESSED = frozenset({"doubted", "empty", "picked_none", "constant_figure"})
# What a widened retry's prompt is fitted toward: under trim.TARGET_TOKENS by room for
# what it holds beside the catalog (the question, the conversation, examples, failures).
RETRY_MARGIN_TOKENS = 10_000


@dataclass(frozen=True)
class Repair:
    codes: tuple[str, ...] = ()
    tables: frozenset[str] = frozenset()
    terminal: bool = False
    # Whether wider linking may mend it: a miss (MISSING, SAID_MISSING) or a structural
    # repair naming the tables it needs (codes).
    widen: bool = False
    # Whether a name it read is not in the knowledge shown (MISSING): the table it lives
    # on is not known, so the retry is linked wider (2 * linking.MOST), `tables` merged in.
    missing: bool = False
    # Why it does not widen, when not terminal: "expressed" (a run doubted or empty),
    # "failed" (no path said anything of the knowledge), "looked" (lean: its last path
    # could open any table and found none that holds what is missing).
    kept: str = ""
    # Lean: no path lacked a table, the computation is what none could say. Wider tables
    # may hold a simpler way to it, the QuerySpec's to say: it alone is asked again.
    simpler: bool = False


def repair_for(
    snapshot: KnowledgeSnapshot, answer: Any, *, lean: bool = False, opened: bool = False
) -> Repair:
    """What the reasons of `answer`, which its linked tables did not give, call for.
    `lean` (lean.py): a later path's refusal is read by the kind it recorded, a miss only
    when it lacks something, with the tables that hold what it named; `opened`: the
    writer of its SQL could open every table of the knowledge (explore.py)."""
    codes = {
        *(failure.code or failure.kind for failure in answer.fallthrough),
        answer.refusal.code if answer.refusal else "",
    }
    if any(code.startswith("data.") for code in codes) or any(
        marker in (answer.message or "")
        for marker in ("[data.empty_at_reference]", "[data.unknown_at_reference]")
    ):
        return Repair(terminal=True)
    if codes & {
        "grounding.source_unavailable",
        "grounding.definition_required",
        "context.too_large",
    }:
        return Repair(terminal=True)
    known = {table.id for table in snapshot.tables}
    needed = set(_read(snapshot, answer.spec, scope_refs=True)) if answer.spec else set()
    metrics = {metric.id: metric.table for metric in snapshot.metrics}
    if answer.refusal:
        for key, value in answer.refusal.params.items():
            if not isinstance(value, str):
                continue
            if key in {"table", "parent", "start", "goal"} and value in known:
                needed.add(value)
            if key == "metric" and value in metrics:
                needed.add(metrics[value])
    physical: dict[str, list[str]] = {}
    for table in snapshot.tables:
        physical.setdefault(f"{table.database}.{table.name}".casefold(), []).append(table.id)
    for failed in answer.fallthrough:
        if failed.kind != "family.partial" or not failed.sql:
            continue
        try:
            for table_name in read_only_tables(failed.sql):
                ids = physical.get(table_name.casefold(), [])
                if len(ids) == 1:
                    needed.add(ids[0])
        except ValueError:
            pass
    families = confirmed(snapshot)
    if "family.partial" in codes or "family.joins_differ" in codes:
        for table_id in tuple(needed):
            needed.update(families.get(table_id, ()))
    structural = tuple(
        sorted(
            code
            for code in codes
            if code.startswith(("family.", "path.", "column.", "metric.", "scope.already"))
        )
    )
    missing = bool(codes & MISSING)
    expressed = bool(codes & EXPRESSED) or any(code.startswith("review.") for code in codes)
    if lean:
        lacking = [f for f in answer.fallthrough if table_missing(f)]
        named = holding(snapshot, [n for f in lacking for n in _lacks(f, answer)])
        needed |= named
        # The writer that could open any table says what it needs is in none it saw listed.
        looked = opened and any(f.engine == "direct" for f in lacking) and not named
        if not (missing or structural) and (looked or not lacking):
            tables = frozenset(needed & known)
            if looked or expressed:
                return Repair(tables=tables, kept="looked" if looked else "expressed")
            if any(not_written(f) for f in answer.fallthrough):
                return Repair(tables=tables, simpler=True)
            return Repair(tables=tables, kept="failed")
        missed = missing or bool(lacking)
    else:
        missed = missing or any(failure.kind == SAID_MISSING for failure in answer.fallthrough)
    widen = missed or bool(structural)
    return Repair(
        codes=structural,
        tables=frozenset(needed & known),
        widen=widen,
        missing=missing,
        kept="" if widen else ("expressed" if expressed else "failed"),
    )


def says_missing(answer: Any) -> bool:
    """Whether a path of `answer` says the tables it was shown lack what the question needs
    (its own word, or a name the compiler does not know there): not that the calculation is
    beyond it, that its SQL failed, or that no SQL was written."""
    return any(table_missing(f) or f.code in MISSING for f in answer.fallthrough)


def _lacks(failure: Any, answer: Any) -> list[str]:
    """What a path that did not answer named as missing: its own record, the QuerySpec's
    in its spec."""
    if failure.engine == "queryspec":
        return list(answer.spec.lacks) if answer.spec is not None else []
    return list(failure.lacks)


def within_budget(
    snapshot: KnowledgeSnapshot,
    first: Any,
    wider: Any,
    fits: Sequence[Callable[[KnowledgeSnapshot], object]],
    budget: int,
) -> tuple[Any, int] | None:
    """`wider` (linking.Linked) cut to what each of `fits` (a path's fitted catalog) sends
    within `budget` tokens: every table of `first` (what the question was sent before),
    and of the tables it adds, the most relevant (wider.ranked, then the rest by id) as
    many as fit, each with the tables joining it in (prompt_knowledge.needed_tables).
    With how many of the added seeds were left out; None when not even `first`'s
    tables fit."""
    from core.query import linking
    from core.query.prompt_knowledge import needed_tables

    order = [t for t in wider.ranked if t in wider.tables]
    added = [t for t in [*order, *sorted(wider.tables - set(order))] if t not in first.tables]

    def taking(count: int) -> Any:
        tables = needed_tables(snapshot, first.tables | set(added[:count]), wider.question)
        return replace(wider, tables=frozenset(tables), budget=budget)

    def fitted(candidate: Any) -> bool:
        shown = linking.linked(snapshot, candidate)
        try:
            for fit in fits:
                fit(shown)
        except ContextTooLarge:
            return False
        return True

    whole = taking(len(added))
    if fitted(whole):
        return whole, 0
    low, high = 0, len(added) - 1  # the most added seeds that fit, if any
    if not fitted(taking(0)):
        said = {"first": len(first.tables), "wider": len(wider.tables), "budget": budget}
        log.warning("linking.retry_over_budget %s", json.dumps(said))
        return None
    while low < high:
        middle = (low + high + 1) // 2
        if fitted(taking(middle)):
            low = middle
        else:
            high = middle - 1
    kept = taking(low)
    said = {"tables": len(kept.tables), "of": len(wider.tables), "left_out": len(added) - low}
    log.warning("linking.retry_trimmed %s", json.dumps(said))
    return kept, len(added) - low
