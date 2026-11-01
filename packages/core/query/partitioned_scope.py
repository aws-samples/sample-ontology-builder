"""Approved copy rules resolve table scope, never the requester's customer identity."""

import json
from collections.abc import Sequence
from typing import Any

from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.partitions import confirmed
from core.query.spec import Clarification, Measure, QuerySpec


def primary_tables(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> set[str]:
    metrics = {metric.id: metric for metric in snapshot.metrics}
    found = {spec.records_from.table} if spec.records_from is not None else set()
    for measure in spec.measures:
        metric = metrics.get(measure.metric or "")
        if table := metric.table if metric else measure.table:
            found.add(table)
        denominator = measure.divide_by or (metric.divide_by if metric else None)
        if denominator in metrics:
            found.add(metrics[denominator].table)
    return found


def payload(snapshot: KnowledgeSnapshot) -> dict[str, Any]:
    families = set(confirmed(snapshot).values())
    selected = (
        snapshot._linked.tables if snapshot._linked else {table.id for table in snapshot.tables}
    )
    shown = [list(members) for members in sorted(families) if set(members) & set(selected)]
    return (
        {
            "approved_partitioned_scopes": shown,
            "partitioned_scope_policy": (
                "These reviewed families hold one population in parts. If no particular member "
                "was requested, compute over all members with combined on the counted table. "
                "Joined parents follow their validated member-specific joins, not a separate "
                "combined measure. A table's existence does not prove a customer's rows exist "
                "in that member. Do not ask again which member when this rule resolves it. "
                "Unresolved customer or service identity still requires clarification."
            ),
        }
        if shown
        else {}
    )


def resolved_clarification(
    snapshot: KnowledgeSnapshot, question: str, asking: Clarification, chosen: Sequence[str]
) -> str | None:
    from core.query.alike_tables import family_choice

    if asking.kind != "choice" or len(asking.options) < 2:
        return None
    refs = [ref for option in asking.options for ref in option.refers]
    if not refs or any(not ref.table or ref.column or ref.values for ref in refs):
        return None
    ids = {ref.table for ref in refs if ref.table}
    families = confirmed(snapshot)
    first = next(iter(sorted(ids)))
    if first not in families or not ids <= set(families[first]):
        return None
    probe = QuerySpec(
        answerable=True, measures=[Measure(table=first, aggregation="count", label="scope")]
    )
    settled, unresolved = family_choice(snapshot, probe, question, chosen)
    if unresolved is not None:
        return None
    facts = {
        "family": list(families[first]),
        "combined": settled.combined,
        "selected_tables": sorted(primary_tables(snapshot, settled)),
        "separate_parts": settled.parts,
    }
    return (
        "The server has already resolved this table-scope choice using an approved rule. "
        "Do not ask it again. Rebuild the calculation with the original customer/service "
        "filters intact; do not infer customer presence in any member. Resolved scope: "
        + json.dumps(facts, ensure_ascii=False)
    )
