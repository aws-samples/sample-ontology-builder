"""The membership contract's expected sets, hand examples and transformations."""

import ast
import inspect
import random
from copy import deepcopy
from datetime import date

import pytest

from core.query.spec import Condition, Period, Top
from oracle import membership_generator, membership_interpreter
from oracle.interpreter import Undefined, interpret
from oracle.membership_generator import (
    BRIDGE,
    BRIDGE_CATEGORY,
    CATEGORIES,
    ENTITIES,
    FACTS,
    ITEMS,
    membership_draws,
    membership_world,
    relationship,
)
from oracle.membership_interpreter import evaluate


def values(answer):
    return [row.values for row in answer.rows]


def test_membership_definition_does_not_import_the_compiler_or_sql_rule_helpers():
    permitted = {
        "core.analysis.interpret",
        "core.knowledge.model",
        "core.query.spec",
        "oracle.generator",
        "oracle.interpreter",
    }
    for module in (membership_generator, membership_interpreter):
        for node in ast.walk(ast.parse(inspect.getsource(module))):
            names = (
                [alias.name for alias in node.names]
                if isinstance(node, ast.Import)
                else [node.module or ""]
                if isinstance(node, ast.ImportFrom)
                else []
            )
            assert all(
                not name.startswith(("core.", "oracle.")) or name in permitted for name in names
            ), (module.__name__, names)


def test_membership_counts_facts_once_per_category_not_once_per_bridge_row():
    example = membership_world()
    result = evaluate(example.world.snapshot, example.spec, example.world.rows)
    assert values(result.answer) == [(100, "same", 3), (200, "same", 2)]
    assert result.population == {1, 2, 3}
    assert result.membership == {(1, 100), (1, 200), (2, 100)}
    assert len(result.classified) == 5 and result.unclassified == set()
    assert values(interpret(example.world.snapshot, example.spec, example.world.rows)) == values(
        result.answer
    )


def test_orphans_row_rules_and_null_labels_have_separate_meanings():
    example = membership_world(rich=True)
    result = evaluate(example.world.snapshot, example.spec, example.world.rows)
    assert values(result.answer) == [
        (None, None, 6),
        (100, "same", 3),
        (200, "same", 2),
        (300, None, 1),
    ]
    assert result.unclassified == {4, 5, 6, 7, 9, 10}
    assert 8 not in result.population  # A fact excluded by its own rule cannot return as NULL.
    assert {(1, 100), (1, 200)} <= result.classified
    assert 1 not in result.unclassified  # The same entity also has a broken C reference.
    assert (3, 300) in result.classified  # A real C key with a NULL name is still classified.


def test_top_keeps_the_full_unclassified_population_beside_the_visible_groups():
    example = membership_world(rich=True)
    example.spec.top = Top(n=1, lowest=True)
    result = evaluate(example.world.snapshot, example.spec, example.world.rows)
    assert values(result.answer) == [(300, None, 1)]
    assert result.unclassified == {4, 5, 6, 7, 9, 10}
    assert result.answer.truncated


def test_population_filters_and_periods_are_applied_before_membership():
    example = membership_world(rich=True)
    example.spec.filters = [Condition(table=FACTS, column="kind", op="=", value="A")]
    example.spec.period = Period(start=date(2026, 7, 2), end=date(2026, 7, 3))
    example.spec.defaulted = ["synthetic-default"]
    result = evaluate(example.world.snapshot, example.spec, example.world.rows)
    assert result.population == {3}
    assert values(result.answer) == [(100, "same", 1), (300, None, 1)]


def test_existing_parent_conditions_do_not_turn_new_row_rules_into_fact_exclusions():
    example = membership_world(rich=True)
    example.spec.filters = [Condition(table=ITEMS, column="id", op=">=", value="50")]
    result = evaluate(example.world.snapshot, example.spec, example.world.rows)
    assert result.population == {9, 10}
    # I=50 passes the existing parent's value condition. Its own row rule prevents
    # the new membership lookup, but that row rule was never an F exclusion.
    assert result.unclassified == {9, 10}
    assert values(result.answer) == [(None, None, 2)]


def test_inherited_entity_rules_remove_facts_instead_of_reviving_them_as_unclassified():
    example = membership_world(rich=True)
    changed = []
    for table in example.world.snapshot.tables:
        if table.id == ENTITIES:
            table = table.model_copy(
                update={
                    "columns": [
                        column.model_copy(update={"exclusion_scope": "entity"})
                        if column.name == "blocked"
                        else column
                        for column in table.columns
                    ]
                }
            )
        changed.append(table)
    example.world.snapshot = example.world.snapshot.model_copy(update={"tables": changed})
    result = evaluate(example.world.snapshot, example.spec, example.world.rows)
    assert 7 not in result.population and 7 not in result.unclassified
    assert len(result.unclassified) == 5


@pytest.mark.parametrize("empty", ["population", "memberships"])
def test_empty_sets_do_not_invent_a_null_zero_row(empty):
    example = membership_world()
    example.world.rows[FACTS if empty == "population" else BRIDGE] = []
    result = evaluate(example.world.snapshot, example.spec, example.world.rows)
    assert values(result.answer) == ([] if empty == "population" else [(None, None, 3)])
    assert len(result.unclassified) == (0 if empty == "population" else 3)


def test_current_membership_can_change_without_changing_the_historical_fact_period():
    example = membership_world()
    example.spec.period = Period(start=date(2026, 7, 1), end=date(2026, 7, 1))
    first = evaluate(example.world.snapshot, example.spec, example.world.rows)
    example.world.rows[BRIDGE] = [(1, 200, "N"), (2, 100, "N")]
    current = evaluate(example.world.snapshot, example.spec, example.world.rows)
    assert values(first.answer) == [(100, "same", 1), (200, "same", 1)]
    assert values(current.answer) == [(200, "same", 1)]
    assert first.population == current.population == {1}


def test_event_time_membership_is_explicitly_unsupported():
    example = membership_world()
    membership = example.spec.dimensions[0].membership
    example.spec.dimensions[0].membership = membership.model_copy(
        update={"time_basis": "event_time"}
    )
    with pytest.raises(Undefined) as error:
        evaluate(example.world.snapshot, example.spec, example.world.rows)
    assert error.value.code == "membership.time"


def test_conditional_relationship_roles_change_memberships_without_changing_category_identity():
    example = membership_world()
    example.world.rows[CATEGORIES].append((300, "other", "N"))
    example.world.rows[BRIDGE].append((1, 300, "N"))
    snapshot = example.world.snapshot
    bridge, categories = snapshot.table(BRIDGE), snapshot.table(CATEGORIES)
    results = []
    for label in ("same", "other"):
        relation = relationship(
            BRIDGE_CATEGORY, bridge, categories, [("category", "id")], [("name", label)]
        )
        changed = snapshot.model_copy(
            update={
                "joins": [
                    relation if join.id == BRIDGE_CATEGORY else join for join in snapshot.joins
                ]
            }
        )
        results.append(evaluate(changed, example.spec, example.world.rows))
    assert values(results[0].answer) == [(100, "same", 3), (200, "same", 2)]
    assert values(results[1].answer) == [(300, "other", 2), (None, None, 1)]


def test_seeded_worlds_preserve_results_under_pair_duplication_and_input_permutation():
    covered = set()
    for seed, example in membership_draws(40, seed=9):
        covered |= example.features
        original = evaluate(example.world.snapshot, example.spec, example.world.rows)
        changed = deepcopy(example.world.rows)
        changed[BRIDGE] = changed[BRIDGE] * 3 + [(999999, 999999, "N")]
        randomizer = random.Random(seed)
        for rows in changed.values():
            randomizer.shuffle(rows)
        repeated = evaluate(example.world.snapshot, example.spec, changed)
        assert values(repeated.answer) == values(original.answer), seed
        assert repeated.population == original.population
        assert repeated.classified == original.classified
        assert repeated.unclassified == original.unclassified
    assert {
        "membership.top",
        "membership.fact_period",
        "membership.fact_filter",
        "membership.metric_filter",
        "membership.wide_key",
        "membership.duplicate_pair",
    } <= covered
