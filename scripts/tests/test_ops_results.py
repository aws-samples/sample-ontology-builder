"""An operator's long run invoked asynchronously: the worker keeps its result (or what it
raised) under ops-results/, and knoria_ops polls for it; a synchronous response held ten
minutes open was lost with the worker done (2026-10-06)."""

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from application.artifacts import InMemoryArtifactStore

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
try:
    import knoria_ops
finally:
    sys.path.pop(0)


@pytest.fixture
def store(monkeypatch):
    from knoria_worker import operator_worker

    kept = InMemoryArtifactStore()
    monkeypatch.setattr(operator_worker, "S3ArtifactStore", lambda bucket: kept)
    monkeypatch.setattr(
        operator_worker, "get_settings", lambda: SimpleNamespace(artifact_bucket="b")
    )
    monkeypatch.setitem(operator_worker.ACTIONS, "echo", lambda: lambda event: {"got": event})
    return kept


def test_a_result_asked_for_is_kept_under_ops_results(store):
    from knoria_worker import operator_worker

    done = operator_worker.handler({"action": "echo", "a": 1, "result_key": "ops-results/x"}, None)
    assert done == {"got": {"a": 1}}
    assert json.loads(store.get_json("ops-results/x")) == done


def test_what_the_worker_raised_is_kept_not_raised(store, monkeypatch):
    from knoria_worker import operator_worker

    def failed(event):
        raise ValueError("operator run failed")

    monkeypatch.setitem(operator_worker.ACTIONS, "echo", lambda: failed)
    done = operator_worker.handler({"action": "echo", "result_key": "ops-results/y"}, None)
    assert done["raised"] and "operator run failed" in done["failed"]
    assert json.loads(store.get_json("ops-results/y")) == done


def test_a_result_is_kept_under_ops_results_alone(store):
    from knoria_worker import operator_worker

    with pytest.raises(ValueError, match="ops-results/"):
        operator_worker.handler({"action": "echo", "result_key": "projects/p/x.json"}, None)


def test_without_a_result_key_the_worker_raises_as_before(store):
    from knoria_worker import operator_worker

    with pytest.raises(ValueError, match="unknown operator action"):
        operator_worker.handler({"action": "nothing"}, None)


class Polled:
    """Our artifact store: the result there after `after` polls."""

    def __init__(self, result, after=2):
        self.result, self.after, self.asked, self.deleted = result, after, [], []

    def get_json(self, key):
        self.asked.append(key)
        if len(self.asked) <= self.after:
            from application.artifacts import ArtifactNotFound

            raise ArtifactNotFound(key)
        return json.dumps(self.result)

    def delete(self, key):
        self.deleted.append(key)


class Lambdas:
    """The worker's function: its configuration (its bucket), and what was invoked."""

    def __init__(self):
        self.invoked = []

    def get_function_configuration(self, FunctionName):
        return {"Environment": {"Variables": {"KNORIA_ARTIFACT_BUCKET": "worker-bucket"}}}

    def invoke(self, **call):
        self.invoked.append(call)


@pytest.fixture
def lambdas(monkeypatch):
    # No Settings stubbed, no KNORIA_ variable set: an operator's command may invoke
    # before load_deployed_settings (2026-10-06: evaluate failed building Settings).
    for name in [n for n in os.environ if n.startswith("KNORIA_")]:
        monkeypatch.delenv(name)
    from application.settings import get_settings

    get_settings.cache_clear()
    client = Lambdas()
    monkeypatch.setattr(knoria_ops.boto3, "client", lambda service, **_: client)
    monkeypatch.setattr(knoria_ops.time, "sleep", lambda seconds: None)
    return client.invoked


def polled(monkeypatch, store):
    def opened(bucket):
        assert bucket == "worker-bucket"  # where the invoked function keeps its result
        return store

    monkeypatch.setattr("adapters.persistence.artifacts.S3ArtifactStore", opened)


def test_an_async_invocation_is_polled_for_its_result_then_cleared(monkeypatch, lambdas):
    store = Polled({"report": 1})
    polled(monkeypatch, store)
    assert knoria_ops.invoke_async("worker", {"action": "evaluate"}) == {"report": 1}
    (call,) = lambdas
    sent = json.loads(call["Payload"])
    assert call["InvocationType"] == "Event"
    assert sent["result_key"].startswith("ops-results/") and sent["action"] == "evaluate"
    assert store.asked == [sent["result_key"]] * 3 and store.deleted == [sent["result_key"]]


def test_an_async_run_that_raised_exits_as_a_synchronous_one(monkeypatch, lambdas):
    polled(monkeypatch, Polled({"failed": "ValueError: no", "raised": True}, after=0))
    with pytest.raises(SystemExit, match="ValueError: no"):
        knoria_ops.invoke_async("worker", {"action": "evaluate"})


def test_a_payload_too_large_to_queue_is_invoked_synchronously(monkeypatch, lambdas):
    monkeypatch.setattr(knoria_ops, "invoke", lambda function, payload: {"sync": True})
    big = {"action": "replay", "cases": ["x" * 1000] * 300}
    assert knoria_ops.invoke_async("worker", big) == {"sync": True}
    assert lambdas == []


def test_copy_batches_are_sized_by_the_throughput_measured(monkeypatch):
    gib = 1024**3
    manifest = [{"bucket": "s", "key": f"k{i}", "size": gib // 4, "etag": "e"} for i in range(40)]
    sizes = []
    clock = {"now": 0.0}

    def copied(worker, payload):
        objects = payload["objects"]
        sizes.append(sum(o["size"] for o in objects))
        clock["now"] += sizes[-1] / (10 * 1024**2)  # 10 MiB/s
        return {"objects": [{**o, "outcome": "copied"} for o in objects]}

    monkeypatch.setattr(knoria_ops, "invoke_async", copied)
    monkeypatch.setattr(knoria_ops.time, "monotonic", lambda: clock["now"])
    args = SimpleNamespace(workers=1, batch_seconds=60.0, batch_objects=1000, log=None)
    assert knoria_ops._copy_run("worker", {}, manifest, args) == 0
    # The first a gigabyte; then 10 MiB/s for 60 s: two quarter-gigabyte objects a batch.
    assert sizes[0] == gib and set(sizes[1:]) == {gib // 2}
    assert sum(sizes) == 10 * gib


def test_a_copy_batch_holds_batch_objects_at_most(monkeypatch):
    """Small objects: the throughput in bytes would put thousands in a batch, each one
    requests of its own, past the async payload (2026-10-06: a median of 3 MB)."""
    manifest = [{"bucket": "s", "key": f"k{i}", "size": 1000, "etag": "e"} for i in range(25)]
    counts = []

    def copied(worker, payload):
        counts.append(len(payload["objects"]))
        return {"objects": [{**o, "outcome": "copied"} for o in payload["objects"]]}

    monkeypatch.setattr(knoria_ops, "invoke_async", copied)
    args = SimpleNamespace(workers=1, batch_seconds=240.0, batch_objects=10, log=None)
    assert knoria_ops._copy_run("worker", {}, manifest, args) == 0
    assert counts == [10, 10, 5]


def test_evaluate_invokes_in_a_clean_environment(monkeypatch, lambdas, tmp_path):
    """The command as an operator runs it: nothing loaded before the invocation."""
    report = {"cases": [], "matched": 0, "scored": 0, "knowledge_version": 1, "key": "k"}
    polled(monkeypatch, Polled(report, after=0))
    monkeypatch.setattr(knoria_ops, "deployed_function", lambda prefix: prefix)
    cases = tmp_path / "cases.jsonl"
    cases.write_text(json.dumps({"id": "c1", "question": "q", "gold_sql": "SELECT 1"}) + "\n")
    out = tmp_path / "report.json"
    monkeypatch.setattr(
        sys, "argv", ["knoria_ops.py", "evaluate", "p", str(cases), "--out", str(out)]
    )
    knoria_ops.main()
    (call,) = lambdas
    assert call["InvocationType"] == "Event" and out.exists()
    assert call["FunctionName"] == "OperatorWorker"


def test_a_differing_table_is_said_by_index_with_each_side_s_state():
    source = {
        "a": {"d=1": 5, "d=2": 3},
        "b": {"failed": "ScanStopped: scan cap 5 GB"},
        "c": {"": 1},
    }
    copy = {"a": {"d=1": 5, "d=2": 4, "d=3": 1}, "b": {"": 9}, "c": {"": 1}}
    names = ["a", "b", "c"]
    assert knoria_ops.count_differences(source, copy, names, ["a", "b"]) == [
        "t01: source 2 partitions, copy 3 partitions; partitions on one side 1, "
        "counted apart 1, rows +2",
        "t02: source failed (its reason in --out), copy 1 partitions",
    ]


def test_a_table_failed_on_both_sides_alike_is_unverified_not_equal():
    stopped = {"failed": "stopped at the scan cap"}
    source = {"a": {"": 1}, "b": stopped, "c": {"d=1": 2}}
    copy = {"a": {"": 1}, "b": dict(stopped), "c": {"d=1": 3}}
    assert knoria_ops.differing(source, copy) == ["b", "c"]
