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


def test_queries_run_together_holding_the_lock_only_to_reserve_and_settle_the_budget():
    """The run lock held across a query made every query of an evaluation
    wait for the one before it. Two now run at once, their caps within what is left; a
    third that would start with less than it gets once they settle waits for them."""
    import threading

    store, run = running(budget=100)
    run.runtime["scan_limit_bytes"] = 40
    control = EvaluationControl(store, run, lambda: 900, lambda _: True)
    both = threading.Barrier(2, timeout=5)
    caps: list[int] = []
    guard = threading.Lock()

    def query(_source, consume, cap, *, stop):
        with guard:
            caps.append(cap)

        def read(sql):
            if sql != "SELECT 3":
                both.wait()  # breaks if the two cannot run at the same time
            consume(30)
            return QueryResult(["n"], [["1"]], 30)

        return read

    read = control.factory(query)(None, lambda _: None)
    errors: list[BaseException] = []

    def run_one(sql):
        try:
            read(sql)
        except BaseException as error:
            errors.append(error)

    threads = [threading.Thread(target=run_one, args=(f"SELECT {i}",)) for i in (1, 2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert errors == [] and sorted(caps) == [40, 40]
    # 40 left: the third's cap is all of it, never more than is left.
    read("SELECT 3")
    assert caps[-1] == 40
    saved = store.get_run("p", "r")
    assert (saved.scanned_bytes, saved.reserved_bytes) == (90, 0)


def test_a_query_with_less_room_than_it_would_get_waits_for_the_running_one_to_settle():
    import threading

    store, run = running(budget=50)
    run.runtime["scan_limit_bytes"] = 40
    control = EvaluationControl(store, run, lambda: 900, lambda _: True)
    started, release = threading.Event(), threading.Event()
    caps: list[int] = []

    def query(_source, consume, cap, *, stop):
        caps.append(cap)

        def read(sql):
            if sql == "SELECT 1":
                started.set()
                release.wait(5)
            return QueryResult(["n"], [["1"]], 5)

        return read

    read = control.factory(query)(None, lambda _: None)
    first = threading.Thread(target=read, args=("SELECT 1",))
    first.start()
    started.wait(5)
    second = threading.Thread(target=read, args=("SELECT 2",))
    second.start()
    second.join(0.3)
    # 10 free beside the first's 40: the second waits rather than start with 10.
    assert second.is_alive() and caps == [40]
    release.set()
    first.join(5)
    second.join(5)
    # The first settled at 5 scanned: 45 left, the second's cap the query's 40.
    assert caps == [40, 40]
    assert store.get_run("p", "r").reserved_bytes == 0


def test_a_run_handed_on_mid_query_settles_what_it_reserved_before_any_query_waits():
    """Paused at its deadline with a query reserved, the invocation before never settled
    it: claimed again, the reservation is said unknown and a query starts at once, never
    waiting for room the ended query holds (eval-20261129041215)."""
    from application.knowledge.evaluation_runner import settle_handed_on

    store, run = running()
    run.reserved_bytes, run.model_reserved_micros = 7, 30
    assert settle_handed_on(run)
    assert (run.reserved_bytes, run.unknown_bytes) == (0, 7)
    assert (run.model_reserved_micros, run.model_unknown_micros) == (0, 30)
    control = EvaluationControl(store, run, lambda: 900, lambda _: True)
    caps = []

    def build(cap, _stop):
        caps.append(cap)
        return lambda _sql: QueryResult(columns=[], rows=[], scanned_bytes=1)

    control._query(build, "SELECT 1", None)
    assert caps == [3]
    assert not settle_handed_on(run)
