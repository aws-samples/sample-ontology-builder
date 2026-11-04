"""Analysis churn is evidence to observe before it becomes a person's decision."""

import pytest

from core.analysis.interpret import Filter
from core.knowledge.edit import MetricUpdate, ProposalAccept, ProposalReject, apply_changes
from core.knowledge.merge import merge_source
from core.knowledge.model import STORED, KnowledgeSnapshot
from core.tests.test_merge import SALES, Analyses, revenue, snapshot

REVENUE = revenue().id


def reading(analyses):
    return analyses.readings[REVENUE]


def read(analyses, active, version, metric=None, **kwargs):
    return analyses(active, snapshot(version, *(metric,) if metric is not None else ()), **kwargs)


def confirmed():
    analyses = Analyses()
    first = read(analyses, snapshot(1, revenue()), 2, revenue(filters=[]))
    return analyses, read(analyses, first, 3, revenue(filters=[]))


def test_confirmation_is_two_distinct_successful_readings_and_retry_is_idempotent():
    analyses = Analyses()
    first = read(analyses, snapshot(1, revenue()), 2, revenue(filters=[]))
    [metric] = first.metrics
    assert metric.proposed is None
    assert reading(analyses).confirmations == ["run2"]
    retry = read(analyses, first, 2, revenue(filters=[]))
    assert retry.metrics == first.metrics and analyses.retried
    assert reading(analyses).confirmations == ["run2"]
    second = read(analyses, retry, 3, revenue(filters=[]))
    assert second.metrics[0].proposed == revenue(filters=[])
    assert reading(analyses).confirmations == ["run2", "run3"]
    assert read(analyses, second, 3, revenue(filters=[])).metrics == second.metrics
    # A stale retry cannot revive its older proposal after a newer differing reading.
    changed = read(analyses, second, 4, revenue(aggregation="avg"))
    assert read(analyses, changed, 2, revenue(filters=[])).metrics == changed.metrics


def test_a_retry_older_than_the_snapshot_history_cannot_replace_a_later_reading():
    analyses = Analyses()
    active = snapshot(1, revenue())
    for version in range(2, 25):
        active = read(analyses, active, version, revenue())
    assert "run2" not in active.analysis_runs
    before = reading(analyses)
    # The caller's activation proof, without the runs its readings name.
    alone = Analyses(analyses.readings)
    retried = read(
        alone,
        active,
        2,
        revenue(filters=[]),
        prior_runs=frozenset(f"run{version}" for version in range(1, 25)),
    )
    assert reading(alone) == before
    assert retried.metrics[0].proposed is None
    # An unpublished attempt is omitted from the caller's activation proof.
    read(
        alone,
        active,
        25,
        revenue(filters=[]),
        prior_runs=frozenset(f"run{version}" for version in range(1, 25)),
    )
    assert reading(alone).confirmations == ["run25"]


def test_the_runs_kept_readings_name_are_no_new_reading():
    analyses = Analyses()
    active = snapshot(1, revenue())
    for version in range(2, 25):
        active = read(analyses, active, version, revenue())
    before = reading(analyses)
    # Runs that published no version (each read every metric as published) are known
    # by their readings alone.
    retried = read(analyses, active, 2, revenue(filters=[]))
    assert analyses.retried and reading(analyses) == before
    assert retried.metrics[0].proposed is None


@pytest.mark.parametrize("intervening", [None, revenue(), revenue(aggregation="avg")])
def test_agreement_missing_metric_or_another_definition_breaks_the_sequence(intervening):
    analyses = Analyses()
    first = read(analyses, snapshot(1, revenue()), 2, revenue(filters=[]))
    changed = read(analyses, first, 3, intervening)
    repeated = read(analyses, changed, 4, revenue(filters=[]))
    assert repeated.metrics[0].proposed is None
    assert reading(analyses).confirmations == ["run4"]
    assert read(analyses, repeated, 5, revenue(filters=[])).metrics[0].proposed is not None


@pytest.mark.parametrize("held", [False, True])
def test_unread_or_partial_table_neither_confirms_nor_clears_its_reading(held):
    analyses = Analyses()
    first = read(analyses, snapshot(1, revenue()), 2, revenue(filters=[]))
    skipped = merge_source(
        first,
        snapshot(3, revenue(aggregation="avg")),
        "s1",
        readings=analyses.readings,
        **({"held": frozenset({SALES.id})} if held else {"observed_tables": frozenset()}),
    )
    assert skipped.snapshot.metrics == first.metrics
    assert skipped.readings == {} and not skipped.retried
    repeated = read(analyses, skipped.snapshot, 4, revenue(filters=[]))
    assert reading(analyses).confirmations == ["run2", "run4"]
    assert repeated.metrics[0].proposed is not None
    untouched = read(analyses, repeated, 5, revenue(), observed_tables=frozenset())
    assert untouched.metrics == repeated.metrics


def test_another_source_preserves_the_reading_and_proposal():
    analyses = Analyses()
    first = read(analyses, snapshot(1, revenue()), 2, revenue(filters=[]))
    other = snapshot(3).model_copy(update={"tables": [], "analysis_runs": ["other-run"]})
    carried = analyses(first, other, "another-source")
    assert carried.metrics == first.metrics
    assert reading(analyses).confirmations == ["run2"]
    assert read(analyses, carried, 4, revenue(filters=[])).metrics[0].proposed is not None


@pytest.mark.parametrize("first_version", [True, False])
@pytest.mark.parametrize("observed", [True, False])
def test_new_metrics_get_receipts_only_when_their_table_was_fully_read(first_version, observed):
    fresh = snapshot(2, revenue())
    result = merge_source(
        None if first_version else snapshot(1),
        fresh,
        "s1",
        observed_tables=frozenset({SALES.id}) if observed else frozenset(),
    )
    [metric] = result.snapshot.metrics
    if observed:
        found = result.readings[metric.id]
        assert (found.run_id, found.proposal_key, found.confirmations) == ("run2", "", [])
    else:
        assert result.readings == {}
    assert metric.proposed is None


def test_a_held_table_cannot_add_a_new_metric_or_fabricate_a_reading():
    result = merge_source(snapshot(1), snapshot(2, revenue()), "s1", held=frozenset({SALES.id}))
    assert result.snapshot.metrics == [] and result.readings == {}


def test_semantically_equal_readings_repeat_despite_filter_order_and_empty_unary_operand():
    candidate = revenue(
        filters=[
            Filter(column="yn", op="is not null", value=""),
            Filter(column="yn", op="in", value=["Y", "N"]),
        ]
    )
    analyses = Analyses()
    first = read(analyses, snapshot(1, revenue()), 2, candidate)
    second = read(
        analyses,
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
    assert reading(analyses).confirmations == ["run2", "run3"]


def test_equal_or_missing_reading_leaves_a_receipt_for_registry_reconciliation():
    for new in (None, revenue()):
        analyses, waiting = confirmed()
        cleared = read(analyses, waiting, 4, new)
        [metric] = cleared.metrics
        assert metric.proposed is None and metric.proposed_by is None
        found = reading(analyses)
        assert (found.run_id, found.proposal_key, found.confirmations) == ("run4", "", [])


def test_an_invalid_new_reading_does_not_confirm_or_lend_measurements_to_the_published_one():
    analyses = Analyses()
    first = read(analyses, snapshot(1, revenue()), 2, revenue(filters=[]))
    invalid = read(
        analyses, first, 3, revenue(filters=[], status="invalid", time_semantics="event")
    )
    [metric] = invalid.metrics
    assert metric.proposed is None
    assert reading(analyses).confirmations == []
    assert metric.time_semantics is None
    assert read(analyses, invalid, 4, revenue(filters=[])).metrics[0].proposed is None


def test_only_actual_definition_edits_restart_the_readings():
    analyses = Analyses()
    first = read(analyses, snapshot(1, revenue()), 2, revenue(filters=[]))
    renamed = apply_changes(first, [MetricUpdate(metric=REVENUE, label="새 매출")])
    assert read(analyses.fork(), renamed, 3, revenue(filters=[])).metrics[0].proposed is not None
    # The reading was of the definition the edit replaced: it does not count.
    changed = apply_changes(first, [MetricUpdate(metric=REVENUE, aggregation="avg")])
    repeated = read(analyses, changed, 3, revenue(filters=[]))
    assert repeated.metrics[0].proposed is None
    assert reading(analyses).confirmations == ["run3"]
    assert read(analyses, repeated, 4, revenue(filters=[])).metrics[0].proposed is not None


def test_a_denominator_edit_invalidates_the_readings_of_its_ratios():
    denominator = revenue(
        id="dw.sales.rows",
        name="rows",
        aggregation="count",
        target_column=None,
        filters=[],
    )
    ratio = revenue(divide_by=denominator.id)
    alternative = ratio.model_copy(update={"filters": []})
    analyses = Analyses()
    first = analyses(snapshot(1, denominator, ratio), snapshot(2, denominator, alternative))
    changed = apply_changes(
        first,
        [MetricUpdate(metric=denominator.id, aggregation="sum", target_column="amt")],
    )
    edited_denominator = next(m for m in changed.metrics if m.id == denominator.id)
    repeated = analyses(changed, snapshot(3, edited_denominator, alternative))
    [waiting] = [m for m in repeated.metrics if m.id == ratio.id]
    assert waiting.proposed is None
    assert analyses.readings[ratio.id].confirmations == ["run3"]
    again = analyses(repeated, snapshot(4, edited_denominator, alternative))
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
    analyses = Analyses()
    first = analyses(snapshot(1, denominator, ratio), snapshot(2, denominator, alternative))
    renamed = denominator.model_copy(update={"id": "dw.sales.entries", "name": "entries"})
    repeated = analyses(
        first,
        snapshot(3, renamed, alternative.model_copy(update={"divide_by": renamed.id})),
    )
    [confirmed_ratio] = [m for m in repeated.metrics if m.id == ratio.id]
    assert confirmed_ratio.proposed.divide_by == denominator.id
    assert analyses.readings[ratio.id].confirmations == ["run2", "run3"]


def test_acceptance_and_rejection_settle_the_proposal_and_declined_definitions_stay_declined():
    analyses, waiting = confirmed()
    accepted = apply_changes(waiting, [ProposalAccept(metric=REVENUE)])
    assert accepted.metrics[0].filters == []
    # Accepted, the definition read twice is the one held: reading it again proposes none.
    again = read(analyses.fork(), accepted, 4, revenue(filters=[]))
    assert again.metrics[0].proposed is None
    rejected = apply_changes(waiting, [ProposalReject(metric=REVENUE)])
    declined = analyses.fork()
    again = read(declined, rejected, 4, revenue(filters=[]))
    assert read(declined, again, 5, revenue(filters=[])).metrics[0].proposed is None
    another = read(analyses, rejected, 4, revenue(aggregation="avg"))
    assert another.metrics[0].proposed is None
    assert read(analyses, another, 5, revenue(aggregation="avg")).metrics[0].proposed is not None


def test_a_candidate_s_reading_is_not_one_of_the_next_active_merge():
    active = snapshot(1, revenue())
    candidate = Analyses()
    held = read(candidate, active, 2, revenue(filters=[]))
    # The lineage keeps none of the candidate's readings (metric_readings.newest).
    lineage = Analyses(seen=candidate.seen)
    next_candidate = read(lineage, active, 3, revenue(filters=[]))
    assert next_candidate.metrics[0].proposed is None
    assert reading(lineage).confirmations == ["run3"]
    # After a candidate is activated, its reading belongs to the active lineage.
    assert read(candidate, held, 3, revenue(filters=[])).metrics[0].proposed is not None


def test_legacy_proposal_is_not_treated_as_a_verified_previous_reading():
    legacy = snapshot(1, revenue(proposed=revenue(filters=[]), proposed_by="legacy-run"))
    analyses = Analyses()
    first = read(analyses, legacy, 2, revenue(filters=[]))
    assert first.metrics[0].proposed is None
    assert reading(analyses).confirmations == ["run2"]
    assert read(analyses, first, 3, revenue(filters=[])).metrics[0].proposed is not None


def test_a_snapshot_holds_no_reading_and_one_stored_inline_is_kept_and_ignored():
    analyses = Analyses()
    first = read(analyses, snapshot(1, revenue()), 2, revenue(filters=[]))
    assert "analysis_observation" not in first.model_dump()["metrics"][0]
    # As a build that kept the reading in the version stored it.
    stored = first.model_dump(mode="json")
    stored["metrics"][0]["analysis_observation"] = {
        "run_id": "run2",
        "basis_key": "published",
        "proposal_key": "different",
        "confirmations": ["run2"],
    }
    restored = KnowledgeSnapshot.model_validate(stored, context=STORED)
    assert restored.schema_version == first.schema_version
    # Not a reading of the next merge: only kept readings are.
    unkept = merge_source(restored, snapshot(3, revenue(filters=[])), "s1")
    assert unkept.snapshot.metrics[0].proposed is None
    assert unkept.readings[REVENUE].confirmations == ["run3"]
    assert read(analyses, restored, 3, revenue(filters=[])).metrics[0].proposed is not None


def test_automatic_publication_makes_a_version_for_the_proposal_alone():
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
    analyses = Analyses()
    for run in (2, 3):
        previous = load_snapshot(artifacts, active)
        fresh = snapshot(active.version + 1, revenue(filters=[]))
        observed = analyses(previous, fresh.model_copy(update={"analysis_runs": [f"run{run}"]}))
        assert not requires_review(previous, observed)
        active = publish_version(
            artifacts,
            knowledge,
            observed,
            origin=f"run{run}",
            applied="automatic",
            replaces=active.version,
        )
        assert active.status == "published"
        # The first reading changes no knowledge, so makes no version; the second
        # proposes the definition, a change automatic publication may make.
        assert knowledge.active("p").version == (1 if run == 2 else 2)
        stored = load_snapshot(artifacts, active)
        assert (stored.metrics[0].proposed is not None) == (run == 3)
    # Evidence alone can publish automatically; an actual computation still needs review.
    changed = stored.model_copy(update={"metrics": [revenue(aggregation="avg")]})
    assert requires_review(stored, changed)
