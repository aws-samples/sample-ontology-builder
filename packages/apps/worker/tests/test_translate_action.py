"""The worker's `translate` action: one round of a project's missing words in its other
languages, told what is left of the invocation, the next round started when time ran out
with some left, up to TRANSLATE_ROUNDS (application/knowledge/translation.py)."""

from datetime import UTC, datetime

from application.knowledge.translation import TRANSLATE_ROUNDS, TranslationRecord
from knoria_worker import analysis_worker


class Job:
    def __init__(self, more: bool) -> None:
        self.more = more
        self.runs: list[tuple[str, int, float]] = []

    def run(self, project_id, round_, remaining):
        self.runs.append((project_id, round_, remaining()))
        return TranslationRecord(
            at=datetime(2026, 10, 1, tzinfo=UTC),
            round=round_,
            version=4,
            written=3,
            failed=0,
            fenced=0,
            missing={"en": 1 if self.more else 0},
            more=self.more,
        )


def test_a_round_that_ran_out_of_time_starts_the_next_until_the_last(monkeypatch):
    started: list[tuple[str, int]] = []
    monkeypatch.setattr(
        analysis_worker, "_start_translation", lambda p, r=0: started.append((p, r))
    )
    job = Job(more=True)
    monkeypatch.setattr(analysis_worker, "_translation", lambda: job)
    monkeypatch.setattr(analysis_worker, "project_open", lambda project_id: True)
    done = analysis_worker._handle({"action": "translate", "project_id": "p", "round": 2}, None)
    assert done["version"] == 4 and job.runs[0][:2] == ("p", 2)
    assert started == [("p", 3)]
    analysis_worker._handle(
        {"action": "translate", "project_id": "p", "round": TRANSLATE_ROUNDS - 1}, None
    )
    assert started == [("p", 3)]


def test_a_finished_round_starts_nothing(monkeypatch):
    started: list[tuple[str, int]] = []
    monkeypatch.setattr(
        analysis_worker, "_start_translation", lambda p, r=0: started.append((p, r))
    )
    monkeypatch.setattr(analysis_worker, "_translation", lambda: Job(more=False))
    monkeypatch.setattr(analysis_worker, "project_open", lambda project_id: True)
    analysis_worker._handle({"action": "translate", "project_id": "p"}, None)
    assert started == []
    assert "translate" in analysis_worker._TIMED
