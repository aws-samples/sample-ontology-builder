"""Mapping preparation overlaps authoring without changing the question or SQL."""

from concurrent.futures import Future, ThreadPoolExecutor
from copy import deepcopy
from datetime import date
from threading import Barrier, BoundedSemaphore, Event
from types import SimpleNamespace

import duckdb
import pytest

from application.questions import paths
from application.questions import translation_preparation as preparing
from application.questions.ontop_guard import SKIPPED, guarded, ontop_turn, skipping, tripped
from application.questions.question_runner import QuestionRunner
from application.questions.translation import PROTOCOL_VERSION, Translation
from core.query.firewall import EVERYTHING
from core.query.path import PathAnswer
from core.stopping import Cancelled
from packages.application.tests import test_ontop_order as ordering
from packages.application.tests.test_ontop_order import database as database


def ready(project=ordering.WHOLE.project_id, version=ordering.WHOLE.version):
    return {
        "ready": True,
        "project_id": project,
        "version": version,
        "protocol": PROTOCOL_VERSION,
    }


class Model(ordering.Model):
    def __init__(self, before=None):
        super().__init__(ordering.SPARQL)
        self.before = before
        self.requests = []

    def converse(self, **request):
        self.requests.append(deepcopy(request))
        if self.before:
            self.before()
        return super().converse(**request)


def translated(*_):
    return {"sql": ordering.NATIVE, "head": ordering.HEAD}


def run_path(monkeypatch, database: duckdb.DuckDBPyConnection, translate, model=None, **options):
    """Reuse the existing real SQL/firewall fixture with a different backend port."""

    def path(**kwargs):
        return paths.sparql_path(**(kwargs | {"translate": translate}))

    with monkeypatch.context() as patched:
        patched.setattr(ordering, "sparql_path", path)
        return ordering.run_path(database, model=model or Model(), **options)


@pytest.fixture
def pool(monkeypatch):
    executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="test-ontop-prepare")
    monkeypatch.setattr(preparing, "_slots", BoundedSemaphore(4))
    monkeypatch.setattr(preparing, "_pool", executor)
    try:
        yield executor
    finally:
        executor.shutdown(wait=True, cancel_futures=True)


def test_preparation_and_model_authoring_overlap_without_changing_wire_or_sql(
    database, monkeypatch, pool
):
    started, model_entered, confirmed = Event(), Event(), Event()
    prepared, written = [], []
    plain_model = Model()
    plain = run_path(monkeypatch, database, translated, plain_model)

    def prepare(project, version):
        prepared.append((project, version))
        started.set()
        assert model_entered.wait(3), "model authoring did not overlap preparation"
        confirmed.set()
        return ready(project, version)

    def before_model():
        assert started.wait(3), "preparation did not start before model completion"
        model_entered.set()

    def translate(project, version, sparql):
        assert confirmed.is_set(), "translation ran before readiness was confirmed"
        written.append((project, version, sparql))
        return translated()

    model = Model(before_model)
    actual = run_path(monkeypatch, database, Translation(translate, prepare), model)
    assert prepared == [(ordering.WHOLE.project_id, ordering.WHOLE.version)]
    assert written == [(ordering.WHOLE.project_id, ordering.WHOLE.version, ordering.SPARQL)]
    assert model.requests == plain_model.requests
    assert actual[0].model_dump() == plain[0].model_dump()
    assert actual[1:] == plain[1:]  # Submitted/checked/capped SQL and firewall calls.


@pytest.mark.parametrize(
    "update",
    [
        {"project_id": "another-project"},
        {"version": 2},
        {"version": True},
        {"version": 1.0},
        {"version": "1"},
        {"protocol": 2},
        {"protocol": True},
        {"protocol": 1.0},
        {"ready": 1},
        {"ready": False},
    ],
)
def test_readiness_is_for_the_exact_project_version_and_protocol(update):
    future = Future()
    future.set_result(preparing.Prepared(ready() | update, 0.0))
    operation = preparing.Preparation(
        future, ordering.WHOLE.project_id, ordering.WHOLE.version, float("inf")
    )
    assert operation.failure() == "Ontop 502: mapping preparation was not confirmed"


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        # The translator's fixed codes (ontop_translator._prepare_error). 2026-12-03 an
        # overloaded router's timeouts and busy refusals all read "not confirmed".
        ({"code": "ontop.prepare_timeout"}, "Ontop 504: mapping preparation timed out"),
        ({"code": "ontop.prepare_busy"}, "Ontop 503: every Ontop engine was busy"),
        (
            {"code": "ontop.prepare_unavailable"},
            "Ontop 502: mapping preparation was not confirmed",
        ),
        ({"error": "Ontop 503: private body"}, "Ontop 503: mapping preparation was not confirmed"),
        ({}, "Ontop 502: mapping preparation was not confirmed"),
    ],
)
@pytest.mark.parametrize("through_guard", [False, True])
def test_a_preparation_failure_says_the_translators_reason_and_no_body(answer, said, through_guard):
    def prepare(_project, _version):
        code = answer.get("code")
        return {"ready": False, "error": code, **answer} if code else dict(answer)

    backend = Translation(translated, prepare)
    if through_guard:
        backend = guarded(backend)
    assert backend.prepare is not None
    with ontop_turn(ordering.WHOLE.project_id, f"reason-{said}-{through_guard}"):
        future = Future()
        future.set_result(
            preparing.Prepared(
                backend.prepare(ordering.WHOLE.project_id, ordering.WHOLE.version), 0.0
            )
        )
        operation = preparing.Preparation(
            future, ordering.WHOLE.project_id, ordering.WHOLE.version, float("inf")
        )
        assert operation.failure() == said
        assert tripped() is through_guard


@pytest.mark.parametrize("completed_at", [99.0, 101.0])
def test_slow_authoring_cannot_make_a_late_preparation_look_timely(monkeypatch, completed_at):
    monkeypatch.setattr(preparing, "time", SimpleNamespace(monotonic=lambda: 120.0))
    future = Future()
    future.set_result(preparing.Prepared(ready(), completed_at))
    operation = preparing.Preparation(
        future, ordering.WHOLE.project_id, ordering.WHOLE.version, 100.0
    )
    assert operation.failure() == (
        None if completed_at <= 100.0 else "Ontop 504: mapping preparation timed out"
    )


def test_a_model_refusal_does_not_wait_for_running_preparation(database, monkeypatch, pool):
    started, release, finished = Event(), Event(), Event()
    translated_queries = []

    def prepare(project, version):
        started.set()
        assert release.wait(3), "the refused path waited for preparation"
        finished.set()
        return ready(project, version)

    class Refusing(Model):
        def converse(self, **request):
            assert started.wait(3)
            result = super().converse(**request)
            result["output"]["message"]["content"][0]["toolUse"]["input"] = {
                "answerable": False,
                "reason": "이 질문은 데이터 조회가 필요하지 않습니다.",
            }
            return result

    def translate(*args):
        translated_queries.append(args)
        return translated()

    try:
        answer, received, executed, _ = run_path(
            monkeypatch, database, Translation(translate, prepare), Refusing()
        )
        assert answer.status == "not_answerable"
        assert not finished.is_set()
        assert translated_queries == received == executed == []
    finally:
        release.set()


@pytest.mark.parametrize("failure", ["exception", "service_error", "wrong_version"])
def test_failed_preparation_executes_no_sql_and_skips_the_rest_of_its_turn(
    database, monkeypatch, pool, failure
):
    prepare_calls, translate_calls = [], []
    secret = "private-mapping-body-and-credential"

    def prepare(project, version):
        prepare_calls.append((project, version))
        if failure == "exception":
            raise RuntimeError(secret)
        if failure == "service_error":
            return {"error": f"Ontop 503: {secret}"}
        return ready(project, version + 1)

    def translate(*args):
        translate_calls.append(args)
        return translated()

    backend = guarded(Translation(translate, prepare))
    assert isinstance(backend, Translation) and backend.prepare is not None
    model = Model()
    with ontop_turn(ordering.WHOLE.project_id, f"preparation-{failure}"):
        answer, received, executed, _ = run_path(monkeypatch, database, backend, model)
        assert answer.status == "failed"
        assert answer.failure_code == "ontop.preparation_failed"
        assert secret not in answer.message
        assert translate_calls == received == executed == []
        assert tripped()
        never_called = skipping(lambda *_: pytest.fail("a tripped turn asked Ontop again"))
        assert never_called("another question").failure_code == SKIPPED
    assert len(prepare_calls) == model.calls == 1


def test_four_running_preparations_do_not_queue_a_fifth_or_block_plain_translation(
    database, monkeypatch, pool
):
    entered, release = Barrier(5), Event()
    prepared, operations = [], []

    def prepare(project, version):
        prepared.append((project, version))
        entered.wait(timeout=3)
        assert release.wait(3)
        return ready(project, version)

    backend = Translation(translated, prepare)
    try:
        for i in range(4):
            operation = preparing.begin(backend, f"mapping-{i}", i)
            assert operation is not None
            operations.append(operation)
        entered.wait(timeout=3)
        assert preparing.begin(backend, "not-queued", 9) is None
        answer, _, executed, _ = run_path(monkeypatch, database, backend)
        assert answer.status == "answered", answer.message
        assert len(executed) == 1
        assert len(prepared) == 4
    finally:
        release.set()
        for operation in operations:
            operation.future.result(timeout=3)


class PendingPool:
    def __init__(self, future):
        self.future = future
        self.calls = []

    def submit(self, *args):
        self.calls.append(args)
        return self.future


def pending(monkeypatch):
    future = Future()
    assert future.set_running_or_notify_cancel()
    submitted = PendingPool(future)
    monkeypatch.setattr(preparing, "_pool", submitted)
    monkeypatch.setattr(preparing, "_slots", BoundedSemaphore(4))
    return future, submitted


def test_preparation_wait_includes_authoring_time_and_trips_once_at_its_deadline(monkeypatch):
    future, submitted = pending(monkeypatch)
    clock, waits, observed = [10.0], [], []
    monkeypatch.setattr(preparing, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    def waiting(timeout):
        waits.append(timeout)
        clock[0] += timeout
        raise TimeoutError()

    monkeypatch.setattr(future, "result", waiting)
    backend = guarded(Translation(translated, lambda *_: ready()))
    observer = backend.observe_failure

    def observe(error):
        observed.append(error)
        observer(error)

    backend = Translation(backend.translate, backend.prepare, observe)
    with ontop_turn("deadline-project", "deadline-turn"):
        operation = preparing.begin(backend, "deadline-project", 7)
        assert len(submitted.calls) == 1
        # Authoring used all but 1/8 second of the preparation's original budget.
        clock[0] = 10.0 + preparing.PREPARATION_WAIT_S - 0.125
        assert operation.failure() == "Ontop 504: mapping preparation timed out"
        assert waits == [0.125]
        assert operation.failure() == observed[0]
        assert len(observed) == 1 and tripped()
        assert skipping(lambda: PathAnswer(status="answered"))().failure_code == SKIPPED
    future.set_result(preparing.Prepared(ready("deadline-project", 7), clock[0]))


def test_cancellation_while_waiting_is_not_an_ordinary_preparation_failure(monkeypatch):
    future, _ = pending(monkeypatch)
    cancelled, observed = Event(), []

    def waiting(timeout):
        cancelled.set()
        raise TimeoutError()

    monkeypatch.setattr(future, "result", waiting)
    operation = preparing.begin(
        Translation(translated, lambda *_: ready(), observed.append),
        ordering.WHOLE.project_id,
        ordering.WHOLE.version,
    )
    with pytest.raises(Cancelled):
        operation.failure(cancelled.is_set)
    assert observed == []
    future.set_result(preparing.Prepared(ready(), 0.0))


def test_later_runner_passes_its_stop_into_the_preparation_wait(monkeypatch):
    future, _ = pending(monkeypatch)
    cancelled, translated_queries = Event(), []

    def waiting(timeout):
        cancelled.set()
        raise TimeoutError()

    monkeypatch.setattr(future, "result", waiting)

    def translate(*args):
        translated_queries.append(args)
        return translated()

    model = Model()
    runner = QuestionRunner(
        questions=None,
        knowledge=None,
        artifacts=None,
        sources=None,
        model_id="synthetic",
        model_client=lambda: model,
        query_factory=lambda *_: pytest.fail("cancelled preparation executed SQL"),
        translate=Translation(translate, lambda *_: ready()),
        direct=False,
    )
    [path] = runner.later(
        ordering.WHOLE.project_id,
        EVERYTHING,
        today=date(2026, 11, 6),
        stop=SimpleNamespace(requested=cancelled.is_set),
    )
    with pytest.raises(Cancelled):
        path.run("그룹별 합계", ordering.WHOLE, ())
    assert model.calls == 1 and translated_queries == []
    future.set_result(preparing.Prepared(ready(), 0.0))


def test_sparql_metadata_repair_reuses_one_preparation(database, monkeypatch, pool):
    prepared, translated_queries = [], []

    def prepare(project, version):
        prepared.append((project, version))
        return ready(project, version)

    def translate(*args):
        translated_queries.append(args)
        return translated()

    class Repairing(Model):
        def __init__(self):
            super().__init__()
            self.time_axis = "missing"

        def converse(self, **request):
            if self.calls:
                self.time_axis = None
            return super().converse(**request)

    answer, received, executed, _ = run_path(
        monkeypatch,
        database,
        Translation(translate, prepare),
        Repairing(),
        expected_calls=2,
    )
    assert answer.status == "answered", answer.message
    assert len(prepared) == 1 and len(translated_queries) == 2
    assert translated_queries[0] == translated_queries[1]
    assert len(received) == len(executed) == 1


def test_ontop_progress_only_marks_operations_reached(database, monkeypatch):
    from core.query import path_progress

    seen = []
    with path_progress.hearing(seen.append):
        actual = run_path(monkeypatch, database, translated)
    assert actual[0].status == "answered"
    assert seen == ["ontop_write", "ontop_translate", "ontop_run"]

    seen.clear()
    with path_progress.hearing(seen.append):
        refused = run_path(monkeypatch, database, lambda *_: {"error": "private body"})
    assert refused[0].status != "answered"
    assert seen == ["ontop_write", "ontop_translate"]
