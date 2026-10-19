"""A run's measured data clock, shared by cases and persisted between worker waves."""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date
from typing import Any

from application.knowledge.evaluation_control import (
    EvaluationControl,
    PrivateArtifacts,
    StopEvaluation,
)
from application.knowledge.evaluation_models import CaseProgress
from application.questions.question_runner import QuestionRunner
from application.questions.question_store import AnsweredScope
from core.knowledge.model import KnowledgeSnapshot
from core.query.execution_trace import fingerprint

CHECKPOINT = "__run_data_clock__"


class PreparationChanged(StopEvaluation):
    def __str__(self) -> str:
        return "평가의 자료·지식·권한 기준이 바뀌었습니다. 새 평가를 시작하세요."


class PreparationArtifacts(PrivateArtifacts):
    def __init__(
        self, runner: QuestionRunner, snapshot: KnowledgeSnapshot, control: EvaluationControl
    ) -> None:
        super().__init__(runner.artifacts)
        self.runner, self.control = runner, control
        self._day: ContextVar[date | None] = ContextVar("evaluation_measurement_day", default=None)
        run = control.run
        self.epoch = runner.knowledge.source_revision(run.project_id)
        sources = sorted(runner.sources.list(run.project_id), key=lambda source: source.id)
        self.basis = fingerprint(
            {
                "run": run.id,
                "project": run.project_id,
                "user": run.requested_by,
                "scope": AnsweredScope.of(
                    runner.scopes(run.project_id, run.requested_by)
                ).model_dump(mode="json"),
                "knowledge": snapshot.version,
                "epoch": self.epoch,
                "execution": run.fingerprint,
                "runtime": run.runtime,
                "source_context": snapshot.source_context,
                "sources": [source.model_dump(mode="json") for source in sources],
                "tables": [
                    [
                        table.id,
                        table.source_id,
                        table.latest_partition,
                        [(c.name, c.type, c.role) for c in table.columns],
                    ]
                    for table in snapshot.tables
                ],
            }
        )
        self.progress = control.store.checkpoint(run, CHECKPOINT)
        prepared = self.progress.preparation
        if prepared and prepared.get("basis") != self.basis:
            raise PreparationChanged()
        self.newest = dict(prepared.get("newest", {})) if prepared else {}

    @property
    def newest_frozen(self) -> bool:
        # This freezes the measured clock, not the mutable warehouse's row contents.
        return True

    @property
    def measurement_day(self) -> date | None:
        return self._day.get()

    @contextmanager
    def calendar(self, day: date) -> Iterator[None]:
        token = self._day.set(day)
        try:
            yield
        finally:
            self._day.reset(token)

    def check(self) -> None:
        self.control.check()
        if self.runner.knowledge.source_revision(self.control.run.project_id) != self.epoch:
            raise PreparationChanged()

    def get_json(self, key: str) -> str:
        if key.endswith("/newest.json"):
            # Never silently start from an operational or another run's clock.
            self.check()
            return json.dumps(self.newest.get(f"{key}#{self.measurement_day}", {"tables": {}}))
        return super().get_json(key)

    def put_json(self, key: str, body: str) -> None:
        if not key.endswith("/newest.json"):
            return super().put_json(key, body)
        self.check()
        value: dict[str, Any] = json.loads(body)
        newest = {**self.newest, f"{key}#{self.measurement_day}": value}
        progress = CaseProgress(preparation={"basis": self.basis, "newest": newest})
        self.control.store.save_checkpoint(self.control.run, CHECKPOINT, progress)
        self.progress, self.newest = progress, newest
