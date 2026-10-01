"""Root causes of the differences the oracle finds on the current compiler: a predicate
over an example (spec, knowledge, rows) and its outcome for each, so a survey's failures
are grouped and each class can be shrunk apart from the others."""

from oracle.engine import Outcome
from oracle.generator import Example


def _conditions(ex: Example):
    s = ex.spec
    yield from s.filters
    for m in s.measures:
        yield from m.filters
        for ri in m.rows_in:
            yield from ri.filters
    for ri in s.rows_in:
        yield from ri.filters
    for d in s.dimensions:
        if d.rows_in:
            yield from d.rows_in.filters
    if s.funnel:
        for st in s.funnel.steps:
            yield from st.filters


def empty_list(ex: Example, out: Outcome) -> bool:
    return any(c.op in ("in", "not in", "=", "!=") and c.value == [] for c in _conditions(ex))


def _tables(ex: Example) -> set[str]:
    out = {m.table for m in ex.spec.measures if m.table}
    for m in ex.spec.measures:
        if m.metric:
            out.add(next(x.table for x in ex.world.snapshot.metrics if x.id == m.metric))
    return out


def snapshot_additivity(ex: Example, out: Outcome) -> bool:
    return out.undefined == "derive.not_additive" and "o.daily" in _tables(ex)


def event_additivity(ex: Example, out: Outcome) -> bool:
    return out.undefined == "derive.not_additive"


def parent_bucket_axis(ex: Example, out: Outcome) -> bool:
    """A parent's date bucketed before the figure's own time bucket: the compiler walks the
    first time bucket as the axis of a spine or a time-ordered figure."""
    dims = ex.spec.dimensions
    own = {"o.pay", "o.logins", "o.daily"}
    firsts = [d for d in dims if d.time_grain]
    ordered = any(
        m.derive and m.derive.op in ("previous", "moving_average", "change_rate", "running_total")
        for m in ex.spec.measures
    ) or any(d.fill for d in dims)
    return (
        out.kind == "mismatch"
        and ordered
        and len(firsts) >= 2
        and firsts[0].table not in own
        and any(d.table in own for d in firsts[1:])
    )


LOOKBACK = ("previous", "moving_average")


def without_lookback(spec):
    """The spec without its figures read back along time (previous, moving average,
    change rate from the bucket before), the others renumbered; None if it has none or
    another figure refers to one."""
    back = [
        i
        for i, m in enumerate(spec.measures)
        if m.derive
        and (m.derive.op in LOOKBACK or (m.derive.op == "change_rate" and m.derive.other is None))
    ]
    if not back:
        return None
    keep = [i for i in range(len(spec.measures)) if i not in back]
    index = {old: new for new, old in enumerate(keep)}
    measures = []
    for i in keep:
        m = spec.measures[i]
        if m.derive:
            refs = [m.derive.of, m.derive.other]
            if any(r is not None and r not in index for r in refs):
                return None
            m = m.model_copy(
                update={
                    "derive": m.derive.model_copy(
                        update={
                            "of": index[m.derive.of],
                            "other": None if m.derive.other is None else index[m.derive.other],
                        }
                    )
                }
            )
        measures.append(m)
    update = {"measures": measures}
    if spec.top_per_group is not None:
        if spec.top_per_group.measure not in index:
            return None
        update["top_per_group"] = spec.top_per_group.model_copy(
            update={"measure": index[spec.top_per_group.measure]}
        )
    return spec.model_copy(update=update)


def lookback_leak(ex: Example, out: Outcome) -> bool:
    """H3: with the read-back figures taken out, the other figures come out right."""
    if out.kind != "mismatch" or ex.spec.period is None:
        return False
    plain = without_lookback(ex.spec)
    if plain is None:
        return False
    from oracle.engine import differ

    return differ(ex.world.snapshot, plain, ex.world.rows).kind == "match"


def across_period_column(ex: Example, out: Outcome) -> bool:
    """H2: figures of two tables met on time, the period on a second date of one: the
    compiler filters by that date and buckets by the table's other one."""
    s = ex.spec
    return (
        out.kind == "mismatch"
        and len(_tables(ex)) > 1
        and s.period is not None
        and s.period.column is not None
        and any(d.time_grain for d in s.dimensions)
    )


def period_column(ex: Example, out: Outcome) -> bool:
    return out.kind == "compiled_undefined" and out.undefined.startswith("period.column")


def two_dates(ex: Example, out: Outcome) -> bool:
    return out.kind == "compiled_undefined" and out.undefined == "time.ambiguous"


CAUSES = {
    "M8b empty list": empty_list,
    "H3 a read-back figure changes the others (share, rank, per-group top)": lookback_leak,
    "time axis taken from a parent's bucketed date": parent_bucket_axis,
    "H4 snapshot additivity": snapshot_additivity,
    "I5 additivity": event_additivity,
    "O5/P1 Period.column no figure is counted on: compiled, not refused": period_column,
    "H2 drill-across buckets by another date than Period.column": across_period_column,
    "(definition) two dates or a partition key: the compiler picks the period's date": two_dates,
}


def cause(ex: Example, out: Outcome) -> str:
    for name, test in CAUSES.items():
        if test(ex, out):
            return name
    return "?"


# Readings of known defects (interpret(..., readings=)): the difference vanishes under one.
READINGS = {
    # Tried first. Not a 1.1 defect: kept, and said (period.partition_other), until the
    # lag of partitions behind the dates is measured (a later knowledge field).
    "prune_by_other_date": "(definition pending) pruning by another date's range",
    "sql_null_complement": "M8a != / not in / not like drop NULL rows",
    "null_key_absent": "M2 rows_in lacks counts a NULL key as absent",
    "rules_after_gap": "k_gap gap computed before the rules",
    "gap_null_subject": "gap over NULL-subject rows as one subject",
    "funnel_reuse": "M1 funnel step reuses the row of the step before",
    "funnel_repeat_at_or_after": "R1 a repeated funnel step may be reached at the same moment",
    "ever_newest": "M3 rows_in within=ever reads only the newest partition",
    "own_rule_hides_inherited": "a table's own rule hides the rule it inherits",
    "h1_alias": "H1 inherited rule in rows_in correlates to itself (alias x0)",
    "groups_outside_period": "H2 figures of two dates: groups from outside every period",
    "axis_dimension_column": "B1 a metric of its own date bucketed on the breakdown's date",
    "axis_ignores_period_column": "H2 drill-across buckets by another date than Period.column",
    "rows_in_self_dropped": "rows_in on the counted table itself is dropped (NULL keys kept)",
    "period_on_every_date": "H2 two dates: the period is put on both date columns",
    "ma_counts_calendar": "a moving average of n calendar buckets, covered or not (F2)",
    "spine_fill_only": "(before 2026-09-30) a time bucket's empty buckets only with fill",
    "missing_as_zero": "missing data shown as 0 (a snapshot bucket with no day, past the newest)",
    "sql_empty_timed": "F2 off the calendar: a time bucket of no rows of a figure is SQL's NULL",
    "sql_empty_untimed": "(definition) a group of no time / a total of no rows: SQL's NULL, not F2",
    "target_all_partitions": "(definition) rows_in with no period reads every partition",
}


def diagnose(ex: Example, out: Outcome) -> str:
    """A mismatch: the reading under which it vanishes, else its known shape, else '?'.
    A refusal difference: its known shape."""
    named = cause(ex, out)
    if out.kind != "mismatch":
        return named
    import itertools

    from oracle import interpreter
    from oracle.engine import compare

    names = list(READINGS)
    for size in (1, 2):
        for combo in itertools.combinations(names, size):
            try:
                again = interpreter.interpret(
                    ex.world.snapshot, ex.spec, ex.world.rows, readings=frozenset(combo)
                )
            except interpreter.Undefined:
                continue
            if compare(again, out.actual) is None:
                return " + ".join(READINGS[c] for c in combo)
    return named
