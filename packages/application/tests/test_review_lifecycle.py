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
