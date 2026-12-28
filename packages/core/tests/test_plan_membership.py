"""Bridge classification counts fact identities, not membership rows or label spellings.

All fixtures are synthetic. Expectations are hand-counted sets, independent of the
planner's join construction and of the oracle's membership implementation.
"""

from dataclasses import replace
from datetime import UTC, date, datetime

import pytest
import sqlglot
from pydantic import ValidationError
from sqlglot import exp
from test_query_semantics import column, loaded, snapshot, table
from trino_duckdb import to_duckdb

from core.analysis.interpret import Filter
from core.knowledge.model import JoinKnowledge, MetricKnowledge, RowIdentity
from core.knowledge.sql import row_rules, with_row_rules
from core.query.join_contract import JoinVerification, signature
from core.query.plan import PlanRefusal, answer_rows, compile_plan
from core.query.spec import (
    ColumnRef,
    Condition,
    Dimension,
    Measure,
    Membership,
    MembershipBridge,
    Period,
    QuerySpec,
    RowsIn,
    Top,
)

F, ITEMS, E, B, C = "m.facts", "m.items", "m.entities", "m.bridge", "m.categories"
TODAY = date(2026, 9, 27)
J_FI, J_IE, J_BE, J_BC = "fact_item", "item_entity", "bridge_entity", "bridge_category"


def verified(child, parent, pairs, ident, *, conditions=()):
    return JoinKnowledge(
        id=ident,
        child_table=child.id,
        parent_table=parent.id,
        pairs=list(pairs),
        parent_conditions=list(conditions),
        cardinality="N:1",
        inner_safe=True,
        coverage=1,
        parent_unique=True,
        verification=JoinVerification(
            project_id="p",
            source_id="s",
            signature=signature(pairs, conditions),
            measured_at=datetime(2026, 8, 1, tzinfo=UTC),
            child_sampled=False,
            parent_complete=True,
            child_types={
                name: next(c.type for c in child.columns if c.name == name) for name, _ in pairs
            },
            parent_types={
                name: next(c.type for c in parent.columns if c.name == name)
                for name in {*(name for _, name in pairs), *(name for name, _ in conditions)}
            },
        ),
    )


def world(*, labels=False):
    facts = table(
        F,
        [
            column("fact_id", "string", "identifier"),
            column("item_id", "string", "identifier"),
            column("occurred", "date", "time"),
            column("eligible", "string", "code"),
            column("excluded", "string", "code"),
        ],
        key_columns=["fact_id"],
        key_verified=True,
        earliest_date="2026-07-01",
        newest_date="2026-07-31",
    )
    items = table(
        ITEMS,
        [
            column("item_id", "string", "identifier"),
            column("entity_ref", "string", "identifier"),
            column("excluded", "string", "code"),
        ],
        role="dimension",
        key_columns=["item_id"],
        key_verified=True,
    )
    entities = table(
        E,
        [
            column("entity_id", "string", "identifier"),
            column("alias", "string", "identifier"),
            column("excluded", "string", "code"),
        ],
        role="dimension",
        key_columns=["entity_id"],
        key_verified=True,
        unique_sets=[["alias"]],
    )
    bridge = table(
        B,
        [
            column("entity_ref", "string", "identifier"),
            column("category_ref", "string", "identifier"),
            column("excluded", "string", "code"),
        ],
        role="dimension",
    )
    categories = table(
        C,
        [
            column("category_id", "string", "identifier"),
            column("name", "string", "attribute"),
            column("family", "string", "code"),
            column("excluded", "string", "code"),
        ],
        role="dimension",
        key_columns=["category_id"],
        key_verified=True,
        names={"category_id": "name"} if labels else {},
    )
    return snapshot(
        [facts, items, entities, bridge, categories],
        [
            verified(facts, items, [("item_id", "item_id")], J_FI),
            verified(items, entities, [("entity_ref", "entity_id")], J_IE),
            verified(bridge, entities, [("entity_ref", "entity_id")], J_BE),
            verified(bridge, categories, [("category_ref", "category_id")], J_BC),
        ],
    )


def rows():
    return {
        F: [
            ("f1", "i1", date(2026, 7, 1), "Y", "N"),
            ("f2", "i1", date(2026, 7, 2), "Y", "N"),
            ("f3", "i2", date(2026, 7, 3), "Y", "N"),
        ],
        ITEMS: [("i1", "e1", "N"), ("i2", "e2", "N")],
        E: [("e1", "alias-one", "N"), ("e2", "alias-two", "N")],
        B: [("e1", "a", "N"), ("e1", "b", "N"), ("e1", "a", "N"), ("e2", "a", "N")],
        C: [("a", "Alpha", "current", "N"), ("b", "Beta", "current", "N")],
    }


def membership(**changes):
    values = {
        "version": 1,
        "entity": ColumnRef(table=E, column="entity_id", via=[J_FI, J_IE]),
        "bridge": MembershipBridge(table=B, entity_join=J_BE, category_join=J_BC),
        "time_basis": "current",
        "null_policy": "keep",
    }
    return Membership(**(values | changes))


def asked(*, member=None, **changes):
    values = {
        "answerable": True,
        "measures": [
            Measure(table=F, column="fact_id", aggregation="count_distinct", label="facts")
        ],
        "dimensions": [
            Dimension(
                table=C,
                column="category_id",
                label="category",
                membership=member if member is not None else membership(),
            )
        ],
    }
    return QuerySpec(**(values | changes))


def ran(known=None, spec=None, data=None, *, with_notes=False):
    known = known if known is not None else world()
    spec = spec if spec is not None else asked()
    data = data if data is not None else rows()
    planned = compile_plan(known, spec, today_is=TODAY)
    with loaded(known, data) as db:
        raw = db.execute(to_duckdb(planned.sql)).fetchall()
    own, notes = answer_rows(planned, [list(row) for row in raw])
    actual = [tuple(row) for row in own]
    return (planned, actual, notes) if with_notes else (planned, actual)


def counts(actual):
    return {row[0]: row[-1] for row in actual}


def assert_unverified(error, ident):
    """Internal diagnostics retain the exact failed reference; public notes redact it."""
    assert error.value.code == "membership.unverified"
    assert error.value.params["table"] == ident
    reason = error.value.params["reason"]
    assert isinstance(reason, str) and reason.strip()


def assert_unsupported(error):
    assert error.value.code == "membership.unsupported"
    detail = error.value.params["detail"]
    assert isinstance(detail, str) and detail.strip()


def changed_table(known, ident, **updates):
    return known.model_copy(
        update={
            "tables": [t.model_copy(update=updates) if t.id == ident else t for t in known.tables]
        }
    )


def changed_join(known, ident, **updates):
    return known.model_copy(
        update={
            "joins": [j.model_copy(update=updates) if j.id == ident else j for j in known.joins]
        }
    )


def excluded(known, ident, *, scope="row", hidden=False):
    original = known.table(ident)
    known = changed_table(
        known,
        ident,
        columns=[
            c.model_copy(
                update={
                    "excludes_rows_when": "Y",
                    "exclusion_scope": scope,
                    "label": "secret-membership-flag" if hidden else "excluded",
                }
            )
            if c.name == "excluded"
            else c
            for c in original.columns
        ],
    )
    if hidden:
        known = with_row_rules(known)
        own = row_rules(known, known.table(ident))
        known._row_rules = {
            **known._row_rules,
            ident: replace(own, own=tuple((c, True) for c, _ in own.own)),
        }
    return known


def test_duplicate_memberships_do_not_change_counts_and_overlapping_groups_are_not_a_total():
    planned, actual, computed = ran(with_notes=True)
    assert counts(actual) == {"a": 3, "b": 2}
    assert sum(row[-1] for row in actual) == 5  # three facts, memberships in five groups
    assert planned.reads == frozenset({F, ITEMS, E, B, C})
    codes = {n.code for n in (*planned.head, *planned.notes, *planned.basis, *computed)}
    assert {"membership.current", "membership.overlap", "membership.unclassified"} <= codes

    duplicate = rows()
    duplicate[B] = list(reversed(duplicate[B])) * 4
    duplicate[F] = list(reversed(duplicate[F]))
    assert counts(ran(data=duplicate)[1]) == {"a": 3, "b": 2}


def test_only_facts_with_no_valid_membership_enter_the_null_group():
    data = rows()
    data[F] += [
        ("f4", "i3", date(2026, 7, 4), "Y", "N"),
        ("f5", "missing-item", date(2026, 7, 4), "Y", "N"),
    ]
    data[ITEMS].append(("i3", "e3", "N"))
    data[E].append(("e3", "alias-three", "N"))
    data[B] += [
        ("e1", "missing-category", "N"),
        ("e1", None, "N"),
        ("e3", "missing-category", "N"),
        ("e3", None, "N"),
    ]
    assert counts(ran(data=data)[1]) == {"a": 3, "b": 2, None: 2}


def test_removing_the_last_valid_membership_moves_only_its_facts_to_null():
    data = rows()
    data[B] = [("e1", "missing-category", "N"), ("e2", "a", "N")]
    assert counts(ran(data=data)[1]) == {"a": 1, None: 2}


@pytest.mark.parametrize(("empty", "expected"), [(F, {}), (B, {None: 3}), (C, {None: 3})])
def test_empty_populations_and_empty_memberships_have_distinct_results(empty, expected):
    data = rows()
    data[empty] = []
    assert counts(ran(data=data)[1]) == expected


def test_canonical_category_keys_keep_equal_and_null_names_separate():
    known, data = world(labels=True), rows()
    data[C] = [("a", "Same name", "current", "N"), ("b", "Same name", "current", "N")]
    _, actual = ran(known, data=data)
    assert actual == [("a", "Same name", 3), ("b", "Same name", 2)]
    data[C][1] = ("b", None, "current", "N")
    data[F].append(("f4", "missing-item", date(2026, 7, 4), "Y", "N"))
    planned, actual = ran(known, data=data)
    assert counts(actual) == {"a": 3, "b": 2, None: 1}
    assert next(row for row in actual if row[0] == "b") == ("b", None, 2)
    assert planned.column_schema is not None
    assert [(c.role, c.of) for c in planned.column_schema.columns] == [
        ("dimension", None),
        ("dimension_label", 0),
        ("measure", None),
    ]


def test_current_membership_still_respects_the_facts_requested_period():
    spec = asked(period=Period(start=date(2026, 7, 2), end=date(2026, 7, 2)))
    assert counts(ran(spec=spec)[1]) == {"a": 1, "b": 1}


J_FT, BATCHES = "fact_batch", "m.batches"


def batched():
    """The world whose every fact is of a batch, and the day each batch was made."""
    known = world()
    facts = known.table(F)
    facts = facts.model_copy(
        update={"columns": [*facts.columns, column("batch", "string", "identifier")]}
    )
    batches = table(
        BATCHES,
        [column("batch", "string", "identifier"), column("made", "date", "time")],
        role="dimension",
        key_columns=["batch"],
        key_verified=True,
    )
    known = known.model_copy(
        update={
            "tables": [facts, *(t for t in known.tables if t.id != F), batches],
            "joins": [*known.joins, verified(facts, batches, [("batch", "batch")], J_FT)],
        }
    )
    data = rows()
    data[F] = [(*row, of) for row, of in zip(data[F], ("early", "late", "late"), strict=True)]
    data[BATCHES] = [("early", date(2026, 7, 5)), ("late", date(2026, 7, 20))]
    return known, data


def made(first: int, last: int) -> Period:
    on = ColumnRef(table=BATCHES, column="made")
    return Period(start=date(2026, 7, first), end=date(2026, 7, last), column=on)


def test_the_period_on_the_date_of_the_row_each_fact_belongs_to_keeps_those_facts():
    known, data = batched()
    assert counts(ran(known, asked(period=made(1, 10)), data)[1]) == {"a": 1, "b": 1}
    assert counts(ran(known, asked(period=made(11, 31)), data)[1]) == {"a": 2, "b": 1}


@pytest.mark.parametrize(
    "change", [{"verification": None}, {"parent_unique": None}, {"parent_repeats": 1}]
)
def test_the_period_s_relationship_is_verified_as_every_other_the_facts_are_read_by(change):
    known, data = batched()
    known = changed_join(known, J_FT, **change)
    with pytest.raises(PlanRefusal) as caught:
        ran(known, asked(period=made(1, 10)), data)
    assert_unverified(caught, J_FT)
    # Asked by the facts' own day, that relationship is not read.
    own = Period(start=date(2026, 7, 2), end=date(2026, 7, 2))
    assert counts(ran(known, asked(period=own), data)[1]) == {"a": 1, "b": 1}


def test_metric_and_user_conditions_filter_facts_before_any_category_group_is_created():
    known, data = world(), rows()
    metric = MetricKnowledge(
        id="m.facts.eligible",
        name="eligible",
        label="eligible facts",
        table=F,
        aggregation="count_distinct",
        target_column="fact_id",
        time_column="occurred",
        time_semantics="event",
        filters=[Filter(column="eligible", op="=", value="Y")],
    )
    known = known.model_copy(update={"metrics": [metric]})
    data[F][0] = ("f1", "i1", date(2026, 7, 1), "N", "N")
    spec = asked(
        measures=[Measure(metric=metric.id, label="eligible facts")],
        filters=[Condition(table=F, column="fact_id", op="!=", value="f3")],
    )
    assert counts(ran(known, spec, data)[1]) == {"a": 1, "b": 1}
    spec = spec.model_copy(
        update={"filters": [Condition(table=F, column="fact_id", op="=", value="f1")]}
    )
    assert ran(known, spec, data)[1] == []


def test_fact_row_rules_do_not_restore_excluded_facts_in_zero_or_null_groups():
    known, data = excluded(world(), F), rows()
    data[F][0] = (*data[F][0][:-1], "Y")
    data[F][1] = (*data[F][1][:-1], "Y")
    assert counts(ran(known, data=data)[1]) == {"a": 1}


@pytest.mark.parametrize("target", [B, C, E, ITEMS])
def test_membership_tables_apply_their_own_row_rules_not_only_inherited_rules(target):
    known, data = excluded(world(), target, scope="row"), rows()
    if target == B:
        data[B] = [(e, c, "Y" if e == "e1" else "N") for e, c, _ in data[B]]
    elif target == C:
        data[C] = [(c, n, f, "Y" if c == "b" else "N") for c, n, f, _ in data[C]]
    elif target == E:
        data[E] = [(e, alias, "Y" if e == "e1" else "N") for e, alias, _ in data[E]]
    else:
        data[ITEMS] = [(item, e, "Y" if item == "i1" else "N") for item, e, _ in data[ITEMS]]
    expected = {"a": 3} if target == C else {"a": 1, None: 2}
    assert counts(ran(known, data=data)[1]) == expected


def test_entity_rules_remove_their_facts_without_resurrecting_them_as_unclassified():
    known, data = excluded(world(), E, scope="entity"), rows()
    data[E][0] = ("e1", "alias-one", "Y")
    assert counts(ran(known, data=data)[1]) == {"a": 1}


def test_inherited_rule_dependencies_are_read_and_stay_inside_the_same_source_boundary():
    known, data = world(), rows()
    policy = table(
        "m.policy",
        [
            column("policy_id", "string", "identifier"),
            column("excluded", "string", "code", excludes_rows_when="Y", exclusion_scope="entity"),
        ],
        role="dimension",
        key_columns=["policy_id"],
        key_verified=True,
    )
    entities = known.table(E).model_copy(
        update={"columns": [*known.table(E).columns, column("policy_ref", "string", "identifier")]}
    )
    relation = verified(entities, policy, [("policy_ref", "policy_id")], "entity_policy")
    known = known.model_copy(
        update={
            "tables": [entities if t.id == E else t for t in known.tables] + [policy],
            "joins": [*known.joins, relation],
        }
    )
    data[E] = [(*row, "blocked" if row[0] == "e1" else "allowed") for row in data[E]]
    data[policy.id] = [("blocked", "Y"), ("allowed", "N")]
    planned, actual = ran(known, data=data)
    assert counts(actual) == {"a": 1}
    assert planned.reads == frozenset({F, ITEMS, E, B, C, policy.id})

    other_source = changed_table(known, policy.id, source_id="other-source")
    with pytest.raises(PlanRefusal):
        ran(other_source, data=data)


def test_checked_sql_keeps_membership_semantics_while_removing_only_hidden_rules():
    known, data = excluded(world(), C, scope="row", hidden=True), rows()
    data[C][1] = ("b", "Beta", "current", "Y")
    planned, actual = ran(known, data=data)
    assert counts(actual) == {"a": 3}
    assert planned.checked_sql
    with loaded(known, data) as db:
        raw = db.execute(to_duckdb(planned.checked_sql)).fetchall()
    checked, _ = answer_rows(planned, [list(row) for row in raw])
    assert counts(checked) == {"a": 3, "b": 2}
    assert "secret-membership-flag" not in " ".join(
        n.text for n in (*planned.head, *planned.notes, *planned.basis)
    )


def test_fact_and_bridge_references_are_resolved_to_the_same_canonical_entity_key():
    known, data = world(), rows()
    items, entities = known.table(ITEMS), known.table(E)
    alternate = verified(items, entities, [("entity_ref", "alias")], J_IE)
    known = known.model_copy(
        update={"joins": [alternate if j.id == J_IE else j for j in known.joins]}
    )
    data[ITEMS] = [("i1", "alias-one", "N"), ("i2", "alias-two", "N")]
    assert counts(ran(known, data=data)[1]) == {"a": 3, "b": 2}


def test_explicit_conditional_category_roles_produce_different_memberships():
    known, data = world(), rows()
    current = verified(
        known.table(B),
        known.table(C),
        [("category_ref", "category_id")],
        "current",
        conditions=[("family", "current")],
    )
    older = verified(
        known.table(B),
        known.table(C),
        [("category_ref", "category_id")],
        "older",
        conditions=[("family", "older")],
    )
    known = known.model_copy(
        update={"joins": [j for j in known.joins if j.id != J_BC] + [current, older]}
    )
    data[C][1] = ("b", "Beta", "older", "N")
    for relation, expected in ((current, {"a": 3}), (older, {"b": 2, None: 1})):
        member = membership(
            bridge=MembershipBridge(table=B, entity_join=J_BE, category_join=relation.id)
        )
        assert counts(ran(known, asked(member=member), data)[1]) == expected


def test_order_and_top_are_applied_after_complete_membership_counts():
    data = rows()
    data[B] = [("e1", "b", "N"), ("e2", "a", "N"), ("e1", "a", "N")]
    planned, actual = ran(spec=asked(top=Top(n=1)), data=data)
    assert counts(actual) == {"a": 3}
    parsed = sqlglot.parse_one(planned.sql, read="trino")
    assert len(list(parsed.find_all(exp.Limit))) == 1
    assert parsed.args["limit"].expression.to_py() == 1


def test_unclassified_count_is_still_reported_when_top_hides_the_null_group():
    data = rows()
    data[F].append(("f4", "missing-item", date(2026, 7, 4), "Y", "N"))
    _, actual, notes = ran(spec=asked(top=Top(n=1)), data=data, with_notes=True)
    assert counts(actual) == {"a": 3}
    assert [n.params["count"] for n in notes if n.code == "membership.unclassified"] == ["1"]


def test_unclassified_count_keeps_large_integer_digits_from_the_query_response():
    planned = compile_plan(world(), asked(top=Top(n=1, lowest=True)), today_is=TODAY)
    many = "9007199254740993"
    own, notes = answer_rows(planned, [["a", "3", many]])
    assert own == [["a", "3"]]
    [reported] = [n.params["count"] for n in notes if n.code == "membership.unclassified"]
    assert reported == many


@pytest.mark.parametrize("target", [F, E, C])
def test_canonical_identity_requires_current_verified_keys(target):
    with pytest.raises(PlanRefusal) as caught:
        ran(changed_table(world(), target, key_verified=False))
    assert_unverified(caught, target)
    with pytest.raises(PlanRefusal) as caught:
        ran(changed_table(world(), target, unverified={"key": "latest verification failed"}))
    assert_unverified(caught, target)


def test_a_recorded_key_contradiction_or_substitute_identity_is_not_silently_deduplicated():
    known = world()
    with pytest.raises(PlanRefusal) as caught:
        ran(changed_table(known, F, counted_not_unique=[["fact_id"]]))
    assert_unverified(caught, F)
    with pytest.raises(PlanRefusal) as caught:
        ran(
            changed_table(
                known,
                F,
                row_identities=[RowIdentity(column="fact_id", marker="-", instead="item_id")],
            )
        )

    assert_unverified(caught, F)


@pytest.mark.parametrize(
    "change",
    [
        {"verification": None},
        {"parent_unique": None},
        {"parent_unique": False},
        {"parent_repeats": 1},
    ],
)
def test_legacy_or_nearly_unique_relationships_are_not_membership_evidence(change):
    with pytest.raises(PlanRefusal) as caught:
        ran(changed_join(world(), J_BE, **change))
    assert_unverified(caught, J_BE)


@pytest.mark.parametrize(
    "field,value",
    [
        ("signature", "stale"),
        ("source_id", "other"),
        ("project_id", "other"),
        ("child_sampled", True),
        ("parent_complete", False),
        ("child_scope", "only some rows"),
        ("parent_scope", "only some parents"),
        ("child_types", {}),
        ("parent_types", {}),
        ("child_types", {"category_ref": "double"}),
        ("parent_types", {"category_id": "double"}),
    ],
)
def test_relationship_verification_must_cover_the_same_complete_read(field, value):
    known = world()
    relation = next(j for j in known.joins if j.id == J_BC)
    verification = relation.verification.model_copy(update={field: value})
    with pytest.raises(PlanRefusal) as caught:
        ran(changed_join(known, J_BC, verification=verification))
    assert_unverified(caught, J_BC)


@pytest.mark.parametrize("target", [F, ITEMS, E, B, C])
def test_initial_membership_scope_does_not_accept_partitioned_or_other_source_inputs(target):
    with pytest.raises(PlanRefusal) as caught:
        ran(changed_table(world(), target, source_id="another-source"))
    assert_unverified(caught, E if target == F else target)
    with pytest.raises(PlanRefusal) as caught:
        ran(changed_table(world(), target, temporal_partition_keys=["unread_day"]))
    assert_unverified(caught, target)


def test_missing_tables_and_known_dead_relationships_are_not_empty_memberships():
    known = world()
    with pytest.raises(PlanRefusal) as caught:
        ran(known.model_copy(update={"tables": [t for t in known.tables if t.id != C]}))
    assert_unverified(caught, C)
    with pytest.raises(PlanRefusal) as caught:
        ran(changed_join(known, J_BC, coverage=0))
    assert caught.value.code == "data.join_unmet"


# A median too (a query of its own over the rows, plan/median): refused, never planned.
@pytest.mark.parametrize("aggregation", ["sum", "avg", "count", "median"])
def test_membership_never_turns_other_aggregates_into_distinct_fact_counts(aggregation):
    spec = asked(measures=[Measure(table=F, column="fact_id", aggregation=aggregation, label="n")])
    with pytest.raises(PlanRefusal) as caught:
        ran(spec=spec)
    assert_unsupported(caught)


def test_only_one_membership_axis_and_one_measure_are_supported():
    spec = asked()
    with pytest.raises(PlanRefusal) as caught:
        ran(spec=spec.model_copy(update={"measures": spec.measures * 2}))
    assert_unsupported(caught)
    with pytest.raises(PlanRefusal) as caught:
        ran(spec=spec.model_copy(update={"dimensions": spec.dimensions * 2}))
    assert_unsupported(caught)
    with pytest.raises(PlanRefusal) as caught:
        ran(spec=spec.model_copy(update={"rows_in": [RowsIn(table=B, subject=E)]}))
    assert_unsupported(caught)


@pytest.mark.parametrize(
    "changes",
    [
        {"offset": 1},
        # The rows a top picks (definition table top.rows) are a table's, not its members'.
        {"top": Top(n=1, rows=True)},
        {"filters": [Condition(table=B, column="excluded", op="=", value="N")]},
        # A kept category read through another table, or by a code set, is not read.
        {"filters": [Condition(table=C, column="name", op="=", value="Alpha", via=[J_BC])]},
    ],
)
def test_unsupported_membership_combinations_are_not_silently_ignored(changes):
    with pytest.raises(PlanRefusal) as caught:
        ran(spec=asked(**changes))
    assert_unsupported(caught)


@pytest.mark.parametrize(
    "entity",
    [
        ColumnRef(table=E, column="entity_id", via=[]),
        ColumnRef(table=E, column="entity_id", via=[J_IE, J_FI]),
        ColumnRef(table=E, column="alias", via=[J_FI, J_IE]),
    ],
)
def test_explicit_entity_path_and_canonical_identity_cannot_be_replaced(entity):
    with pytest.raises(PlanRefusal):
        ran(spec=asked(member=membership(entity=entity)))


def test_event_time_membership_is_refused_instead_of_replaced_with_current_membership():
    with pytest.raises(PlanRefusal) as caught:
        ran(spec=asked(member=membership(time_basis="event_time")))
    assert caught.value.code == "membership.time"


@pytest.mark.parametrize("missing", ["version", "time_basis", "null_policy"])
def test_membership_meaning_has_no_implicit_policy_defaults(missing):
    written = membership().model_dump(mode="json")
    del written[missing]
    with pytest.raises(ValidationError):
        Membership.model_validate(written)


def test_membership_is_preserved_for_readers_but_absent_from_the_model_schema():
    spec = asked()
    stored = QuerySpec.model_validate_json(spec.model_dump_json())
    assert stored == spec
    fields = QuerySpec.model_json_schema()["$defs"]["Dimension"]["properties"]
    assert "membership" not in fields
    assert (
        "membership" not in Dimension(table=C, column="category_id", label="category").model_dump()
    )
    with pytest.raises(ValidationError):
        QuerySpec.model_validate(
            spec.model_dump(mode="json"), context={"model": True}, extra="forbid"
        )
    assert (
        QuerySpec.model_validate(
            spec.model_dump(mode="json"),
            context={"model": True, "membership": True},
            extra="forbid",
        )
        == spec
    )


def test_a_category_named_by_its_key_s_label_column_is_classified_by_its_key():
    known = world(labels=True)
    by_key = asked()
    by_name = asked(
        dimensions=[
            by_key.dimensions[0].model_copy(update={"column": "name"}),
        ]
    )
    assert ran(known, by_name)[1] == ran(known, by_key)[1]
    # A column that is no label of the key is no classification.
    with pytest.raises(PlanRefusal) as caught:
        ran(world(labels=False), by_name)
    assert_unverified(caught, C)


def kept(*names):
    """Categories kept by name (a document's 주요 장르: four genres of all)."""
    value = list(names) if len(names) > 1 else names[0]
    return [Condition(table=C, column="name", op="in" if len(names) > 1 else "=", value=value)]


def subset_totals(notes):
    [said] = [n for n in notes if n.code == "membership.subset_totals"]
    return int(said.params["distinct"]), int(said.params["summed"])


@pytest.mark.parametrize(
    ("names", "groups", "totals"),
    [
        # f1, f2 are in Alpha and Beta; f3 in Alpha alone.
        (("Alpha", "Beta"), {"a": 3, "b": 2}, (3, 5)),
        (("Alpha",), {"a": 3}, (3, 3)),
        (("Beta",), {"b": 2}, (2, 2)),
    ],
)
def test_kept_categories_count_each_and_say_both_totals(names, groups, totals):
    """2026-12-01: "주요 장르 대여 건수" (four genres of sixteen, a film in two or three)
    was refused; the kept genres are counted each, and the answer says the rentals in any
    of them once (375) beside the genres' counts added (432)."""
    data = rows()
    # A fact in no category, and one whose entity has no membership: neither is asked of.
    data[F] += [("f4", "missing-item", date(2026, 7, 4), "Y", "N")]
    planned, actual, notes = ran(spec=asked(filters=kept(*names)), data=data, with_notes=True)
    assert counts(actual) == groups
    assert subset_totals(notes) == totals
    codes = {n.code for n in notes}
    assert "membership.unclassified" not in codes
    assert planned.reads == frozenset({F, ITEMS, E, B, C})


def test_a_condition_on_the_facts_stands_anywhere_among_those_on_the_category():
    """The question's one list is bound in two, the facts' and the category's: each condition is
    read by its place in the question's."""
    early = Condition(table=F, column="occurred", op="<=", value="2026-07-02")
    second = Condition(table=F, column="fact_id", op="!=", value="f1")
    both = kept("Alpha", "Beta")
    for asked_of, groups in (
        ([early, *both], {"a": 2, "b": 2}),
        ([*both, early], {"a": 2, "b": 2}),
        ([*kept("Alpha"), early, second], {"a": 1}),
        ([second, *both, early], {"a": 1, "b": 1}),
        ([*kept("Alpha", "Beta"), second, *kept("Alpha")], {"a": 2}),
    ):
        assert counts(ran(spec=asked(filters=asked_of))[1]) == groups


def test_kept_categories_totals_read_the_measures_own_period():
    """The once-each total is the figure the groups are of: a fact outside the period is
    in no group and not in the total."""
    spec = asked(
        filters=kept("Alpha", "Beta"),
        period=Period(start=date(2026, 7, 2), end=date(2026, 7, 2)),
    )
    _, actual, notes = ran(spec=spec, with_notes=True)
    assert counts(actual) == {"a": 1, "b": 1}
    assert subset_totals(notes) == (1, 2)


def test_no_kept_category_is_no_row_and_both_totals_zero():
    _, actual, notes = ran(spec=asked(filters=kept("Nothing")), with_notes=True)
    assert actual == []
    assert subset_totals(notes) == (0, 0)


def test_a_measure_condition_on_the_category_is_still_not_read():
    spec = asked()
    measure = spec.measures[0].model_copy(update={"filters": kept("Alpha")})
    with pytest.raises(PlanRefusal) as caught:
        ran(spec=spec.model_copy(update={"measures": [measure]}))
    assert_unsupported(caught)


def _nodes(tree, kind):
    """Every node of a described plan of `kind`, through inputs, parts and lookups."""
    found, stack = [], [tree]
    while stack:
        node = stack.pop()
        if node.get("node") == kind:
            found.append(node)
        stack.extend(n for k in ("input",) if isinstance(node.get(k), dict) for n in [node[k]])
        stack.extend(node.get("parts", []))
        stack.extend(node.get("lookups", []))
    return found


def test_the_described_plan_says_its_kept_categories_and_what_its_totals_carry():
    """The plan as the web draws it: the kept categories' conditions on the membership, and
    what its totals carry (the subset's two totals, else the unclassified count)."""
    kept_plan = ran(spec=asked(filters=kept("Alpha", "Beta")))[0].explain_json
    [rows] = _nodes(kept_plan, "MembershipRows")
    [totals] = _nodes(kept_plan, "MembershipTotals")
    [said] = rows["kept_categories"]
    assert C in said and "name in" in said and "Alpha" in said and "Beta" in said
    assert totals["carries"] == "distinct and summed counts of the kept categories"
    plain = ran()[0].explain_json
    [rows] = _nodes(plain, "MembershipRows")
    [totals] = _nodes(plain, "MembershipTotals")
    assert "kept_categories" not in rows
    assert totals["carries"] == "unclassified count"
    assert (totals["category"], totals["measure"]) == ("d0", "m0")


def _row_count_metric(known):
    metric = MetricKnowledge(
        id="m.facts.rows",
        name="rows",
        label="facts",
        table=F,
        aggregation="count",
        target_column=None,
        time_column="occurred",
    )
    return known.model_copy(update={"metrics": [metric]}), metric


def test_a_row_count_metric_is_counted_as_its_facts_one_verified_key():
    """A row-count metric (대여 건수: COUNT(*) on rentals, its own date) by a current
    membership is the count of the facts' one verified key, the same figure, read in the
    metric's own period (2026-12-02: refused, and the distinct count the writer took
    instead had no date of its own)."""
    known, metric = _row_count_metric(world())
    spec = asked(measures=[Measure(metric=metric.id, label="n")])
    assert counts(ran(known, spec)[1]) == counts(ran()[1]) == {"a": 3, "b": 2}
    within = spec.model_copy(
        update={"period": Period(start=date(2026, 7, 2), end=date(2026, 7, 2))}
    )
    assert counts(ran(known, within)[1]) == {"a": 1, "b": 1}
    rows_alone = asked(measures=[Measure(table=F, aggregation="count", label="n")])
    assert counts(ran(spec=rows_alone)[1]) == {"a": 3, "b": 2}


@pytest.mark.parametrize(
    "keyless",
    [
        {"key_verified": False},
        {"key_columns": ["fact_id", "item_id"]},
        {"unverified": ["key"]},
        {"counted_not_unique": [["fact_id"]]},
    ],
)
def test_a_row_count_over_facts_of_no_one_verified_key_stays_refused(keyless):
    known, metric = _row_count_metric(changed_table(world(), F, **keyless))
    spec = asked(measures=[Measure(metric=metric.id, label="n")])
    # Refused as before: a count of rows it is not (unsupported), not a key it doubts.
    with pytest.raises(PlanRefusal) as caught:
        ran(known, spec)
    assert_unsupported(caught)
    assert caught.value.params["detail"] == "only the distinct canonical fact key is counted"
