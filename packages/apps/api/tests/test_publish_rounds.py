"""A publish with too little of its invocation left for another read stops, what it read
kept, and the next round resumes it: no read run twice, none billed twice, the version
published once and as an uninterrupted publish publishes it (a 17-table source's
publish was cut off at 15 minutes in the middle of its scope values)."""

import json
import math
from collections import Counter
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from application.analysis.analysis import Pipeline
from application.analysis.analysis_store import AnalysisRun
from application.analysis.round_reads import (
    ROUND_RESERVE_S,
    RoundPaused,
    RoundReads,
    link_reads_key,
    publish_reads_key,
)
from application.artifacts import ArtifactNotFound, InMemoryArtifactStore
from application.knowledge.metric_readings import MetricReadings
from core.analysis.athena import QueryFailed, QueryResult, ScanStopped

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}


def connected(client, as_user, name):
    project = client.post("/projects", json={"name": name}, headers=as_user("alice")).json()["id"]
    client.post(
        f"/projects/{project}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    )
    return project


def rounds_of(app, source_queries, monkeypatch, live_reads_first_round):
    """Each publish round's event and the SQL it ran; the first round has time for
    `live_reads_first_round` reads, the later ones for every read."""
    pipeline = app.state.analysis_starter._pipeline
    rounds: list[tuple[dict, list[str]]] = []

    def publish(event):
        allowed = {"reads": live_reads_first_round if not rounds else math.inf}

        def remaining_s():
            if allowed["reads"] <= 0:
                return ROUND_RESERVE_S - 1
            allowed["reads"] -= 1
            return math.inf

        before = len(source_queries.sql)
        published = Pipeline.publish(pipeline, event, remaining_s)
        rounds.append((event, source_queries.sql[before:]))
        return published

    monkeypatch.setattr(pipeline, "publish", publish)
    return rounds


def only_run(app, project_id):
    [source] = app.state.sources.list(project_id)
    [run] = app.state.analyses.list(project_id, source.id)
    return run


def test_a_publish_out_of_time_is_resumed_reading_and_billing_each_read_once(
    app, client, as_user, source_queries, monkeypatch
):
    source_queries.result = QueryResult(["n"], [["1"]], 100)
    whole = rounds_of(app, source_queries, monkeypatch, math.inf)
    uninterrupted = only_run(app, connected(client, as_user, "a"))
    [(_, asked)] = whole
    assert len(asked) >= 2  # more reads than the first round below has time for

    resumed = rounds_of(app, source_queries, monkeypatch, 1)
    project = connected(client, as_user, "b")
    run = only_run(app, project)

    assert [e.get("round", 0) for e, _ in resumed] == [0, 1]
    first, second = (sql for _, sql in resumed)
    assert len(first) == 1
    # Nothing the first round read is read again, and together they read what one did.
    assert not set(first) & set(second)
    assert Counter(first + second) == Counter(asked)
    assert run.status == "succeeded" and run.knowledge_version == 1
    assert run.scanned_by_stage == uninterrupted.scanned_by_stage
    assert run.scanned_bytes == uninterrupted.scanned_bytes
    published = app.state.knowledge.list(project)
    assert [v.version for v in published] == [1]
    kept = json.loads(app.state.artifacts.get_json(publish_reads_key(run)))["reads"]
    assert len(kept) == len(asked)


def test_a_round_that_stops_says_continue_and_its_next_number(app, client, as_user, monkeypatch):
    pipeline = app.state.analysis_starter._pipeline
    said = []
    publish = pipeline.publish

    def no_time(event):
        if not said:
            said.append(Pipeline.publish(pipeline, event, lambda: 0.0))
            return said[0]
        return publish(event)

    monkeypatch.setattr(pipeline, "publish", no_time)
    run = only_run(app, connected(client, as_user, "p"))

    assert said == [{"continue": True, "round": 1}]
    assert run.status == "succeeded"


# RoundReads alone: what is kept of a read, and what is asked again.

RUN = AnalysisRun(
    id="analysis-1",
    project_id="project-1",
    source_id="source-1",
    catalog_key="c",
    status="running",
    stage="publish",
    budget_bytes=10,
    table_count=1,
    started_at=datetime(2026, 10, 8, tzinfo=UTC),
)


class Source:
    """The source's reads, each answered by `answer` (a result, or a failure raised)."""

    def __init__(self, answer):
        self.answer = answer
        self.asked: list[tuple[int | None, str]] = []
        self.billed = 0

    def __call__(self, source, consume, cap=None):
        def query(sql):
            self.asked.append((cap, sql))
            if isinstance(self.answer, QueryFailed):
                consume(self.answer.scanned_bytes)
                raise self.answer
            consume(self.answer.scanned_bytes)
            return self.answer

        return query


def billing(source):
    return lambda n: setattr(source, "billed", source.billed + n)


def reads(store, *, resumed, remaining_s=lambda: math.inf):
    return RoundReads(store, publish_reads_key(RUN), resumed=resumed, remaining_s=remaining_s)


def test_a_read_kept_is_answered_again_as_it_was_not_run_nor_billed():
    store = InMemoryArtifactStore()
    source = Source(QueryResult(["a"], [["1"], [None]], 7, types=("bigint",)))
    first = reads(store, resumed=False).factory(source)(None, billing(source), 50)
    answered = first("SELECT 1")

    again = reads(store, resumed=True).factory(source)(None, billing(source), 50)
    assert again("SELECT 1") == answered
    assert (source.asked, source.billed) == ([(50, "SELECT 1")], 7)


def test_a_read_stopped_at_its_cap_is_kept_with_its_bytes_and_raised_again():
    store = InMemoryArtifactStore()
    source = Source(ScanStopped("past its cap", 640))
    with pytest.raises(ScanStopped):
        reads(store, resumed=False).factory(source)(None, billing(source), 64)("SELECT 2")

    with pytest.raises(ScanStopped) as raised:
        reads(store, resumed=True).factory(source)(None, billing(source), 64)("SELECT 2")
    assert raised.value.scanned_bytes == 640
    assert (len(source.asked), source.billed) == (1, 640)


def test_a_read_the_engine_turned_away_for_its_load_is_not_kept_but_read_again():
    store = InMemoryArtifactStore()
    source = Source(QueryFailed("TOO_MANY_REQUESTS", transient=True))
    kept = reads(store, resumed=False)
    with pytest.raises(QueryFailed):
        kept.factory(source)(None, billing(source))("SELECT 3")
    kept.save()

    source.answer = QueryResult([], [], 0)
    reads(store, resumed=True).factory(source)(None, billing(source))("SELECT 3")
    assert len(source.asked) == 2


def test_a_read_within_another_cap_is_another_read():
    store = InMemoryArtifactStore()
    source = Source(QueryResult([], [], 1))
    reads(store, resumed=False).factory(source)(None, billing(source), 10)("SELECT 4")

    reads(store, resumed=True).factory(source)(None, billing(source), 20)("SELECT 4")
    assert source.asked == [(10, "SELECT 4"), (20, "SELECT 4")]


def test_a_first_round_reads_anew_whatever_an_earlier_publish_kept():
    store = InMemoryArtifactStore()
    source = Source(QueryResult([], [], 1))
    reads(store, resumed=False).factory(source)(None, billing(source))("SELECT 5")

    reads(store, resumed=False).factory(source)(None, billing(source))("SELECT 5")
    assert len(source.asked) == 2


def test_no_read_starts_with_less_left_than_the_reserve_and_a_kept_one_needs_no_time():
    store = InMemoryArtifactStore()
    source = Source(QueryResult([], [], 1))
    reads(store, resumed=False).factory(source)(None, billing(source))("SELECT 6")

    short = reads(store, resumed=True, remaining_s=lambda: ROUND_RESERVE_S - 1)
    query = short.factory(source)(None, billing(source))
    query("SELECT 6")  # kept: answered without the source
    with pytest.raises(RoundPaused):
        query("SELECT 7")
    assert source.asked == [(None, "SELECT 6")]


def test_reads_ending_close_together_are_written_together_and_a_stop_writes_them_all():
    store = InMemoryArtifactStore()
    source = Source(QueryResult([], [], 1))
    kept = reads(store, resumed=False)
    query = kept.factory(source)(None, billing(source))
    query("SELECT 8")
    query("SELECT 9")

    def written():
        return [r["sql"] for r in json.loads(store.get_json(publish_reads_key(RUN)))["reads"]]

    assert written() == ["SELECT 8"]
    kept.save()
    assert written() == ["SELECT 8", "SELECT 9"]


def test_reads_written_only_when_a_round_stops_are_not_written_before_it():
    # A link's: its reads hold every dictionary's rows, too large to write every few seconds.
    store = InMemoryArtifactStore()
    source = Source(QueryResult([], [], 1))
    kept = RoundReads(store, link_reads_key(RUN), resumed=False, save_every_s=None)
    query = kept.factory(source)(None, billing(source))
    query("SELECT 10")
    query("SELECT 11")

    with pytest.raises(ArtifactNotFound):
        store.get_json(link_reads_key(RUN))
    kept.save()
    written = json.loads(store.get_json(link_reads_key(RUN)))["reads"]
    assert [r["sql"] for r in written] == ["SELECT 10", "SELECT 11"]


def test_a_stage_budget_read_down_by_kept_reads_starts_its_next_read_within_the_same_cap():
    """What a measuring stage has left (ReadBudget) is read down by each answer's bytes,
    kept or live: resumed, its next read starts within the cap it would have had."""
    from core.knowledge.read_budget import ReadBudget

    def stage(reads_, source):
        budget = ReadBudget(10, lambda cap: reads_.factory(source)(None, billing(source), cap))
        return [budget.run(sql) for sql in ("SELECT a", "SELECT b")]

    store = InMemoryArtifactStore()
    source = Source(QueryResult([], [], 6))
    left = iter([math.inf, 0.0])
    with pytest.raises(RoundPaused):
        stage(reads(store, resumed=False, remaining_s=lambda: next(left)), source)
    stage(reads(store, resumed=True), source)

    assert source.asked == [(10, "SELECT a"), (4, "SELECT b")]
    assert source.billed == 12


def test_the_worker_tells_a_publish_what_is_left_of_its_invocation(monkeypatch):
    from knoria_worker import analysis_worker

    told = []
    stub = SimpleNamespace(publish=lambda event, remaining_s: told.append(remaining_s()) or {})
    monkeypatch.setitem(analysis_worker.ACTIONS, "publish", lambda: stub.publish)
    context = SimpleNamespace(get_remaining_time_in_millis=lambda: 123_000)

    analysis_worker.handler({"action": "publish", "run_id": "r"}, context)
    assert told == [123.0]


def test_definition_pairs_measured_before_a_round_paused_are_resumed_not_measured_again(
    app, client, as_user, monkeypatch
):
    # Each resumed round once compiled every pair measured before it again, and had
    # less time for new reads than the one before (1827, 43, 11, 4, 2): never finished.
    from application.analysis import analysis
    from core.knowledge.definitions import PairRead
    from core.knowledge.model import DefinitionPair

    seen: list[tuple[list[str], bool]] = []

    def paired(snapshot, query_within, budget, *, source_id, done, time_left):
        seen.append((sorted(done), time_left() > 0))
        if not done:
            done["a|b|x"] = (
                DefinitionPair(metrics=("a", "b")),
                PairRead(metrics=("a", "b"), outcome="pair.unmeasurable"),
            )
            raise RoundPaused
        return snapshot, [r for _, r in done.values()]

    monkeypatch.setattr(analysis, "measure_definition_pairs", paired)
    run = only_run(app, connected(client, as_user, "pairs"))

    assert seen == [([], True), (["a|b|x"], True)]
    assert run.status == "succeeded"


def test_relationships_compared_before_a_round_paused_are_resumed_not_compared_again(
    app, client, as_user, monkeypatch
):
    from application.analysis import analysis
    from application.knowledge.knowledge_store import load_snapshot
    from core.knowledge.model import SameRows
    from core.knowledge.same_rows import SameRowsRead

    seen: list[list[str]] = []
    fact = SameRows(
        table="a", other_table="b", paths=[["x"], ["y"]], read=["1", "2"], rows=5, met=5
    )

    def compared(snapshot, query_within, budget, *, source_id, done, time_left, previous, **_):
        seen.append(sorted(done))
        if not done:
            done["q"] = ([5, 5, 5], SameRowsRead(table="a", other_table="b", paths=2, rows=5))
            raise RoundPaused
        assert done["q"][0] == [5, 5, 5]
        return snapshot.model_copy(update={"same_rows": [fact]}), [r for _, r in done.values()]

    monkeypatch.setattr(analysis, "measure_same_rows", compared)
    run = only_run(app, connected(client, as_user, "one"))

    assert seen == [[], ["q"]]
    assert run.status == "succeeded"
    # What it found is of the version published.
    version = app.state.knowledge.get(run.project_id, run.knowledge_version)
    assert load_snapshot(app.state.artifacts, version).same_rows == [fact]


def test_scope_coverage_is_measured_first_and_each_measurement_within_its_own_time(
    app, client, as_user, monkeypatch
):
    # The pairs, measured first, once spent the one time both shared and the
    # coverage, which decides which joins an answer may take, never ran.
    from application.analysis import analysis, publish_measures
    from application.settings import SAME_ROWS_SHARE
    from core.knowledge.same_rows import SameRowsRead
    from core.knowledge.scope_coverage import ScopeCoverageRead

    limits = {"scope_coverage": 50.0, "same_rows": 100.0, "definition_pairs": 200.0}
    monkeypatch.setattr(publish_measures, "LIMITS_S", limits)
    order: list[tuple[str, float]] = []
    left: list[int] = []

    def covered(snapshot, defaults, query_within, budget, *, done, time_left, previous):
        order.append(("scope_coverage", time_left()))
        left.append(budget)
        return snapshot, [ScopeCoverageRead(join="j", scope="s", scanned_bytes=30)]

    def compared(snapshot, query_within, budget, *, source_id, done, time_left, previous, **_):
        order.append(("same_rows", time_left()))
        left.append(budget)
        return snapshot, [SameRowsRead(table="a", other_table="b", paths=2, scanned_bytes=7)]

    def paired(snapshot, query_within, budget, *, source_id, done, time_left):
        order.append(("definition_pairs", time_left()))
        left.append(budget)
        return snapshot, []

    monkeypatch.setattr(analysis, "measure_scope_coverage", covered)
    monkeypatch.setattr(analysis, "measure_same_rows", compared)
    monkeypatch.setattr(analysis, "measure_definition_pairs", paired)
    run = only_run(app, connected(client, as_user, "order"))

    assert [name for name, _ in order] == ["scope_coverage", "same_rows", "definition_pairs"]
    assert 0 < order[0][1] <= 50 < order[1][1] <= 100 < order[2][1] <= 200
    # One budget in bytes: each has what those before it left, but that the relationships,
    # as many reads as there are pairs of tables, leave the definition pairs their share.
    assert (left[1], left[2]) == (int((left[0] - 30) * SAME_ROWS_SHARE), left[0] - 37)
    assert run.status == "succeeded"
    # What each two tables' read came to, and what it scanned, is on the run's record.
    [read] = run.same_rows
    assert (read.table, read.other_table, read.paths) == ("a", "b", 2)
    assert (read.outcome, read.scanned_bytes) == ("same", 7)


def test_what_a_definition_asks_between_is_read_with_the_relationships(
    app, client, as_user, monkeypatch
):
    """The registry's definitions say which ways they are held beside, and what was read of
    them since the analysis before."""
    from application.analysis import analysis
    from application.knowledge.document_definitions import _keep_pending
    from application.knowledge.expansion_store import InMemoryExpansionRepository
    from core.knowledge.document_definitions import (
        DocumentDefinition,
        ReadCalculation,
        SettledRelation,
    )
    from core.knowledge.model import SameRows

    given = []

    def compared(snapshot, query_within, budget, *, asked, since, previous, **_):
        given.append((asked, since, previous and previous.analysis_runs))
        return snapshot, []

    monkeypatch.setattr(analysis, "measure_same_rows", compared)
    records = InMemoryExpansionRepository()
    app.state.analysis_starter._pipeline.expansion = SimpleNamespace(
        registry=SimpleNamespace(records=records), register_analysis=lambda *_, **__: (0, 0)
    )
    run = only_run(app, connected(client, as_user, "one"))
    ways = [["x"], ["y", "z"]]
    fact = SameRows(table="a", other_table="b", paths=ways, read=["1", "2"], rows=50, met=50)

    def defined(word, *questions):
        return DocumentDefinition(
            document_id="guide",
            document_name="Guide.pdf",
            word=word,
            meaning=word,
            kind="metric",
            citations=[],
            candidate_id=word,
            calculation=ReadCalculation(settled=list(questions)),
        )

    def asked(read_beside, **more):
        return SettledRelation(name="b", ways=ways, read=fact.read, analysis=read_beside, **more)

    _keep_pending(records, run.project_id, defined("Charge", asked(run.id, fact=fact)))
    _keep_pending(records, run.project_id, defined("Late charge", asked("before", fact=fact)))
    _keep_pending(records, run.project_id, defined("Fee"))
    client.post(
        f"/projects/{run.project_id}/sources/{run.source_id}/analyses", headers=as_user("alice")
    )
    # Of the second, read beside an earlier analysis, the ways alone are given.
    assert given == [([], [], None), ([ways, ways], [fact], [run.id])]


def test_a_round_with_too_little_left_for_the_last_work_stops_before_it_unless_it_is_the_last(
    app, client, as_user, monkeypatch
):
    """The work after the measurements (labels, floors, the version, the receipts) reads
    nothing and keeps nothing: a round reaching it with less than FINAL_RESERVE_S left
    stops before it, and the next one does it; the last round never stops there."""
    import application.analysis.analysis as analysis_module
    from application.analysis.deadlines import PUBLISH_ROUNDS

    pipeline = app.state.analysis_starter._pipeline
    said = []
    published_before: list[int] = []

    def short(event):
        # Time for every read, not for the last work: FINAL_RESERVE_S above what is left.
        left = 10 * ROUND_RESERVE_S
        monkeypatch.setattr(analysis_module, "FINAL_RESERVE_S", left + 1)
        project = event["project_id"]
        published_before.append(len(app.state.knowledge.list(project)))
        try:
            outcome = Pipeline.publish(pipeline, event, lambda: left)
        finally:
            monkeypatch.setattr(analysis_module, "FINAL_RESERVE_S", 300.0)
        said.append(outcome)
        return outcome

    monkeypatch.setattr(pipeline, "publish", short)
    run = only_run(app, connected(client, as_user, "final"))
    # Rounds 0 .. PUBLISH_ROUNDS - 2 stop before it, versions untouched; the last does it.
    assert [s["continue"] for s in said] == [True] * (PUBLISH_ROUNDS - 1) + [False]
    assert published_before == [0] * PUBLISH_ROUNDS
    assert run.status == "succeeded" and run.knowledge_version == 1


class Expansion:
    """The registration after a version is written: how many it leaves each call."""

    def __init__(self, *left: int) -> None:
        self.left = list(left)
        self.calls: list[int] = []

    def register_analysis(self, snapshot, run_id, source_id, remaining_s=lambda: math.inf):
        self.calls.append(snapshot.version)
        return [], self.left.pop(0) if self.left else 0


def test_the_steps_after_the_version_resume_in_the_next_round_and_publish_nothing_again(
    app, client, as_user, monkeypatch, caplog
):
    """A round wrote its version, then ran out of its 15 minutes registering
    it; the run failed with the version written. A round with no time left for a step
    after it stops before that step, and the next does the rest: the version once."""
    caplog.set_level("INFO")
    pipeline = app.state.analysis_starter._pipeline
    expansion = Expansion()
    monkeypatch.setattr(pipeline, "expansion", expansion)
    said, versions = [], []

    def first_short(event):
        reserve = math.inf if not said else 0.0
        monkeypatch.setattr(Pipeline, "AFTER_PUBLISH_RESERVE_S", reserve)
        outcome = Pipeline.publish(pipeline, event, lambda: 10_000.0)
        said.append(outcome)
        versions.append(len(app.state.knowledge.list(event["project_id"])))
        return outcome

    monkeypatch.setattr(pipeline, "publish", first_short)
    run = only_run(app, connected(client, as_user, "after"))
    assert [s["continue"] for s in said] == [True, False]
    assert versions == [1, 1]
    assert expansion.calls == [1]
    assert run.status == "succeeded" and run.knowledge_version == 1
    # Said as each step ends, and the version's final line before them.
    steps = [r.getMessage() for r in caplog.records if r.getMessage().startswith("publish.")]
    assert [
        s.split(" ")[0] for s in steps if not s.startswith(("publish.paused", "publish.memory"))
    ] == ["publish.final"] + ["publish.step"] * 5  # supersede ... documents


def test_registration_still_left_in_the_last_round_is_deferred_and_the_run_succeeds(
    app, client, as_user, monkeypatch, caplog
):
    from application.analysis.deadlines import PUBLISH_ROUNDS

    pipeline = app.state.analysis_starter._pipeline
    # Every call leaves some: each round resumes it, the last defers what is left.
    expansion = Expansion(*([3] * PUBLISH_ROUNDS))
    monkeypatch.setattr(pipeline, "expansion", expansion)
    said = []
    publish = pipeline.publish

    def counted(event):
        said.append(publish(event))
        return said[-1]

    monkeypatch.setattr(pipeline, "publish", counted)
    run = only_run(app, connected(client, as_user, "deferred"))
    assert [s["continue"] for s in said] == [True] * (PUBLISH_ROUNDS - 1) + [False]
    assert len(expansion.calls) == PUBLISH_ROUNDS
    assert len(app.state.knowledge.list(run.project_id)) == 1
    assert run.status == "succeeded" and run.knowledge_version == 1
    assert "publish.deferred" in caplog.text


class Failing(Expansion):
    """A registration whose store is unavailable for its first `times` calls."""

    def __init__(self, times: int) -> None:
        super().__init__()
        self.times = times

    def register_analysis(self, snapshot, run_id, source_id, remaining_s=lambda: math.inf):
        self.calls.append(snapshot.version)
        if len(self.calls) <= self.times:
            raise ConnectionError("receipt store briefly unavailable")
        return [], 0


@pytest.mark.parametrize("times", [1, 99])
def test_a_step_failing_after_the_version_is_tried_again_then_deferred_never_the_run_s_failure(
    app, client, as_user, monkeypatch, caplog, times
):
    """A registration error after the version was written failed the
    run, its knowledge_version 1 active. Once: the next round does it; always: the last
    round defers it, said; the run succeeds either way."""
    from application.analysis.deadlines import PUBLISH_ROUNDS

    pipeline = app.state.analysis_starter._pipeline
    expansion = Failing(times)
    monkeypatch.setattr(pipeline, "expansion", expansion)
    run = only_run(app, connected(client, as_user, f"failing-{times}"))
    assert run.status == "succeeded" and run.knowledge_version == 1
    assert len(app.state.knowledge.list(run.project_id)) == 1
    assert "publish.step_failed" in caplog.text
    assert len(expansion.calls) == (2 if times == 1 else PUBLISH_ROUNDS)
    assert ("publish.deferred" in caplog.text) == (times > 1)


class Receipt(BaseModel):
    concepts: list[str]


# A concept's name the store kept: kept out of the line that raises.
KEPT = {"concepts": "Conservation Budget Crisis"}


class Unreadable(Expansion):
    """A registration reading a receipt that does not validate: its error's own message
    quotes the name it holds (`input_value=...`)."""

    def register_analysis(self, snapshot, run_id, source_id, remaining_s=lambda: math.inf):
        self.calls.append(snapshot.version)
        Receipt.model_validate(KEPT)


def test_a_step_failing_on_a_record_that_does_not_validate_says_its_fields_never_their_values(
    app, client, as_user, monkeypatch, caplog
):
    pipeline = app.state.analysis_starter._pipeline
    monkeypatch.setattr(pipeline, "expansion", Unreadable())
    run = only_run(app, connected(client, as_user, "unreadable"))
    assert run.status == "succeeded" and run.knowledge_version == 1
    failed = [
        json.loads(r.getMessage().removeprefix("publish.step_failed "))
        for r in caplog.records
        if r.getMessage().startswith("publish.step_failed ")
    ]
    assert failed and {f["step"] for f in failed} == {"expansion"}
    assert {f["error"] for f in failed} == {
        "ValidationError: 1 validation error: concepts [type=list_type]"
    }
    assert "Conservation Budget Crisis" not in caplog.text


class Unstaged(MetricReadings):
    """The run's readings, whose staging reads a record that does not validate: its
    error's own message quotes the name it holds (`input_value=...`)."""

    def stage(self, *args, **kwargs):
        Receipt.model_validate(KEPT)


def test_staging_readings_on_a_record_that_does_not_validate_says_its_fields_never_their_values(
    app, client, as_user, monkeypatch, caplog
):
    """Readings the store refuses to stage are said, never the run's failure
    (Pipeline._stage_readings): by where and how each check failed."""
    pipeline = app.state.analysis_starter._pipeline
    monkeypatch.setattr(pipeline, "readings", Unstaged(pipeline.readings.records))
    run = only_run(app, connected(client, as_user, "unstaged"))
    assert run.status == "succeeded" and run.knowledge_version == 1
    unstaged = [
        json.loads(r.getMessage().removeprefix("publish.readings_unstaged "))
        for r in caplog.records
        if r.getMessage().startswith("publish.readings_unstaged ")
    ]
    assert unstaged and {u["error"] for u in unstaged} == {
        "ValidationError: 1 validation error: concepts [type=list_type]"
    }
    assert "Conservation Budget Crisis" not in caplog.text


def test_a_republish_changing_nothing_registers_the_version_stored_not_the_next_number(
    app, client, as_user, monkeypatch
):
    """Publishing the same knowledge again returns v1, but the steps
    after it were handed the snapshot numbered v2, a version that does not exist."""
    pipeline = app.state.analysis_starter._pipeline
    expansion = Expansion()
    monkeypatch.setattr(pipeline, "expansion", expansion)
    run = only_run(app, connected(client, as_user, "again"))
    assert expansion.calls == [1]
    again = Pipeline.publish(pipeline, {"project_id": run.project_id, "run_id": run.id})
    assert again["version"] == 1
    assert [v.version for v in app.state.knowledge.list(run.project_id)] == [1]
    assert expansion.calls == [1, 1]


@pytest.mark.parametrize("held", [False, True])
def test_after_publish_skips_registry_work_for_held_or_replaced_versions(
    app, client, as_user, monkeypatch, held
):
    from application.analysis.publish_measures import PublishMeasures, publish_measures_key
    from application.knowledge.knowledge_store import load_snapshot, publish_version

    pipeline = app.state.analysis_starter._pipeline
    project = connected(client, as_user, "registration-basis")
    run = only_run(app, project)
    active = app.state.knowledge.active(project)
    snapshot = load_snapshot(app.state.artifacts, active).model_copy(deep=True)
    snapshot.version = 2
    snapshot.tables[0].description += " A later analysis."
    publish_version(
        app.state.artifacts,
        app.state.knowledge,
        snapshot,
        origin="later",
        applied="approved",
        replaces=1,
        candidate=held,
    )
    expansion = Expansion()
    monkeypatch.setattr(pipeline, "expansion", expansion)
    measures = PublishMeasures(
        app.state.artifacts, publish_measures_key(run), resumed=False, round_=0
    )
    measures.published = {
        "version": 2 if held else 1,
        "candidate": held,
        "changed": True,
        "result": {"version": 2 if held else 1},
        "done": ["supersede", "translations"],
        "deferred": [],
    }
    result = pipeline._after_publish(run, measures, lambda: math.inf)
    assert result["version"] == (2 if held else 1)
    # A round of the release before staged no readings: none to write.
    assert measures.published["done"] == [
        "supersede",
        "translations",
        "readings",
        "expansion",
        "documents",
    ]
    assert expansion.calls == []


@pytest.mark.parametrize(
    ("candidate", "changed", "started"),
    [(False, True, ["p"]), (True, True, []), (False, False, [])],
)
def test_a_version_made_active_starts_the_documents_read_before_the_tables(
    app, client, as_user, monkeypatch, candidate, changed, started
):
    """A version this run made active, and changed: the documents analysed before any
    table's knowledge was are registered again on it (documents_before_tables). A held
    candidate is not active; a publish changing nothing has no new knowledge to read on."""
    from application.analysis.publish_measures import PublishMeasures, publish_measures_key
    from application.knowledge.knowledge_store import load_snapshot
    from core.knowledge.model import ColumnKnowledge

    pipeline = app.state.analysis_starter._pipeline
    project = connected(client, as_user, "documents-before-tables")
    run = only_run(app, project)
    asked: list[str] = []
    monkeypatch.setattr(pipeline, "documents_before_tables", asked.append)
    indexed: list[str] = []
    monkeypatch.setattr(pipeline, "document_field_backfill", indexed.append)
    monkeypatch.setattr(pipeline, "expansion", Expansion())
    measures = PublishMeasures(
        app.state.artifacts, publish_measures_key(run), resumed=False, round_=0
    )
    measures.published = {
        "version": 1,
        "candidate": candidate,
        "changed": changed,
        "result": {"version": 1},
        "done": ["supersede", "readings", "translations", "expansion"],
        "deferred": [],
    }
    snapshot = load_snapshot(app.state.artifacts, app.state.knowledge.active(project))
    assert not any(c.json_fields for t in snapshot.tables for c in t.columns)
    table = snapshot.tables[0]
    table.columns.append(
        ColumnKnowledge(name="title", type="string", label="Title", role="attribute")
    )
    table.repeated_names = {"guid": "title"}
    pipeline._after_publish(run, measures, lambda: math.inf, snapshot)
    assert asked == [project] * len(started)
    assert indexed == ([] if candidate else [project])
    assert measures.published["done"][-1] == "documents"


def test_confirmation_history_requires_activation_and_keeps_legacy_ancestry(app, client, as_user):
    from application.analysis.analysis import published_run_ids

    project = connected(client, as_user, "confirmation-history")
    knowledge = app.state.knowledge
    first = knowledge.active(project)
    unactivated = first.model_copy(
        update={"version": 2, "origin": "unactivated", "base_version": 1}
    )
    held = first.model_copy(
        update={"version": 3, "origin": "held", "base_version": 1, "status": "candidate"}
    )
    latest = first.model_copy(update={"version": 4, "origin": "latest", "base_version": 1})
    for version in (unactivated, held, latest):
        knowledge.claim(version)
    knowledge.activate(latest, 1)
    assert published_run_ids(knowledge, project, knowledge.list(project), latest) == {
        first.origin,
        "latest",
    }
    # Existing versions from before activation receipts remain proven by the base chain.
    knowledge._activated[project].clear()
    assert published_run_ids(knowledge, project, knowledge.list(project), latest) == {
        first.origin,
        "latest",
    }


def test_a_round_near_the_function_s_memory_does_not_begin_the_version_s_write(
    app, client, as_user, monkeypatch, caplog
):
    """A round began the version's write at 1.8 of 2 GB and thrashed past
    its 15 minutes. Past FINAL_MEMORY_SHARE (after freeing what is unreachable) a round
    stops before the final work; the last one does it whatever."""
    import application.analysis.analysis as analysis_module
    from application.analysis.deadlines import PUBLISH_ROUNDS

    caplog.set_level("INFO")
    monkeypatch.setattr(analysis_module.process_memory, "share_used", lambda: 0.95)
    pipeline = app.state.analysis_starter._pipeline
    said = []
    publish = pipeline.publish

    def counted(event):
        said.append(publish(event))
        return said[-1]

    monkeypatch.setattr(pipeline, "publish", counted)
    run = only_run(app, connected(client, as_user, "memory"))
    assert [s["continue"] for s in said] == [True] * (PUBLISH_ROUNDS - 1) + [False]
    assert run.status == "succeeded" and run.knowledge_version == 1
    assert "publish.memory" in caplog.text
