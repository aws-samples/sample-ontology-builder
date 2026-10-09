"""Ports for project reference cases and evaluation jobs."""

import threading
from datetime import UTC, datetime
from typing import Protocol

from application.knowledge.evaluation_models import (
    EvaluationRun,
    EvaluationSummary,
    ReferenceCase,
    summary,
)


class EvaluationConflict(Exception):
    pass


class EvaluationRepository(Protocol):
    def cases(self, project_id: str) -> list[ReferenceCase]: ...
    def case(self, project_id: str, case_id: str) -> ReferenceCase | None: ...
    def save_case(self, case: ReferenceCase, expected_revision: int) -> None: ...
    def case_history(self, project_id: str, case_id: str) -> list[ReferenceCase]: ...
    def create_run(self, run: EvaluationRun) -> None: ...
    def get_run(self, project_id: str, run_id: str) -> EvaluationRun | None: ...
    def claim_run(self, project_id: str, run_id: str) -> bool: ...
    def fail_queued(self, project_id: str, run_id: str, error: str) -> bool: ...
    def save_run(self, run: EvaluationRun) -> None: ...
    def runs(self, project_id: str, limit: int = 30) -> list[EvaluationSummary]: ...


class InMemoryEvaluationRepository:
    def __init__(self) -> None:
        self._cases: dict[tuple[str, str], ReferenceCase] = {}
        self._versions: dict[tuple[str, str, int], ReferenceCase] = {}
        self._runs: dict[tuple[str, str], EvaluationRun] = {}
        self._lock = threading.Lock()

    def cases(self, project_id: str) -> list[ReferenceCase]:
        return sorted(
            (c.model_copy(deep=True) for (p, _), c in self._cases.items() if p == project_id),
            key=lambda c: (c.suite, c.title, c.id),
        )

    def case(self, project_id: str, case_id: str) -> ReferenceCase | None:
        found = self._cases.get((project_id, case_id))
        return found.model_copy(deep=True) if found else None

    def save_case(self, case: ReferenceCase, expected_revision: int) -> None:
        with self._lock:
            old = self._cases.get((case.project_id, case.id))
            if (old.revision if old else 0) != expected_revision:
                raise EvaluationConflict("다른 사람이 기준 질문을 수정했습니다. 다시 읽어 주세요.")
            self._cases[(case.project_id, case.id)] = case.model_copy(deep=True)
            self._versions[(case.project_id, case.id, case.revision)] = case.model_copy(deep=True)

    def case_history(self, project_id: str, case_id: str) -> list[ReferenceCase]:
        return sorted(
            (
                c.model_copy(deep=True)
                for (p, id, _), c in self._versions.items()
                if p == project_id and id == case_id
            ),
            key=lambda c: c.revision,
            reverse=True,
        )[:100]

    def create_run(self, run: EvaluationRun) -> None:
        with self._lock:
            key = (run.project_id, run.id)
            if key in self._runs:
                raise EvaluationConflict("이미 있는 평가입니다.")
            self._runs[key] = run.model_copy(deep=True)

    def get_run(self, project_id: str, run_id: str) -> EvaluationRun | None:
        found = self._runs.get((project_id, run_id))
        return found.model_copy(deep=True) if found else None

    def claim_run(self, project_id: str, run_id: str) -> bool:
        with self._lock:
            run = self._runs.get((project_id, run_id))
            if run is None or run.status != "queued":
                return False
            run.status = "running"
            run.started_at = datetime.now(UTC)
            return True

    def save_run(self, run: EvaluationRun) -> None:
        with self._lock:
            self._runs[(run.project_id, run.id)] = run.model_copy(deep=True)

    def fail_queued(self, project_id: str, run_id: str, error: str) -> bool:
        with self._lock:
            run = self._runs.get((project_id, run_id))
            if run is None or run.status != "queued":
                return False
            run.status, run.error, run.finished_at = "failed", error, datetime.now(UTC)
            return True

    def runs(self, project_id: str, limit: int = 30) -> list[EvaluationSummary]:
        return [
            summary(r)
            for r in sorted(
                (r for (p, _), r in self._runs.items() if p == project_id),
                key=lambda r: r.created_at,
                reverse=True,
            )[:limit]
        ]
