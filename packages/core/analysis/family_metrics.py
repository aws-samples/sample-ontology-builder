"""One metric contract for the tables of a family, after each was interpreted.

Tables of one template (a region's or a game's copy of one table: knowledge/labels.py
table_families, the same role and nearly every (column, type) pair in common) are
interpreted one at a time, each by its own model call, and come back with different
metric sets and different time columns for one figure: the region asked about decides
which figures exist and what "in July" is read on. Families are known only here: their
role is the interpretation's.

Aligned before the knowledge is assembled, from the interpretations alone (no call):
- a metric some member has is given to every member holding all its columns (the target,
  the time column, the filters' columns, and the metric it divides by, given too);
- one metric's time column is the one most members chose (ties: the first member's,
  by table id), wherever the member has that column.
What can differ between members stays theirs: their values and coverage are measured on
each member as published (verify_metrics, scope values); a metric copied that a member's
data does not support is found invalid there.
"""

from collections import Counter

from core.analysis.interpret import InterpretationResult, Metric, TableInterpretation
from core.knowledge.labels import table_families
from core.knowledge.model import ColumnKnowledge, TableKnowledge
from core.sources.catalog import Catalog


def _columns(metric: Metric) -> set[str]:
    named = {metric.target_column, metric.time_column, *(f.column for f in metric.filters)}
    return {c for c in named if c}


def _definition(metric: Metric) -> tuple:
    return (
        metric.aggregation,
        metric.target_column,
        metric.time_column,
        tuple(sorted((f.column, f.op, str(f.value)) for f in metric.filters)),
        metric.divide_by,
    )


def _harmonized(metric: Metric, wanted: str | None, held: set[str]) -> Metric:
    """The metric on the family's time column for it, where the member has that column."""
    if wanted != metric.time_column and (wanted is None or wanted in held):
        return metric.model_copy(update={"time_column": wanted})
    return metric


def _families(catalog: Catalog, meanings: dict[str, TableInterpretation]) -> list[list[str]]:
    """The families among the interpreted tables, each its table ids in order."""
    shapes = [
        TableKnowledge(
            id=f"{t.database}.{t.name}",
            source_id="",
            database=t.database,
            name=t.name,
            role=meanings[f"{t.database}.{t.name}"].role,
            columns=[
                ColumnKnowledge(name=c.name, type=c.type) for c in [*t.columns, *t.partition_keys]
            ],
        )
        for t in catalog.tables
        if f"{t.database}.{t.name}" in meanings
    ]
    return [sorted(t.id for t in family) for family in table_families(shapes)]


def _aligned(
    members: list[str], meanings: dict[str, TableInterpretation], columns: dict[str, set[str]]
) -> dict[str, list[Metric]]:
    """Each member's metrics under the family's one contract (module docstring)."""
    # Each metric's definition as the first member having it gives it, and its time
    # column as most members chose it.
    first: dict[str, Metric] = {}
    chosen: dict[str, Counter[str | None]] = {}
    for member in members:
        for metric in meanings[member].metrics:
            first.setdefault(metric.name, metric)
            chosen.setdefault(metric.name, Counter())[metric.time_column] += 1
    order = {member: i for i, member in enumerate(members)}

    def time_of(name: str) -> str | None:
        counts = chosen[name]
        top = max(counts.values())
        tied = {t for t, n in counts.items() if n == top}
        if len(tied) == 1:
            return next(iter(tied))
        # The first member's choice among the tied ones.
        for member in sorted(members, key=order.__getitem__):
            for metric in meanings[member].metrics:
                if metric.name == name and metric.time_column in tied:
                    return metric.time_column
        return first[name].time_column

    out: dict[str, list[Metric]] = {}
    for member in members:
        held = columns[member]
        own = {m.name: m for m in meanings[member].metrics}

        metrics = {name: _harmonized(m, time_of(name), held) for name, m in own.items()}
        for name, template in first.items():
            metric = _harmonized(template, time_of(name), held)
            # Carried where the member holds its columns, and not one it has under
            # another name.
            if (
                name not in metrics
                and _columns(metric) <= held
                and _definition(metric) not in {_definition(m) for m in metrics.values()}
            ):
                metrics[name] = metric
        # A ratio whose denominator the member does not have is not the member's, unless
        # its own interpretation gave it.
        changed = True
        while changed:
            changed = False
            for name, metric in list(metrics.items()):
                if name not in own and metric.divide_by and metric.divide_by not in metrics:
                    del metrics[name]
                    changed = True
        # The member's own metrics first, as the model listed them; those carried after.
        out[member] = list(metrics.values())
    return out


def align_family_metrics(
    catalog: Catalog, interpretations: dict[str, InterpretationResult]
) -> dict[str, InterpretationResult]:
    """The interpretations with every family's members under one metric contract (module
    docstring); a table of no family, or not interpreted, as it was."""
    meanings = {
        table_id: result.interpretation
        for table_id, result in interpretations.items()
        if result.status == "interpreted" and result.interpretation is not None
    }
    columns = {
        f"{t.database}.{t.name}": {c.name for c in [*t.columns, *t.partition_keys]}
        for t in catalog.tables
    }
    out = dict(interpretations)
    for members in _families(catalog, meanings):
        for member, metrics in _aligned(members, meanings, columns).items():
            if metrics != meanings[member].metrics:
                meaning = meanings[member].model_copy(update={"metrics": metrics})
                out[member] = out[member].model_copy(update={"interpretation": meaning})
    return out
