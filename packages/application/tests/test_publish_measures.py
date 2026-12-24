"""A publish's optional measurements kept across its rounds, within their time in all
(a 233-table publish replayed every definition pair each round and never finished in
five)."""

import json
from datetime import UTC, datetime

import pytest

from application.analysis.analysis_store import AnalysisRun
from application.analysis.deadlines import PUBLISH_ROUNDS
from application.analysis.publish_measures import PublishMeasures, publish_measures_key
from application.artifacts import InMemoryArtifactStore
from core.knowledge.definitions import PairRead
from core.knowledge.model import DefinitionPair
from core.knowledge.same_rows import SameRowsRead
from core.knowledge.scope_coverage import ScopeCoverageRead

RUN = AnalysisRun(
    id="analysis-1",
    project_id="project-1",
    source_id="source-1",
    catalog_key="c",
    status="running",
    stage="publish",
    budget_bytes=10,
    table_count=1,
    started_at=datetime(2026, 10, 20, tzinfo=UTC),
)


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


LIMITS = {"scope_coverage": 50.0, "same_rows": 60.0, "definition_pairs": 100.0}


def test_what_a_round_measured_and_the_time_it_took_are_read_by_the_next():
    store, clock = InMemoryArtifactStore(), Clock()
    key = publish_measures_key(RUN)
    first = PublishMeasures(store, key, resumed=False, round_=0, limits_s=LIMITS, clock=clock)
    with first.measuring("definition_pairs") as left:
        clock.now = 30
        assert left() == 70 and first.time_left("definition_pairs") == 70
        # The coverage's time is its own: the pairs spend none of it.
        assert first.time_left("scope_coverage") == 50
        first.pairs["a|b|x"] = (
            DefinitionPair(metrics=("a", "b"), agree=True),
            PairRead(metrics=("a", "b"), scanned_bytes=7, outcome="measured"),
        )
        first.coverage["j|s|y"] = (0.5, ScopeCoverageRead(join="j", scope="s"))
        first.same_rows["z"] = ([60, 60, 30], SameRowsRead(table="a", other_table="b", paths=2))
    with first.measuring("scope_coverage"):
        clock.now = 40
    with first.measuring("same_rows"):
        clock.now = 45
    first.save()

    second = PublishMeasures(store, key, resumed=True, round_=1, limits_s=LIMITS, clock=clock)
    assert second.spent == {"scope_coverage": 10, "same_rows": 5, "definition_pairs": 30}
    assert second.spent_s == 45
    assert second.time_left("definition_pairs") == 70
    assert second.time_left("same_rows") == 55
    assert second.time_left("scope_coverage") == 40
    assert second.pairs == first.pairs and second.coverage == first.coverage
    assert second.same_rows == first.same_rows
    # A paused phase counts its time too.
    with pytest.raises(RuntimeError), second.measuring("definition_pairs"):
        clock.now = 145
        raise RuntimeError
    assert second.time_left("definition_pairs") <= 0
    assert second.time_left("scope_coverage") == 40


def test_a_first_round_reads_nothing_kept_and_the_last_round_measures_nothing_new():
    store = InMemoryArtifactStore()
    key = publish_measures_key(RUN)
    PublishMeasures(store, key, resumed=True, round_=1).save()  # nothing kept yet: empty
    stale = PublishMeasures(store, key, resumed=True, round_=1)
    stale.spent["definition_pairs"] = 999
    stale.save()
    anew = PublishMeasures(store, key, resumed=False, round_=0, limits_s=LIMITS)
    assert anew.spent_s == 0 and anew.time_left("definition_pairs") == 100
    last = PublishMeasures(
        store,
        key,
        resumed=True,
        round_=PUBLISH_ROUNDS - 1,
        limits_s=dict.fromkeys(LIMITS, 10**6),
    )
    assert all(last.time_left(measure) <= 0 for measure in LIMITS)


def test_the_one_time_a_round_of_the_release_before_kept_is_the_pairs_and_is_still_written():
    store = InMemoryArtifactStore()
    key = publish_measures_key(RUN)
    store.put_json(key, json.dumps({"spent_s": 30.0, "pairs": {}, "coverage": {}}))
    resumed = PublishMeasures(store, key, resumed=True, round_=1, limits_s=LIMITS)
    assert resumed.spent == {"scope_coverage": 0.0, "same_rows": 0.0, "definition_pairs": 30.0}
    assert resumed.same_rows == {}  # it measured none
    resumed.spent["scope_coverage"] = 5.0
    resumed.save()
    # The release before reads the one total it knows.
    assert json.loads(store.get_json(key))["spent_s"] == 35.0
