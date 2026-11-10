import copy
import hashlib
import json
import sys
import threading
import time
from concurrent.futures import Future
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import run_answer_role_batch as batch


class Remote:
    def __init__(self):
        self.reads, self.writes = [], []

    def get(self, *args):
        self.reads.append(("get", args))
        return "read"

    def list(self, *args):
        self.reads.append(("list", args))
        return []

    def get_json(self, key):
        self.reads.append(("get_json", key))
        return "remote"

    def pending_by(self, *args):
        self.reads.append(("pending_by", args))
        return []

    def put(self, *args):
        self.writes.append(("put", args))
        raise AssertionError("remote write")

    put_json = delete = activate = put


class Local:
    def __init__(self):
        self.writes = []

    def put(self, *args):
        self.writes.append(args)


@dataclass
class Runner:
    questions: object
    changes: object
    artifacts: object
    knowledge: object
    sources: object
    verified: object
    model_client: object
    query_factory: object
    scoped_query: object = None
    model_id: str = "global.anthropic.claude-sonnet-5-5"
    definitions: object = None
    evidence: object = None
    translate: object = None
    scopes: object = None
    project_open: object = lambda project: True
    start_part: object = lambda question: None
    version: int | None = None
    operational: bool = True
    membership_writes: bool = False


def deployed():
    return Runner(
        *(Remote() for _ in range(6)),
        model_client=lambda: None,
        query_factory=lambda *args: None,
        definitions=lambda project: ["definition"],
        evidence=lambda *args: ["evidence"],
        translate=lambda *args: "head",
        scopes=lambda *args: "scope",
    )


def test_deployed_write_ports_are_replaced_or_unreachable_and_read_inputs_are_kept():
    old = deployed()
    questions, changes = Local(), Local()
    version = SimpleNamespace(project_id="p", version=7, snapshot_key="snapshot")
    new, overlay = batch.isolate_runner(old, version, "pinned", "actor", questions, changes)
    new.questions.put("question")
    new.changes.put("change")
    assert questions.writes and changes.writes
    assert overlay.get_json("snapshot") == "pinned" and not old.artifacts.reads
    assert overlay.get_json("document") == "remote"
    overlay.put_json("document", "local")
    assert overlay.get_json("document") == "local"
    overlay.delete("document")
    from application.artifacts import ArtifactNotFound

    with pytest.raises(ArtifactNotFound):
        overlay.get_json("document")
    for target, method in [
        (new.sources, "put"),
        (new.verified, "put"),
        (new.knowledge, "activate"),
    ]:
        with pytest.raises(RuntimeError, match="write_disabled"):
            getattr(target, method)("blocked")
    assert new.sources.get("p", "source") == "read"
    assert new.verified.list("p") == []
    assert all(
        not getattr(old, name).writes
        for name in ("questions", "changes", "artifacts", "knowledge", "sources", "verified")
    )
    for field in (
        "model_client",
        "query_factory",
        "definitions",
        "evidence",
        "translate",
        "scopes",
    ):
        assert getattr(new, field) is getattr(old, field)
    assert new.start_part is None and new.operational is False and new.version == 7
    assert new.knowledge.get("p", 7) is version
    with pytest.raises(RuntimeError):
        new.knowledge.get("p", 8)
    with pytest.raises(RuntimeError):
        new.knowledge.active("another")


def test_pending_terms_are_copied_locally_without_changing_the_remote_items():
    old = deployed()
    original = SimpleNamespace(changes=["term"])
    original.model_copy = lambda **kwargs: copy.deepcopy(original)
    old.changes.pending_by = lambda *args: [original]
    changes = Local()
    batch.isolate_runner(
        old,
        SimpleNamespace(project_id="p", version=1, snapshot_key="s"),
        "{}",
        "actor",
        Local(),
        changes,
    )
    copied = changes.writes[0][0]
    assert copied is not original
    copied.changes.append("local only")
    assert original.changes == ["term"] and old.changes.writes == []


def test_route_span_must_match_final_source_sql_and_version():
    answer = {"source": "source", "sql": "sql", "knowledge_version": 7}
    event = {
        "kind": "answer.columns",
        "status": "completed",
        "producer": "ontop",
        "analysis_status": "unsupported",
        "reason": "computed_group",
        "source_sha256": hashlib.sha256(b"source").hexdigest(),
        "sql_sha256": hashlib.sha256(b"sql").hexdigest(),
        "knowledge_version": 7,
    }
    got = batch.route_evidence(answer, [{"spans": [event]}], "candidate")
    assert got["status"] == "unsupported" and got["reason"] == "computed_group"
    other = {**event, "analysis_status": "invalid", "reason": "projection_mismatch"}
    assert (
        batch.route_evidence(answer, [{"spans": [event, other]}], "candidate")["status"]
        == "invalid"
    )
    assert (
        batch.route_evidence({**answer, "sql": "new"}, [{"spans": [event]}], "candidate")["status"]
        == "invalid"
    )


def test_recount_requires_a_unique_complete_role_preservation_chain():
    def digest(value):
        return hashlib.sha256(value.encode()).hexdigest()

    answer = {"source": "source", "sql": "new", "knowledge_version": 7}
    base = {
        "status": "completed",
        "producer": "ontop",
        "source_sha256": digest("source"),
        "knowledge_version": 7,
    }
    decision = {
        **base,
        "kind": "answer.columns",
        "analysis_status": "supported",
        "sql_sha256": digest("old"),
        "reason": "",
    }
    edge = {
        **base,
        "kind": "answer.columns.recount",
        "old_sql_sha256": digest("old"),
        "new_sql_sha256": digest("new"),
        "columns_preserved": True,
        "schema_preserved": True,
        "reason": "date_literals_shifted",
    }
    report = batch.route_evidence(answer, [{"spans": [decision, edge]}], "candidate")
    assert report["status"] == "supported" and report["recount_steps"] == 1
    assert report["original_sql_sha256"] == digest("old")
    for field, value in (
        ("columns_preserved", False),
        ("schema_preserved", False),
        ("knowledge_version", 6),
        ("source_sha256", digest("other")),
        ("reason", "not_a_proof"),
        ("status", "failed"),
    ):
        changed = {**edge, field: value}
        assert (
            batch.route_evidence(answer, [{"spans": [decision, changed]}], "candidate")["status"]
            == "invalid"
        )
    branch = {**edge, "new_sql_sha256": digest("branch")}
    assert (
        batch.route_evidence(answer, [{"spans": [decision, edge, branch]}], "candidate")["status"]
        == "invalid"
    )
    cycle = {**edge, "old_sql_sha256": digest("new"), "new_sql_sha256": digest("old")}
    assert (
        batch.route_evidence(answer, [{"spans": [decision, edge, cycle]}], "candidate")["status"]
        == "invalid"
    )
    middle = {**edge, "new_sql_sha256": digest("middle")}
    tail = {**edge, "old_sql_sha256": digest("middle")}
    assert (
        batch.route_evidence(answer, [{"spans": [decision, middle, tail]}], "candidate")[
            "recount_steps"
        ]
        == 2
    )


def test_default_cli_checks_pins_without_constructing_a_live_runner(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(batch, "validate_execution", lambda _: ({}, {}))
    monkeypatch.setattr(batch, "run_suite", lambda *args: pytest.fail("live run"))
    assert batch.main(["--manifest", "unused", "--out", str(tmp_path / "new")]) == 0
    assert json.loads(capsys.readouterr().out)["executed"] is False
    assert not (tmp_path / "new").exists()


def test_existing_output_blocks_execution_before_live_import_or_calls(tmp_path, monkeypatch):
    monkeypatch.setattr(batch, "validate_execution", lambda _: ({}, {}))
    monkeypatch.setattr(batch, "run_suite", lambda *args: pytest.fail("live run"))
    with pytest.raises(ValueError, match="already_exists"):
        batch.main(["--manifest", "unused", "--out", str(tmp_path), "--execute"])


@pytest.mark.parametrize("fail", [False, True])
@pytest.mark.parametrize("membership_writes", [False, True])
def test_suite_runs_once_per_question_with_local_storage_and_no_automatic_retry(
    tmp_path, monkeypatch, fail, membership_writes
):
    from adapters.execution import deployed_runner
    from adapters.persistence import repository
    from adapters.warehouse import analysis
    from application.questions.conversation_state import history_of
    from core.query.answer import Answer

    calls = []
    conversations = []
    old = deployed()
    old.membership_writes = membership_writes

    def run(self, event):
        calls.append(event)
        assert self.questions._membership_writes is membership_writes
        if fail:
            raise RuntimeError("synthetic failure")
        q = self.questions.get(event["project_id"], event["question_id"])
        conversations.append(q.conversation_id)
        assert history_of(self.questions.in_conversation(q.project_id, q.conversation_id), q) == []
        self.questions.put(
            q.model_copy(
                update={
                    "status": "answered",
                    "answer": Answer(
                        question=q.question,
                        status="answered",
                        knowledge_version=1,
                        message="An earlier independent answer",
                    ),
                }
            )
        )
        return {"status": "answered"}

    monkeypatch.setattr(Runner, "run", run, raising=False)
    monkeypatch.setattr(deployed_runner, "deployed_runner", lambda *args, **kwargs: old)
    monkeypatch.setattr(repository, "DynamoProjectRepository", lambda _: Remote())
    monkeypatch.setattr(analysis, "capped_query", lambda _: lambda *args, **kwargs: None)

    def pin(name, value):
        path = tmp_path / name
        path.write_text(value)
        return {"path": str(path), "sha256": batch.sha256(path)}

    version = {
        "project_id": "p",
        "version": 1,
        "created_at": "2026-01-01T00:00:00Z",
        "origin": "fixture",
        "applied": "approved",
        "snapshot_key": "snapshot",
        "ontology_key": "ontology",
        "mapping_key": "mapping",
        "tables": 1,
        "joins": 0,
        "metrics": 1,
        "valid_metrics": 1,
    }
    suite = {
        "name": "synthetic",
        "project_id": "p",
        "asked_by": "actor",
        "count": 2,
        "knowledge_version": pin("version.json", json.dumps(version)),
        "snapshot": pin("snapshot.json", "{}"),
        "questions": pin("questions.txt", "q1\nq2\n"),
        "scan_bytes": 1000,
        "model_micros": 1000000,
    }
    settings = SimpleNamespace(
        table_name="table",
        question_scan_limit_bytes=1000,
        scope_engine=False,
        llm_model_id=old.model_id,
    )
    manifest = {
        "candidate_sha256": "candidate",
        "budget": {
            "question_seconds": 900,
            "scan_bytes": 1000,
            "model_micros": 1000000,
        },
    }
    control = batch.make_control(settings, manifest, time.monotonic() + 1800)
    result = batch.run_suite(
        suite,
        settings,
        manifest,
        tmp_path / "output",
        control,
    )
    assert len(calls) == (1 if fail else 2)
    assert result["complete"] is (not fail)
    assert result["completed"] == (0 if fail else 2)
    assert old.questions.writes == old.artifacts.writes == old.changes.writes == []
    assert all(conversations) and len(set(conversations)) == len(conversations)


def test_one_global_budget_reserves_across_multiple_question_contexts():
    from application.knowledge.evaluation_control import BudgetExhausted

    settings = SimpleNamespace(
        llm_model_id="global.anthropic.claude-sonnet-5-5", question_scan_limit_bytes=1000
    )
    control = batch.make_control(
        settings,
        {
            "budget": {
                "scan_bytes": 1000,
                "model_micros": 1000000,
            }
        },
        time.monotonic() + 1800,
    )
    request = {"modelId": settings.llm_model_id, "inferenceConfig": {"maxTokens": 20000}}
    first = control.reserve_model(request)
    assert control.run.model_reserved_micros == first[0]
    control.run.max_model_micros = first[0]
    with pytest.raises(BudgetExhausted):
        control.reserve_model(request)
    assert control.run.model_reserved_micros == first[0]
    control.finish_model(first, None)
    assert control.run.model_reserved_micros == 0
    assert control.run.model_unknown_micros == first[0]


@pytest.mark.parametrize("scoped", [False, True])
def test_query_polling_keeps_both_question_lease_and_budget_cancellation(scoped):
    from application.analysis.analysis import Stop

    flags = {"question": False, "budget": False}
    question = Stop("real-project", "real-question", lambda: flags["question"])
    budget = Stop("budget-project", "budget", lambda: flags["budget"])
    seen = []

    def original(source, consume_or_policy, cap=None, /, *, stop=None):
        seen.append(stop)
        return lambda sql: stop.requested()

    class Control:
        def factory(self, factory):
            def wrapped(source, consume, cap=None, /, *, stop=None):
                return factory(source, consume, cap, stop=budget)

            return wrapped

        scoped = factory

    factory = (batch.bounded_scoped if scoped else batch.bounded_factory)(Control(), original)
    query = factory("source", "policy" if scoped else lambda _: None, 100, stop=question)
    assert not query("sql")
    assert (seen[0].project_id, seen[0].question_id) == ("real-project", "real-question")
    flags["question"] = True
    assert query("sql")
    flags["question"], flags["budget"] = False, True
    assert query("sql")
    assert batch.bounded_scoped(Control(), None) is None


def test_main_interruption_cancels_before_waiting_for_workers(tmp_path, monkeypatch):
    stop = threading.Event()
    paused = []
    control = SimpleNamespace(
        _lock=threading.RLock(),
        run=SimpleNamespace(cancel_requested=False),
        pause=lambda: paused.append(True),
    )
    futures = []

    class Executor:
        def __init__(self, **kwargs):
            pass

        def submit(self, *args):
            future = Future()
            futures.append(future)
            return future

        def shutdown(self, *, wait, cancel_futures):
            assert stop.is_set() and control.run.cancel_requested and paused
            assert wait and cancel_futures and all(future.cancelled() for future in futures)

    def interrupted(_):
        raise KeyboardInterrupt()

    monkeypatch.setattr(batch, "ThreadPoolExecutor", Executor)
    monkeypatch.setattr(batch, "as_completed", interrupted)
    result, was_interrupted = batch.execute_suites(
        None,
        {
            "max_parallel_suites": 2,
            "suites": [{"name": "a"}, {"name": "b"}],
        },
        tmp_path,
        control,
        stop,
    )
    assert was_interrupted and all(not suite["complete"] for suite in result)
    assert batch.LocalBudgetStore(stop).stopped(SimpleNamespace(cancel_requested=False))


def execution_fixture(tmp_path, monkeypatch):
    def pin(name, value):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value)
        return {"path": str(path), "sha256": batch.sha256(path)}

    questions = [f"question {i:02d}" for i in range(58)]
    expected = [{"q": question, "expect": "answer", "gold": 30} for question in questions]
    before = pin("synthetic/old.json", json.dumps(expected))
    after = pin("synthetic/new.json", json.dumps(expected))
    old_checker = pin("baseline.py", "# frozen checker")
    question_file = pin("synthetic/questions.txt", "\n".join(questions))
    plan = {
        "total_questions": 58,
        "baseline_checker_sha256": old_checker["sha256"],
        "input_pins": [{"kind": "expected", "backup": before["path"], "sha256": before["sha256"]}],
        "cases": [
            {
                "suite": "synthetic",
                "index": i,
                "question_sha256": hashlib.sha256(question.encode()).hexdigest(),
            }
            for i, question in enumerate(questions)
        ],
        "suites": [
            {
                "name": "synthetic",
                "project_id": "p",
                "count": 58,
                "fixture_sha256": after["sha256"],
                "questions": question_file["path"],
                "reference_base": str(tmp_path),
            }
        ],
    }
    version = pin("version.json", '{"project_id":"p","version":1}')
    manifest = {
        "schema_version": 1,
        "candidate_sha256": "candidate",
        "expected_account": "123456789012",
        "plan": pin("plan.json", json.dumps(plan)),
        "settings": pin("settings.json", "{}"),
        "checkers": {"old": old_checker, "new": pin("new.py", "# new")},
        "suites": [
            {
                "name": "synthetic",
                "project_id": "p",
                "count": 58,
                "questions": question_file,
                "expected": after,
                "baseline_expected": before,
                "knowledge_version": version,
                "snapshot": version,
                "reference_base": str(tmp_path),
            }
        ],
        "budget": {
            "model_micros": 12000000,
            "scan_bytes": 20 * 1024**3,
            "wall_seconds": 1800,
            "question_seconds": 900,
        },
        "max_parallel_suites": 2,
    }
    path = tmp_path / "execution.json"
    path.write_text(json.dumps(manifest))
    monkeypatch.setattr(batch, "source_digest", lambda _: "candidate")
    return path, manifest, plan


def test_all_question_hashes_are_checked_before_any_provider_call(tmp_path, monkeypatch):
    path, manifest, plan = execution_fixture(tmp_path, monkeypatch)
    batch.validate_execution(path)
    plan["cases"][0]["question_sha256"] = "changed"
    plan_path = Path(manifest["plan"]["path"])
    plan_path.write_text(json.dumps(plan))
    manifest["plan"]["sha256"] = batch.sha256(plan_path)
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="question_order_or_hash"):
        batch.validate_execution(path)


def test_root_authorized_budget_and_parallelism_cannot_be_exceeded(tmp_path, monkeypatch):
    path, manifest, _ = execution_fixture(tmp_path, monkeypatch)
    manifest["budget"]["model_micros"] += 1
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="budget"):
        batch.validate_execution(path)


def test_boolean_is_not_a_valid_time_or_parallelism_limit(tmp_path, monkeypatch):
    path, manifest, _ = execution_fixture(tmp_path, monkeypatch)
    manifest["max_parallel_suites"] = True
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="integer_execution_limits"):
        batch.validate_execution(path)


def test_existing_profile_account_must_match_capture_without_printing_ids(monkeypatch, capsys):
    import boto3

    from adapters.models import bedrock

    monkeypatch.setenv("AWS_PROFILE", "synthetic")
    dropped = []
    monkeypatch.setattr(bedrock, "drop_foreign_key", lambda: dropped.append(True))
    monkeypatch.setattr(
        boto3,
        "client",
        lambda service: SimpleNamespace(get_caller_identity=lambda: {"Account": "123456789012"}),
    )
    batch.check_account("123456789012")
    with pytest.raises(ValueError, match="account_mismatch"):
        batch.check_account("000000000000")
    assert dropped == [True, True]
    assert capsys.readouterr().out == ""
