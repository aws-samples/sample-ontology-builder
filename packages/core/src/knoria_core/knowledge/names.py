"""The names the answering prompts read the knowledge's records by.

A metric's label is its own (a person may have written it); where several valid metrics
share one (an ARPPU on the payments and on each daily user table), the prompts read each
with its table's label after it, so the model chooses among figures it can tell apart
rather than among the same word. What is stored stays as it is.
"""

import re

from knoria_core.knowledge.model import KnowledgeSnapshot, MetricKnowledge


def _key(label: str) -> str:
    return re.sub(r"\s+", "", label.strip().lower())


def metric_labels(snapshot: KnowledgeSnapshot) -> dict[str, str]:
    """Metric id -> the label a prompt shows: its own, or with its table's where several
    valid metrics share it (and the table's name where their tables share a label too)."""
    valid = [m for m in snapshot.metrics if m.status == "valid"]
    tables = {t.id: t for t in snapshot.tables}
    shown = {m.id: m.label for m in snapshot.metrics}
    for group in _alike(valid, lambda m: _key(m.label)):
        for m in group:
            table = tables.get(m.table)
            if table:
                shown[m.id] = f"{m.label.strip()} · {table.label or table.name}"
    for group in _alike(valid, lambda m: _key(shown[m.id])):
        for m in group:
            table = tables.get(m.table)
            if table:
                shown[m.id] = f"{shown[m.id]} ({table.name})"
    return shown


def _alike(metrics: list[MetricKnowledge], key) -> list[list[MetricKnowledge]]:
    groups: dict[str, list[MetricKnowledge]] = {}
    for m in metrics:
        groups.setdefault(key(m), []).append(m)
    return [g for g in groups.values() if len(g) > 1]
