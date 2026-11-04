from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from application.artifacts import InMemoryArtifactStore
from application.knowledge.change_store import InMemoryChangeRepository, new_change_set
from application.knowledge.expansion_decisions import ExpansionDecisions
from application.knowledge.expansion_models import ReviewedCandidate
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import ExpansionConflict, InMemoryExpansionRepository
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, KnowledgeVersion
from application.knowledge.review_applicability import CandidateNotApplicable, candidate_issues
from application.knowledge.review_lifecycle import (
    JOBS,
    attach_review_lifecycle,
    superseded_case,
)
from core.knowledge.edit import DefinitionDecide, MetricAdd, MetricDefinition, MetricUpdate
from core.knowledge.model import (
    ColumnKnowledge,
    DefinitionPair,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from packages.application.tests.test_metric_readings import keep_readings


def metric(name="count_a", denominator=None):
    return MetricKnowledge(
        id=f"db.things.{name}",
        name=name,
        label=name,
        table="db.things",
        aggregation="count_distinct",
        target_column="id",
        time_column=None,
        divide_by=denominator,
    )


def snapshot(version, metrics, pairs=()):
    return KnowledgeSnapshot(
        project_id="p",
        version=version,
        created_at=datetime.now(UTC) + timedelta(seconds=version),
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id="db.things",
                database="db",
                name="things",
                source_id="source",
                columns=[ColumnKnowledge(name="id", type="bigint", role="identifier")],
            )
        ],
        metrics=metrics,
        definition_pairs=list(pairs),
        joins=[],
        concepts=[],
        code_domains=[],
    )


def activate(world, value, replaces=None, origin="test"):
    key = f"snapshots/{value.version}"
    world.artifacts.put_json(key, value.model_dump_json())
    version = KnowledgeVersion(
        project_id="p",
        version=value.version,
        created_at=value.created_at,
        origin=origin,
        applied="approved",
        snapshot_key=key,
        ontology_key="unused",
        mapping_key="unused",
        tables=len(value.tables),
        joins=0,
        metrics=len(value.metrics),
        valid_metrics=len(value.metrics),
        base_version=replaces,
    )
    world.knowledge.claim(version)
    world.knowledge.activate(version, replaces)


@pytest.fixture
def world():
    knowledge = InMemoryKnowledgeRepository()
    artifacts = InMemoryArtifactStore()
    registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
    changes = InMemoryChangeRepository(knowledge)
    lifecycle = attach_review_lifecycle(knowledge, artifacts, registry, changes)
    return SimpleNamespace(
        knowledge=knowledge,
        artifacts=artifacts,
        registry=registry,
        changes=changes,
        lifecycle=lifecycle,
        decisions=ExpansionDecisions(registry),
    )


def observe(world, name="count_a", denominator=None, existing=False):
    candidate = world.registry.observe(
        "p",
        MetricAdd(
            table="db.things",
            name=name,
            definition=MetricDefinition(label=name, aggregation="count", divide_by=denominator),
        ),
        source_kind="person",
        source_id="alice",
        content_version="1",
        locator=name,
        extractor="test",
        run_id="test",
        knowledge_version=1,
    )
    if existing:
        key = "DECISION_CONTEXT#" + candidate.case_id
        world.registry.records.transact(
            "p",
            {key: None},
            {key: {"need": {"affected": [f"metric:db.things.{name}"]}}},
        )
    return candidate


def prepare(world, candidate, value, operation="apply"):
    return world.decisions.prepare(
        "p",
        candidate.case_id,
        world.registry.review("p", candidate.case_id).revision,
        [
            ReviewedCandidate(
                id=candidate.id,
                semantic_revision=candidate.semantic_revision,
                support_revision=candidate.support_revision,
            )
        ],
        "adopt",
        "Reviewed current definition",
        "alice",
        operation,
        value,
        0,
    )


def test_missing_denominator_blocks_adoption_without_losing_candidate_and_can_recover(world):
    before = snapshot(1, [metric()])
    activate(world, before)
    candidate = observe(world, "new_ratio", "db.things.denominator")
    original = world.artifacts.get_json(candidate.payload_key)
    assert candidate_issues(world.registry, candidate, before) == [
        {"code": "missing_denominator", "reference": "db.things.denominator"}
    ]
    with pytest.raises(CandidateNotApplicable):
        prepare(world, candidate, before)
    assert world.registry.records.page("p", "DECISION#")[0] == []
    assert world.registry.candidate("p", candidate.id).status == "open"
    assert world.artifacts.get_json(candidate.payload_key) == original

    after = snapshot(2, [metric(), metric("denominator")])
    activate(world, after, 1)
    world.lifecycle.ensure_current("p")
    assert world.registry.review("p", candidate.case_id).state == "open"
    assert candidate_issues(world.registry, candidate, after) == []
    assert prepare(world, candidate, after).state == "prepared"


def test_a_prepared_candidate_rechecks_denominator_at_apply_time(world):
    before = snapshot(1, [metric(), metric("denominator")])
    activate(world, before)
    candidate = observe(world, "new_ratio", "db.things.denominator")
    decision = prepare(world, candidate, before)
    after = snapshot(2, [metric()])
    with pytest.raises(CandidateNotApplicable):
        world.decisions.check_basis("p", decision, after)


def test_publication_supersedes_former_target_but_keeps_new_metric_and_rejected_history(world):
    before = snapshot(1, [metric()])
    activate(world, before)
    obsolete = observe(world, existing=True)
    new = observe(world, "new_metric")
    missing_dependency = observe(world, "new_ratio", "db.things.missing")
    original = world.artifacts.get_json(obsolete.payload_key)
    after = snapshot(2, [])
    activate(world, after, 1)

    report = world.lifecycle.ensure_current("p")
    assert report["state"] == "complete" and report["cases"] == 1
    case = world.registry.review("p", obsolete.case_id)
    assert case.state == "resolved"
    assert superseded_case(world.registry, case)["state"] == "superseded"
    assert world.registry.candidate("p", obsolete.id).status == "open"
    assert world.artifacts.get_json(obsolete.payload_key) == original
    assert world.registry.review("p", new.case_id).state == "open"
    assert world.registry.review("p", missing_dependency.case_id).state == "open"
    assert world.lifecycle.ensure_current("p") == report
    assert len(world.registry.records.page("p", "REVIEW_SUPERSESSION_HISTORY#")[0]) == 1
    with pytest.raises(CandidateNotApplicable):
        prepare(world, obsolete, after)


def test_pair_removal_supersedes_pending_decision_even_when_both_metrics_remain(world):
    members = metric().id, metric("count_b").id
    before = snapshot(1, [metric(), metric("count_b")], [DefinitionPair(metrics=members)])
    activate(world, before)
    change = new_change_set(
        "p",
        [DefinitionDecide(metrics=members, metric=members[0])],
        title="Choose the comparison",
        author="alice",
        base_version=1,
    )
    world.changes.put(change)
    after = snapshot(2, before.metrics)
    activate(world, after, 1)
    report = world.lifecycle.ensure_current("p")
    assert report["changes"] == 1
    assert world.changes.pending("p") == []
    kept = world.changes.get("p", change.id)
    assert kept.status == "discarded"  # readable by the previous release
    assert kept.superseded["state"] == "superseded"
    assert kept.changes == change.changes
    assert kept.rejection is None
    assert world.changes.history("p", 10)[0] == [kept]


def test_registry_pair_premise_is_superseded_without_removing_either_metric(world):
    members = metric().id, metric("count_b").id
    before = snapshot(1, [metric(), metric("count_b")], [DefinitionPair(metrics=members)])
    activate(world, before)
    candidate = world.registry.observe(
        "p",
        DefinitionDecide(metrics=members, metric=members[0]),
        source_kind="person",
        source_id="alice",
        content_version="1",
        locator="comparison",
        extractor="test",
        run_id="test",
        knowledge_version=1,
    )
    after = snapshot(2, before.metrics)
    activate(world, after, 1)
    assert world.lifecycle.ensure_current("p")["cases"] == 1
    case = world.registry.review("p", candidate.case_id)
    assert superseded_case(world.registry, case)["references"] == [
        "definition_pair:" + "|".join(members)
    ]


def test_retry_finishes_after_an_interrupted_pending_change_reconciliation(world, monkeypatch):
    before = snapshot(1, [metric()])
    activate(world, before)
    candidate = observe(world, existing=True)
    change = new_change_set(
        "p",
        [MetricUpdate(metric=metric().id, label="Revised")],
        title="Rename",
        author="alice",
        base_version=1,
    )
    world.changes.put(change)
    after = snapshot(2, [])
    activate(world, after, 1)
    original = world.lifecycle._change

    def interrupted(*args):
        original(*args)
        raise RuntimeError("interrupted")

    monkeypatch.setattr(world.lifecycle, "_change", interrupted)
    with pytest.raises(RuntimeError, match="interrupted"):
        world.lifecycle.ensure_current("p")
    assert world.registry.records.get("p", JOBS + f"{2:012d}").data["state"] == "pending"
    assert world.registry.review("p", candidate.case_id).state == "resolved"
    assert world.changes.get("p", change.id).status == "discarded"
    monkeypatch.setattr(world.lifecycle, "_change", original)
    report = world.lifecycle.ensure_current("p")
    assert (report["state"], report["cases"], report["changes"]) == ("complete", 1, 1)
    assert world.changes.get("p", change.id).superseded is not None
    assert len(world.registry.records.page("p", "REVIEW_SUPERSESSION_HISTORY#")[0]) == 1


def test_same_version_publication_retry_uses_the_original_base(world):
    before = snapshot(1, [metric()])
    activate(world, before)
    candidate = observe(world)  # no explicit context; the prior target establishes intent
    after = snapshot(2, [])
    activate(world, after, 1)
    report = world.lifecycle(after, after)
    assert report["cases"] == 1
    assert superseded_case(world.registry, world.registry.review("p", candidate.case_id))


def test_concurrent_publication_prevents_supersession_against_an_old_snapshot(world, monkeypatch):
    before = snapshot(1, [metric()])
    activate(world, before)
    candidate = observe(world, existing=True)
    after = snapshot(2, [])
    activate(world, after, 1)
    original = world.registry.records.transact

    def concurrent(project, expected, puts, deletes=None, **kwargs):
        if any(key.startswith("REVIEW_SUPERSESSION#") for key in puts):
            activate(world, snapshot(3, [metric()]), 2)
        return original(project, expected, puts, deletes, **kwargs)

    monkeypatch.setattr(world.registry.records, "transact", concurrent)
    with pytest.raises(ExpansionConflict):
        world.lifecycle.ensure_current("p")
    case = world.registry.review("p", candidate.case_id)
    assert case.state == "open"
    assert superseded_case(world.registry, case) is None


def test_concurrent_context_update_invalidates_the_supersession_transaction(world, monkeypatch):
    before = snapshot(1, [metric()])
    activate(world, before)
    candidate = observe(world, existing=True)
    after = snapshot(2, [])
    activate(world, after, 1)
    original = world.registry.records.transact
    context_key = "DECISION_CONTEXT#" + candidate.case_id

    def concurrent(project, expected, puts, deletes=None, **kwargs):
        if any(key.startswith("REVIEW_SUPERSESSION#") for key in puts):
            context = world.registry.records.get(project, context_key)
            original(
                project,
                {context_key: context.revision},
                {context_key: {"need": {"affected": ["metric:another"]}}},
            )
        return original(project, expected, puts, deletes, **kwargs)

    monkeypatch.setattr(world.registry.records, "transact", concurrent)
    with pytest.raises(ExpansionConflict):
        world.lifecycle.ensure_current("p")
    assert world.registry.review("p", candidate.case_id).state == "open"
    assert world.registry.records.page("p", "REVIEW_SUPERSESSION_HISTORY#")[0] == []


def analysed(world, version, *, proposal=False, receipt=True, runs=None):
    """Version `version` as its analysis made it; `receipt`: the run's readings kept."""
    run = f"analysis-{version}"
    value = metric()
    if proposal:
        value = value.model_copy(
            update={
                "proposed": value.model_copy(update={"aggregation": "count"}),
                "proposed_by": run,
            }
        )
    made = snapshot(version, [value]).model_copy(
        update={"analysis_runs": runs or [f"analysis-{n}" for n in range(1, version + 1)]}
    )
    if receipt:
        keep_readings(world.registry.records, made, run)
    return made


def analysis_candidate(world, version=1, *, source_kind="analysis", source_id="source"):
    return world.registry.observe(
        "p",
        MetricAdd(
            table="db.things",
            name="count_a",
            definition=MetricDefinition(label="count_a", aggregation="count"),
        ),
        source_kind=source_kind,
        source_id=source_id,
        content_version=str(version),
        locator="metric:db.things.count_a",
        extractor="structured-analysis",
        run_id=f"analysis-{version}",
        knowledge_version=version,
    )


def test_analysis_receipt_supersedes_case_and_retains_immutable_candidates(world):
    before = analysed(world, 1, proposal=True)
    activate(world, before, origin="analysis-1")
    candidate = analysis_candidate(world)
    contents = world.registry.candidate("p", candidate.id).model_dump()
    supports = world.registry.supports("p", candidate.id)[0]
    after = analysed(world, 2)
    activate(world, after, 1, origin="analysis-2")

    report = world.lifecycle.ensure_current("p")
    case = world.registry.review("p", candidate.case_id)
    receipt = superseded_case(world.registry, case)
    assert report["cases"] == 1
    assert receipt["reason"] == "analysis_replaced"
    assert receipt["analysis_run"] == "analysis-2"
    assert receipt["analysis_version"] == 2
    assert receipt["evidence"].startswith("METRIC_READING#")
    assert receipt["evidence_kind"] == "metric_reading"
    assert world.registry.candidate("p", candidate.id).model_dump() == contents
    assert world.registry.supports("p", candidate.id)[0] == supports
    assert world.lifecycle.ensure_current("p") == report
    with pytest.raises(CandidateNotApplicable) as refused:
        prepare(world, candidate, after)
    assert refused.value.issues == [{"code": "superseded", "reference": candidate.case_id}]


@pytest.mark.parametrize("kind", ["person", "document", "conversation", "asset"])
def test_an_analysis_receipt_preserves_cases_with_other_supports(world, kind):
    activate(world, analysed(world, 1, proposal=True), origin="analysis-1")
    candidate = analysis_candidate(world)
    shared = analysis_candidate(world, source_kind=kind, source_id="someone")
    assert shared.id == candidate.id
    activate(world, analysed(world, 2), 1, origin="analysis-2")
    assert world.lifecycle.ensure_current("p")["cases"] == 0
    assert world.registry.review("p", candidate.case_id).state == "open"


def test_an_analysis_receipt_preserves_an_explicit_prepared_decision(world):
    before = analysed(world, 1, proposal=True)
    activate(world, before, origin="analysis-1")
    candidate = analysis_candidate(world)
    prepare(world, candidate, before)
    activate(world, analysed(world, 2), 1, origin="analysis-2")
    assert world.lifecycle.ensure_current("p")["cases"] == 0
    assert world.registry.review("p", candidate.case_id).state == "prepared"


def test_confirmed_proposal_and_unread_table_keep_their_review(world):
    before = analysed(world, 1, proposal=True)
    activate(world, before, origin="analysis-1")
    candidate = analysis_candidate(world)
    # Another source published; this table's failed/held reading remains unchanged.
    after = snapshot(2, before.metrics).model_copy(
        update={"analysis_runs": ["analysis-1", "other-source"]}
    )
    activate(world, after, 1, origin="other-source")
    assert world.lifecycle.ensure_current("p")["cases"] == 0
    assert world.registry.review("p", candidate.case_id).state == "open"


def test_newer_analysis_reopens_same_candidate_after_automatic_supersession(world):
    activate(world, analysed(world, 1, proposal=True), origin="analysis-1")
    candidate = analysis_candidate(world)
    activate(world, analysed(world, 2), 1, origin="analysis-2")
    world.lifecycle.ensure_current("p")
    closed = world.registry.review("p", candidate.case_id)
    # Replaying its old registration does not revive the obsolete alternative.
    assert analysis_candidate(world).id == candidate.id
    assert world.registry.review("p", candidate.case_id).state == "resolved"

    activate(world, analysed(world, 3, proposal=True), 2, origin="analysis-3")
    revived = analysis_candidate(world, 3)
    case = world.registry.review("p", candidate.case_id)
    assert revived.id == candidate.id
    assert revived.semantic_revision == candidate.semantic_revision + 1
    assert (case.state, case.revision) == ("open", closed.revision + 1)
    assert superseded_case(world.registry, case) is None
    assert len(world.registry.records.page("p", "REVIEW_SUPERSESSION_HISTORY#")[0]) == 1


def test_support_added_while_reconciling_prevents_automatic_supersession(world, monkeypatch):
    activate(world, analysed(world, 1, proposal=True), origin="analysis-1")
    candidate = analysis_candidate(world)
    activate(world, analysed(world, 2), 1, origin="analysis-2")
    original = world.registry.records.transact
    added = False

    def concurrent(project, expected, puts, deletes=None, **kwargs):
        nonlocal added
        if not added and any(key.startswith("REVIEW_SUPERSESSION#") for key in puts):
            added = True
            analysis_candidate(world, source_kind="person", source_id="alice")
        return original(project, expected, puts, deletes, **kwargs)

    monkeypatch.setattr(world.registry.records, "transact", concurrent)
    with pytest.raises(ExpansionConflict):
        world.lifecycle.ensure_current("p")
    assert world.registry.review("p", candidate.case_id).state == "open"
    assert world.lifecycle.ensure_current("p")["cases"] == 0


def legacy_receipt(world, version):
    world.registry.observe_raw(
        "p",
        source_kind="analysis",
        source_id="source",
        content_version=str(version),
        locator="metric:db.things.count_a",
        extractor="structured-analysis:registration-v1",
        run_id=f"analysis-{version}",
        knowledge_version=version,
        scope={"table": "db.things"},
        kind="metric",
        target="count_a",
        references=[],
        payload={
            "classification": {"disposition": "observation"},
            "change": MetricAdd(
                table="db.things",
                name="count_a",
                definition=MetricDefinition(
                    label="count_a", aggregation="count_distinct", target_column="id"
                ),
            ).model_dump(mode="json"),
        },
    )


def test_legacy_published_receipt_reconciles_previously_completed_version(world):
    activate(world, analysed(world, 1, proposal=True, receipt=False), origin="analysis-1")
    candidate = analysis_candidate(world)
    activate(world, analysed(world, 2, receipt=False), 1, origin="analysis-2")
    legacy_receipt(world, 2)
    # A previous release finished target-removal reconciliation for this same version.
    key = JOBS + f"{2:012d}"
    world.registry.records.transact(
        "p", {key: None}, {key: {"state": "complete", "cases": 0, "changes": 0}}
    )
    assert world.lifecycle.ensure_current("p")["cases"] == 1
    receipt = superseded_case(world.registry, world.registry.review("p", candidate.case_id))
    assert receipt["analysis_version"] == 2
    assert receipt["evidence"].startswith("OBSERVATION#")


def test_missing_legacy_receipt_does_not_infer_analysis_success(world):
    activate(world, analysed(world, 1, proposal=True, receipt=False), origin="analysis-1")
    candidate = analysis_candidate(world)
    activate(world, analysed(world, 2, receipt=False), 1, origin="analysis-2")
    assert world.lifecycle.ensure_current("p")["cases"] == 0
    assert world.registry.review("p", candidate.case_id).state == "open"


def test_never_activated_analysis_cannot_supply_legacy_retirement_evidence(world):
    activate(world, analysed(world, 1, proposal=True, receipt=False), origin="analysis-1")
    candidate = analysis_candidate(world)
    value = analysed(world, 2, receipt=False)
    key = "snapshots/2"
    world.artifacts.put_json(key, value.model_dump_json())
    unactivated = world.knowledge.get("p", 1).model_copy(
        update={"version": 2, "origin": "analysis-2", "snapshot_key": key, "base_version": 1}
    )
    world.knowledge.claim(unactivated)
    legacy_receipt(world, 2)
    activate(world, analysed(world, 3, receipt=False), 1, origin="analysis-3")
    assert world.lifecycle.ensure_current("p")["cases"] == 0
    assert world.registry.review("p", candidate.case_id).state == "open"


def test_receipt_older_than_a_candidate_does_not_retire_that_candidate(world):
    activate(world, analysed(world, 1), origin="analysis-1")
    candidate = analysis_candidate(world, 2)
    assert world.lifecycle.ensure_current("p")["cases"] == 0
    assert world.registry.review("p", candidate.case_id).state == "open"


def test_a_reanalysis_making_no_version_closes_the_case_by_its_readings(world):
    # A case opened by an earlier analysis whose proposal the knowledge no longer holds.
    activate(world, analysed(world, 1, receipt=False), origin="analysis-1")
    candidate = analysis_candidate(world)
    assert world.lifecycle.ensure_current("p")["cases"] == 0
    # The next run reads every metric as published: no version, but its readings kept,
    # the epoch advanced, so the finished reconciliation is done again.
    keep_readings(world.registry.records, analysed(world, 1, receipt=False), "analysis-2")
    assert world.knowledge.active("p").version == 1
    assert world.lifecycle.ensure_current("p")["cases"] == 1
    receipt = superseded_case(world.registry, world.registry.review("p", candidate.case_id))
    assert (receipt["analysis_run"], receipt["analysis_version"]) == ("analysis-2", 1)
    assert world.lifecycle.ensure_current("p")["cases"] == 1


def test_readings_of_another_definition_another_lineage_or_a_proposal_close_nothing(world):
    from core.knowledge.edit import computation

    activate(world, analysed(world, 1, receipt=False), origin="analysis-1")
    candidate = analysis_candidate(world)
    held = analysed(world, 1, receipt=False)
    # Read against a definition a person has since changed.
    edited = held.model_copy(
        update={"metrics": [held.metrics[0].model_copy(update={"target_column": "other"})]}
    )
    keep_readings(world.registry.records, edited, "analysis-2", version=1)
    assert world.lifecycle.ensure_current("p")["cases"] == 0
    # Read against a candidate never activated.
    keep_readings(world.registry.records, held, "analysis-3", version=7)
    assert world.lifecycle.ensure_current("p")["cases"] == 0
    # A reading that proposed what the knowledge does not hold (a reading after it
    # still unwritten, or a person's decision).
    proposing = held.metrics[0].model_copy(
        update={"proposed": held.metrics[0].model_copy(update={"aggregation": "sum"})}
    )
    keep_readings(
        world.registry.records,
        held.model_copy(update={"metrics": [proposing]}),
        "analysis-4",
        version=1,
    )
    assert computation(proposing.proposed) != computation(held.metrics[0])
    assert world.lifecycle.ensure_current("p")["cases"] == 0
    assert world.registry.review("p", candidate.case_id).state == "open"


def test_a_reconciliation_of_the_release_before_is_current_until_readings_arrive(world):
    activate(world, analysed(world, 1, receipt=False), origin="analysis-1")
    key = JOBS + f"{1:012d}"
    finished = {
        "state": "complete",
        "policy": "analysis-lifecycle-v1",
        "cases": 0,
        "changes": 0,
        "version": 1,
    }
    world.registry.records.transact("p", {key: None}, {key: finished})
    assert world.lifecycle.ensure_current("p") == finished
    keep_readings(world.registry.records, analysed(world, 1, receipt=False), "analysis-2")
    report = world.lifecycle.ensure_current("p")
    assert report["readings_epoch"] == 1 and report["state"] == "complete"


def test_a_filtered_declined_definition_does_not_hide_a_live_different_proposal(world):
    from core.analysis.interpret import Filter
    from core.knowledge.edit import computation

    before = analysed(world, 1, proposal=True)
    declined = computation(
        metric().model_copy(update={"filters": [Filter(column="id", op="!=", value="0")]})
    )
    before = before.model_copy(
        update={"metrics": [before.metrics[0].model_copy(update={"declined": [declined]})]}
    )
    activate(world, before, origin="analysis-1")
    candidate = analysis_candidate(world)
    assert world.lifecycle.ensure_current("p")["cases"] == 0
    assert world.registry.review("p", candidate.case_id).state == "open"


def test_many_automatic_alternatives_share_one_guarded_supersession(world):
    activate(world, analysed(world, 1, proposal=True), origin="analysis-1")
    candidates = [
        world.registry.observe(
            "p",
            MetricAdd(
                table="db.things",
                name="count_a",
                definition=MetricDefinition(
                    label="count_a", aggregation="count", target_column=f"alternative_{n}"
                ),
            ),
            source_kind="analysis",
            source_id="source",
            content_version="1",
            locator=f"alternative:{n}",
            extractor="test",
            run_id="analysis-1",
            knowledge_version=1,
        )
        for n in range(30)
    ]
    activate(world, analysed(world, 2), 1, origin="analysis-2")
    assert world.lifecycle.ensure_current("p")["cases"] == 1
    case = world.registry.review("p", candidates[0].case_id)
    assert case.candidates == 30 and case.state == "resolved"
    assert all(world.registry.candidate("p", c.id) == c for c in candidates)


def test_stale_analysis_observation_cannot_refresh_basis_or_register(world):
    activate(world, analysed(world, 1, proposal=True), origin="analysis-1")
    candidate = analysis_candidate(world)
    activate(world, analysed(world, 2), 1, origin="analysis-2")
    world.lifecycle.ensure_current("p")
    before = world.registry.candidate("p", candidate.id)
    with pytest.raises(ExpansionConflict):
        world.registry.refresh_basis("p", candidate.id, "changed", expected_knowledge_version=1)
    assert world.registry.candidate("p", candidate.id) == before
    with pytest.raises(ExpansionConflict):
        world.registry.observe(
            "p",
            MetricAdd(
                table="db.things",
                name="count_a",
                definition=MetricDefinition(label="count_a", aggregation="count"),
            ),
            source_kind="analysis",
            source_id="source",
            content_version="1",
            locator="metric:db.things.count_a",
            extractor="structured-analysis",
            run_id="analysis-1",
            knowledge_version=1,
            expected_knowledge_version=1,
        )
    assert world.registry.candidate("p", candidate.id) == before


def test_stale_receipt_retry_checks_active_version_even_when_already_observed(world):
    activate(world, analysed(world, 1), origin="analysis-1")
    options = {
        "source_kind": "analysis",
        "source_id": "source",
        "content_version": "1",
        "locator": "receipt",
        "extractor": "test",
        "run_id": "analysis-1",
        "knowledge_version": 1,
        "kind": "metric",
        "target": "count_a",
        "references": [],
        "payload": {},
        "expected_knowledge_version": 1,
    }
    first = world.registry.observe_raw("p", **options)
    activate(world, analysed(world, 2), 1, origin="analysis-2")
    with pytest.raises(ExpansionConflict):
        world.registry.observe_raw("p", **options)
    observations, _ = world.registry.records.page("p", "OBSERVATION#")
    assert len(observations) == 1 and observations[0].data["observation"]["id"] == first.id


@pytest.mark.parametrize("accepted", [False, True])
def test_person_settling_legacy_proposal_is_not_attributed_to_an_analysis(world, accepted):
    from core.knowledge.edit import computation

    before = analysed(world, 1, proposal=True, receipt=False)
    activate(world, before, origin="analysis-1")
    candidate = analysis_candidate(world)
    proposed = before.metrics[0].proposed
    settled = (
        proposed
        if accepted
        else before.metrics[0].model_copy(
            update={
                "proposed": None,
                "proposed_by": None,
                "declined": [computation(proposed)],
            }
        )
    )
    after = snapshot(2, [settled]).model_copy(update={"analysis_runs": ["analysis-1"]})
    activate(world, after, 1, origin="change:user-decision")
    assert world.lifecycle.ensure_current("p")["cases"] == 0
    assert superseded_case(world.registry, world.registry.review("p", candidate.case_id)) is None


def many_review_cases(world, count=3):
    before = analysed(world, 1, proposal=True, receipt=False)
    after = analysed(world, 2, receipt=False)
    before_metrics, after_metrics = [], []
    for index in range(count):
        identity = {"id": f"db.things.count_{index}", "name": f"count_{index}"}
        before_metrics.append(before.metrics[0].model_copy(update=identity))
        after_metrics.append(after.metrics[0].model_copy(update=identity))
    before = before.model_copy(update={"metrics": before_metrics})
    after = after.model_copy(update={"metrics": after_metrics})
    keep_readings(world.registry.records, after, "analysis-2")
    activate(world, before, origin="analysis-1")
    candidates = [
        world.registry.observe(
            "p",
            MetricAdd(
                table=value.table,
                name=value.name,
                definition=MetricDefinition(label=value.name, aggregation="count"),
            ),
            source_kind="analysis",
            source_id="source",
            content_version="1",
            locator=value.id,
            extractor="test",
            run_id="analysis-1",
            knowledge_version=1,
        )
        for value in before_metrics
    ]
    activate(world, after, 1, origin="analysis-2")
    return before, after, sorted(candidates, key=lambda candidate: candidate.case_id)


def test_bounded_reads_resume_and_count_targeted_case_cleanup_once(world, monkeypatch):
    import application.knowledge.review_lifecycle as lifecycle

    monkeypatch.setattr(lifecycle, "READ_CASE_LIMIT", 1)
    _, after, candidates = many_review_cases(world)
    first = world.lifecycle.ensure_current("p")
    assert (first["state"], first["cases"]) == ("pending", 1)
    # A stale tab may try a case the list cursor has not reached. The write itself
    # checks that case and cannot adopt an obsolete automatic definition.
    assert world.registry.review("p", candidates[-1].case_id).state == "open"
    with pytest.raises(CandidateNotApplicable):
        prepare(world, candidates[-1], after)
    assert world.registry.records.page("p", "DECISION#")[0] == []
    second = world.lifecycle.ensure_current("p")
    assert (second["state"], second["cases"]) == ("pending", 2)
    final = world.lifecycle.ensure_current("p")
    assert (final["state"], final["cases"]) == ("complete", 3)
    assert len(world.registry.records.page("p", "REVIEW_SUPERSESSION_HISTORY#")[0]) == 3
    assert world.lifecycle.ensure_current("p") == final


def test_publication_finishes_reconciliation_without_the_read_limit(world, monkeypatch):
    import application.knowledge.review_lifecycle as lifecycle

    monkeypatch.setattr(lifecycle, "READ_CASE_LIMIT", 1)
    before, after, _ = many_review_cases(world)
    report = world.lifecycle(before, after)
    assert (report["state"], report["cases"]) == ("complete", 3)


def test_interrupted_case_write_resumes_before_the_cursor_without_duplicate_history(
    world, monkeypatch
):
    import application.knowledge.review_lifecycle as lifecycle

    monkeypatch.setattr(lifecycle, "READ_CASE_LIMIT", 1)
    many_review_cases(world)
    original = world.lifecycle._supersede_case

    def interrupted(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("interrupted after case")

    monkeypatch.setattr(world.lifecycle, "_supersede_case", interrupted)
    with pytest.raises(RuntimeError, match="interrupted after case"):
        world.lifecycle.ensure_current("p")
    monkeypatch.setattr(world.lifecycle, "_supersede_case", original)
    reports = [world.lifecycle.ensure_current("p") for _ in range(3)]
    assert [report["cases"] for report in reports] == [1, 2, 3]
    assert reports[-1]["state"] == "complete"
    assert len(world.registry.records.page("p", "REVIEW_SUPERSESSION_HISTORY#")[0]) == 3


@pytest.mark.parametrize(
    ("later_origin", "superseded"),
    [("translate:analysis-2", True), ("change:manual", False), ("analysis-3", False)],
)
def test_legacy_equal_candidate_requires_unchanged_computation_since_its_analysis(
    world, later_origin, superseded
):
    activate(world, analysed(world, 1, proposal=True, receipt=False), origin="analysis-1")
    earlier = analysis_candidate(world)
    after = analysed(world, 2, receipt=False)
    activate(world, after, 1, origin="analysis-2")
    world.registry.observe(
        "p",
        MetricAdd(
            table="db.things",
            name="count_a",
            definition=MetricDefinition(
                label="Different words", aggregation="count_distinct", target_column="id"
            ),
        ),
        source_kind="analysis",
        source_id="source",
        content_version="2",
        locator="metric:db.things.count_a",
        extractor="structured-analysis",
        run_id="analysis-2",
        knowledge_version=2,
    )
    translated = snapshot(3, after.metrics).model_copy(
        update={"analysis_runs": after.analysis_runs}
    )
    activate(world, translated, 2, origin=later_origin)
    assert world.lifecycle.ensure_current("p")["cases"] == int(superseded)
    case = world.registry.review("p", earlier.case_id)
    assert case.state == ("resolved" if superseded else "open")


def test_missing_ancestry_cannot_prove_a_legacy_observation_was_published(world):
    activate(world, analysed(world, 1, proposal=True, receipt=False), origin="analysis-1")
    candidate = analysis_candidate(world)
    activate(world, analysed(world, 2, receipt=False), 1, origin="analysis-2")
    legacy_receipt(world, 2)
    translated = analysed(world, 3, receipt=False).model_copy(
        update={"analysis_runs": ["analysis-2"]}
    )
    activate(world, translated, 2, origin="translate:analysis-2")
    # The historical version metadata is unavailable: no proof through this gap.
    world.knowledge._versions.pop(("p", 2))
    with pytest.raises(LookupError, match="Review basis version 2 is unavailable"):
        world.lifecycle.ensure_current("p")
    assert world.registry.review("p", candidate.case_id).state == "open"


def test_an_old_attempt_cannot_overwrite_a_newer_reconciliation_cursor(world, monkeypatch):
    import application.knowledge.review_lifecycle as lifecycle

    monkeypatch.setattr(lifecycle, "READ_CASE_LIMIT", 1)
    many_review_cases(world)
    first = world.lifecycle.ensure_current("p")
    second = world.lifecycle.ensure_current("p")
    assert first["case_cursor"] != second["case_cursor"]
    key = JOBS + f"{2:012d}"
    with pytest.raises(ExpansionConflict, match="Another worker"):
        world.lifecycle._report("p", key, first)
    assert world.registry.records.get("p", key).data == second
    final = world.lifecycle.ensure_current("p")
    assert (final["state"], final["cases"]) == ("complete", 3)
