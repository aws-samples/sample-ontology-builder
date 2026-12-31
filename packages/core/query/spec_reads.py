"""What a spec reads of the catalog: every table and column that something of it computes with."""

from typing import Any, NamedTuple

from core.knowledge.model import KnowledgeSnapshot
from core.query.spec import QuerySpec

# What a spec says of itself and of its question, which computes nothing.
WORDS = frozenset({"reason", "said", "chat", "assumed_terms", "used_terms", "clarify", "parts"})


class Reads(NamedTuple):
    tables: set[str]
    columns: set[tuple[str, str]]


def reads(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> Reads:
    """The tables and the (table, column)s of its conditions, dimensions and measures, its inner
    question's too, wherever they stand in it, and those its metrics are defined by."""
    found = Reads(set(), set())

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            table, column = value.get("table"), value.get("column")
            if isinstance(table, str):
                found.tables.add(table)
                if isinstance(column, str):
                    found.columns.add((table, column))
            for inner in value.values():
                walk(inner)
        elif isinstance(value, list):
            for inner in value:
                walk(inner)

    walk(spec.model_dump(exclude=set(WORDS)))
    metrics = {m.id: m for m in snapshot.metrics}
    asked = [*spec.measures, *(spec.over.measures if spec.over is not None else [])]
    named = [name for m in asked for name in (m.metric, m.divide_by) if name in metrics]
    for name in dict.fromkeys(named):
        metric = metrics[name]
        over = metrics.get(metric.divide_by or "")
        for one in (metric, *([over] if over is not None else [])):
            found.tables.add(one.table)
            columns = [one.time_column, one.target_column, *(f.column for f in one.filters)]
            found.columns.update((one.table, c) for c in columns if c)
    return found
