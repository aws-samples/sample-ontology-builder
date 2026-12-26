"""Membership v1 counted as sets, independently of binding, plans and SQL.

P is the kept fact-key population; q maps each fact to an allowed entity.
M contains allowed canonical (entity, category) pairs. R joins these sets,
and U keeps each fact with no visible membership exactly once under NULL.
"""

import hashlib
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from core.knowledge.model import JoinKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.spec import QuerySpec
from oracle.interpreter import (
    Answer,
    Context,
    Data,
    ParentDate,
    Range,
    Row,
    Undefined,
    _figure,
    _keys,
    _read_sense,
    entity_scope,
    figure_rows,
    holds,
    kept_by_rules,
    need_time,
    uncovered,
)


class MembershipData(Data):
    def _parents_read(self, join: JoinKnowledge) -> list[dict]:
        # Conditional roles sharing the same columns have different parent rows.
        return [
            row
            for row in super()._parents_read(join)
            if all(
                holds(
                    "=",
                    self.column(join.parent_table, column),
                    row.get(column),
                    value,
                    self.readings,
                )
                for column, value in join.parent_conditions
            )
        ]

    def follow(self, row: dict, path: list[JoinKnowledge]) -> dict | None:
        here = row
        for relation in path:
            parent = self.parent_row(relation, here)
            if parent is None or not kept_by_rules(self, relation.parent_table, parent):
                return None
            here = parent
        return here


@dataclass(frozen=True)
class MembershipResult:
    answer: Answer
    population: frozenset[Any]
    membership: frozenset[tuple[Any, Any]]
    classified: frozenset[tuple[Any, Any]]
    unclassified: frozenset[Any]
    # Over kept categories: (the facts in any of them, each once; the groups' counts added).
    subset_totals: tuple[int, int] | None = None


def _unsupported(spec: QuerySpec) -> None:
    if (
        len(spec.measures) != 1
        or len(spec.dimensions) != 1
        or spec.over
        or spec.records_from
        or spec.funnel
        or spec.during
        or spec.windows
        or spec.rows_in
        or spec.compare
        or spec.top_per_group
        or spec.top_share
        or spec.combined
        or spec.offset
    ):
        raise Undefined("membership.unsupported")
    measure, dimension = spec.measures[0], spec.dimensions[0]
    if (
        dimension.membership is None
        or dimension.via
        or dimension.rows_in
        or dimension.bins is not None
        or dimension.time_grain
        or dimension.fill
        or measure.derive
        or measure.gap
        or measure.between
        or measure.rows_in
        or measure.window
        or measure.period_shift
        or measure.divide_by
        or measure.denominator_scope
        or measure.ranked_by
        or measure.reading
        or measure.by
    ):
        raise Undefined("membership.unsupported")
    if dimension.membership.time_basis != "current":
        raise Undefined("membership.time")
    if spec.period_relative is not None:
        raise uncovered("membership.relative_period", "the independent calendar is not supplied")


def _key(table: TableKnowledge, asked: str) -> str:
    if (
        not table.key_verified
        or table.key_columns != [asked]
        or "key" in table.unverified
        or table.row_identities
    ):
        raise Undefined("membership.unverified", "a canonical single key is not established")
    return asked


def _kind(type_: str) -> str:
    lower = type_.lower().replace(" ", "")
    if lower in {"tinyint", "smallint", "int", "integer", "bigint"}:
        return "integer"
    if lower == "string" or re.fullmatch(r"varchar(?:\(\d+\))?", lower):
        return "text"
    return lower


def _scope_orphans(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> frozenset[str]:
    """Published zero coverage of an explicitly applied default, from model fields."""
    conditions = [*spec.filters, *spec.measures[0].filters]
    scopes = {
        f"{ref.table}.{ref.column}=" + ",".join(sorted(ref.values))
        for term in snapshot.terms
        if term.default_filter and term.term in spec.defaulted
        for ref in term.refers
        if ref.values
        and any(
            (condition.table, condition.column) == (ref.table, ref.column)
            and condition.op in {"=", "in"}
            and condition.code_set is None
            and set(condition.value if isinstance(condition.value, list) else [condition.value])
            == set(ref.values)
            for condition in conditions
        )
    }
    return frozenset(
        relation.id
        for relation in snapshot.joins
        if any(relation.scope_coverage.get(scope) == 0 for scope in scopes)
    )


def _relation(data: Data, relation: JoinKnowledge, source: str, scoped: frozenset[str]) -> None:
    child, parent = data.table(relation.child_table), data.table(relation.parent_table)
    if relation.id in scoped:
        raise Undefined("data.join_unmet_scope")
    if relation.coverage == 0:
        raise Undefined("data.join_unmet")
    if (
        relation.cardinality not in {"N:1", "1:1"}
        or relation.parent_unique is not True
        or relation.parent_repeats != 0
        or relation.aligned_on is not None
        or f"join:{relation.id}" in child.unverified
        or f"join:{relation.id}" in parent.unverified
    ):
        raise Undefined("membership.unverified", "the selected relationship is not a function")
    evidence = relation.verification
    expected_signature = hashlib.sha256(
        json.dumps(
            ["raw-equality-v1", list(relation.pairs), list(relation.parent_conditions)]
        ).encode()
    ).hexdigest()
    if (
        evidence is None
        or evidence.contract != "raw-equality-v1"
        or evidence.project_id != data.snapshot.project_id
        or evidence.source_id != source
        or evidence.signature != expected_signature
        or not evidence.parent_complete
        or evidence.parent_partition
        or evidence.parent_scope
        or evidence.child_scope
    ):
        raise Undefined(
            "membership.unverified", "the relationship receipt does not cover this read"
        )
    for table, types in ((child, evidence.child_types), (parent, evidence.parent_types)):
        if any(data.column(table.id, name).type != kind for name, kind in types.items()):
            raise Undefined("membership.unverified", "the measured column type changed")
    if any(
        _kind(data.column(child.id, left).type) != _kind(data.column(parent.id, right).type)
        for left, right in relation.pairs
    ):
        raise Undefined("membership.unverified", "the key comparison changes identity")


def _rule_dependencies(data: Data, table_id: str, seen: frozenset[str] = frozenset()) -> set[str]:
    """D3's inherited-rule reads, from model fields rather than SQL rule helpers."""
    found: set[str] = set()
    own = _keys(data.table(table_id))
    for relation in data.parents(table_id):
        parent = data.table(relation.parent_table)
        if parent.id in seen:
            continue
        keys = _keys(parent)
        if keys and not any(key <= {p for _, p in relation.pairs} for key in keys):
            continue
        one_entity = any(key <= {c for c, _ in relation.pairs} for key in own)
        if relation.cardinality == "1:1" and not one_entity:
            continue
        inherited = _rule_dependencies(data, parent.id, seen | {table_id})
        marked = any(
            column.excludes_rows_when is not None and entity_scope(parent, column)
            for column in parent.columns
        )
        if marked or inherited:
            found |= {parent.id, *inherited}
    return found


def _identity_rows(data: Data, table: str, key: str) -> None:
    values = [row.get(key) for row in data.rows[table]]
    if None in values or len(values) != len(set(values)):
        # A stale receipt cannot magically reveal a post-analysis data mutation.
        raise uncovered("membership.input_identity", "rows violate the declared key contract")


def evaluate(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, rows: dict[str, list[tuple]]
) -> MembershipResult:
    _unsupported(spec)
    # The question's conditions on C's own columns keep those categories (set apart: the
    # fact rows are not read by them); any other on the membership side is not read.
    chosen = [c for c in spec.filters if c.table == spec.dimensions[0].table]
    if any(c.via or c.code_set for c in chosen):
        raise Undefined("membership.unsupported", "kept categories read through another table")
    spec = spec.model_copy(update={"filters": [c for c in spec.filters if c not in chosen]})
    data = MembershipData(snapshot, rows)
    dimension = spec.dimensions[0]
    membership = dimension.membership
    assert membership is not None
    if membership.version != 1 or membership.null_policy != "keep":
        raise Undefined("membership.unsupported")
    _read_sense(snapshot, spec)
    figure = _figure(data, spec, 0, spec.measures[0])
    if figure.agg != "count_distinct" or figure.column is None or figure.divide_by is not None:
        raise Undefined("membership.unsupported")
    fact = data.table(figure.table)
    entity = data.table(membership.entity.table)
    bridge = data.table(membership.bridge.table)
    category = data.table(dimension.table)
    fact_key = _key(fact, figure.column)
    entity_key = _key(entity, membership.entity.column)
    category_key = _key(category, dimension.column)
    selected: list[JoinKnowledge] = []
    by_id = {relation.id: relation for relation in snapshot.joins}
    here = fact.id
    for name in membership.entity.via:
        relation = by_id.get(name)
        if relation is None or relation.child_table != here:
            raise Undefined("membership.unverified", "the entity path does not start here")
        selected.append(relation)
        here = relation.parent_table
    if here != entity.id:
        raise Undefined("membership.unverified", "the selected path does not reach the entity")
    entity_join = by_id.get(membership.bridge.entity_join)
    category_join = by_id.get(membership.bridge.category_join)
    if (
        entity_join is None
        or category_join is None
        or entity_join.child_table != bridge.id
        or category_join.child_table != bridge.id
        or entity_join.parent_table != entity.id
        or category_join.parent_table != category.id
    ):
        raise Undefined("membership.unverified", "the bridge endpoints differ")
    used = {fact.id, entity.id, bridge.id, category.id, *(j.parent_table for j in selected)}
    conditions = [*spec.filters, *figure.conditions]
    for condition in conditions:
        if condition.table in {bridge.id, category.id}:
            raise Undefined("membership.unsupported", "membership-side user conditions")
        path = data.path(fact.id, condition.table, condition.via)
        if path is None:
            raise Undefined("membership.unsupported", "a condition is outside the population")
        used.update(relation.parent_table for relation in path)
    if isinstance(figure.time, ParentDate):  # D54: the date of the row each fact belongs to
        way = data.path(fact.id, figure.time.table, figure.time.via) or []
        used.update(relation.parent_table for relation in way)
    for table in tuple(used):
        used.update(_rule_dependencies(data, table))
    if not fact.source_id or any(
        data.table(table).source_id != fact.source_id
        or data.table(table).temporal_partition_keys
        or data.table(table).latest_partition
        or any(c.partition_key for c in data.table(table).columns)
        for table in used
    ):
        raise Undefined("membership.unverified", "one unpartitioned source is required")
    scoped = _scope_orphans(snapshot, spec)
    for relation in [*selected, entity_join, category_join]:
        _relation(data, relation, fact.source_id, scoped)
    for table, key in ((fact.id, fact_key), (entity.id, entity_key), (category.id, category_key)):
        _identity_rows(data, table, key)
    period = None
    if spec.period is not None:
        if spec.period.start > spec.period.end:
            raise Undefined("period.order")
        need_time(figure)
        period = Range(spec.period.start, spec.period.end)
    context = Context(data, spec, period)
    population: dict[Any, Any | None] = {}
    for counted in figure_rows(context, figure):
        if not counted.own or (period is not None and not period.holds(counted.day)):
            continue
        parent = data.follow(counted.row, selected)
        population[counted.row[fact_key]] = parent.get(entity_key) if parent is not None else None
    memberships = set()
    for row in data.rows[bridge.id]:
        if not kept_by_rules(data, bridge.id, row):
            continue
        owner = data.follow(row, [entity_join])
        group = data.follow(row, [category_join])
        if group is not None and not all(
            holds(c.op, data.column(category.id, c.column), group.get(c.column), c.value)
            for c in chosen
        ):
            group = None
        if owner is not None and group is not None:
            memberships.add((owner[entity_key], group[category_key]))
    classified = {
        (key, group)
        for key, owner in population.items()
        if owner is not None
        for member, group in memberships
        if member == owner
    }
    unclassified = set(population) - {key for key, _ in classified}
    groups: dict[Any, set[Any]] = defaultdict(set)
    for key, group in classified:
        groups[group].add(key)
    if unclassified and not chosen:
        groups[None] = unclassified
    lowest = bool(spec.top and spec.top.lowest)
    if spec.sort is not None and (spec.sort.then or spec.sort.measure is None):
        raise Undefined("order.asked", "categories by more than the count", strict=False)
    if spec.sort is not None and spec.top is None:
        lowest = spec.sort.lowest  # no cut: every category by the count, as asked
    ordered = sorted(
        groups, key=lambda key: (len(groups[key]) * (1 if lowest else -1), key is None, key)
    )
    limit = spec.top.n if spec.top else spec.limit
    kept = ordered[:limit]
    if spec.sort is not None and spec.top is not None and spec.sort.lowest != lowest:
        kept = kept[::-1]  # the first n by the count, shown the other way round
    name = category.names.get(category_key)
    names = {row[category_key]: row.get(name) for row in data.rows[category.id]} if name else {}
    shown_rows = [
        Row((key, names.get(key), len(groups[key])) if name else (key, len(groups[key])))
        for key in kept
    ]
    labels = (
        [dimension.label, f"{dimension.label} 이름", figure.label]
        if name
        else [dimension.label, figure.label]
    )
    answer = Answer(
        labels,
        2 if name else 1,
        shown_rows,
        order="rank",
        descending=not (spec.sort.lowest if spec.sort is not None else lowest),
        shape="membership",
        truncated=len(ordered) > limit,
    )
    return MembershipResult(
        answer,
        frozenset(population),
        frozenset(memberships),
        frozenset(classified),
        frozenset(unclassified) if not chosen else frozenset(),
        (len({key for key, _ in classified}), len(classified)) if chosen else None,
    )


def interpret(snapshot, spec, rows, readings=frozenset(), shown=True) -> Answer:
    if readings:
        raise uncovered("membership.diagnostic_reading")
    return evaluate(snapshot, spec, rows).answer
