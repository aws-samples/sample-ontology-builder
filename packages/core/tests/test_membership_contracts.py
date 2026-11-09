"""Membership identity, eligibility and filter contracts on synthetic data."""

from datetime import date

import pytest
from test_membership_read import hidden_policy, read_for
from test_plan_membership import (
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
    assert_unsupported,
    assert_unverified,
    changed_join,
    changed_table,
    counts,
    membership,
    ran,
    rows,
    verified,
    world,
)
from test_query_semantics import column, loaded, table
from trino_duckdb import to_duckdb

from core.knowledge.model import CodeSet, MetricKnowledge
from core.query.plan import PlanRefusal, answer_rows, compile_plan
from core.query.plan.nodes import MembershipRows, Project, walk
from core.query.spec import Condition, MembershipBridge, Period, RowsIn, Top


@pytest.mark.parametrize("marker", ["earliest_only", "latest_only", "column_only"])
def test_membership_refuses_each_independent_partition_indicator(marker):
    known = world()
    if marker == "earliest_only":
        known = changed_table(known, B, earliest_partition={"excluded": "N"})
    elif marker == "latest_only":
        known = changed_table(known, B, latest_partition={"excluded": "N"})
    else:
        known = changed_table(
            known,
            B,
            columns=[
                item.model_copy(update={"partition_key": True}) if item.name == "excluded" else item
                for item in known.table(B).columns
            ],
        )
    with pytest.raises(PlanRefusal) as error:
        compile_plan(known, asked(), today_is=TODAY)
    assert_unverified(error, B)


@pytest.mark.parametrize(
    ("ident", "keys"),
    [
        (F, ["fact_id", "item_id"]),
        (E, ["entity_id", "alias"]),
        (C, ["category_id", "family"]),
    ],
)
def test_membership_never_counts_one_component_of_a_verified_composite_key(ident, keys):
    known = changed_table(world(), ident, key_columns=keys)
    with pytest.raises(PlanRefusal) as error:
        compile_plan(known, asked(), today_is=TODAY)
    assert_unverified(error, ident)


@pytest.mark.parametrize("field", ["entity_join", "category_join"])
def test_unknown_bridge_relationship_is_a_coded_refusal_not_a_compiler_crash(field):
    original = membership()
    selected = original.model_copy(
        update={"bridge": original.bridge.model_copy(update={field: "missing-relationship"})}
    )
    with pytest.raises(PlanRefusal) as error:
        compile_plan(world(), asked(member=selected), today_is=TODAY)
    assert_unverified(error, "missing-relationship")


def test_a_failed_latest_relationship_check_is_not_overridden_by_the_old_proof():
    known = changed_table(world(), B, unverified={f"join:{J_BE}": "latest check unavailable"})
    with pytest.raises(PlanRefusal) as error:
        compile_plan(known, asked(), today_is=TODAY)
    assert_unverified(error, J_BE)


def test_day_limited_relationship_evidence_is_not_current_all_row_membership_evidence():
    known = world()
    edge = next(item for item in known.joins if item.id == J_BE)
    known = changed_join(
        known,
        J_BE,
        verification=edge.verification.model_copy(update={"aligned_days": ["2026-07-01"]}),
    )
    with pytest.raises(PlanRefusal) as error:
        compile_plan(known, asked(), today_is=TODAY)
    assert_unverified(error, J_BE)


@pytest.mark.parametrize(
    "modifier",
    [
        {"via": [J_BC]},
        {"rows_in": RowsIn(table=B, subject=E)},
        {"bins": [1.0, 2.0]},
        {"time_grain": "month"},
        {"fill": True},
    ],
)
def test_other_dimension_operations_are_not_discarded_by_membership(modifier):
    spec = asked()
    spec = spec.model_copy(update={"dimensions": [spec.dimensions[0].model_copy(update=modifier)]})
    with pytest.raises(PlanRefusal) as error:
        compile_plan(world(), spec, today_is=TODAY)
    assert_unsupported(error)


def test_membership_keeps_the_existing_explicit_period_quote_boundary():
    spec = asked(period=Period(start="2026-07-01", end="2026-07-31", quote="2026년 7월"))
    with pytest.raises(PlanRefusal) as error:
        compile_plan(world(), spec, today_is=TODAY, question="2026년 8월 건수")
    assert error.value.code == "period.quote_not_asked"


def test_measure_local_conditions_filter_the_population_before_membership():
    data, spec = rows(), asked()
    data[F][2] = ("f3", "i2", date(2026, 7, 3), "N", "N")
    measure = spec.measures[0].model_copy(
        update={"filters": [Condition(table=F, column="eligible", op="=", value="Y")]}
    )
    spec = spec.model_copy(update={"measures": [measure]})
    assert counts(ran(spec=spec, data=data)[1]) == {"a": 2, "b": 2}


@pytest.mark.parametrize("at", ["question", "measure"])
def test_a_forward_parent_condition_is_applied_before_current_membership(at):
    condition = Condition(
        table=E,
        column="alias",
        op="=",
        value="alias-one",
        via=[J_FI, J_IE],
    )
    spec = asked(filters=[condition]) if at == "question" else asked()
    if at == "measure":
        spec = spec.model_copy(
            update={"measures": [spec.measures[0].model_copy(update={"filters": [condition]})]}
        )
    assert counts(ran(spec=spec)[1]) == {"a": 2, "b": 2}


def test_smallest_category_is_selected_before_top_limit():
    assert ran(spec=asked(top=Top(n=1, lowest=True)))[1] == [("b", 2)]


def test_custom_public_dimension_and_measure_labels_survive_membership():
    spec = asked()
    spec = spec.model_copy(
        update={
            "dimensions": [spec.dimensions[0].model_copy(update={"label": "현재 분류"})],
            "measures": [spec.measures[0].model_copy(update={"label": "분류된 사건 수"})],
        }
    )
    compiled, _ = ran(spec=spec)
    assert compiled.labels == ("현재 분류", "분류된 사건 수")


def test_a_previous_valid_metric_with_unverified_current_evidence_is_refused():
    known = world()
    metric = MetricKnowledge(
        id="facts.count",
        name="count",
        label="facts",
        table=F,
        aggregation="count_distinct",
        target_column="fact_id",
        time_column="occurred",
        status="valid",
        unverified="latest verification could not finish",
    )
    known = known.model_copy(update={"metrics": [metric]})
    spec = asked()
    spec = spec.model_copy(
        update={"measures": [spec.measures[0].model_copy(update={"metric": metric.id})]}
    )
    with pytest.raises(PlanRefusal) as error:
        compile_plan(known, spec, today_is=TODAY)
    assert_unverified(error, F)


@pytest.mark.parametrize("aggregation", ["sum", "avg"])
def test_registered_non_count_metrics_are_not_reinterpreted_as_membership_counts(aggregation):
    known = world()
    known = changed_table(
        known,
        F,
        columns=[
            item.model_copy(update={"type": "bigint"}) if item.name == "fact_id" else item
            for item in known.table(F).columns
        ],
    )
    metric = MetricKnowledge(
        id="facts.value",
        name="value",
        label="value",
        table=F,
        aggregation=aggregation,
        target_column="fact_id",
        time_column="occurred",
    )
    known = known.model_copy(update={"metrics": [metric]})
    spec = asked()
    spec = spec.model_copy(
        update={"measures": [spec.measures[0].model_copy(update={"metric": metric.id})]}
    )
    with pytest.raises(PlanRefusal) as error:
        compile_plan(known, spec, today_is=TODAY)
    assert_unsupported(error)


def test_a_registered_ratio_cannot_silently_lose_its_denominator_in_membership():
    known = world()
    denominator = MetricKnowledge(
        id="facts.total",
        name="total",
        label="total",
        table=F,
        aggregation="count",
        target_column=None,
        time_column="occurred",
    )
    numerator = denominator.model_copy(
        update={
            "id": "facts.ratio",
            "aggregation": "count_distinct",
            "target_column": "fact_id",
            "divide_by": denominator.id,
        }
    )
    known = known.model_copy(update={"metrics": [numerator, denominator]})
    spec = asked()
    spec = spec.model_copy(
        update={"measures": [spec.measures[0].model_copy(update={"metric": numerator.id})]}
    )
    with pytest.raises(PlanRefusal) as error:
        compile_plan(known, spec, today_is=TODAY)
    assert_unsupported(error)


def test_membership_requires_one_named_sql_source_even_when_all_metadata_agrees():
    known = world()
    known = known.model_copy(
        update={
            "tables": [item.model_copy(update={"source_id": ""}) for item in known.tables],
            "joins": [
                edge.model_copy(
                    update={"verification": edge.verification.model_copy(update={"source_id": ""})}
                )
                for edge in known.joins
            ],
        }
    )
    with pytest.raises(PlanRefusal) as error:
        compile_plan(known, asked(), today_is=TODAY)
    assert_unverified(error, F)


def test_a_registered_relationship_with_the_wrong_bridge_child_is_refused_cleanly():
    selected = membership(bridge=MembershipBridge(table=B, entity_join=J_IE, category_join=J_BC))
    with pytest.raises(PlanRefusal) as error:
        compile_plan(world(), asked(member=selected), today_is=TODAY)
    assert_unverified(error, B)


def test_a_registered_relationship_with_the_wrong_category_parent_is_refused_cleanly():
    known = world()
    extra = next(edge for edge in known.joins if edge.id == J_BE).model_copy(
        update={"id": "second_entity_role"}
    )
    known = known.model_copy(update={"joins": [*known.joins, extra]})
    selected = membership(
        bridge=MembershipBridge(table=B, entity_join=J_BE, category_join=extra.id)
    )
    with pytest.raises(PlanRefusal) as error:
        compile_plan(known, asked(member=selected), today_is=TODAY)
    assert_unverified(error, B)


def test_hidden_rule_descriptors_are_recovered_from_scoped_private_evidence():
    complete, hidden, relation = hidden_policy()
    scoped = complete.model_copy(
        update={
            "tables": [item for item in complete.tables if item.id != hidden.id],
            "joins": [item for item in complete.joins if item.id != relation.id],
        }
    )
    data = rows()
    data[E] = [
        ("e1", "alias-one", "N", "allow"),
        ("e2", "alias-two", "N", "deny"),
    ]
    data[hidden.id] = [("allow", "N"), ("deny", "secret_value")]
    compiled = compile_plan(scoped, asked(), today_is=TODAY)
    with loaded(complete, data) as db:
        raw = db.execute(to_duckdb(compiled.sql)).fetchall()
    actual, _ = answer_rows(compiled, [list(item) for item in raw])
    assert counts(actual) == {"a": 2, "b": 2}
    assert hidden.id in compiled.reads
    assert hidden.id not in read_for(scoped, compiled).model_dump_json()


def test_rule_only_no_match_relationship_does_not_reject_retained_facts():
    known, hidden, relation = hidden_policy()
    known = changed_join(known, relation.id, coverage=0, inner_safe=False)
    known._row_rules = None
    data = rows()
    data[E] = [
        ("e1", "alias-one", "N", "missing-policy"),
        ("e2", "alias-two", "N", "missing-policy"),
    ]
    data[hidden.id] = [("other-policy", "secret_value")]
    assert counts(ran(known, data=data)[1]) == {"a": 3, "b": 2}


def test_nested_rule_relationships_need_complete_evidence_too():
    known, hidden, _ = hidden_policy()
    parent = hidden.model_copy(
        update={"columns": [*hidden.columns, column("gate_ref", "string", "identifier")]}
    )
    gate = table(
        "m.policy_gate",
        [
            column("gate_id", "string", "identifier"),
            column(
                "excluded",
                "string",
                "code",
                excludes_rows_when="Y",
                exclusion_scope="entity",
            ),
        ],
        role="dimension",
        key_columns=["gate_id"],
        key_verified=True,
    )
    edge = verified(parent, gate, [("gate_ref", "gate_id")], "nested_policy_gate")
    known = known.model_copy(
        update={
            "tables": [parent if item.id == parent.id else item for item in known.tables] + [gate],
            "joins": [*known.joins, edge],
        }
    )
    known._row_rules = None
    compile_plan(known, asked(), today_is=TODAY)
    changed = changed_join(
        known,
        edge.id,
        verification=edge.verification.model_copy(update={"child_sampled": True}),
    )
    changed._row_rules = None
    with pytest.raises(PlanRefusal) as error:
        compile_plan(changed, asked(), today_is=TODAY)
    assert_unverified(error, edge.id)


def test_code_set_conditions_keep_only_their_dictionary_members():
    known, data = world(), rows()
    dictionary = table(
        "m.membership_codes",
        [
            column("set_id", "string", "code"),
            column("code", "string", "code"),
            column("excluded", "string", "code", excludes_rows_when="Y", exclusion_scope="row"),
        ],
        role="dimension",
    )
    group = CodeSet(
        id="m.membership_codes#allowed",
        name="allowed",
        table=dictionary.id,
        code_column="code",
        key=[("set_id", "allowed")],
        codes=["Y"],
        columns=[F + ".eligible"],
    )
    known = known.model_copy(update={"tables": [*known.tables, dictionary], "code_sets": [group]})
    data[dictionary.id] = [("allowed", "Y", "N"), ("allowed", "N", "Y")]
    data[F][2] = ("f3", "i2", date(2026, 7, 3), "N", "N")
    spec = asked(filters=[Condition(table=F, column="eligible", op="in", code_set=group.id)])
    assert counts(ran(known, spec, data)[1]) == {"a": 2, "b": 2}


def test_same_physical_fact_and_category_keys_keep_their_distinct_roles():
    known, data = world(), rows()
    category_edge = verified(
        known.table(B), known.table(F), [("category_ref", "fact_id")], "bridge_fact_category"
    )
    known = known.model_copy(update={"joins": [*known.joins, category_edge]})
    selected = membership(
        bridge=MembershipBridge(table=B, entity_join=J_BE, category_join=category_edge.id)
    )
    spec = asked(member=selected)
    spec = spec.model_copy(
        update={
            "dimensions": [spec.dimensions[0].model_copy(update={"table": F, "column": "fact_id"})]
        }
    )
    data[B] = [
        ("e1", "f1", "N"),
        ("e1", "f2", "N"),
        ("e1", "f1", "N"),
        ("e2", "f1", "N"),
    ]
    assert counts(ran(known, spec, data)[1]) == {"f1": 3, "f2": 2}


def test_membership_code_dictionary_inherited_policy_requires_complete_join_evidence():
    known, data = world(), rows()
    dictionary = table(
        "m.membership_codes",
        [
            column("set_id", "string", "code"),
            column("code", "string", "code"),
            column("policy_ref", "string", "identifier"),
        ],
        role="dimension",
    )
    policy = table(
        "m.membership_code_policy",
        [
            column("policy_id", "string", "identifier"),
            column("excluded", "string", "code", excludes_rows_when="Y", exclusion_scope="entity"),
        ],
        role="dimension",
        key_columns=["policy_id"],
        key_verified=True,
    )
    edge = verified(dictionary, policy, [("policy_ref", "policy_id")], "dictionary_policy")
    group = CodeSet(
        id="m.membership_codes#allowed",
        name="allowed",
        table=dictionary.id,
        code_column="code",
        key=[("set_id", "allowed")],
        codes=["Y"],
        columns=[F + ".eligible"],
    )
    known = known.model_copy(
        update={
            "tables": [*known.tables, dictionary, policy],
            "joins": [*known.joins, edge],
            "code_sets": [group],
        }
    )
    data[dictionary.id] = [("allowed", "Y", "allow"), ("allowed", "N", "deny")]
    data[policy.id] = [("allow", "N"), ("deny", "Y")]
    data[F][2] = (*data[F][2][:3], "N", "N")
    spec = asked(filters=[Condition(table=F, column="eligible", op="in", code_set=group.id)])
    assert counts(ran(known, spec, data)[1]) == {"a": 2, "b": 2}

    incomplete = changed_join(
        known,
        edge.id,
        verification=edge.verification.model_copy(update={"child_sampled": True}),
    )
    incomplete._row_rules = None
    with pytest.raises(PlanRefusal) as caught:
        compile_plan(incomplete, spec, today_is=TODAY)
    assert caught.value.code == "membership.unverified"
    assert caught.value.params["table"] == edge.id


def test_membership_preserves_authored_field_provenance_in_the_bound_and_rendered_plan():
    compiled = compile_plan(world(labels=True), asked(), today_is=TODAY)
    bound, plan = compiled.bound, compiled.plan
    assert bound is not None and bound.membership is not None and plan is not None
    prefix = "dimensions[0].membership"
    assert {
        f"{prefix}.version",
        f"{prefix}.entity.table",
        f"{prefix}.entity.column",
        f"{prefix}.entity.via",
        f"{prefix}.bridge.table",
        f"{prefix}.bridge.entity_join",
        f"{prefix}.bridge.category_join",
        f"{prefix}.time_basis",
        f"{prefix}.null_policy",
    } <= bound.set_fields
    assert bound.membership.source == prefix
    [relation] = [node for node in walk(plan) if isinstance(node, MembershipRows)]
    assert relation.source == frozenset({prefix})
    projections = [node for node in walk(plan) if isinstance(node, Project)]
    assert projections
    for project in projections:
        for output in project.outputs:
            if output.name == "m0":
                assert output.source == frozenset({"measures[0]"})
            elif output.name in {"d0", "d0_name"}:
                assert output.source == frozenset({"dimensions[0]"})


@pytest.mark.parametrize("role", ["entity_parent", "category_child"])
def test_each_bridge_role_checks_its_other_endpoint_independently(role):
    from test_plan_membership import ITEMS, J_BC, J_BE, B, C, membership

    from core.query.spec import MembershipBridge

    known = world()
    if role == "entity_parent":
        extra = verified(
            known.table(B), known.table(C), [("category_ref", "category_id")], "wrong_entity_parent"
        )
        chosen = MembershipBridge(table=B, entity_join=extra.id, category_join=J_BC)
    else:
        extra = verified(
            known.table(ITEMS),
            known.table(C),
            [("entity_ref", "category_id")],
            "wrong_category_child",
        )
        chosen = MembershipBridge(table=B, entity_join=J_BE, category_join=extra.id)
    known = known.model_copy(update={"joins": [*known.joins, extra]})
    with pytest.raises(PlanRefusal) as caught:
        compile_plan(known, asked(member=membership(bridge=chosen)), today_is=TODAY)
    assert caught.value.code == "membership.unverified"
    assert caught.value.params["table"] == B


def test_a_category_name_removed_from_the_visible_columns_is_not_used():
    from test_plan_membership import C, changed_table

    from core.query.membership_read import from_plan

    known = world(labels=True)
    known = changed_table(
        known, C, columns=[col for col in known.table(C).columns if col.name != "name"]
    )
    compiled = compile_plan(known, asked(), today_is=TODAY)
    reading, _ = from_plan(compiled)
    assert reading is not None and reading.category_name is None
    assert compiled.labels == ("category", "facts")


def test_a_registered_ratio_with_a_different_denominator_population_is_refused():
    from test_plan_membership import E

    from core.knowledge.model import MetricKnowledge

    known = world()
    denominator = MetricKnowledge(
        id="entities.total",
        name="entities",
        label="entities",
        table=E,
        aggregation="count",
        target_column=None,
        time_column=None,
    )
    numerator = MetricKnowledge(
        id="facts.per_entity",
        name="facts per entity",
        label="facts per entity",
        table=F,
        aggregation="count_distinct",
        target_column="fact_id",
        time_column="occurred",
        divide_by=denominator.id,
    )
    known = known.model_copy(update={"metrics": [denominator, numerator]})
    spec = asked()
    spec = spec.model_copy(
        update={"measures": [spec.measures[0].model_copy(update={"metric": numerator.id})]}
    )
    with pytest.raises(PlanRefusal) as caught:
        compile_plan(known, spec, today_is=TODAY)
    assert caught.value.code == "membership.unsupported"
    assert isinstance(caught.value.params["detail"], str) and caught.value.params["detail"]
