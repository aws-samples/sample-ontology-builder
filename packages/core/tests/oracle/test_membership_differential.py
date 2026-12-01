"""The generated SQL must agree with independent membership sets."""

import os
import random
from collections import Counter
from copy import deepcopy
from datetime import UTC, date, datetime

import pytest

from core.knowledge.model import TermKnowledge, TermRef
from core.query.firewall import DataScope, visible
from core.query.plan import answer_rows, compile_plan
from core.query.spec import Condition, InnerQuery, Measure, Top
from oracle.engine import _ran, compare, differ
from oracle.membership_generator import (
    BRIDGE,
    BRIDGE_CATEGORY,
    CATEGORIES,
    ENTITIES,
    FACTS,
    ITEMS,
    membership_draws,
    membership_world,
)
from oracle.membership_interpreter import evaluate


def compiled(example, *, snapshot=None, rewrite=True):
    planned = compile_plan(
        snapshot or example.world.snapshot,
        example.spec,
        today_is=date(2026, 9, 27),
        rewrite=rewrite,
    )
    rows, notes = answer_rows(
        planned, _ran(example.world.snapshot, example.world.rows, planned.sql)
    )
    return planned, [tuple(row) for row in rows], notes


@pytest.mark.parametrize("named", [False, True])
@pytest.mark.parametrize("rich", [False, True])
def test_membership_sql_matches_the_whole_group_keys_and_counts(named, rich):
    example = membership_world(named=named, rich=rich)
    expected = evaluate(example.world.snapshot, example.spec, example.world.rows)
    for rewrite in (False, True):
        planned, rows, notes = compiled(example, rewrite=rewrite)
        assert compare(expected.answer, rows) is None, rows
        codes = [note.code for note in [*planned.head, *planned.notes, *notes]]
        assert "membership.current" in codes and "membership.overlap" in codes
        counts = [
            int(note.params["count"]) for note in notes if note.code == "membership.unclassified"
        ]
        assert sum(counts) == len(expected.unclassified)


def test_hidden_rules_are_applied_without_showing_them_or_counting_excluded_facts():
    example = membership_world(rich=True)
    expected = evaluate(example.world.snapshot, example.spec, example.world.rows)
    scope = DataScope(
        denied_columns=frozenset(
            f"{table}.blocked" for table in (FACTS, ITEMS, ENTITIES, BRIDGE, CATEGORIES)
        )
    )
    narrowed = visible(example.world.snapshot, scope)
    planned, rows, notes = compiled(example, snapshot=narrowed)
    assert compare(expected.answer, rows) is None, rows
    assert all(
        "blocked" not in str(note.params) for note in [*planned.notes, *planned.head, *notes]
    )
    assert "blocked" not in str(planned.labels)
    assert planned.checked_sql and "blocked" not in planned.checked_sql
    # The checked SQL removes only the hidden rules. Count that alternative directly
    # from model fields, without using the production without_hidden_rules helper.
    unruled = example.world.snapshot.model_copy(
        update={
            "tables": [
                table.model_copy(
                    update={
                        "columns": [
                            column.model_copy(update={"excludes_rows_when": None})
                            for column in table.columns
                        ]
                    }
                )
                for table in example.world.snapshot.tables
            ]
        }
    )
    public_expected = evaluate(unruled, example.spec, example.world.rows)
    public_rows, _ = answer_rows(
        planned, _ran(example.world.snapshot, example.world.rows, planned.checked_sql)
    )
    assert compare(public_expected.answer, [tuple(row) for row in public_rows]) is None


def test_a_top_cut_does_not_erase_the_count_of_unclassified_facts():
    example = membership_world(rich=True)
    example.spec.top = Top(n=1, lowest=True)
    expected = evaluate(example.world.snapshot, example.spec, example.world.rows)
    _, rows, notes = compiled(example)
    assert rows == [(300, None, 1)]
    assert compare(expected.answer, rows) is None
    assert [
        int(note.params["count"]) for note in notes if note.code == "membership.unclassified"
    ] == [6]


def test_a_hidden_display_name_changes_only_the_public_columns():
    example = membership_world(rich=True)
    scope = DataScope(denied_columns=frozenset({f"{CATEGORIES}.name"}))
    narrowed = visible(example.world.snapshot, scope)
    expected_snapshot = example.world.snapshot.model_copy(
        update={
            "tables": [
                table.model_copy(update={"names": {}}) if table.id == CATEGORIES else table
                for table in example.world.snapshot.tables
            ]
        }
    )
    expected = evaluate(expected_snapshot, example.spec, example.world.rows)
    planned, rows, _ = compiled(example, snapshot=narrowed)
    assert compare(expected.answer, rows) is None
    assert planned.name_columns == {} and all(len(row) == 2 for row in rows)


def test_fact_conditions_on_a_parent_keep_their_existing_meaning():
    example = membership_world(rich=True)
    example.spec.filters = [Condition(table=ITEMS, column="id", op=">=", value="50")]
    result = differ(example.world.snapshot, example.spec, example.world.rows)
    assert result.kind == "match", (result.kind, result.detail, result.sql)
    assert result.actual == [(None, None, 2)]


@pytest.mark.parametrize("empty", [FACTS, BRIDGE])
def test_empty_population_or_memberships_keeps_the_defined_null_behavior(empty):
    example = membership_world()
    example.world.rows[empty] = []
    result = differ(example.world.snapshot, example.spec, example.world.rows)
    assert result.kind == "match", (result.kind, result.detail, result.sql)
    assert result.actual == ([] if empty == FACTS else [(None, None, 3)])


@pytest.mark.parametrize(
    "change",
    [
        "event_time",
        "sum",
        "offset",
        "unverified_key",
        "missing_receipt",
        "stale_receipt",
        "coverage_zero",
        "scope_orphan",
        "approximate_parent",
        "category_filter",
        "over",
    ],
)
def test_unsupported_or_unverified_memberships_are_refused_by_both_sides(change):
    example = membership_world()
    snapshot, spec = example.world.snapshot, example.spec
    if change == "event_time":
        spec.dimensions[0].membership = spec.dimensions[0].membership.model_copy(
            update={"time_basis": "event_time"}
        )
    elif change == "sum":
        spec.measures = [Measure(table=FACTS, column="id", aggregation="sum", label="sum")]
    elif change == "offset":
        spec.offset = 1
    elif change == "category_filter":
        # Kept categories are read on C's own columns; through a join, by neither.
        spec.filters = [
            Condition(table=CATEGORIES, column="id", op="=", value="100", via=[BRIDGE_CATEGORY])
        ]
    elif change == "over":
        spec.over = InnerQuery(measures=spec.measures, dimensions=spec.dimensions)
        spec.measures = [Measure(table="over", column="m0", aggregation="sum", label="regrouped")]
        spec.dimensions = []
    elif change == "scope_orphan":
        default = TermKnowledge(
            term="selected-kind",
            meaning="Only kind A",
            refers=[TermRef(table=FACTS, column="kind", values=["A"])],
            default_filter=True,
            source="synthetic",
            added_by="synthetic",
            added_at=datetime(2026, 9, 26, tzinfo=UTC),
        )
        first, *rest = snapshot.joins
        snapshot = snapshot.model_copy(
            update={
                "terms": [default],
                "joins": [
                    first.model_copy(update={"scope_coverage": {f"{FACTS}.kind=A": 0.0}}),
                    *rest,
                ],
            }
        )
        spec.defaulted = [default.term]
        spec.filters = [Condition(table=FACTS, column="kind", op="=", value="A")]
    elif change == "unverified_key":
        snapshot = snapshot.model_copy(
            update={
                "tables": [
                    t.model_copy(update={"key_verified": False}) if t.id == FACTS else t
                    for t in snapshot.tables
                ]
            }
        )
    else:
        first, *rest = snapshot.joins
        if change == "missing_receipt":
            first = first.model_copy(update={"verification": None})
        elif change == "stale_receipt":
            first = first.model_copy(
                update={
                    "verification": first.verification.model_copy(update={"signature": "stale"})
                }
            )
        elif change == "approximate_parent":
            first = first.model_copy(update={"parent_unique": False, "parent_repeats": 1})
        else:
            first = first.model_copy(update={"coverage": 0.0})
        snapshot = snapshot.model_copy(update={"joins": [first, *rest]})
    result = differ(snapshot, spec, example.world.rows)
    assert result.kind == "refused_both", (change, result.kind, result.detail, result.sql)


def test_permutation_and_duplicate_membership_rows_do_not_change_compiled_answers():
    for seed, example in membership_draws(8, seed=23):
        original = differ(example.world.snapshot, example.spec, example.world.rows)
        changed = deepcopy(example.world.rows)
        changed[BRIDGE] *= 3
        changed[BRIDGE].append((999999, 999999, "N"))
        randomizer = random.Random(seed)
        for rows in changed.values():
            randomizer.shuffle(rows)
        repeated = differ(example.world.snapshot, example.spec, changed)
        assert original.kind == repeated.kind == "match", (
            seed,
            original.kind,
            original.detail,
            repeated.kind,
            repeated.detail,
        )
        assert original.actual == repeated.actual


@pytest.mark.oracle
@pytest.mark.skipif(
    os.environ.get("KNORIA_ORACLE") != "1",
    reason="the oracle runs with KNORIA_ORACLE=1 (membership survey)",
)
def test_generated_memberships_all_match_the_independent_set_interpreter():
    n = int(os.environ.get("KNORIA_ORACLE_EXAMPLES", "200"))
    seed = int(os.environ.get("KNORIA_ORACLE_SEED", "0"))
    features = Counter()
    failures = []
    for current, example in membership_draws(n, seed):
        features.update(example.features)
        result = differ(example.world.snapshot, example.spec, example.world.rows)
        if result.kind != "match":
            failures.append((current, result.kind, result.detail[:300], result.sql))
    assert not failures, failures[:5]
    assert features["membership.current"] == n


def test_kept_categories_rows_and_both_totals_match_the_independent_sets():
    """Over drawn worlds with kept categories (by name, by key): the groups, and the facts
    in any kept category once and the groups' counts added, as the sets count them."""
    seen = 0
    for seed, example in membership_draws(120, seed=7):
        if "membership.kept_categories" not in example.features:
            continue
        try:
            expected = evaluate(example.world.snapshot, example.spec, example.world.rows)
        except Exception:
            continue  # refused or not covered by the sets: differ() holds those to agree
        _, rows, notes = compiled(example)
        assert compare(expected.answer, rows) is None, (seed, rows)
        [said] = [n for n in notes if n.code == "membership.subset_totals"]
        totals = (int(said.params["distinct"]), int(said.params["summed"]))
        assert totals == expected.subset_totals, (seed, totals, expected.subset_totals)
        assert not [n for n in notes if n.code == "membership.unclassified"]
        seen += 1
    assert seen >= 10
