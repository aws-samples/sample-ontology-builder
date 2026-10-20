"""Server-classified repairs: add missing knowledge, not an unchanged full retry."""

from dataclasses import dataclass
from typing import Any

from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.partitions import confirmed
from core.query.alike_tables import _read
from core.query.evaluate import read_only_tables


@dataclass(frozen=True)
class Repair:
    codes: tuple[str, ...] = ()
    tables: frozenset[str] = frozenset()
    terminal: bool = False


def repair_for(snapshot: KnowledgeSnapshot, answer: Any) -> Repair:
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
    return Repair(
        codes=tuple(
            sorted(
                code
                for code in codes
                if code.startswith(("family.", "path.", "column.", "metric.", "scope.already"))
            )
        ),
        tables=frozenset(needed & known),
    )
