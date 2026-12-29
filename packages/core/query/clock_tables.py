"""A conservative, execution-derived set of tables whose data clocks are needed.

This is only a measurement hint. It never changes the execution snapshot or accepts a
query: an unsupported or ambiguous shape keeps the ordinary whole-snapshot refresh.
"""

from collections.abc import Sequence
from datetime import date

from core.knowledge.identifiers import canonical_tables
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.partitions import confirmed
from core.knowledge.sql import execution_tables, row_rules, with_row_rules
from core.query.alike_tables import _read, family_choice
from core.query.code_set_choice import code_set_choice
from core.query.default_filter import placed_refs, with_default_filters
from core.query.metric_choice import metric_choice, namesake_choice, threshold_choice
from core.query.outside_default import copies_of, scope_defaults, spec_lookup_at
from core.query.plan import PlanBug, PlanRefusal, compile_plan
from core.query.relative_days import resolved
from core.query.service_choice import person_words, service_choice
from core.query.settle import by_sense, settle
from core.query.spec import QuerySpec, column_leaves, condition_columns
from core.query.withheld_defaults import as_decided


def _simple(spec: QuerySpec) -> bool:
    return (
        spec.answerable
        and spec.time_sense == "unstated"
        and bool(spec.measures or spec.dimensions)
        and not any(
            (
                spec.period,
                spec.period_relative,
                spec.over,
                spec.funnel,
                spec.during,
                spec.windows,
                spec.rows_in,
                spec.top_per_group,
                spec.top_share,
                spec.compare,
                spec.clarify,
                spec.parts,
                spec.chat,
                spec.unsupported,
            )
        )
        and not any(
            d.rows_in or d.bins is not None or d.time_grain or d.fill or d.labels
            for d in spec.dimensions
        )
        and not any(
            m.derive
            or m.rows_in
            or m.window
            or m.gap
            or m.between
            or m.expression
            or m.overall
            or m.period_shift
            or m.ranked_by
            or m.reading
            or m.aggregation in {"first", "last", "list"}
            or m.labels
            for m in spec.measures
        )
        and not any(
            c.code_set or c.reading
            for c in column_leaves([*spec.filters, *(c for m in spec.measures for c in m.filters)])
        )
    )


def _refs(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> set[str]:
    """Direct references and metric denominators, without prompt-retrieval guesses."""
    found = set(_read(snapshot, spec, scope_refs=True))
    metrics = {metric.id: metric for metric in snapshot.metrics}
    pending = [key for m in spec.measures for key in (m.metric, m.divide_by) if key]
    seen: set[str] = set()
    while pending:
        key = pending.pop()
        if key in seen:
            continue
        seen.add(key)
        metric = metrics[key]  # Unknown definitions require the normal path.
        if metric.status != "valid":
            raise ValueError("unverified metric")
        found.add(metric.table)
        if metric.divide_by:
            pending.append(metric.divide_by)
    return found


def clock_tables(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    question: str,
    today: date,
    *,
    chosen: Sequence[str] = (),
) -> frozenset[str] | None:
    """Clocks for a plain undated lookup/count, or None for the full refresh.

    A provisional compile includes implicit joins, labels and private row policies.
    Confirmed family members are included even when the supplied plan names one: the
    later family gate can read them together. Decisions that need a probe or change
    services/definitions are deliberately left to the normal fresh-data path.
    """
    if not _simple(spec):
        return None
    try:
        known = with_row_rules(snapshot)
        candidate = canonical_tables(spec.model_copy(deep=True), known.table_aliases)
        wanted = _refs(known, candidate)
        dated, notes = resolved(known, candidate, today, question, chosen)
        if dated != candidate or notes:
            return None
        reading = by_sense(known, settle(known, candidate))
        if reading.refused or not _simple(reading.spec):
            return None
        candidate = reading.spec
        wanted |= _refs(known, candidate)

        # Do not replace the real gates, which can also probe the actual data.
        # If the conservative, no-probe view cannot keep this shape, refresh fully.
        family, asking = family_choice(known, candidate, question, chosen)
        if asking or family.model_copy(update={"combined": candidate.combined}) != candidate:
            return None
        candidate = family
        coded, asking = code_set_choice(known, candidate, question)
        if asking or coded != candidate:
            return None
        metric, asking = metric_choice(known, candidate, question, chosen)
        if asking or metric != candidate:
            return None
        namesake, asking, _ = namesake_choice(known, candidate, question)
        if asking or namesake != candidate:
            return None
        threshold, asking = threshold_choice(known, candidate, question)
        if asking or threshold != candidate:
            return None
        service, asking, _ = service_choice(known, candidate, question, chosen, person_words())
        if asking or service != candidate:
            return None

        prepared = with_default_filters(known, candidate, question)
        # Those its person may not read, whose tables the query reads too.
        prepared, _ = as_decided(known, candidate, prepared, question)
        if not _simple(prepared):
            return None
        # An empty scoped lookup may execute and return another regional copy
        # after the main query, without a second fresh() call. Its retargeted joins
        # are not proved by this compile; keep the full refresh for that route.
        scoped = scope_defaults(known, placed_refs(known, prepared))
        if scoped:
            value, looked_in = spec_lookup_at(known, prepared, question)
            if value and copies_of(known, looked_in, scoped[0][0]):
                return None
        tables = execution_tables(known)
        # A date in a condition can become the query period (key_days). Keep that
        # resolution on the fully refreshed path too, including published defaults.
        # Every column a condition reads, inside a tree (cond.tree) too: the full refresh
        # is kept whenever a day may be read from one.
        for condition in [*prepared.filters, *(c for m in prepared.measures for c in m.filters)]:
            for table_id, name in condition_columns(condition):
                table = tables[table_id]
                column = next(c for c in table.columns if c.name == name)
                if (
                    column.role == "time"
                    or column.type.lower().startswith(("date", "timestamp"))
                    or name in table.temporal_partition_keys
                ):
                    return None
        compiled = compile_plan(
            known, prepared, today_is=today, question=question, sense_read=reading.read
        )
        wanted |= _refs(known, prepared) | set(compiled.reads)
        wanted.update(point.table for point in compiled.points)
        families = confirmed(known)
        pending = list(wanted)
        seen: set[str] = set()
        while pending:
            key = pending.pop()
            if key in seen:
                continue
            seen.add(key)
            table = tables[key]
            dependencies = set(families.get(key, ()))
            for rule in row_rules(known, table).inherited:
                dependencies.update(t.id for t in (*rule.read, *rule.marks, rule.parent))
                dependencies.update(join.child_table for join in (*rule.joins, *rule.partners))
                dependencies.update(join.parent_table for join in (*rule.joins, *rule.partners))
            wanted |= dependencies
            pending.extend(dependencies - seen)
        if not wanted or len({tables[key].source_id for key in wanted}) != 1:
            return None
        return frozenset(wanted)
    except PlanRefusal, PlanBug, ValueError, KeyError, StopIteration:
        # A failed provisional compile is not the answer's failure: the ordinary
        # path measures everything and makes its own authoritative decision.
        return None
