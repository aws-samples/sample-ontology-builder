"""Analysis churn is evidence to observe before it becomes a person's decision."""

import pytest

from core.analysis.interpret import Filter
from core.knowledge.edit import MetricUpdate, ProposalAccept, ProposalReject, apply_changes
from core.knowledge.merge import replace_source
from core.knowledge.model import STORED, KnowledgeSnapshot
from core.tests.test_merge import SALES, revenue, snapshot


def read(active, version, metric=None, **kwargs):
    return replace_source(
        active,
        snapshot(version, *(metric,) if metric is not None else ()),
        "s1",
        **kwargs,
    )


def confirmed():
    first = read(snapshot(1, revenue()), 2, revenue(filters=[]))
    return read(first, 3, revenue(filters=[]))


def test_confirmation_is_two_distinct_successful_observations_and_retry_is_idempotent():
    first = read(snapshot(1, revenue()), 2, revenue(filters=[]))
    [metric] = first.metrics
    assert metric.proposed is None
    assert metric.analysis_observation.confirmations == ["run2"]
    retry = read(first, 2, revenue(filters=[]))
    assert retry.metrics == first.metrics
    second = read(retry, 3, revenue(filters=[]))
    assert second.metrics[0].proposed == revenue(filters=[])
    assert second.metrics[0].analysis_observation.confirmations == ["run2", "run3"]
    assert read(second, 3, revenue(filters=[])).metrics == second.metrics
    # A stale retry cannot revive its older proposal after a newer differing reading.
    changed = read(second, 4, revenue(aggregation="avg"))
    assert read(changed, 2, revenue(filters=[])).metrics == changed.metrics


def test_a_retry_older_than_the_snapshot_history_cannot_replace_a_later_observation():
    active = snapshot(1, revenue())
    for version in range(2, 25):
        active = read(active, version, revenue())
    assert "run2" not in active.analysis_runs
    before = active.metrics[0].analysis_observation
    retried = read(
        active,
        2,
        revenue(filters=[]),
        prior_runs=frozenset(f"run{version}" for version in range(1, 25)),
    )
    assert retried.metrics[0].analysis_observation == before
    assert retried.metrics[0].proposed is None
    # An unpublished attempt is omitted from the caller's activation proof.
    first = read(
        active,
        25,
        revenue(filters=[]),
        prior_runs=frozenset(f"run{version}" for version in range(1, 25)),
    )
    assert first.metrics[0].analysis_observation.confirmations == ["run25"]


@pytest.mark.parametrize("intervening", [None, revenue(), revenue(aggregation="avg")])
def test_agreement_missing_metric_or_another_definition_breaks_the_sequence(intervening):
    first = read(snapshot(1, revenue()), 2, revenue(filters=[]))
    changed = read(first, 3, intervening)
    repeated = read(changed, 4, revenue(filters=[]))
    assert repeated.metrics[0].proposed is None
    assert repeated.metrics[0].analysis_observation.confirmations == ["run4"]
    assert read(repeated, 5, revenue(filters=[])).metrics[0].proposed is not None


@pytest.mark.parametrize("held", [False, True])
def test_unread_or_partial_table_neither_confirms_nor_clears_its_observation(held):
    first = read(snapshot(1, revenue()), 2, revenue(filters=[]))
    skipped = read(
        first,
        3,
        revenue(aggregation="avg"),
        **({"held": frozenset({SALES.id})} if held else {"observed_tables": frozenset()}),
    )
    assert skipped.metrics == first.metrics
    repeated = read(skipped, 4, revenue(filters=[]))
    assert repeated.metrics[0].analysis_observation.confirmations == ["run2", "run4"]
    assert repeated.metrics[0].proposed is not None
    untouched = read(repeated, 5, revenue(), observed_tables=frozenset())
    assert untouched.metrics == repeated.metrics


def test_another_source_preserves_the_observation_and_proposal():
    first = read(snapshot(1, revenue()), 2, revenue(filters=[]))
    other = snapshot(3).model_copy(update={"tables": [], "analysis_runs": ["other-run"]})
    carried = replace_source(first, other, "another-source")
    assert carried.metrics == first.metrics
    assert read(carried, 4, revenue(filters=[])).metrics[0].proposed is not None


@pytest.mark.parametrize("first_version", [True, False])
@pytest.mark.parametrize("observed", [True, False])
def test_new_metrics_get_receipts_only_when_their_table_was_fully_read(first_version, observed):
    fresh = snapshot(2, revenue())
    result = replace_source(
        None if first_version else snapshot(1),
        fresh,
        "s1",
        observed_tables=frozenset({SALES.id}) if observed else frozenset(),
    )
    [metric] = result.metrics
    if observed:
        assert metric.analysis_observation.run_id == "run2"
        assert metric.analysis_observation.proposal_key == ""
        assert metric.analysis_observation.confirmations == []
    else:
        assert metric.analysis_observation is None
    assert metric.proposed is None


def test_a_held_table_cannot_add_a_new_metric_or_fabricate_an_observation():
    result = read(snapshot(1), 2, revenue(), held=frozenset({SALES.id}))
    assert result.metrics == []


def test_semantically_equal_readings_repeat_despite_filter_order_and_empty_unary_operand():
    candidate = revenue(
        filters=[
            Filter(column="yn", op="is not null", value=""),
            Filter(column="yn", op="in", value=["Y", "N"]),
        ]
    )
    first = read(snapshot(1, revenue()), 2, candidate)
    second = read(
        first,
        3,
        candidate.model_copy(
            update={
                "filters": [
                    Filter(column="yn", op="in", value=["N", "Y", "Y"]),
                    Filter(column="yn", op="is not null", value=[]),
                ]
            }
        ),
    )
    assert second.metrics[0].proposed is not None
    assert second.metrics[0].analysis_observation.confirmations == ["run2", "run3"]


def test_equal_or_missing_reading_leaves_a_receipt_for_registry_reconciliation():
    for new in (None, revenue()):
        cleared = read(confirmed(), 4, new)
        [metric] = cleared.metrics
        assert metric.proposed is None and metric.proposed_by is None
        assert metric.analysis_observation.run_id == "run4"
        assert metric.analysis_observation.proposal_key == ""
        assert metric.analysis_observation.confirmations == []


def test_an_invalid_new_reading_does_not_confirm_or_lend_measurements_to_the_published_one():
    first = read(snapshot(1, revenue()), 2, revenue(filters=[]))
    invalid = read(first, 3, revenue(filters=[], status="invalid", time_semantics="event"))
    [metric] = invalid.metrics
    assert metric.proposed is None
    assert metric.analysis_observation.confirmations == []
    assert metric.time_semantics is None
    assert read(invalid, 4, revenue(filters=[])).metrics[0].proposed is None


def test_only_actual_definition_edits_reset_the_observation():
    first = read(snapshot(1, revenue()), 2, revenue(filters=[]))
    renamed = apply_changes(first, [MetricUpdate(metric=revenue().id, label="새 매출")])
    assert renamed.metrics[0].analysis_observation == first.metrics[0].analysis_observation
    assert read(renamed, 3, revenue(filters=[])).metrics[0].proposed is not None
    changed = apply_changes(first, [MetricUpdate(metric=revenue().id, aggregation="avg")])
    assert changed.metrics[0].analysis_observation is None
    repeated = read(changed, 3, revenue(filters=[]))
    assert repeated.metrics[0].proposed is None
    assert read(repeated, 4, revenue(filters=[])).metrics[0].proposed is not None


def test_a_denominator_edit_invalidates_the_observations_of_its_ratios():
    denominator = revenue(
        id="dw.sales.rows",
        name="rows",
        aggregation="count",
        target_column=None,
        filters=[],
    )
    ratio = revenue(divide_by=denominator.id)
    alternative = ratio.model_copy(update={"filters": []})
    first = replace_source(
        snapshot(1, denominator, ratio),
        snapshot(2, denominator, alternative),
        "s1",
    )
    changed = apply_changes(
        first,
        [MetricUpdate(metric=denominator.id, aggregation="sum", target_column="amt")],
    )
    edited_denominator = next(m for m in changed.metrics if m.id == denominator.id)
    repeated = replace_source(changed, snapshot(3, edited_denominator, alternative), "s1")
    [waiting] = [m for m in repeated.metrics if m.id == ratio.id]
    assert waiting.proposed is None
    assert waiting.analysis_observation.confirmations == ["run3"]
    again = replace_source(repeated, snapshot(4, edited_denominator, alternative), "s1")
    assert next(m for m in again.metrics if m.id == ratio.id).proposed is not None


def test_an_equivalent_new_denominator_name_does_not_break_confirmation():
    denominator = revenue(
        id="dw.sales.rows",
        name="rows",
        aggregation="count",
        target_column=None,
        filters=[],
    )
    ratio = revenue(divide_by=denominator.id)
    alternative = ratio.model_copy(update={"filters": []})
    first = replace_source(
        snapshot(1, denominator, ratio),
        snapshot(2, denominator, alternative),
        "s1",
    )
    renamed = denominator.model_copy(update={"id": "dw.sales.entries", "name": "entries"})
    repeated = replace_source(
        first,
        snapshot(3, renamed, alternative.model_copy(update={"divide_by": renamed.id})),
        "s1",
    )
    [confirmed_ratio] = [m for m in repeated.metrics if m.id == ratio.id]
    assert confirmed_ratio.proposed.divide_by == denominator.id
    assert confirmed_ratio.analysis_observation.confirmations == ["run2", "run3"]


def test_acceptance_and_rejection_clear_observation_and_declined_definitions_stay_declined():
    waiting = confirmed()
    accepted = apply_changes(waiting, [ProposalAccept(metric=revenue().id)])
    assert accepted.metrics[0].analysis_observation is None
    assert accepted.metrics[0].filters == []
    rejected = apply_changes(waiting, [ProposalReject(metric=revenue().id)])
    assert rejected.metrics[0].analysis_observation is None
    again = read(rejected, 4, revenue(filters=[]))
    assert read(again, 5, revenue(filters=[])).metrics[0].proposed is None
    another = read(rejected, 4, revenue(aggregation="avg"))
    assert another.metrics[0].proposed is None
    assert read(another, 5, revenue(aggregation="avg")).metrics[0].proposed is not None


def test_unpublished_candidate_is_not_an_observation_of_the_next_active_merge():
    active = snapshot(1, revenue())
    candidate = read(active, 2, revenue(filters=[]))
    next_candidate = read(active, 3, revenue(filters=[]))
    assert next_candidate.metrics[0].proposed is None
    assert next_candidate.metrics[0].analysis_observation.confirmations == ["run3"]
    # After a candidate is activated, its observation belongs to the active lineage.
    assert read(candidate, 3, revenue(filters=[])).metrics[0].proposed is not None


def test_legacy_proposal_is_not_treated_as_a_verified_previous_observation():
    legacy = snapshot(1, revenue(proposed=revenue(filters=[]), proposed_by="legacy-run"))
    first = read(legacy, 2, revenue(filters=[]))
    assert first.metrics[0].proposed is None
    assert first.metrics[0].analysis_observation.confirmations == ["run2"]
    assert read(first, 3, revenue(filters=[])).metrics[0].proposed is not None


def test_optional_observation_round_trips_without_raising_the_snapshot_schema():
    old = snapshot(1, revenue())
    assert "analysis_observation" not in old.model_dump()["metrics"][0]
    assert KnowledgeSnapshot.model_validate_json(old.model_dump_json(), context=STORED) == old
    first = read(old, 2, revenue(filters=[]))
    restored = KnowledgeSnapshot.model_validate_json(first.model_dump_json(), context=STORED)
    assert restored.schema_version == old.schema_version
    assert read(restored, 3, revenue(filters=[])).metrics[0].proposed is not None


def test_automatic_publication_activates_observations_and_then_a_confirmed_proposal():
    from application.artifacts import InMemoryArtifactStore
    from application.knowledge.knowledge_store import (
        InMemoryKnowledgeRepository,
        load_snapshot,
        publish_version,
    )
    from core.knowledge.publication import requires_review

    artifacts, knowledge = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    active = publish_version(
        artifacts,
        knowledge,
        snapshot(1, revenue()),
        origin="run1",
        applied="automatic",
        replaces=None,
    )
    for version in (2, 3):
        previous = load_snapshot(artifacts, active)
        observed = read(previous, version, revenue(filters=[]))
        assert not requires_review(previous, observed)
        active = publish_version(
            artifacts,
            knowledge,
            observed,
            origin=f"run{version}",
            applied="automatic",
            replaces=active.version,
        )
        assert active.status == "published"
        assert knowledge.active("p").version == version
        stored = load_snapshot(artifacts, active)
        assert stored.metrics[0].analysis_observation.run_id == f"run{version}"
        assert (stored.metrics[0].proposed is not None) == (version == 3)
    # Evidence alone can publish automatically; an actual computation still needs review.
    changed = stored.model_copy(update={"metrics": [revenue(aggregation="avg")]})
    assert requires_review(stored, changed)
