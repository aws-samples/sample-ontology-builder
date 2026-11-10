"""Membership read provenance and proof survive ambiguous SQL spellings and hidden rules."""

from dataclasses import fields, replace

import pytest
from sqlglot import exp
from test_plan_membership import (
    ITEMS,
    J_BC,
    J_BE,
    J_FI,
    J_IE,
    TODAY,
    B,
    C,
    E,
    F,
    asked,
    changed_table,
    excluded,
    membership,
    rows,
    verified,
    world,
)
from test_query_semantics import column, loaded, table
from trino_duckdb import to_duckdb

from core.knowledge.sql import row_rules, with_row_rules
from core.query.answer import _planned
from core.query.membership_read import attach, from_plan
from core.query.plan import PlanBug, answer_rows, compile_plan
from core.query.plan.check import check_i10, check_membership_sql
from core.query.plan.lower import lower
from core.query.plan.nodes import Filter, MembershipRows, Part, Scan, walk
from core.query.read import Read, ReadMembershipColumn, answer_read
from core.query.spec import MembershipBridge, QuerySpec
from core.sqltree import column as sql_column


def conditional():
    known = world()
    earlier = verified(
        known.table(B),
        known.table(C),
        [("category_ref", "category_id")],
        "earlier_role",
        conditions=[("family", "earlier")],
    )
    current = verified(
        known.table(B),
        known.table(C),
        [("category_ref", "category_id")],
        "current_role",
        conditions=[("family", "current")],
    )
    known = known.model_copy(
        update={"joins": [j for j in known.joins if j.id != J_BC] + [earlier, current]}
    )
    selected = membership(
        bridge=MembershipBridge(table=B, entity_join=J_BE, category_join=current.id)
    )
    return known, asked(member=selected), current


def read_for(known, compiled):
    made, joins = from_plan(compiled)
    visible = answer_read(
        known,
        compiled.checked_sql or compiled.sql,
        [*compiled.head, *compiled.notes, *compiled.basis],
    )
    return attach(visible, made, joins)


def test_read_names_the_selected_conditional_role_not_the_first_matching_column_pair():
    known, spec, selected = conditional()
    compiled = compile_plan(known, spec, today_is=TODAY)
    made, joins = from_plan(compiled)
    assert made is not None
    assert made.fact == ReadMembershipColumn(table=F, column="fact_id")
    assert made.entity == ReadMembershipColumn(table=E, column="entity_id")
    assert made.category == ReadMembershipColumn(table=C, column="category_id")
    assert made.bridge.id == B
    assert [edge.id for edge in made.fact_path] == [J_FI, J_IE]
    assert made.entity_join.id == J_BE
    assert made.category_join.id == selected.id
    assert made.category_join.child.id == B and made.category_join.parent.id == C
    assert made.category_join.pairs == [("category_ref", "category_id")]
    assert made.category_join.parent_conditions == [("family", "current")]
    assert (made.version, made.time_basis, made.null_policy) == (1, "current", "keep")
    assert made.non_additive and made.distinct_pairs

    read = read_for(known, compiled)
    assert read is not None and read.membership == made
    assert read.population is None
    category_joins = [
        join
        for join in read.joins
        if (join.child, join.parent) == (f"{B}.category_ref", f"{C}.category_id")
    ]
    assert len(category_joins) == 1 and category_joins[0].join == selected.id
    assert "earlier_role" not in {join.join for join in read.joins}
    ready = _planned(compiled)
    assert ready.membership_read == made and ready.membership_joins == joins


def test_category_display_name_is_separate_from_its_canonical_identity_in_read():
    known = world(labels=True)
    compiled = compile_plan(known, asked(), today_is=TODAY)
    made, _ = from_plan(compiled)
    assert made is not None
    assert made.category.column == "category_id"
    assert made.category_name == ReadMembershipColumn(table=C, column="name")


def test_old_reads_and_plans_do_not_acquire_a_membership_field():
    previous = Read(knowledge_version=1, tables=[])
    assert "membership" not in previous.model_dump()
    assert attach(previous, None, ()) is previous
    known = world()
    ordinary = QuerySpec(answerable=True, measures=asked().measures)
    compiled = compile_plan(known, ordinary, today_is=TODAY)
    assert from_plan(compiled) == (None, ())
    assert _planned(compiled).membership_read is None


def hidden_policy():
    known = world()
    hidden = table(
        "m.hidden_policy",
        [
            column("policy_id", "string", "identifier"),
            column(
                "secret_flag",
                "string",
                "code",
                excludes_rows_when="secret_value",
                exclusion_scope="entity",
            ),
        ],
        role="dimension",
        label="secret-policy-label",
        key_columns=["policy_id"],
        key_verified=True,
    )
    entity = known.table(E).model_copy(
        update={"columns": [*known.table(E).columns, column("policy_ref", "string", "identifier")]}
    )
    relation = verified(entity, hidden, [("policy_ref", "policy_id")], "secret_policy_join")
    known = known.model_copy(
        update={
            "tables": [entity if t.id == E else t for t in known.tables] + [hidden],
            "joins": [*known.joins, relation],
        }
    )
    known = with_row_rules(known)
    concealed = {}
    for source in known.tables:
        policy = row_rules(known, source)
        concealed[source.id] = replace(
            policy,
            own=tuple(
                (mark, True if source.id == hidden.id else private) for mark, private in policy.own
            ),
            inherited=tuple(
                replace(rule, hidden=True)
                if any(t.id == hidden.id for t in (*rule.read, *rule.marks, rule.parent))
                else rule
                for rule in policy.inherited
            ),
        )
    known._row_rules = concealed
    return known, hidden, relation


def test_a_table_read_only_by_hidden_rules_is_absent_from_public_membership_joins():
    known, hidden, relation = hidden_policy()
    compiled = compile_plan(known, asked(), today_is=TODAY)
    assert hidden.id in compiled.reads and compiled.checked_sql
    read = read_for(known, compiled)
    assert read is not None and read.membership is not None
    assert hidden.id not in {item.id for item in read.tables}
    assert relation.id not in {join.join for join in read.joins}
    assert "secret" not in read.model_dump_json()


def tagged(tree, role):
    found = [
        joined
        for joined in tree.find_all(exp.Join)
        if isinstance(joined.args.get("on"), exp.Expr)
        and joined.args["on"].meta.get("membership_edge", ("", ""))[1] == role
    ]
    assert len(found) == 1
    return found[0]


def test_membership_sql_checks_the_parent_condition_even_when_the_edge_tag_is_retained():
    known, spec, _ = conditional()
    compiled = compile_plan(known, spec, today_is=TODAY)
    lowered = lower(compiled.plan)
    check_membership_sql(compiled.plan, lowered)
    changed = lowered.tree.copy()
    joined = tagged(changed, "category")
    original = joined.args["on"]
    [pair] = [
        item
        for item in original.find_all(exp.EQ)
        if isinstance(item.this, exp.Column) and isinstance(item.expression, exp.Column)
    ]
    omitted = pair.copy()
    omitted.meta.update(original.meta)
    joined.set("on", omitted)
    with pytest.raises(PlanBug):
        check_membership_sql(compiled.plan, replace(lowered, tree=changed))


@pytest.mark.parametrize("role", ["entity", "category", "path:0", "path:1"])
def test_membership_sql_keeps_the_join_preservation_direction(role):
    compiled = compile_plan(world(), asked(), today_is=TODAY)
    lowered = lower(compiled.plan)
    changed = lowered.tree.copy()
    joined = tagged(changed, role)
    joined.set("side", None if role.startswith("path:") else "LEFT")
    joined.set("kind", "INNER" if role.startswith("path:") else None)
    with pytest.raises(PlanBug):
        check_membership_sql(compiled.plan, replace(lowered, tree=changed))


def test_a_missing_relationship_tag_does_not_skip_sql_verification():
    compiled = compile_plan(world(), asked(), today_is=TODAY)
    lowered = lower(compiled.plan)
    changed = lowered.tree.copy()
    tagged(changed, "category").args["on"].meta.pop("membership_edge")
    with pytest.raises(PlanBug):
        check_membership_sql(compiled.plan, replace(lowered, tree=changed))


def replaced(node, target, replacement):
    if node is target:
        return replacement
    updated = {}
    for field in fields(node):
        child = getattr(node, field.name)
        if isinstance(child, Part):
            updated[field.name] = replaced(child, target, replacement)
        elif isinstance(child, tuple) and any(isinstance(item, Part) for item in child):
            updated[field.name] = tuple(
                replaced(item, target, replacement) if isinstance(item, Part) else item
                for item in child
            )
    return replace(node, **updated) if updated else node


@pytest.mark.parametrize("source", [F, ITEMS, E, B, C])
def test_removing_a_rule_from_any_independent_membership_read_fails_i10(source):
    known = excluded(world(), source, scope="row")
    compiled = compile_plan(known, asked(), today_is=TODAY)
    [membership_rows] = [n for n in walk(compiled.plan) if isinstance(n, MembershipRows)]
    [scope] = [
        candidate
        for candidate in (membership_rows.input, *membership_rows.lookups)
        if next(n for n in walk(candidate) if isinstance(n, Scan)).table.id == source
    ]
    [rule] = [
        n
        for n in walk(scope)
        if isinstance(n, Filter) and n.scope == "rule" and n.predicate.column.table.id == source
    ]
    broken = replaced(compiled.plan, rule, rule.input)
    with pytest.raises(PlanBug) as raised:
        check_i10(broken, compiled.bound)
    assert raised.value.code == "bug.semi_rules" and raised.value.params["table"] == source


def test_joining_fact_population_to_memberships_must_preserve_unclassified_facts():
    known, data = world(), rows()
    data[F].append(("outside", "missing", TODAY, "Y", "N"))
    compiled = compile_plan(known, asked(), today_is=TODAY)
    lowered = lower(compiled.plan)
    changed = lowered.tree.copy()
    # This is the membership result join after the F→E path, not a registered edge.
    path = tagged(changed, "path:1")
    siblings = path.parent.args["joins"]
    result_join = siblings[siblings.index(path) + 1]
    result_join.set("side", None)
    result_join.set("kind", "INNER")
    with loaded(known, data) as db:
        original = db.execute(to_duckdb(compiled.sql)).fetchall()
        damaged = db.execute(to_duckdb(changed.sql(dialect="trino"))).fetchall()
    original_rows, _ = answer_rows(compiled, [list(row) for row in original])
    damaged_rows, _ = answer_rows(compiled, [list(row) for row in damaged])
    assert any(row[0] is None for row in original_rows)
    assert not any(row[0] is None for row in damaged_rows)
    with pytest.raises(PlanBug):
        check_membership_sql(compiled.plan, replace(lowered, tree=changed))


def test_a_tag_cannot_redirect_a_category_equality_to_another_existing_alias():
    known, data = world(), rows()
    entity = known.table(E)
    known = changed_table(
        known,
        E,
        columns=[
            c.model_copy(update={"name": "category_id"}) if c.name == "alias" else c
            for c in entity.columns
        ],
        unique_sets=[["category_id"]],
    )
    alternative = verified(known.table(B), known.table(E), [("entity_ref", "category_id")], J_BE)
    known = known.model_copy(
        update={
            "joins": [alternative if relation.id == J_BE else relation for relation in known.joins]
        }
    )
    data[E] = [("e1", "a", "N"), ("e2", "b", "N")]
    data[B] = [
        ("a" if entity == "e1" else "b", category, marker) for entity, category, marker in data[B]
    ]
    compiled = compile_plan(known, asked(), today_is=TODAY)
    lowered = lower(compiled.plan)
    changed = lowered.tree.copy()
    entity_alias = tagged(changed, "entity").this.alias_or_name
    category = tagged(changed, "category")
    original_on = category.args["on"]
    tag = original_on.meta["membership_edge"]
    redirected = exp.EQ(
        this=original_on.this.copy(), expression=sql_column(entity_alias, "category_id")
    )
    redirected.meta["membership_edge"] = (*tag[:-1], entity_alias)
    category.set("on", redirected)
    with loaded(known, data) as db:
        original = db.execute(to_duckdb(compiled.sql)).fetchall()
        damaged = db.execute(to_duckdb(changed.sql(dialect="trino"))).fetchall()
    assert original != damaged
    with pytest.raises(PlanBug):
        check_membership_sql(compiled.plan, replace(lowered, tree=changed))


def test_membership_sql_rejects_another_known_relationship_id_on_unchanged_sql():
    compiled = compile_plan(world(), asked(), today_is=TODAY)
    lowered = lower(compiled.plan)
    check_membership_sql(compiled.plan, lowered)
    changed = lowered.tree.copy()
    on = tagged(changed, "category").args["on"]
    source, role, original, child, parent = on.meta["membership_edge"]
    other = tagged(changed, "entity").args["on"].meta["membership_edge"][2]
    assert other != original
    on.meta["membership_edge"] = (source, role, other, child, parent)
    assert changed.sql(dialect="trino") == lowered.tree.sql(dialect="trino")
    with pytest.raises(PlanBug) as error:
        check_membership_sql(compiled.plan, replace(lowered, tree=changed))
    assert error.value.code == "bug.node"


def test_membership_sql_rejects_an_unknown_role_on_unchanged_sql():
    compiled = compile_plan(world(), asked(), today_is=TODAY)
    lowered = lower(compiled.plan)
    check_membership_sql(compiled.plan, lowered)
    changed = lowered.tree.copy()
    on = tagged(changed, "category").args["on"]
    source, _, relationship, child, parent = on.meta["membership_edge"]
    on.meta["membership_edge"] = (source, "unregistered-role", relationship, child, parent)
    assert changed.sql(dialect="trino") == lowered.tree.sql(dialect="trino")
    with pytest.raises(PlanBug) as error:
        check_membership_sql(compiled.plan, replace(lowered, tree=changed))
    assert error.value.code == "bug.node"


def test_membership_explanation_preserves_selected_roles_and_counting_policies():
    """The public plan describes the requested identities, not the first matching role."""
    known, spec, selected = conditional()
    compiled = compile_plan(known, spec, today_is=TODAY)
    pending = [compiled.explain_json]
    membership_nodes = []
    totals_nodes = []
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            if item.get("node") == "MembershipRows":
                membership_nodes.append(item)
            elif item.get("node") == "MembershipTotals":
                totals_nodes.append(item)
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    [member] = membership_nodes
    [totals] = totals_nodes
    expected = {
        "version": 1,
        "fact": f"{F}.fact_id",
        "entity": f"{E}.entity_id",
        "category": f"{C}.category_id",
        "bridge": B,
        "fact_path": [J_FI, J_IE],
        "entity_join": J_BE,
        "category_join": selected.id,
        "time_basis": "current",
        "null_policy": "keep",
        "distinct_pairs": True,
        "additivity": "non_additive",
    }
    assert {key: member[key] for key in expected} == expected
    assert {lookup["table"] for lookup in member["lookups"]} == {ITEMS, E, B, C}
    assert len(member["lookups"]) == 4
    assert (totals["category"], totals["measure"]) == ("d0", "m0")


@pytest.mark.parametrize(
    "damage",
    [
        "wrong_relationship_id",
        "unknown_role",
        "join_without_select",
        "join_without_from",
        "alias_not_owner",
        "parent_not_subquery",
        "parent_without_from",
        "parent_wrong_table",
        "predicate_not_equal",
        "entity_join_left",
        "category_join_left",
        "path0_join_inner",
        "path1_join_inner",
        "missing_category_tag",
        "missing_path0_tag",
        "missing_pairs_tag",
        "missing_rows_tag",
        "missing_attachment_tag",
        "bridge_source_not_subquery",
        "fact_source_not_subquery",
        "bridge_source_without_from",
        "fact_source_without_from",
        "bridge_source_wrong_table",
        "fact_source_wrong_table",
        "extra_pair_join",
        "extra_fact_join",
        "misowned_entity",
        "pair_not_distinct",
        "rows_not_distinct",
        "attachment_wrong_parent",
        "attachment_inner",
        "attachment_wrong_key",
        "pair_wrong_identity",
        "fact_wrong_identity",
    ],
)
def test_membership_sql_damage_keeps_a_structured_alarm_attributed_to_its_ir_node(damage):
    """A real lowered plan rejects one broken relationship contract at a time."""
    from core.query.plan.bound import Additivity, BoundMembership, TimelessMeasure
    from core.query.plan.nodes import (
        MEMBERSHIP_UNCLASSIFIED,
        NOT_SNAPSHOT,
        Aggregate,
        GrainKey,
        MembershipTotals,
        Output,
        Project,
        TimelessAgg,
    )
    from core.query.plan.resolve_tables import _bound_join, bound_column, bound_table

    # Build the small typed IR directly: no QuerySpec compilation, note rendering,
    # replacement namespace, bypassed constructor, or hand-built Lowered result.
    known = world()
    tables = {item.id: bound_table(item) for item in known.tables}
    joins = {item.id: _bound_join(known, item) for item in known.joins}
    fact = bound_column(known.table(F), "fact_id")
    category = bound_column(known.table(C), "category_id", via_selected=True)
    binding = BoundMembership(
        version=1,
        fact=fact,
        entity=bound_column(
            known.table(E), "entity_id", via=(joins[J_FI], joins[J_IE]), via_selected=True
        ),
        bridge=tables[B],
        category=category,
        entity_join=joins[J_BE],
        category_join=joins[J_BC],
        time_basis="current",
        null_policy="keep",
        source="dimensions[0].membership",
    )
    member = MembershipRows(
        input=Scan(table=tables[F], days=NOT_SNAPSHOT),
        lookups=tuple(Scan(table=tables[key], days=NOT_SNAPSHOT) for key in (ITEMS, E, B, C)),
        binding=binding,
        source=frozenset({binding.source}),
    )
    measure = TimelessMeasure(
        label="facts",
        agg="count_distinct",
        target=fact,
        filters=(),
        table=fact.table,
        additivity=Additivity("non_additive"),
        source="measures[0]",
    )
    outputs = (
        Output(name="d0", label="category", sql_type="VARCHAR", value="d0", role="dimension"),
        Output(name="m0", label="facts", sql_type="BIGINT", value="m0", role="measure"),
    )
    grouped = Project(
        input=Aggregate(
            input=member,
            grain=(
                GrainKey(name="d0", label="category", column=category, grain=None, dimension=0),
            ),
            measures=(TimelessAgg(name="m0", measure=measure),),
        ),
        outputs=outputs,
    )
    plan = Project(
        input=MembershipTotals(input=grouped),
        outputs=outputs,
        carried=(MEMBERSHIP_UNCLASSIFIED,),
    )
    lowered = lower(plan)
    check_membership_sql(plan, lowered)
    changed = lowered.tree.copy()
    assert isinstance(changed, exp.Select)

    def one(items):
        [item] = list(items)
        return item

    def edge(role):
        return one(
            joined
            for joined in changed.find_all(exp.Join)
            if isinstance(joined.args.get("on"), exp.Expr)
            and joined.args["on"].meta.get("membership_edge", (None, None))[1] == role
        )

    pair = one(
        item
        for item in changed.find_all(exp.Select)
        if item.meta.get("membership_pairs") == binding.source
    )
    population = one(
        item
        for item in changed.find_all(exp.Select)
        if item.meta.get("membership_rows") == binding.source
    )
    attachment = one(
        item
        for item in changed.find_all(exp.Join)
        if item.meta.get("membership_attachment") == binding.source
    )
    category_join = edge("category")
    on = category_join.args["on"]
    source, role, relationship, child, parent = on.meta["membership_edge"]

    if damage == "wrong_relationship_id":
        on.meta["membership_edge"] = (source, role, binding.entity_join.id, child, parent)
    elif damage == "unknown_role":
        on.meta["membership_edge"] = (source, "unregistered-role", relationship, child, parent)
    elif damage == "join_without_select":
        category_join.parent = None
    elif damage == "join_without_from":
        category_join.parent.set("from_", None)
    elif damage == "alias_not_owner":
        on.meta["membership_edge"] = (
            source,
            role,
            relationship,
            child,
            edge("entity").this.alias_or_name,
        )
    elif damage == "parent_not_subquery":
        direct = category_join.this.this.args["from_"].this.copy()
        direct.set("alias", category_join.this.args["alias"].copy())
        category_join.set("this", direct)
    elif damage == "parent_without_from":
        category_join.this.this.set("from_", None)
    elif damage == "parent_wrong_table":
        physical = category_join.this.this.args["from_"].this
        physical.set("this", exp.to_identifier(known.table(E).name, quoted=True))
    elif damage == "predicate_not_equal":
        unequal = exp.NEQ(this=on.this.copy(), expression=on.expression.copy())
        unequal.meta.update(on.meta)
        category_join.set("on", unequal)
    elif damage in {
        "entity_join_left",
        "category_join_left",
        "path0_join_inner",
        "path1_join_inner",
    }:
        role = {
            "entity_join_left": "entity",
            "category_join_left": "category",
            "path0_join_inner": "path:0",
            "path1_join_inner": "path:1",
        }[damage]
        joined = edge(role)
        joined.set("side", None if role.startswith("path:") else "LEFT")
        joined.set("kind", "INNER" if role.startswith("path:") else None)
    elif damage in {"missing_category_tag", "missing_path0_tag"}:
        edge("category" if damage == "missing_category_tag" else "path:0").args["on"].meta.pop(
            "membership_edge"
        )
    elif damage in {"missing_pairs_tag", "missing_rows_tag", "missing_attachment_tag"}:
        owner, key = {
            "missing_pairs_tag": (pair, "membership_pairs"),
            "missing_rows_tag": (population, "membership_rows"),
            "missing_attachment_tag": (attachment, "membership_attachment"),
        }[damage]
        owner.meta.pop(key)
    elif damage.startswith(("bridge_source_", "fact_source_")):
        owner = pair if damage.startswith("bridge_") else population
        selected = owner.args["from_"].this
        if damage.endswith("not_subquery"):
            direct = selected.this.args["from_"].this.copy()
            direct.set("alias", selected.args["alias"].copy())
            owner.args["from_"].set("this", direct)
        elif damage.endswith("without_from"):
            selected.this.set("from_", None)
        else:
            physical = selected.this.args["from_"].this
            physical.set("this", exp.to_identifier(known.table(C).name, quoted=True))
    elif damage in {"extra_pair_join", "extra_fact_join"}:
        owner = pair if damage == "extra_pair_join" else population
        empty = (
            exp.select(exp.Literal.number(1))
            .where(exp.Boolean(this=False))
            .subquery("unexpected_empty")
        )
        owner.set("joins", [*owner.args["joins"], exp.Join(this=empty, kind="CROSS")])
    elif damage == "misowned_entity":
        edge("entity").parent = pair.copy()
    elif damage in {"pair_not_distinct", "rows_not_distinct"}:
        (pair if damage == "pair_not_distinct" else population).set("distinct", None)
    elif damage == "attachment_wrong_parent":
        attachment.parent = None
    elif damage == "attachment_inner":
        attachment.set("side", None)
        attachment.set("kind", "INNER")
    elif damage == "attachment_wrong_key":
        attachment.args["on"].set("expression", sql_column(attachment.this.alias_or_name, "c"))
    elif damage == "pair_wrong_identity":
        pair.expressions[1].set("this", pair.expressions[0].this.copy())
    elif damage == "fact_wrong_identity":
        population.expressions[0].set("this", population.expressions[1].this.copy())
    else:
        raise AssertionError(damage)

    if damage in {"wrong_relationship_id", "unknown_role", "alias_not_owner", "misowned_entity"}:
        assert changed.sql(dialect="trino") == lowered.tree.sql(dialect="trino")
    with pytest.raises(PlanBug) as error:
        check_membership_sql(plan, replace(lowered, tree=changed, select=changed))
    assert error.value.code == "bug.node"
    assert error.value.params["node"] == type(member).__name__
    detail = error.value.params["detail"]
    assert isinstance(detail, str) and detail.strip()


@pytest.mark.parametrize(
    "damage",
    [
        "plan_without_bound_membership",
        "bound_without_plan_membership",
        "duplicate_membership",
        "different_selected_relationship",
        "no_aggregation",
        "two_aggregations",
        "non_direct_aggregation",
        "no_measures",
        "two_measures",
        "wrong_aggregation",
        "wrong_fact_key",
        "additive_count",
        "no_category_grain",
        "label_only_grain",
        "foreign_grain",
    ],
)
def test_membership_global_composition_keeps_a_structured_ir_alarm(damage):
    """Valid local constructors do not prove the requested global membership reading."""
    from core.query.plan.bound import Additivity, BoundPredicate
    from core.query.plan.check import check_membership
    from core.query.plan.membership import bind as bind_membership
    from core.query.plan.membership import plan as membership_plan
    from core.query.plan.nodes import Aggregate, Project
    from core.query.plan.resolve import resolve
    from core.query.plan.resolve_tables import bound_column
    from core.query.plan.single import plan_single

    known, spec, selected = conditional()
    known = changed_table(known, C, names={"category_id": "name"})
    bound = bind_membership(known, spec, today=TODAY, question=None)
    plan = membership_plan(bound)
    check_membership(plan, bound)
    [member] = [node for node in walk(plan) if isinstance(node, MembershipRows)]
    [aggregate] = [node for node in walk(plan) if isinstance(node, Aggregate)]
    [grouped] = [
        node for node in walk(plan) if isinstance(node, Project) and node.input is aggregate
    ]
    binding = bound.membership
    assert binding is not None and binding.category_name is not None
    check_membership(grouped, bound)
    broken_plan, broken_bound = grouped, bound

    if damage in {"plan_without_bound_membership", "bound_without_plan_membership"}:
        ordinary_spec = spec.model_copy(update={"dimensions": []})
        ordinary_bound = resolve(known, ordinary_spec, today=TODAY)
        ordinary_plan = plan_single(ordinary_bound)
        check_membership(ordinary_plan, ordinary_bound)
        assert ordinary_bound.membership is None
        if damage == "plan_without_bound_membership":
            broken_bound = ordinary_bound
        else:
            broken_plan = ordinary_plan
    elif damage == "different_selected_relationship":
        other = next(
            relation
            for relation in known.joins
            if relation.child_table == B
            and relation.parent_table == C
            and relation.id != selected.id
        )
        dimension = spec.dimensions[0]
        choice = dimension.membership
        assert choice is not None
        alternative = choice.model_copy(
            update={"bridge": choice.bridge.model_copy(update={"category_join": other.id})}
        )
        other_spec = spec.model_copy(
            update={"dimensions": [dimension.model_copy(update={"membership": alternative})]}
        )
        broken_bound = bind_membership(known, other_spec, today=TODAY, question=None)
        check_membership(membership_plan(broken_bound), broken_bound)
        assert broken_bound.membership != binding
    elif damage == "duplicate_membership":
        nested = replace(member, input=member)
        broken_plan = replace(grouped, input=replace(aggregate, input=nested))
    elif damage == "no_aggregation":
        broken_plan = member
    elif damage == "two_aggregations":
        broken_plan = Aggregate(input=grouped, grain=aggregate.grain, measures=aggregate.measures)
    elif damage == "non_direct_aggregation":
        # A legal Filter/Project subtree, not a bypass of MembershipTotals' constructor.
        filtered = Filter(
            input=member,
            predicate=BoundPredicate(binding.category, "=", ("a",)),
            scope="row",
        )
        broken_plan = replace(grouped, input=replace(aggregate, input=filtered))
    else:
        [figure] = aggregate.measures
        if damage == "no_measures":
            broken_plan = replace(aggregate, measures=())
        elif damage == "two_measures":
            broken_plan = replace(aggregate, measures=(figure, replace(figure, name="extra_count")))
        elif damage in {"wrong_aggregation", "wrong_fact_key", "additive_count"}:
            changed = {
                "wrong_aggregation": {"agg": "count"},
                "wrong_fact_key": {"target": bound_column(known.table(F), "item_id")},
                "additive_count": {"additivity": Additivity("additive")},
            }[damage]
            measure = replace(figure.measure, **changed)
            broken_plan = replace(aggregate, measures=(replace(figure, measure=measure),))
        elif damage == "no_category_grain":
            broken_plan = replace(aggregate, grain=())
        elif damage == "label_only_grain":
            # Name is allowed beside a canonical category; it cannot replace that key.
            [label] = [key for key in aggregate.grain if key.column == binding.category_name]
            broken_plan = replace(aggregate, grain=(label,))
        elif damage == "foreign_grain":
            foreign = replace(aggregate.grain[0], name="fact_breakdown", column=binding.fact)
            broken_plan = replace(aggregate, grain=(*aggregate.grain, foreign))
        else:
            raise AssertionError(damage)

    with pytest.raises(PlanBug) as error:
        check_membership(broken_plan, broken_bound)
    assert error.value.code == "bug.node"
    assert error.value.params["node"] == type(member).__name__
    detail = error.value.params["detail"]
    assert isinstance(detail, str) and detail.strip()
