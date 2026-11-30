"""A reader-only release cannot introduce membership through execution or storage."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import boto3
import pytest
from moto import mock_aws
from pydantic import ValidationError

from adapters.persistence.question_store import DynamoQuestionRepository
from application.artifacts import InMemoryArtifactStore
from application.knowledge.identifier_migration import IdentifierMigrations
from application.knowledge.identifier_verification import BenchmarkCase
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository
from application.projects.source_store import InMemorySourceRepository
from application.questions.membership_writes import (
    MembershipWritesDisabled,
    admit_spec,
    admit_write,
    representations,
    writer,
)
from application.questions.pins import Pins
from application.questions.question_runner import QuestionRunner
from application.questions.question_store import (
    InMemoryQuestionRepository,
    PendingCalculation,
    QuestionChanged,
)
from application.settings import Settings
from core.knowledge.model import KnowledgeSnapshot
from core.query.answer import Answer, PlanCrash
from core.query.engines import ReplayEngine, SpecRequest
from core.query.spec import QuerySpec
from packages.application.tests.test_answer_membership_scope import membership_question

AT = datetime(2026, 11, 9, tzinfo=UTC)
MARKERS = ["membership.event_time", "membership.invalid", "membership.unsupported"]


def question(*, membership=True):
    found = membership_question().model_copy(update={"conversation_id": ""}, deep=True)
    if not membership:
        found.answer.spec = QuerySpec(answerable=True)
        found.answer.read = None
    return found


@pytest.fixture(params=["memory", "inline", "artifact"])
def world(request, monkeypatch):
    artifacts = InMemoryArtifactStore()
    if request.param == "memory":
        yield SimpleNamespace(
            store=InMemoryQuestionRepository(), artifacts=artifacts, large=False, native=None
        )
        return
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    with mock_aws():
        native = boto3.resource("dynamodb").create_table(
            TableName="membership-admission",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": name, "AttributeType": "S"} for name in ("PK", "SK")
            ],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
        )
        yield SimpleNamespace(
            store=DynamoQuestionRepository("membership-admission", artifacts),
            artifacts=artifacts,
            large=request.param == "artifact",
            native=native,
        )


def sized(world, found):
    if world.large:
        found.answer.rows = [["x" * 200_000], ["y" * 200_000]]
    return found


def seed(world, found):
    world.store._membership_writes = True
    world.store.put(sized(world, found))
    world.store._membership_writes = False
    return found


def test_new_membership_is_blocked_before_any_body_or_record_write(world):
    found = sized(world, question())
    with pytest.raises(MembershipWritesDisabled):
        world.store.put(found)
    assert world.store.get(found.project_id, found.id) is None
    assert world.artifacts._items == {}


@pytest.mark.parametrize("marker", MARKERS)
def test_refusal_markers_are_new_semantics_even_without_a_membership_field(world, marker):
    found = question(membership=False)
    found.answer.spec = QuerySpec(answerable=False, unsupported=marker)
    with pytest.raises(MembershipWritesDisabled):
        world.store.put(found)
    assert world.store.get(found.project_id, found.id) is None


def test_unchanged_membership_survives_metadata_updates_after_writes_are_disabled(world):
    original = seed(world, question())
    held = world.store.get(original.project_id, original.id)
    held.error = "status metadata"
    world.store.put(held)
    read = world.store.get(original.project_id, original.id)
    assert read.error == "status metadata"
    assert read.answer.spec == original.answer.spec
    assert read.answer.read == original.answer.read


@pytest.mark.parametrize("change", ["member", "measure", "remove_member", "remove_read"])
def test_disabled_updates_cannot_change_or_erase_the_existing_operation(world, change):
    original = seed(world, question())
    held = world.store.get(original.project_id, original.id)
    before = representations(held)
    if change == "member":
        held.answer.spec.dimensions[0].membership.entity.table = "another"
    elif change == "measure":
        held.answer.spec.measures[0].column = "another"
    elif change == "remove_member":
        held.answer.spec.dimensions[0].membership = None
    else:
        held.answer.read = None
    with pytest.raises(MembershipWritesDisabled):
        world.store.put(held)
    assert representations(world.store.get(original.project_id, original.id)) == before


def test_original_and_read_objects_do_not_alias_the_stored_previous_spec(world):
    original = question(membership=False)
    world.store.put(original)
    original.answer.spec = question().answer.spec
    assert not representations(world.store.get(original.project_id, original.id))
    with pytest.raises(MembershipWritesDisabled):
        world.store.put(original)
    seed(world, question().at_rev(original.rev))
    readers = [
        world.store.get(original.project_id, original.id),
        world.store.list(original.project_id, 10)[0],
    ]
    if world.native is None:
        readers.extend(world.store.in_conversation(original.project_id, ""))
    for read in readers:
        before = representations(world.store.get(original.project_id, original.id))
        read.answer.spec.dimensions[0].membership.entity.table = "changed"
        assert representations(world.store.get(original.project_id, original.id)) == before
        with pytest.raises(MembershipWritesDisabled):
            world.store.put(read)


def test_member_cannot_be_moved_from_a_preview_into_a_new_answer_while_off(world):
    full = question()
    pending = PendingCalculation(
        id="preview",
        revision=1,
        created_at=AT,
        expires_at=AT + timedelta(minutes=1),
        run_token="lease",
        answer=full.answer,
    )
    full = full.model_copy(
        update={"answer": None, "pending_calculation": pending, "status": "running"}
    )
    # This fixture is deliberately small: the preview, not a public answer, is stored.
    world.store._membership_writes = True
    world.store.put(full)
    world.store._membership_writes = False
    moved = world.store.get(full.project_id, full.id)
    moved.answer = moved.pending_calculation.answer
    moved.pending_calculation = None
    with pytest.raises(MembershipWritesDisabled):
        world.store.put(moved)
    stopped = world.store.get(full.project_id, full.id)
    stopped.cancel_requested = True
    stopped.pending_calculation = None
    world.store.put(stopped)
    assert world.store.get(full.project_id, full.id).cancel_requested


def test_terminal_cancellation_discards_the_whole_result_without_reinterpreting_it(world):
    original = seed(world, question())
    stopped = world.store.get(original.project_id, original.id)
    stopped.status = "cancelled"
    stopped.answer = Answer(question=stopped.question, status="cancelled", knowledge_version=1)
    world.store.put(stopped)
    assert world.store.get(original.project_id, original.id).answer.spec is None


# Dynamo's conditional write is the independent second fence: the Dynamo worlds only.
@pytest.mark.parametrize("world", ["inline", "artifact"], indirect=True)
def test_a_lost_private_marker_cannot_overwrite_a_persisted_membership_item(world):
    original = seed(world, question())
    stripped = question(membership=False).at_rev(original.rev)
    with pytest.raises(QuestionChanged):
        world.store.put(stripped)
    assert representations(world.store.get(original.project_id, original.id))


# A Dynamo request count: the Dynamo worlds only.
@pytest.mark.parametrize("world", ["inline", "artifact"], indirect=True)
def test_ordinary_dynamo_writes_do_not_add_a_read_request(world, monkeypatch):
    ordinary = question(membership=False)
    monkeypatch.setattr(world.store, "get", lambda *_: pytest.fail("ordinary write read"))
    world.store.put(ordinary)
    ordinary.error = "metadata"
    world.store.put(ordinary)


def test_large_rows_and_opaque_data_are_not_traversed_by_membership_admission():
    class Rows(list):
        def __iter__(self):
            pytest.fail("result cells are not executable specs")

    found = question(membership=False)
    found.answer.rows = Rows([["membership"]])
    found.answer.coverage = {"spec": {"membership": "ordinary customer data"}}
    assert representations(found) == {}
    admit_write(found)


def test_private_plan_crash_specs_are_also_part_of_stored_questions():
    found = question(membership=False)
    found.answer.plan_crash = PlanCrash(spec_hash="x", spec=question().answer.spec, error="example")
    with pytest.raises(MembershipWritesDisabled):
        admit_write(found)


@pytest.mark.parametrize("marker", [None, *MARKERS])
def test_replay_and_other_engines_are_checked_before_the_compiler_or_sql(marker, monkeypatch):
    spec = (
        question().answer.spec
        if marker is None
        else QuerySpec(answerable=False, unsupported=marker)
    )
    engine = ReplayEngine(spec)
    request = SpecRequest("count", None, AT.date())
    with pytest.raises(MembershipWritesDisabled):
        writer(engine, enabled=False).author(request)
    assert writer(engine, enabled=True).author(request).spec == spec

    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=AT,
        analysis_runs=[],
        tables=[],
        joins=[],
        metrics=[],
        code_domains=[],
        concepts=[],
    )
    runner = QuestionRunner(
        InMemoryQuestionRepository(),
        InMemoryKnowledgeRepository(),
        InMemoryArtifactStore(),
        InMemorySourceRepository(),
        "test",
        model_client=lambda: None,
        query_factory=lambda *_: pytest.fail("disabled membership reached SQL"),
    )
    with pytest.raises(MembershipWritesDisabled):
        runner.ask("p", "count", snapshot, engine=engine, pins=Pins(today=AT.date()), later=())


@pytest.mark.parametrize("bad", ["true", "True", "yes", "on", " 1 ", "", 2, 1.0])
def test_settings_reject_other_boolean_spellings_for_the_write_protocol(bad):
    with pytest.raises(ValidationError, match="exactly 0 or 1"):
        Settings(auth_mode="dev", membership_writes=bad)


def test_membership_model_writer_requires_explicit_write_activation(monkeypatch):
    # Not activated by a developer's own environment (a deploy worktree's local.env sets it).
    monkeypatch.delenv("KNORIA_MEMBERSHIP_WRITES", raising=False)
    with pytest.raises(ValidationError, match="requires KNORIA_MEMBERSHIP_WRITES"):
        Settings(auth_mode="dev", spec_engine="llm_membership")
    assert Settings(
        auth_mode="dev", spec_engine="llm_membership", membership_writes="1"
    ).membership_writes


@pytest.mark.parametrize("marker", [None, *MARKERS])
def test_identifier_verification_rejects_new_specs_before_lease_sql_or_artifact_write(marker):
    spec = (
        question().answer.spec
        if marker is None
        else QuerySpec(answerable=False, unsupported=marker)
    )
    cases = [BenchmarkCase(id="case", title="case", spec=spec)]
    migrations = IdentifierMigrations(None, None, None, None, None)
    with pytest.raises(MembershipWritesDisabled):
        migrations.verify(
            "project",
            "migration",
            cases,
            "operator",
            lambda *_: pytest.fail("disabled case ran SQL"),
            max_scan_bytes=1,
        )
    admit_spec(spec, enabled=True)


@pytest.mark.parametrize("enabled", [False, True])
def test_steward_measurement_is_rejected_before_scope_snapshot_or_sql(monkeypatch, enabled):
    from core.knowledge.steward import MeasureInput

    spec = question().answer.spec
    request = MeasureInput(measures=spec.measures, dimensions=spec.dimensions)
    runner = QuestionRunner(
        InMemoryQuestionRepository(),
        InMemoryKnowledgeRepository(),
        InMemoryArtifactStore(),
        InMemorySourceRepository(),
        "test",
        membership_writes=enabled,
        model_client=lambda: None,
        query_factory=lambda *_: pytest.fail("disabled measurement reached SQL"),
    )
    monkeypatch.setattr(runner, "snapshot", lambda *_: pytest.fail("measurement reached source"))
    with pytest.raises(MembershipWritesDisabled):
        runner.measure("p", "operator", request)


@pytest.mark.parametrize("enabled", [False, True])
def test_ordinary_steward_measurement_still_compiles_and_executes(monkeypatch, enabled):
    from core.analysis.athena import QueryResult
    from core.knowledge.steward import MeasureInput
    from packages.core.tests.test_steward import CHURNED, SNAPSHOT

    statements = []

    def execute(table, sql):
        statements.append((table, sql))
        return QueryResult(["m0"], [["0"]], 0)

    runner = QuestionRunner(
        InMemoryQuestionRepository(),
        InMemoryKnowledgeRepository(),
        InMemoryArtifactStore(),
        InMemorySourceRepository(),
        "test",
        membership_writes=enabled,
        model_client=lambda: None,
        query_factory=lambda *_: pytest.fail("the SQL port is supplied directly"),
    )
    monkeypatch.setattr(runner, "snapshot", lambda *_: SNAPSHOT.model_copy(deep=True))
    monkeypatch.setattr(runner, "sql_runner", lambda *_: execute)
    result = runner.measure("p", "operator", MeasureInput.model_validate(CHURNED))
    assert len(statements) == 1
    assert "CHURN" in statements[0][1] and "expt_yn" in statements[0][1]
    assert (result.columns, result.rows) == (["이탈"], [["0"]])
