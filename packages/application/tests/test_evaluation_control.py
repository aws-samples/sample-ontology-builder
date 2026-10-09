from datetime import UTC, datetime

import pytest

from application.artifacts import InMemoryArtifactStore
from application.knowledge.evaluation_control import (
    BudgetExhausted,
    EvaluationControl,
    PauseEvaluation,
    PrivateArtifacts,
)
from application.knowledge.evaluation_models import EvaluationRun
from application.knowledge.evaluation_store import InMemoryEvaluationRepository
from core.analysis.athena import QueryResult


def running(budget=10):
    store = InMemoryEvaluationRepository()
    run = EvaluationRun(
        id="r",
        project_id="p",
        requested_by="editor",
        created_at=datetime.now(UTC),
        base_version=1,
        model_id="test",
        candidate_model_id="test",
        cases=[],
        today=datetime.now(UTC).date(),
        max_scan_bytes=budget,
    )
    store.create_run(run)
    store.claim_run("p", "r")
    return store, store.get_run("p", "r")


def test_every_query_uses_remaining_budget_and_no_query_starts_after_exhaustion():
    store, run = running()
    control = EvaluationControl(store, run, lambda: 900, lambda _: True)
    caps = []

    def query(_source, consume, cap, *, stop):
        caps.append(cap)

        def read(_sql):
            assert not stop.requested()
            amount = 6 if len(caps) == 1 else 4
            consume(amount)
            return QueryResult(["n"], [["1"]], amount)

        return read

    read = control.factory(query)(None, lambda _: None)
    read("SELECT 1")
    read("SELECT 2")
    with pytest.raises(BudgetExhausted):
        read("SELECT 3")
    assert caps == [10, 4]
    assert store.get_run("p", "r").scanned_bytes == 10
    assert store.get_run("p", "r").reserved_bytes == 0


def test_a_cutoff_prevents_new_model_and_query_calls_without_recording_a_failed_case():
    store, run = running()
    control = EvaluationControl(store, run, lambda: 40, lambda _: True)
    with pytest.raises(PauseEvaluation):
        control.client(lambda: pytest.fail("model must not be called"))().converse()
    assert store.get_run("p", "r").results == []
    assert store.get_run("p", "r").scanned_bytes == 0


def test_unknown_query_usage_survives_as_a_reservation_instead_of_refunding_the_budget():
    store, run = running()
    control = EvaluationControl(store, run, lambda: 900, lambda _: True)

    def factory(*_args, **_kwargs):
        def fail(_sql):
            raise OSError("connection lost")

        return fail

    with pytest.raises(OSError):
        control.factory(factory)(None, lambda _: None)("SELECT 1")
    assert store.get_run("p", "r").unknown_bytes == 10
    with pytest.raises(BudgetExhausted):
        control.factory(factory)(None, lambda _: None)("SELECT 1")


def test_pinning_can_write_only_a_private_cache_and_never_an_operational_artifact():
    source = InMemoryArtifactStore()
    source.put_json("projects/p/knowledge/newest.json", "old")
    private = PrivateArtifacts(source)
    private.put_json("projects/p/knowledge/newest.json", "measured")
    assert private.get_json("projects/p/knowledge/newest.json") == "measured"
    assert source.get_json("projects/p/knowledge/newest.json") == "old"
    with pytest.raises(RuntimeError):
        private.put_json("projects/p/knowledge/v2/snapshot.json", "changed")
    with pytest.raises(RuntimeError):
        private.delete("projects/p/knowledge/newest.json")
