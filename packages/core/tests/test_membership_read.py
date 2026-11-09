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
