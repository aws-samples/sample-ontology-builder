"""Bind and plan the first, explicitly selected current-membership classification."""

from dataclasses import replace
from datetime import date
from typing import NoReturn

from core.knowledge.model import JoinKnowledge, KnowledgeSnapshot, TableKnowledge
from core.knowledge.sql import execution_tables, row_rules
from core.query.plan.bound import (
    Additivity,
    BoundColumn,
    BoundDimension,
    BoundMembership,
    BoundPredicate,
    BoundRule,
    BoundSpec,
    ParentRule,
)
from core.query.plan.errors import ResolveError, Unsupported
from core.query.plan.nodes import (
    MEMBERSHIP_DISTINCT,
    MEMBERSHIP_PAIRS,
    MEMBERSHIP_UNCLASSIFIED,
    NOT_SNAPSHOT,
    Aggregate,
    Filter,
    MembershipRows,
    MembershipTotals,
    Plan,
    Project,
    Scan,
)
from core.query.plan.resolve import resolve
from core.query.plan.resolve_fields import ranking, set_fields
from core.query.plan.resolve_tables import (
    _bound_join,
    bound_column,
    bound_table,
    held_on,
    join_path,
    table_rules,
    with_scope_orphans,
)
from core.query.plan.resolve_tables import predicate as kept_category
from core.query.plan.single import grain_keys, ordered, part, sql_type
from core.query.spec import Condition, QuerySpec


def present(spec: QuerySpec) -> bool:
    return any(d.membership is not None for d in spec.dimensions) or (
        spec.over is not None and any(d.membership is not None for d in spec.over.dimensions)
    )


def _unsupported(detail: str) -> NoReturn:
    raise Unsupported("membership.unsupported", detail=detail)


def _unverified(table: str, reason: str) -> NoReturn:
    raise ResolveError("membership.unverified", table=table, reason=reason)


def _table(snapshot: KnowledgeSnapshot, ident: str) -> TableKnowledge:
    found = next((table for table in snapshot.tables if table.id == ident), None)
    if found is None:
        _unverified(ident, "table is not available")
    assert found is not None
    return found


def _readable(table: TableKnowledge, source: str) -> None:
    if table.source_id != source:
        _unverified(table.id, "different SQL source")
    if (
        table.temporal_partition_keys
        or table.latest_partition
        or table.earliest_partition
        or any(column.partition_key for column in table.columns)
    ):
        _unverified(table.id, "partitioned input")
    if table.row_identities:
        _unverified(table.id, "substituted row identity")


def _one_key(table: TableKnowledge) -> bool:
    """Whether the table holds one current canonical key of one column (what _key binds)."""
    return (
        table.key_verified
        and len(table.key_columns) == 1
        and "key" not in table.unverified
        and table.key_columns not in table.counted_not_unique
    )


def _key(table: TableKnowledge, column: str | None) -> BoundColumn:
    if (
        not table.key_verified
        or len(table.key_columns) != 1
        or column != table.key_columns[0]
        or "key" in table.unverified
        or table.key_columns in table.counted_not_unique
    ):
        _unverified(table.id, "no current single canonical key")
    assert column is not None
    return bound_column(table, column)


def _strict_join(
    snapshot: KnowledgeSnapshot, ident: str, source: str, *, selected: bool = True
) -> JoinKnowledge:
    found = next((join for join in snapshot.joins if join.id == ident), None)
    if found is None:
        _unverified(ident, "relationship is unavailable")
    assert found is not None
    child, parent = _table(snapshot, found.child_table), _table(snapshot, found.parent_table)
    _readable(child, source)
    _readable(parent, source)
    proof = found.verification
    if (
        found.parent_unique is not True
        or found.parent_repeats
        or found.aligned_on
        or proof is None
        or proof.child_sampled
        or proof.child_scope
        or proof.parent_scope
        or proof.parent_partition
        or proof.aligned_days
        or f"join:{ident}" in child.unverified
        or not found.pairs
    ):
        _unverified(ident, "relationship evidence is not complete for these rows")
    assert proof is not None
    child_types = {column.name: column.type for column in child.columns}
    parent_types = {column.name: column.type for column in parent.columns}
    if any(proof.child_types.get(name) != child_types.get(name) for name, _ in found.pairs) or any(
        proof.parent_types.get(name) != parent_types.get(name) for _, name in found.pairs
    ):
        _unverified(ident, "relationship key types are not completely recorded")
    # Checks contract, project/source, signature, parent completeness and raw equality.
    try:
        _bound_join(snapshot, found)
    except ResolveError as error:
        _unverified(ident, error.code)
    # Keep existing measured no-match and default-scope refusals.
    if selected:
        join_path(snapshot, child.id, parent.id, via=[ident])
    return found


def _rule_evidence(snapshot: KnowledgeSnapshot) -> KnowledgeSnapshot:
    """Private descriptors used only to validate enforced rule dependencies."""
    tables = execution_tables(snapshot)
    joins = {join.id: join for join in snapshot.joins}
    for table in snapshot.tables:
        for inherited in row_rules(snapshot, table).inherited:
            for join in (*inherited.joins, *inherited.partners):
                joins.setdefault(join.id, join)
    return snapshot.model_copy(
        update={"tables": list(tables.values()), "joins": list(joins.values())}
    )


def _check_rule(snapshot: KnowledgeSnapshot, rule: BoundRule, source: str) -> None:
    if isinstance(rule, ParentRule):
        _strict_join(snapshot, rule.join.id, source, selected=False)
        _readable(rule.join.parent.knowledge, source)
        for child in rule.rules:
            _check_rule(snapshot, child, source)


def _rules_checked(
    snapshot: KnowledgeSnapshot, evidence: KnowledgeSnapshot, table: TableKnowledge, source: str
) -> tuple[BoundRule, ...]:
    rules = table_rules(snapshot, table)
    for rule in rules:
        _check_rule(evidence, rule, source)
    return rules


def _check_predicate(snapshot: KnowledgeSnapshot, predicate: BoundPredicate, source: str) -> None:
    for join in predicate.column.via:
        _strict_join(snapshot, join.id, source)
    if predicate.code_set is not None:
        codes = predicate.code_set
        _readable(codes.dictionary.knowledge, source)
        for rule in codes.rules:
            _check_rule(snapshot, rule, source)


def bind(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, *, today: date, question: str | None
) -> BoundSpec:
    if (
        not spec.answerable
        or len(spec.measures) != 1
        or len(spec.dimensions) != 1
        or spec.dimensions[0].membership is None
    ):
        _unsupported("one measure and one membership dimension are required")
    for name in (
        "over",
        "records_from",
        "funnel",
        "during",
        "windows",
        "rows_in",
        "top_per_group",
        "top_share",
        "compare",
        "combined",
        "offset",
        "parts",
        "clarify",
    ):
        if getattr(spec, name):
            _unsupported(name)
    if spec.top is not None and spec.top.rows:
        _unsupported("top.rows")
    dim = spec.dimensions[0]
    member = dim.membership
    assert member is not None
    if member.time_basis != "current":
        raise Unsupported("membership.time")
    if dim.via or dim.rows_in or dim.bins is not None or dim.time_grain or dim.fill or dim.labels:
        _unsupported("dimension modifiers")
    # Conditions on a column only (a tree is not planned beside membership yet).
    filters = [c for c in spec.filters if isinstance(c, Condition)]
    own = [c for c in spec.measures[0].filters if isinstance(c, Condition)]
    if len(filters) != len(spec.filters) or len(own) != len(spec.measures[0].filters):
        _unsupported("condition trees")
    measure = spec.measures[0]
    # Its decimals are how it is shown, rounded on the answer's own outputs (plan/decimals.py).
    allowed = {"metric", "aggregation", "table", "column", "label", "filters", "decimals"}
    if set(measure.model_dump(exclude_defaults=True)) - allowed:
        _unsupported("measure modifiers")
    rows_counted = measure.aggregation == "count" and measure.column is None
    if measure.metric is None and measure.aggregation != "count_distinct" and not rows_counted:
        _unsupported("only a distinct canonical fact count is supported")
    # A condition on the category's own columns keeps those categories (one a document
    # names: 주요 장르 = four genres); any other on the classification's tables is not read.
    kept = [c for c in filters if c.table == dim.table]
    if any(c.via or c.code_set for c in kept):
        _unsupported("category conditions read through a join or a code set")
    if any(c.table == member.bridge.table for c in (*filters, *own)) or any(
        c.table == dim.table for c in own
    ):
        _unsupported("membership table conditions")
    base = resolve(
        snapshot,
        spec.model_copy(
            update={
                "dimensions": [],
                "top": None,
                "sort": None,
                "offset": 0,
                "filters": [c for c in filters if c.table != dim.table],
            }
        ),
        today=today,
        question=question,
    )
    if len(base.measures) != 1 or base.parts or base.inner:
        _unsupported("combined measure")
    # The conditions on the facts were bound as a list of their own, without the category's. The
    # plan reads each by its place in the question's (I1).
    facts_at = [f"filters[{i}]" for i, c in enumerate(filters) if c.table != dim.table]
    places = {f"filters[{n}]": place for n, place in enumerate(facts_at)}
    base = replace(base, filters=tuple((places[path], p) for path, p in base.filters))
    counted = base.measures[0]
    if (
        counted.agg == "count"
        and counted.target is None
        and counted.divided_by is None
        and _one_key(counted.table.knowledge)
    ):
        # A count of the fact's rows is the count of its one verified key, the same figure:
        # a row-count metric (대여 건수, its own date beside) is counted as that key.
        facts = counted.table.knowledge
        counted = replace(counted, agg="count_distinct", target=_key(facts, facts.key_columns[0]))
    if counted.agg != "count_distinct" or counted.target is None or counted.divided_by is not None:
        _unsupported("only the distinct canonical fact key is counted")
    if counted.rows_in or counted.gap or counted.between or counted.window:
        _unsupported("measure population modifiers")
    facts = counted.table.knowledge
    source = facts.source_id
    if not source or counted.target.table.id != facts.id or counted.target.via:
        _unverified(facts.id, "fact identity is not local to one SQL source")
    _readable(facts, source)
    fact = _key(facts, counted.target.name)
    if counted.metric:
        metric = next(m for m in snapshot.metrics if m.id == counted.metric)
        if metric.status != "valid" or metric.unverified:
            _unverified(facts.id, "metric evidence is not current")
    entity = _table(snapshot, member.entity.table)
    category = _table(snapshot, dim.table)
    bridge = _table(snapshot, member.bridge.table)
    for table in (entity, category, bridge):
        _readable(table, source)
    entity_key = _key(entity, member.entity.column)
    # A category named by its key's label column (a category's name, not its id) is the
    # classification by its key, the label shown beside it (category_name below): asked
    # either way, the model wrote either, about half each.
    keys = category.key_columns
    named_by_label = (
        len(keys) == 1 and dim.column != keys[0] and category.names.get(keys[0]) == dim.column
    )
    category_key = _key(category, keys[0] if named_by_label else dim.column)
    if facts.id != entity.id and not member.entity.via:
        _unverified(entity.id, "fact-to-entity path must be explicit")
    scoped = with_scope_orphans(snapshot, spec.defaulted, held_on(snapshot, spec))
    for ident in member.entity.via:
        _strict_join(scoped, ident, source)
    path = join_path(scoped, facts.id, entity.id, via=member.entity.via)
    entity_relation = _strict_join(scoped, member.bridge.entity_join, source)
    category_relation = _strict_join(scoped, member.bridge.category_join, source)
    if (
        entity_relation.child_table != bridge.id
        or entity_relation.parent_table != entity.id
        or category_relation.child_table != bridge.id
        or category_relation.parent_table != category.id
        or entity_relation.id == category_relation.id
    ):
        _unverified(bridge.id, "membership relationship endpoints differ")
    to_entity, to_category = (
        _bound_join(scoped, entity_relation),
        _bound_join(scoped, category_relation),
    )
    names = {column.name for column in category.columns}
    label_name = category.names.get(category_key.name)
    category_key = replace(category_key, via_selected=True)
    label = (
        bound_column(category, label_name, via_selected=True)
        if label_name and label_name != category_key.name and label_name in names
        else None
    )
    binding = BoundMembership(
        version=member.version,
        fact=fact,
        entity=replace(entity_key, via=path, via_selected=True),
        bridge=bound_table(bridge),
        category=category_key,
        entity_join=to_entity,
        category_join=to_category,
        time_basis="current",
        null_policy=member.null_policy,
        source="dimensions[0].membership",
        category_name=label,
        categories=tuple(
            (f"filters[{i}]", kept_category(bound_column(category, c.column), c.op, c.value))
            for i, c in enumerate(filters)
            if c.table == dim.table
        ),
    )
    lookup_tables = {
        table.id: table
        for table in (bridge, entity, category, *(join.parent.knowledge for join in path))
    }
    ranked, shown_in = ranking(spec)  # of its one figure, the count (m0)
    evidence = _rule_evidence(scoped)
    rules = {facts.id: _rules_checked(snapshot, evidence, facts, source)}
    for table in lookup_tables.values():
        rules[table.id] = _rules_checked(snapshot, evidence, table, source)
    # Existing fact conditions can read forward parents. Their evidence and complete
    # rule dependencies must obey the same source/read boundary.
    for predicate in (*(p for _, p in base.filters), *counted.metric_filters, *counted.filters):
        assert isinstance(predicate, BoundPredicate)  # no tree beside membership (above)
        _check_predicate(evidence, predicate, source)
    if base.period is not None and base.period.column is not None:
        # The date of the row each fact belongs to (period.parent) is read the same way.
        for join in base.period.column.via:
            _strict_join(evidence, join.id, source)
    return replace(
        base,
        measures=(replace(counted, additivity=Additivity("non_additive")),),
        dimensions=(
            BoundDimension(0, dim.label, category_key, None, False, "dimensions[0]", name=label),
        ),
        rules=tuple(rules.items()),
        top=spec.top.n if spec.top else None,
        lowest=spec.top.lowest if spec.top else False,
        offset=0,
        set_fields=set_fields(spec),
        ranked=ranked,
        sort=shown_in,
        membership=binding,
    )


def check_read_scope(snapshot: KnowledgeSnapshot, bound: BoundSpec, read: frozenset[str]) -> None:
    """Every emitted read, including private rules and code-set predicates, is in scope."""
    if bound.membership is None:
        return
    known = execution_tables(snapshot)
    source = bound.membership.fact.table.knowledge.source_id
    for ident in read:
        table = known.get(ident)
        if table is None:
            _unverified(ident, "read is not an available execution table")
        assert table is not None
        _readable(table, source)


def population(spec: BoundSpec) -> tuple[Plan, Aggregate]:
    """The same complete single-measure row population used by an inner query."""
    own = replace(spec, dimensions=(), membership=None, top=None, sort=(), offset=0)
    shown, _ = part(own, inner=True)
    assert isinstance(shown.input, Aggregate)
    return shown.input.input, shown.input


def plan(spec: BoundSpec) -> Plan:
    binding = spec.membership
    assert binding is not None
    rows, counted = population(spec)
    lookup_tables = {
        table.id: table
        for table in (
            binding.bridge,
            binding.entity.table,
            binding.category.table,
            *(join.parent for join in binding.entity.via),
        )
    }
    lookups = []
    for table in lookup_tables.values():
        own: Plan = Scan(table=table, days=NOT_SNAPSHOT)
        for rule in spec.rules_of(table.id):
            own = Filter(input=own, predicate=rule, scope="rule", hidden=rule.hidden)
        if table.id == binding.category.table.id:
            for path, kept in binding.categories:
                own = Filter(input=own, predicate=kept, scope="row", source=frozenset({path}))
        lookups.append(own)
    expanded = MembershipRows(
        input=rows,
        lookups=tuple(lookups),
        binding=binding,
        source=frozenset({binding.source, *(path for path, _ in binding.categories)}),
    )
    keys = grain_keys(spec)
    from core.query.plan.nodes import Output

    outputs = [
        Output(
            name=key.name,
            label=key.label,
            sql_type=sql_type(key.column.type),
            value=key.name,
            role=key.output_role,
            of="d0" if key.output_role == "dimension_label" else None,
            source=key.source,
        )
        for key in keys
    ]
    outputs.append(
        Output(
            name="m0",
            label=spec.measures[0].label,
            sql_type="BIGINT",
            value="m0",
            role="measure",
            source=frozenset({"measures[0]"}),
        )
    )
    grouped = Project(
        input=replace(counted, input=expanded, grain=tuple(keys)),
        outputs=tuple(outputs),
    )
    subset = bool(binding.categories)
    totals = MembershipTotals(input=grouped, subset=subset)
    carried = (MEMBERSHIP_DISTINCT, MEMBERSHIP_PAIRS) if subset else (MEMBERSHIP_UNCLASSIFIED,)
    shown = Project(input=totals, outputs=tuple(outputs), carried=carried)
    return ordered(spec, shown, keys)
