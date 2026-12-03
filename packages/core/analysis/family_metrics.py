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
  hold is another member's slice, not the family's figure (`value = 'batteryPercent'` of
  one array child is not carried to the others);
- one metric's time column is the one most members chose (ties: the first member's,
  by table id), wherever the member has that column.
What can differ between members stays theirs: their values and coverage are measured on
each member as published (verify_metrics, scope values); a metric copied that a member's
data does not support is found invalid there.

A figure is compared by its definition, its denominator's included, not by its name; a
count is never taken for another by its key here: a column seen once a row in a sample is
no key (a denominator by a second identifier, swapped for the grain's, read 30 as 20
where a row out of the sample had none). Counts of the rows by two
keys are made one at publish, on the keys as counted (knowledge/namesakes.py). A
denominator carried under a name of its own is labelled by what tells it apart, never by
that name; and a figure has one label across the family, the first member's.

Beside the families, a role the knowledge binds across services (knowledge/concept_roles:
an apply or enrol result status in each service's table) has one success rate in each
service, labelled alike by the role (align_role_rates): proposed where a table holds
such a result status the knowledge identified the success and failure values of, and the
model gave no rate on it.
"""

from collections import Counter
from collections.abc import Container

from core.analysis.interpret import (
    Filter,
    InterpretationResult,
    Issue,
    Metric,
    TableInterpretation,
    check,
    condition_key,
)
from core.analysis.profile import TableProfile
from core.knowledge.labels import table_families
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.sources.catalog import Catalog, Table
from core.sources.value_definitions import defined_values


def _columns(metric: Metric) -> set[str]:
    named = {metric.target_column, metric.time_column, *(f.column for f in metric.filters)}
    return {c for c in named if c}


def _norm(label: str) -> str:
    """A label as compared with another: its words, case aside (namesakes.py's)."""
    return " ".join(label.split()).casefold()


def _figure(metric: Metric, over: Metric | None = None) -> tuple:
    """What a metric computes: its definition, conditions however spelled, and its
    denominator's, when given, for its name."""
    return (
        metric.aggregation,
        metric.target_column,
        metric.time_column,
        tuple(sorted(condition_key(f) for f in metric.filters)),
        _figure(over) if over is not None else metric.divide_by,
    )


def _free_name(name: str, taken: Container[str]) -> str:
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
    # that name, not the first member's of that name (a carried rate over every row
    # instead of over the finished ones read 50% as 33.3%).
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

    def figures(metrics: dict[str, Metric]) -> dict[str, tuple]:
        return {n: _figure(m, metrics.get(m.divide_by or "")) for n, m in metrics.items()}

    out: dict[str, list[Metric]] = {}
    for member in members:
        held = columns[member]
        own = {m.name: m for m in meanings[member].metrics}

        metrics = {name: _harmonized(m, time_of(name), held) for name, m in own.items()}
        for name, template in first.items():
            metric = _harmonized(template, time_of(name), held)
            denominator = over.get(name)
            # Carried where the member holds its columns and values, and not one it has under
            # another name (a ratio's denominator by its definition).
            if (
                name not in metrics
                and _held(metric, held, values[member])
                and _figure(metric, denominator) not in figures(metrics).values()
            ):
                metrics[name] = metric
        # A ratio carried divides by the template's denominator, not by one of the member's
        # own of that name defined otherwise (succeeded over every row, not over the
        # finished): by the member's metric of that definition, whatever its name,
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
            same = next((n for n, m in metrics.items() if _figure(m) == _figure(wanted)), None)
            if same is None and _held(wanted, held, values[member]):
                minted = _minted(wanted, metrics, meanings[member])
                if minted is not None:
                    same = _free_name(f"{wanted.name}_family", metrics)
                    metrics[same] = minted.model_copy(update={"name": same})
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
                or _figure(metrics[ratio.divide_by]) != _figure(wanted)
            ):
                del metrics[name]
        # The member's own metrics first, as the model listed them; those carried after.
        out[member] = list(metrics.values())
    return _one_label_each(members, out)


def _minted(
    wanted: Metric, metrics: dict[str, Metric], meaning: TableInterpretation
) -> Metric | None:
    """The template's denominator carried under a name of its own, labelled as no metric
    of the member is: told apart by the values its conditions name, else by the column it
    counts, never by the name minted for it ("단말 수 (device_count_family)"). None:
    nothing tells it apart, and it is not carried."""
    labels = {_norm(m.label) for m in metrics.values()}
    if _norm(wanted.label) not in labels:
        return wanted
    said = [
        str(v)
        for f in wanted.filters
        for v in (f.value if isinstance(f.value, list) else [f.value])
        if str(v).strip()
    ]
    named = {c.column: c.label for c in meaning.columns}
    counted = wanted.target_column
    by = ", ".join(dict.fromkeys(said)) or (named.get(counted) or counted if counted else "")
    told = f"{wanted.label} ({by})" if by else ""
    if not told or _norm(told) in labels:
        return None
    return wanted.model_copy(update={"label": told, "synonyms": [*wanted.synonyms, wanted.label]})


def _one_label_each(members: list[str], out: dict[str, list[Metric]]) -> dict[str, list[Metric]]:
    """Each figure under the label the first member having it gives it, on every member
    (a region's "등록 시작" is another's "등록 완료" of one condition), its own label kept
    as a synonym; not where that label is the member's name of another figure."""
    first: dict[tuple, str] = {}
    shown: dict[str, dict[str, tuple]] = {}
    for member in members:
        named = {m.name: m for m in out[member]}
        shown[member] = {m.name: _figure(m, named.get(m.divide_by or "")) for m in out[member]}
        for m in out[member]:
            first.setdefault(shown[member][m.name], m.label)
    relabelled: dict[str, list[Metric]] = {}
    for member in members:
        by_label: dict[str, set[tuple]] = {}
        for m in out[member]:
            by_label.setdefault(_norm(m.label), set()).add(shown[member][m.name])
        kept = []
        for m in out[member]:
            figure = shown[member][m.name]
            label = first[figure]
            if _norm(label) != _norm(m.label) and by_label.get(_norm(label), set()) <= {figure}:
                said = {_norm(label), *(_norm(w) for w in m.synonyms)}
                synonyms = [*m.synonyms, *([m.label] if _norm(m.label) not in said else [])]
                m = m.model_copy(update={"label": label, "synonyms": synonyms})
            kept.append(m)
        relabelled[member] = kept
    return relabelled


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
        meaning = meanings.get(f"{t.database}.{t.name}")
        read = {
            c.column: {s.value: s.meaning for s in c.source_values}
            for c in (meaning.columns if meaning else [])
        }
        for c in [*t.columns, *t.partition_keys]:
            held.setdefault(c.name, set()).update(
                defined_values(c.description or "", read.get(c.name))
            )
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


# A role's success rate, said in the knowledge's base language: the rate, and the count of
# its finished rows it is over (concept label, column label).
_RATE_WORDS = {
    "ko": ("{role} 성공률(결과 확정 기준)", "{column} 결과 확정 건수"),
    "en": ("{role} success rate (finished)", "{column} finished count"),
    "ja": ("{role}成功率(結果確定基準)", "{column}結果確定件数"),
}
_RATE_TEXT = {
    "ko": (
        "{column}이(가) 성공({success})인 행을 성공 또는 실패({failure})로 끝난 행으로 나눈 "
        "비율. 서비스마다 같은 이름으로 둔 {role}의 성공률이다."
    ),
    "en": (
        "Rows whose {column} is a success ({success}) over those that finished in a success "
        "or a failure ({failure}): the success rate of {role}, named alike in every service."
    ),
    "ja": (
        "{column}が成功({success})の行を、成功または失敗({failure})で終わった行で割った比率。"
        "サービスごとに同じ名前で置いた{role}の成功率。"
    ),
}


def _has_rate(meaning: TableInterpretation, column: str, success: set[str]) -> bool:
    """Whether the table has a rate over a count, its numerator held to the column's
    success values."""
    for metric in meaning.metrics:
        if not metric.divide_by:
            continue
        for f in metric.filters:
            named = f.value if isinstance(f.value, list) else [f.value]
            if f.column == column and f.op in ("=", "in") and {str(v) for v in named} <= success:
                return True
    return False


def align_role_rates(
    catalog: Catalog,
    interpretations: dict[str, InterpretationResult],
    profiles: dict[str, TableProfile],
    known: KnowledgeSnapshot | None,
    language: str = "ko",
) -> dict[str, InterpretationResult]:
    """Each service's success rate of a role the knowledge binds across services
    (knowledge/concept_roles.py), where a table of this analysis holds one of its result
    statuses and has none: the successes over the finished
    rows (successes and failures) of that column, labelled alike in every service by the
    role, the count it is over beside it. Only where the knowledge identified the column's
    success and failure values (RoleBinding.success, .failure: the data's or the catalog's
    words, never a guess); a table's own rate on it, or a column gone, is left as it is.
    `known`: the knowledge as derived (its concepts' role bindings), None for a first
    analysis."""
    if known is None:
        return interpretations
    rate, finished = _RATE_WORDS.get(language, _RATE_WORDS["ko"])
    text = _RATE_TEXT.get(language, _RATE_TEXT["ko"])
    tables = {f"{t.database}.{t.name}": t for t in catalog.tables}
    out = dict(interpretations)
    for concept in known.concepts:
        services = {b.service for b in concept.role_bindings if b.service}
        if len(services) < 2:
            continue
        for binding in concept.role_bindings:
            if not binding.success or not binding.failure:
                continue
            published = known.table(binding.table)
            table_id = f"{published.database}.{published.name}"
            result = out.get(table_id)
            table = tables.get(table_id)
            if (
                result is None
                or table is None
                or result.status != "interpreted"
                or result.interpretation is None
                or binding.column not in {c.name for c in [*table.columns, *table.partition_keys]}
            ):
                continue
            meaning = result.interpretation
            if _has_rate(meaning, binding.column, set(binding.success)):
                continue
            label = next(
                (c.label for c in meaning.columns if c.column == binding.column), binding.column
            )
            times = Counter(m.time_column for m in meaning.metrics if m.time_column)
            time_column = times.most_common(1)[0][0] if times else None
            taken = {m.name: m for m in meaning.metrics}
            over = _free_name(f"{binding.column}_finished", taken)
            ratio = _free_name(f"{binding.column}_success_rate", {*taken, over})
            outcome = [*binding.success, *binding.failure]
            said = {
                "column": label,
                "role": concept.label,
                "success": ", ".join(binding.success),
                "failure": ", ".join(binding.failure),
            }
            added = [
                Metric(
                    name=ratio,
                    label=rate.format(**said),
                    description=text.format(**said),
                    aggregation="count",
                    filters=[Filter(column=binding.column, op="in", value=list(binding.success))],
                    time_column=time_column,
                    divide_by=over,
                ),
                Metric(
                    name=over,
                    label=finished.format(**said),
                    description=text.format(**said),
                    aggregation="count",
                    filters=[Filter(column=binding.column, op="in", value=outcome)],
                    time_column=time_column,
                ),
            ]
            meaning = meaning.model_copy(update={"metrics": [*meaning.metrics, *added]})
            out[table_id] = result.model_copy(
                update={
                    "interpretation": meaning,
                    "issues": _checked_again(result, meaning, table, profiles),
                }
            )
    return out
