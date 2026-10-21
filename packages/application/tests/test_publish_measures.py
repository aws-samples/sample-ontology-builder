"""A publish's optional measurements kept across its rounds, within their time in all
(2026-10-20: a 233-table publish replayed every definition pair each round and never
finished in five)."""

from datetime import UTC, datetime

import pytest

from application.analysis.analysis_store import AnalysisRun
from application.analysis.deadlines import PUBLISH_ROUNDS
from application.analysis.publish_measures import PublishMeasures, publish_measures_key
from application.artifacts import InMemoryArtifactStore
from core.knowledge.definitions import PairRead
from core.knowledge.model import DefinitionPair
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


def test_what_a_round_measured_and_the_time_it_took_are_read_by_the_next():
    store, clock = InMemoryArtifactStore(), Clock()
    key = publish_measures_key(RUN)
    first = PublishMeasures(store, key, resumed=False, round_=0, limit_s=100, clock=clock)
    with first.measuring():
        clock.now = 30
        assert first.time_left() == 70
        first.pairs["a|b|x"] = (
            DefinitionPair(metrics=("a", "b"), agree=True),
            PairRead(metrics=("a", "b"), scanned_bytes=7, outcome="measured"),
        )
        first.coverage["j|s|y"] = (0.5, ScopeCoverageRead(join="j", scope="s"))
    first.save()

    second = PublishMeasures(store, key, resumed=True, round_=1, limit_s=100, clock=clock)
    assert second.spent_s == 30 and second.time_left() == 70
    assert second.pairs == first.pairs and second.coverage == first.coverage
    # A paused phase counts its time too.
    with pytest.raises(RuntimeError), second.measuring():
        clock.now = 130
        raise RuntimeError
    assert second.time_left() <= 0


def test_a_first_round_reads_nothing_kept_and_the_last_round_measures_nothing_new():
    store = InMemoryArtifactStore()
    key = publish_measures_key(RUN)
    PublishMeasures(store, key, resumed=True, round_=1).save()  # nothing kept yet: empty
    stale = PublishMeasures(store, key, resumed=True, round_=1)
    stale.spent_s = 999
    stale.save()
    anew = PublishMeasures(store, key, resumed=False, round_=0, limit_s=100)
    assert anew.spent_s == 0 and anew.time_left() == 100
    last = PublishMeasures(store, key, resumed=True, round_=PUBLISH_ROUNDS - 1, limit_s=10**6)
    assert last.time_left() <= 0
