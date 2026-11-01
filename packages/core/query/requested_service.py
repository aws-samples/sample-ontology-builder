"""Explicit service names constrain candidate discovery, not access permissions.

Use only service/group terms already grounded in the visible knowledge. The person's
original request wins over an agent's rewritten calculation. Shared tables and declared
metric dependencies remain available for joins; unrelated services are not candidates.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from core.knowledge.concept_roles import scope_terms, service_groups
from core.knowledge.model import KnowledgeSnapshot
from core.query.service_choice import named_scopes, person_words
from core.query.spec import QuerySpec

if TYPE_CHECKING:
    from core.query.linking import Linked


@dataclass(frozen=True)
class RequestedService:
    names: tuple[str, ...]
    tables: frozenset[str]
    outside: frozenset[str]

    def mismatch(self, snapshot: KnowledgeSnapshot, spec: QuerySpec) -> str | None:
        if not spec.answerable and spec.clarify is None:
            missing = self._missing_parts(snapshot, spec.parts)
            if missing:
                return (
                    f"The person explicitly selected service(s) {', '.join(self.names)}. "
                    f"The proposed independent queries omit: {', '.join(missing)}. "
                    "Read the request again and cover every expressly selected service. "
                    "Do not invent a service or silently drop one. If a selected service "
                    "cannot be answered, keep it in an explicit clarification."
                )
        metrics = {m.id: m for m in snapshot.metrics}
        read: set[str] = {spec.records_from.table} if spec.records_from is not None else set()
        for measure in spec.measures:
            metric = metrics.get(measure.metric or "")
            if metric is not None:
                read.add(metric.table)
            elif measure.table:
                read.add(measure.table)
            # An explicit extra denominator must stay in scope; a published formula's
            # own denominator remains its definition, including shared populations.
            denominator = metrics.get(measure.divide_by or "")
            if denominator is not None and (metric is None or metric.divide_by != denominator.id):
                read.add(denominator.table)
        if spec.clarify:
            read.update(
                r.table for option in spec.clarify.options for r in option.refers if r.table
            )
        wrong = read & self.outside
        if not wrong:
            return None
        return (
            f"The person explicitly selected service(s) {', '.join(self.names)}. "
            f"These candidate tables belong to other services: {', '.join(sorted(wrong))}. "
            "Read the request again using the selected service's metrics or columns. "
            "Do not ask the person to select an unrelated service. If its definition is "
            "ambiguous, ask only about alternatives within the requested service."
        )

    def _missing_parts(self, snapshot: KnowledgeSnapshot, parts: Sequence[str]) -> list[str]:
        """Check only an unambiguous split into named service queries.

        Generic calculations and document steps need not name a service themselves;
        their meaning remains the planner's. Never generate replacement query text.
        """
        if len(parts) < 2:
            return []
        named = [named_scopes(snapshot, part) for part in parts]
        if any(not scopes for scopes in named):
            return []
        offered = {table for scopes in named for tables in scopes.values() for table in tables}
        requested = {
            term.term: {ref.table for ref in term.refers if ref.table}
            for term in scope_terms(snapshot)
            if term.term in self.names
        }
        return [
            name for name in self.names if requested.get(name) and not requested[name] & offered
        ]


def requested_service(
    snapshot: KnowledgeSnapshot, question: str, chosen: Sequence[str] = ()
) -> RequestedService | None:
    # The original person may have named a service that the agent omitted or changed.
    person = person_words()
    scopes = named_scopes(snapshot, question if person is None else person)
    if not scopes and chosen:
        from core.query.alike_tables import EACH

        groups = service_groups(snapshot)
        for pick in reversed(chosen):
            ids = pick.removeprefix(EACH).split(",") if pick.startswith(EACH) else [pick]
            matched = {groups[id].name: groups[id] for id in ids if id in groups}
            if matched:
                scopes = {name: set(group.tables) for name, group in matched.items()}
                break
    if not scopes:
        return None
    if person is not None:
        # A split calculation may narrow the user's selection, never widen it or
        # create one. Keep all requested services when this part names none of them.
        part = named_scopes(snapshot, question)
        allowed = set().union(*scopes.values())
        part_tables = set().union(*part.values()) if part else set()
        if part_tables and part_tables <= allowed:
            scopes = part
    known = {t.id for t in snapshot.tables}
    tables = set().union(*scopes.values()) & known
    assigned = {
        r.table
        for term in scope_terms(snapshot)
        for r in term.refers
        if r.table is not None and r.table in known
    }
    return RequestedService(tuple(scopes), frozenset(tables), frozenset(assigned - tables))


def candidate_catalog(
    snapshot: KnowledgeSnapshot, question: str, chosen: Sequence[str] = ()
) -> KnowledgeSnapshot:
    scope = requested_service(snapshot, question, chosen)
    if scope is None:
        return snapshot
    from core.query.linking import expanded, restricted

    metrics = {m.id: m for m in snapshot.metrics}
    kept = {m.id for m in snapshot.metrics if m.table in scope.tables}
    pending = list(kept)
    while pending:
        metric = metrics[pending.pop()]
        denominator = metric.divide_by
        if denominator is not None and denominator in metrics and denominator not in kept:
            kept.add(denominator)
            pending.append(denominator)
    available = snapshot.model_copy(
        update={"metrics": [m for m in snapshot.metrics if m.id in kept]}
    )
    tables = set(scope.tables)
    tables.update(m.table for m in available.metrics)
    while True:
        wider = expanded(available, tables, joined="parents")
        if wider == tables:
            break
        tables = wider
    selected = restricted(available, tables)
    return _relinked(selected, snapshot._linked)


def _relinked(selected: KnowledgeSnapshot, linked: Linked | None) -> KnowledgeSnapshot:
    """The service's catalog linked as the whole one was: every one of its tables a line
    (tier 0) and in full only those the question needs among them. Unlinked, a service of
    many tables is its whole catalog in the prompt (2026-10-28: 39 tables, past the
    limit, where the linked prompt fitted). The whole catalog's tier 0 is never kept:
    its other services' tables would come back through it. The tables linked for the
    question that are the service's stay; the question's own best within the service
    (BM25 over its tables, linking.MOST of them) join them, so a pick made among other
    services' tables still leaves the service its own."""
    if linked is None:
        selected._linked = None
        return selected
    from core.query.linking import Linked, index_for, tier0
    from core.query.linking import linked as linked_to
    from core.query.prompt_knowledge import needed_tables

    known = {t.id for t in selected.tables}
    question = linked.question
    ranked = [i for i, _ in index_for(selected).rank(question)] if question else []
    seeds = [*(t for t in linked.ranked if t in known), *ranked[: linked.most]]
    kept = (linked.tables & known) | (needed_tables(selected, seeds, question) & known)
    return linked_to(
        selected,
        Linked(
            frozenset(kept),
            tier0(selected),
            linked.most,
            {},  # the pick was billed where it was made
            question,
            linked.repair,
            ranked=tuple(dict.fromkeys(seeds)),
            budget=linked.budget,
        ),
    )
