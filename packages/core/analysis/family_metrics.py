"""One metric contract for the tables of a family, after each was interpreted.

Tables of one template (a region's or a game's copy of one table: knowledge/labels.py
table_families, the same role and nearly every (column, type) pair in common) are
interpreted one at a time, each by its own model call, and come back with different
metric sets and different time columns for one figure: the region asked about decides
which figures exist and what "in July" is read on. Families are known only here: their
role is the interpretation's.

Aligned before the knowledge is assembled, from the interpretations alone (no call):
- a metric some member has is given to every member holding all its columns (the target,
  the time column, the filters' columns, and the metric it divides by, given too), and,
  for a metric of conditions, each value they name among the member's own (its profile's
  values or the codes its source describes): a condition on a value the member does not
  hold is another member's slice, not the family's figure (2026-10-21: `value =
  'batteryPercent'` of one array child carried to 110);
- one metric's time column is the one most members chose (ties: the first member's,
  by table id), wherever the member has that column.
What can differ between members stays theirs: their values and coverage are measured on
each member as published (verify_metrics, scope values); a metric copied that a member's
data does not support is found invalid there.
"""

from collections import Counter

from core.analysis.interpret import (
    InterpretationResult,
    Issue,
    Metric,
    TableInterpretation,
    check,
    condition_key,
)
from core.analysis.profile import TableProfile
from core.knowledge.labels import table_families
from core.knowledge.model import ColumnKnowledge, TableKnowledge
from core.sources.catalog import Catalog, Table
from core.sources.value_definitions import defined_values


def _columns(metric: Metric) -> set[str]:
    named = {metric.target_column, metric.time_column, *(f.column for f in metric.filters)}
    return {c for c in named if c}


def _definition(metric: Metric) -> tuple:
    return (
        metric.aggregation,
        metric.target_column,
        metric.time_column,
        tuple(sorted(condition_key(f) for f in metric.filters)),
        metric.divide_by,
    )


def _free_name(name: str, taken: dict[str, Metric]) -> str:
    """`name`, or it numbered, not one of `taken`."""
    found, n = name, 2
    while found in taken:
        found, n = f"{name}_{n}", n + 1
    return found


def _harmonized(metric: Metric, wanted: str | None, held: set[str]) -> Metric:
    """The metric on the family's time column for it, where the member has that column."""
    if wanted != metric.time_column and (wanted is None or wanted in held):
        return metric.model_copy(update={"time_column": wanted})
    return metric


# Conditions whose values a member's own values tell: an equality or a list of them. A
# range or a pattern says nothing a member's values confirm; one of no value (is null)
# names none.
_VALUED = frozenset({"=", "!=", "in", "not in"})
_UNVALUED = frozenset({"is null", "is not null"})


def _held(metric: Metric, columns: set[str], values: dict[str, set[str]]) -> bool:
    """Whether a member holds a metric's columns and every value its conditions name."""
    if not _columns(metric) <= columns:
        return False
    for condition in metric.filters:
        if condition.op in _UNVALUED:
            continue
        if condition.op not in _VALUED:
            return False
        named = condition.value if isinstance(condition.value, list) else [condition.value]
        if not {str(v) for v in named} <= values.get(condition.column, set()):
            return False
    return True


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
                ColumnKnowledge(name=c.name, type=c.type, partition_key=c in t.partition_keys)
                for c in [*t.columns, *t.partition_keys]
            ],
        )
        for t in catalog.tables
        if f"{t.database}.{t.name}" in meanings
    ]
    return [sorted(t.id for t in family) for family in table_families(shapes)]


def _aligned(
    members: list[str],
    meanings: dict[str, TableInterpretation],
    columns: dict[str, set[str]],
    values: dict[str, dict[str, set[str]]],
) -> dict[str, list[Metric]]:
    """Each member's metrics under the family's one contract (module docstring)."""
    # Each metric's definition as the first member having it gives it, and its time
    # column as most members chose it.
    first: dict[str, Metric] = {}
    # A ratio's denominator as the member giving the ratio defines it: its own metric of
    # that name, not the first member's of that name (2026-10-22 review (5): a carried
    # rate over every row instead of over the finished ones, 50% read 33.3%).
    over: dict[str, Metric] = {}
    chosen: dict[str, Counter[str | None]] = {}
    for member in members:
        named = {m.name: m for m in meanings[member].metrics}
        for metric in meanings[member].metrics:
            if metric.name not in first:
                first[metric.name] = metric
                if metric.divide_by in named:
                    over[metric.name] = named[metric.divide_by]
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
            # Carried where the member holds its columns and values, and not one it has under
            # another name.
            if (
                name not in metrics
                and _held(metric, held, values[member])
                and _definition(metric) not in {_definition(m) for m in metrics.values()}
            ):
                metrics[name] = metric
        # A ratio carried divides by the template's denominator, not by one of the member's
        # own of that name defined otherwise (2026-10-22 review F6: succeeded / finished
        # over every row): by the member's metric of that definition, whatever its name,
        # or the template's carried under a name of its own.
        wanted_of: dict[str, Metric] = {}
        for name, metric in list(metrics.items()):
            if name in own or not metric.divide_by:
                continue
            if name not in over:
                del metrics[name]  # its template's denominator is not known: not carried
                continue
            wanted = _harmonized(over[name], time_of(metric.divide_by), held)
            wanted_of[name] = wanted
            same = next(
                (n for n, m in metrics.items() if _definition(m) == _definition(wanted)), None
            )
            if same is None and _held(wanted, held, values[member]):
                same = _free_name(f"{wanted.name}_family", metrics)
                metrics[same] = wanted.model_copy(update={"name": same})
            if same is not None and same != metric.divide_by:
                metrics[name] = metric.model_copy(update={"divide_by": same})
            elif same is None:
                del metrics[name]
        # A ratio whose denominator the member does not have is not the member's, unless
        # its own interpretation gave it.
        changed = True
        while changed:
            changed = False
            for name, metric in list(metrics.items()):
                if name not in own and metric.divide_by and metric.divide_by not in metrics:
                    del metrics[name]
                    changed = True
        # Each carried ratio divides by its template's denominator, checked by definition:
        # one that does not is not carried.
        for name, wanted in wanted_of.items():
            ratio = metrics.get(name)
            if ratio is not None and (
                ratio.divide_by not in metrics
                or _definition(metrics[ratio.divide_by]) != _definition(wanted)
            ):
                del metrics[name]
        # The member's own metrics first, as the model listed them; those carried after.
        out[member] = list(metrics.values())
    return out


def align_family_metrics(
    catalog: Catalog,
    interpretations: dict[str, InterpretationResult],
    profiles: dict[str, TableProfile],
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
    values: dict[str, dict[str, set[str]]] = {}
    for t in catalog.tables:
        held = values.setdefault(f"{t.database}.{t.name}", {})
        for c in [*t.columns, *t.partition_keys]:
            held.setdefault(c.name, set()).update(defined_values(c.description or ""))
        profile = profiles.get(f"{t.database}.{t.name}")
        for c in profile.columns if profile else []:
            held.setdefault(c.name, set()).update(str(v.value) for v in c.values)
    tables = {f"{t.database}.{t.name}": t for t in catalog.tables}
    out = dict(interpretations)
    for members in _families(catalog, meanings):
        for member, metrics in _aligned(members, meanings, columns, values).items():
            if metrics != meanings[member].metrics:
                meaning = meanings[member].model_copy(update={"metrics": metrics})
                out[member] = out[member].model_copy(
                    update={
                        "interpretation": meaning,
                        "issues": _checked_again(out[member], meaning, tables[member], profiles),
                    }
                )
    return out


def _checked_again(
    result: InterpretationResult,
    meaning: TableInterpretation,
    table: Table,
    profiles: dict[str, TableProfile],
) -> list[Issue]:
    """A member's issues with its metrics checked as they now are: a metric carried, or
    given the family's time column, is checked on the member as its own would have been
    (interpret.check), not published on the checks of another table's."""
    table_id = f"{table.database}.{table.name}"
    profile = profiles.get(table_id) or TableProfile(
        database=table.database, table=table.name, status="failed"
    )
    kept = [i for i in result.issues if not i.where.startswith("metric ")]
    return [*kept, *(i for i in check(meaning, table, profile) if i.where.startswith("metric "))]
