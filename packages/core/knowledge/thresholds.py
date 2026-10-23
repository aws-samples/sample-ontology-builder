"""A figure cut at a threshold the data does not state: the other readings of it beside it.

An interpretation writes a figure of "late" or "large" as a comparison of a measure with a
number it chose (`arr_delay > 0`), and says itself when that number is not settled ("지연의
기준(0분 초과 또는 15분 이상 등)은 확정되지 않았다"). Which threshold the business means is
not in the data; answered from the one the model wrote, a question saying none reads one
silently (2026-10-23 flights: "지연된 항공편 비율" read as 0 minutes, 39.49%, where 15
minutes reads 23.71%).

Here, at publish, for each valid metric comparing a measure column with a number its
catalog does not state (the column's source description), the metric's other readings are
added beside it: one per number the catalog states for the column, then those its own
words (its description and unknowns) and the column's interpretation name, and always the
literal reading (0, the comparison of the sign alone), at most MAX_READINGS. Never a
number of a domain's convention written here: the candidates are the knowledge's own
words. Each is the metric with that one number
changed, its label saying it, named by the metric's names too, so the words collide and
the pair is measured (definitions.threshold_pairs) and asked (metric_choice.threshold_choice).
"""

import re

from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, TableKnowledge

MAX_READINGS = 3
_COMPARED = frozenset({">", ">=", "<", "<="})
_NUMBER = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)(?![\d.])")


def _number(value: object) -> float | None:
    if isinstance(value, list) or value is None:
        return None
    try:
        return float(str(value))
    except ValueError:
        return None


def _numbers(texts: list[str]) -> list[float]:
    return [float(n) for t in texts for n in _NUMBER.findall(t or "")]


def _written(value: float) -> str:
    return str(int(value)) if value == int(value) else str(value)


def threshold(metric: MetricKnowledge, table: TableKnowledge) -> tuple[int, float] | None:
    """The one filter of `metric` comparing a measure column with a number (its index, the
    number), when there is one such filter."""
    roles = {c.name: c.role for c in table.columns}
    found = [
        (i, n)
        for i, f in enumerate(metric.filters)
        if f.op in _COMPARED
        and roles.get(f.column) == "measure"
        and (n := _number(f.value)) is not None
    ]
    return found[0] if len(found) == 1 else None


def readings(snapshot: KnowledgeSnapshot, metric: MetricKnowledge) -> list[float]:
    """The other thresholds `metric` may be read at (module docstring), in order."""
    table = next((t for t in snapshot.tables if t.id == metric.table), None)
    if table is None or metric.status != "valid":
        return []
    found = threshold(metric, table)
    if found is None:
        return []
    at, value = found
    column = next(c for c in table.columns if c.name == metric.filters[at].column)
    stated = _numbers([column.source_description])
    if value in stated:
        return []  # the catalog states it: the figure is defined
    # The catalog's numbers first, then the interpretation's own words, then the literal.
    said = _numbers([metric.description, *metric.unknowns, column.description])
    candidates = [*stated, *said, 0.0]
    out: list[float] = []
    for n in candidates:
        if n != value and n not in out:
            out.append(n)
    return out[:MAX_READINGS]


def with_threshold_readings(snapshot: KnowledgeSnapshot) -> KnowledgeSnapshot:
    """`snapshot` with each threshold metric's other readings beside it (module docstring);
    a ratio over one of them is read again over the same denominator."""
    taken = {m.id for m in snapshot.metrics}
    tables = {t.id: t for t in snapshot.tables}
    added: list[MetricKnowledge] = []
    for metric in snapshot.metrics:
        table = tables.get(metric.table)
        found = threshold(metric, table) if table is not None else None
        if found is None:
            continue
        at, _ = found
        f = metric.filters[at]
        column = next(c for c in table.columns if c.name == f.column)  # type: ignore[union-attr]
        for n in readings(snapshot, metric):
            written = _written(n)
            name = f"{metric.name}_at_{written.replace('.', '_')}"
            id_ = f"{metric.table}.{name}"
            if id_ in taken:
                continue
            taken.add(id_)
            filters = list(metric.filters)
            filters[at] = f.model_copy(update={"value": written})
            added.append(
                metric.model_copy(
                    update={
                        "id": id_,
                        "name": name,
                        "label": f"{metric.label} ({column.label or column.name} {f.op} {written})",
                        "synonyms": list(dict.fromkeys([metric.label, *metric.synonyms])),
                        "filters": filters,
                        "unknowns": [],
                        "proposed": None,
                        "proposed_by": None,
                        "i18n": {},
                    }
                )
            )
    if not added:
        return snapshot
    return snapshot.model_copy(update={"metrics": [*snapshot.metrics, *added]})
