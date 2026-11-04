"""An analysis's reading of each metric, kept beside the knowledge (metric_readings)."""

from collections import defaultdict

import pytest

from application.artifacts import InMemoryArtifactStore
from application.knowledge.expansion_store import ExpansionConflict, InMemoryExpansionRepository
from application.knowledge.metric_readings import (
    EPOCH,
    KEPT,
    MetricReading,
    MetricReadings,
    epoch,
    head_key,
    locators,
    row_key,
)
from core.knowledge.merge import reading_key
from core.knowledge.model import KnowledgeSnapshot, MetricAnalysisObservation
from core.tests.test_merge import SALES, revenue, snapshot

LOCATOR = ("dw", "sales", "revenue")


def keep_readings(records, known: KnowledgeSnapshot, run_id: str, version: int | None = None):
    """As a run's readings step writes them: every metric of `known` read by `run_id`
    against `version` (the snapshot's own when none), a proposed one read twice."""
    store = MetricReadings(records)
    artifacts = InMemoryArtifactStore()
    tables = {table.id: table for table in known.tables}
    usable = {metric.id: metric for metric in known.metrics if metric.status != "invalid"}
    by_source: dict[str, dict] = defaultdict(dict)
    for metric in known.metrics:
        table = tables[metric.table]
        by_source[table.source_id][(table.database, table.name, metric.name)] = (
            MetricAnalysisObservation(
                run_id=run_id,
                basis_key=reading_key(metric, metrics=usable, tables=tables),
                proposal_key="different" if metric.proposed else "",
                confirmations=["previous-" + run_id, run_id] if metric.proposed else [],
            )
        )
    for source, readings in by_source.items():
        key = store.stage(
            artifacts,
            f"readings/{run_id}/{source}.json",
            known.project_id,
            source,
            run_id,
            known.version if version is None else version,
            readings,
            retried=False,
        )
        assert key is not None and store.record(artifacts, key) == 0


def observation(run, proposal="", confirmations=()):
    return MetricAnalysisObservation(
        run_id=run, basis_key="basis", proposal_key=proposal, confirmations=list(confirmations)
    )


def staged(store, artifacts, run, version, readings, retried=False):
    return store.stage(
        artifacts, f"r/{run}.json", "p", "s1", run, version, readings, retried=retried
    )


@pytest.fixture
def store():
    return MetricReadings(InMemoryExpansionRepository())


def test_a_metric_is_named_by_its_table_s_database_and_name_not_its_identifier():
    legacy = snapshot(1, revenue())
    scoped = legacy.model_copy(
        update={
            "tables": [SALES.model_copy(update={"id": "tbl_1"})],
            "metrics": [revenue(id="tbl_1.revenue", table="tbl_1")],
        }
    )
    assert locators(legacy, "s1") == {"dw.sales.revenue": LOCATOR}
    assert locators(scoped, "s1") == {"tbl_1.revenue": LOCATOR}
    assert locators(legacy, "another") == {} and locators(None, "s1") == {}


def test_readings_are_kept_newest_first_and_only_the_lineage_s_count(store):
    artifacts = InMemoryArtifactStore()
    for run, version in (("run2", 2), ("run3", 3), ("run4", 4)):
        key = staged(store, artifacts, run, version, {LOCATOR: observation(run)})
        assert store.record(artifacts, key) == 0
    kept = store.of_source("p", "s1")
    assert [r.run_id for r in kept.rows[LOCATOR]] == ["run4", "run3", "run2"]
    # v4 a candidate never activated, v3 discarded: the lineage's newest is run2's.
    assert kept.newest({1, 2}) == {
        LOCATOR: MetricReading(**observation("run2").model_dump(), knowledge_version=2)
    }
    assert kept.newest({5}) == {}
    assert kept.runs() == {"run2", "run3", "run4"}
    assert kept.read_by("run3", 3) == {LOCATOR} and kept.read_by("run3", 2) == set()
    assert epoch(store.records, "p") == 3


def test_a_row_keeps_a_few_readings_and_a_run_s_own_once(store):
    artifacts = InMemoryArtifactStore()
    for n in range(KEPT + 2):
        key = staged(store, artifacts, f"run{n}", n, {LOCATOR: observation(f"run{n}")})
        store.record(artifacts, key)
    again = staged(store, artifacts, "run5", 5, {LOCATOR: observation("run5", "x", ["run5"])})
    store.record(artifacts, again)
    readings = store.of_metric("p", "s1", LOCATOR)[1]
    assert [r.run_id for r in readings] == ["run5", "run4", "run3", "run2"]
    assert readings[0].proposal_key == "x"


def test_a_resumed_write_skips_what_it_wrote_and_finishes_the_head(store):
    artifacts = InMemoryArtifactStore()
    many = {("dw", "sales", f"m{n}"): observation("run2") for n in range(60)}
    key = staged(store, artifacts, "run2", 2, many)
    assert store.of_source("p", "s1").head["state"] == "recording"
    assert not store.of_source("p", "s1").complete({2}, "run3")
    clock = iter([1000.0, 1000.0, 0.0])
    assert store.record(artifacts, key, lambda: next(clock)) == 10
    assert len(store.of_source("p", "s1").rows) == 50
    assert epoch(store.records, "p") == 0
    writes = []
    original = store.records.transact
    store.records.transact = lambda *a, **k: writes.append(a[2]) or original(*a, **k)
    assert store.record(artifacts, key) == 0
    # The ten rows left, then the head and the epoch.
    assert [len(w) for w in writes] == [10, 2]
    kept = store.of_source("p", "s1")
    assert kept.head["state"] == "recorded" and kept.complete({2}, "run3")
    assert epoch(store.records, "p") == 1


def test_a_retried_run_leaves_the_head_incomplete_and_one_with_nothing_writes_none(store):
    artifacts = InMemoryArtifactStore()
    assert staged(store, artifacts, "run2", 2, {}) is None
    assert store.records.get("p", head_key("s1")) is None
    key = staged(store, artifacts, "run2", 2, {}, retried=True)
    assert store.record(artifacts, key) == 0
    kept = store.of_source("p", "s1")
    assert kept.head["state"] == "incomplete"
    assert not kept.complete({2}, "run3")
    # Its own merge, or one over a lineage without its version, is not held by it.
    assert kept.complete({2}, "run2") and kept.complete({1}, "run3")


def test_a_later_run_s_head_is_not_marked_recorded_by_an_earlier_one(store):
    artifacts = InMemoryArtifactStore()
    first = staged(store, artifacts, "run2", 2, {LOCATOR: observation("run2")})
    staged(store, artifacts, "run3", 3, {LOCATOR: observation("run3")})
    store.record(artifacts, first)
    assert store.of_source("p", "s1").head["run"] == "run3"
    assert store.of_source("p", "s1").head["state"] == "recording"


def test_a_row_written_meanwhile_is_read_again_not_overwritten(store):
    artifacts = InMemoryArtifactStore()
    key = staged(store, artifacts, "run3", 3, {LOCATOR: observation("run3")})
    original = store.records.transact
    raced = False

    def concurrent(project, expected, puts, deletes=None, **kwargs):
        nonlocal raced
        if not raced and row_key("s1", LOCATOR) in puts:
            raced = True
            other = staged(store, artifacts, "run2", 2, {LOCATOR: observation("run2")})
            store.records.transact = original
            store.record(artifacts, other)
            store.records.transact = concurrent
        return original(project, expected, puts, deletes, **kwargs)

    store.records.transact = concurrent
    assert store.record(artifacts, key) == 0
    assert [r.run_id for r in store.of_metric("p", "s1", LOCATOR)[1]] == ["run3", "run2"]


def test_a_row_contended_every_time_fails_the_write_for_the_step_to_retry(store):
    artifacts = InMemoryArtifactStore()
    key = staged(store, artifacts, "run2", 2, {LOCATOR: observation("run2")})

    def contended(project, expected, puts, deletes=None, **kwargs):
        raise ExpansionConflict("changed")

    store.records.transact = contended
    with pytest.raises(ExpansionConflict):
        store.record(artifacts, key)


def test_a_reading_written_by_a_newer_release_is_read_with_its_fields_kept(store):
    artifacts = InMemoryArtifactStore()
    store.record(artifacts, staged(store, artifacts, "run2", 2, {LOCATOR: observation("run2")}))
    key = row_key("s1", LOCATOR)
    row = store.records.get("p", key)
    newer = {**row.data, "readings": [{**row.data["readings"][0], "weight": 2}]}
    store.records.transact("p", {key: row.revision}, {key: newer})
    [reading] = store.of_metric("p", "s1", LOCATOR)[1]
    assert reading.run_id == "run2" and reading.model_extra == {"weight": 2}
    assert store.records.get("p", EPOCH).revision == 1
