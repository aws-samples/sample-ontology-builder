"""Ports for bounded reference registries and resumable, leased evaluation jobs."""

import threading
from datetime import UTC, datetime, timedelta
from typing import Protocol
from uuid import uuid4

from application.knowledge.evaluation_models import (
    CASE_LIMIT,
    PAGE_SIZE,
    CaseProgress,
    EvaluationRun,
    EvaluationSummary,
    ReferenceCase,
    ReferenceResult,
    summary,
)

ACTIVE = {"queued", "running"}
LEASE_SECONDS = 960


class EvaluationConflict(Exception):
    pass


class EvaluationRepository(Protocol):
    def reference_revision(self, project_id: str) -> int: ...
    def cases(self, project_id: str) -> list[ReferenceCase]: ...
    def case_count(self, project_id: str) -> int: ...
    def case_page(
        self, project_id: str, before: str = "", words: str = "", archived: bool = False
    ) -> tuple[list[ReferenceCase], str | None]: ...
    def case(self, project_id: str, case_id: str) -> ReferenceCase | None: ...
    def save_case(self, case: ReferenceCase, expected_revision: int) -> None: ...
    def case_history(
        self, project_id: str, case_id: str, before: int = 0
    ) -> list[ReferenceCase]: ...
    def create_run(self, run: EvaluationRun) -> None: ...
    def get_run(self, project_id: str, run_id: str) -> EvaluationRun | None: ...
    def claim_run(self, project_id: str, run_id: str) -> bool: ...
    def fail_queued(self, project_id: str, run_id: str, error: str) -> bool: ...
    def save_run(self, run: EvaluationRun) -> None: ...
    def checkpoint(self, run: EvaluationRun, case_id: str) -> CaseProgress: ...
    def save_checkpoint(self, run: EvaluationRun, case_id: str, progress: CaseProgress) -> None: ...
    def save_result(self, run: EvaluationRun, result: ReferenceResult) -> None: ...
    def budget(self, run: EvaluationRun) -> None: ...
    def stopped(self, run: EvaluationRun) -> bool: ...
    def cancel(self, project_id: str, run_id: str) -> None: ...
    def resume(self, project_id: str, run_id: str) -> None: ...
    def review_result(
        self, project_id: str, run_id: str, case_id: str, revision: int, reason: str, user: str
    ) -> None: ...
    def latest_review(self, project_id: str, token: str) -> EvaluationRun | None: ...
    def runs(self, project_id: str, limit: int = 30) -> list[EvaluationSummary]: ...


def matches(case: ReferenceCase, words: str, archived: bool) -> bool:
    return (archived or not case.archived) and words.casefold() in (
        f"{case.title} {case.question} {case.suite} {' '.join(case.tables)}".casefold()
    )


def expire(run: EvaluationRun) -> bool:
    """A dead invocation is a persisted interruption, never an incorrect answer."""
    if run.status not in ACTIVE or not run.lease_until or run.lease_until > datetime.now(UTC):
        return False
    run.status = "cancelled" if run.cancel_requested else "interrupted"
    # The worker stopped without a word (its memory or time limit, a crash): said so here,
    # the one place that sees it, for the run would read as interrupted for no reason.
    run.error = (
        "평가 작업자가 상태를 기록하지 못하고 멈췄습니다(메모리·실행 시간 한도 등). "
        "완료한 사례를 보존했고 남은 사례부터 이어서 실행할 수 있습니다."
    )
    run.unknown_bytes += run.reserved_bytes
    run.reserved_bytes = 0
    run.model_unknown_micros += run.model_reserved_micros
    run.model_reserved_micros = 0
    run.lease_token = ""
    run.revision += 1
    return True


def reviewed(result: ReferenceResult, reason: str, user: str) -> ReferenceResult:
    if result.change not in {"regressed", "changed", "intended"}:
        raise EvaluationConflict("의도한 변화로 검토할 결과가 아닙니다.")
    return result.model_copy(
        update={
            "change": "intended",
            "observed_change": result.observed_change
            if result.observed_change != "unverified"
            else result.change,
            "intended_reason": reason,
            "reviewed_by": user,
            "reviewed_at": datetime.now(UTC),
        }
    )


class InMemoryEvaluationRepository:
    def __init__(self) -> None:
        self._cases: dict[tuple[str, str], ReferenceCase] = {}
        self._versions: dict[tuple[str, str, int], ReferenceCase] = {}
        self._runs: dict[tuple[str, str], EvaluationRun] = {}
        self._progress: dict[tuple[str, str, str], CaseProgress] = {}
        self._lock = threading.RLock()
        self._reference_revisions: dict[str, int] = {}

    def reference_revision(self, project_id: str) -> int:
        with self._lock:
            return self._reference_revisions.get(project_id, 0)

    def cases(self, project_id: str) -> list[ReferenceCase]:
        with self._lock:
            return sorted(
                (c.model_copy(deep=True) for (p, _), c in self._cases.items() if p == project_id),
                key=lambda c: c.id,
                reverse=True,
            )

    def case_count(self, project_id: str) -> int:
        return sum(p == project_id for p, _ in self._cases)

    def case_page(
        self, project_id: str, before: str = "", words: str = "", archived: bool = False
    ) -> tuple[list[ReferenceCase], str | None]:
        cases = [
            c
            for c in self.cases(project_id)
            if (not before or c.id < before) and matches(c, words, archived)
        ]
        page = cases[:PAGE_SIZE]
        return page, page[-1].id if len(cases) > PAGE_SIZE else None

    def case(self, project_id: str, case_id: str) -> ReferenceCase | None:
        found = self._cases.get((project_id, case_id))
        return found.model_copy(deep=True) if found else None

    def save_case(self, case: ReferenceCase, expected_revision: int) -> None:
        with self._lock:
            old = self._cases.get((case.project_id, case.id))
            if (old.revision if old else 0) != expected_revision:
                raise EvaluationConflict("다른 사람이 기준 질문을 수정했습니다. 다시 읽어 주세요.")
            if old is None and sum(p == case.project_id for p, _ in self._cases) >= CASE_LIMIT:
                raise EvaluationConflict("프로젝트에는 기준 질문을 1,000개까지 등록할 수 있습니다.")
            self._cases[(case.project_id, case.id)] = case.model_copy(deep=True)
            self._versions[(case.project_id, case.id, case.revision)] = case.model_copy(deep=True)
            self._reference_revisions[case.project_id] = (
                self.reference_revision(case.project_id) + 1
            )

    def case_history(self, project_id: str, case_id: str, before: int = 0) -> list[ReferenceCase]:
        return sorted(
            (
                c.model_copy(deep=True)
                for (p, id, revision), c in self._versions.items()
                if p == project_id and id == case_id and (not before or revision < before)
            ),
            key=lambda c: c.revision,
            reverse=True,
        )[:PAGE_SIZE]

    def _available(self, project_id: str) -> None:
        for (project, _), run in self._runs.items():
            if project == project_id:
                expire(run)
                if run.status in ACTIVE:
                    raise EvaluationConflict("이 프로젝트에서 이미 평가가 실행 중입니다.")

    def create_run(self, run: EvaluationRun) -> None:
        with self._lock:
            self._available(run.project_id)
            key = (run.project_id, run.id)
            if key in self._runs:
                raise EvaluationConflict("이미 있는 평가입니다.")
            run.lease_until = datetime.now(UTC) + timedelta(seconds=LEASE_SECONDS)
            self._runs[key] = run.model_copy(deep=True)

    def get_run(self, project_id: str, run_id: str) -> EvaluationRun | None:
        with self._lock:
            found = self._runs.get((project_id, run_id))
            if found:
                expire(found)
            return found.model_copy(deep=True) if found else None

    def claim_run(self, project_id: str, run_id: str) -> bool:
        with self._lock:
            run = self._runs.get((project_id, run_id))
            if run is None or expire(run) or run.status != "queued":
                return False
            run.status, run.started_at = "running", datetime.now(UTC)
            run.lease_token = uuid4().hex
            run.lease_until = datetime.now(UTC) + timedelta(seconds=LEASE_SECONDS)
            return True

    def _owned(self, run: EvaluationRun) -> EvaluationRun:
        old = self._runs.get((run.project_id, run.id))
        if (
            old is None
            or expire(old)
            or old.status != "running"
            or not run.lease_token
            or old.lease_token != run.lease_token
        ):
            raise EvaluationConflict("이 평가를 처리하던 실행 권한이 만료되었습니다.")
        return old

    def save_run(self, run: EvaluationRun) -> None:
        with self._lock:
            old = self._owned(run)
            run.cancel_requested |= old.cancel_requested
            if run.cancel_requested:
                run.status = "cancelled"
            run.revision = old.revision + 1
            if run.status != "running":
                run.lease_token = ""
            if run.status == "queued":
                run.lease_until = datetime.now(UTC) + timedelta(seconds=LEASE_SECONDS)
            self._runs[(run.project_id, run.id)] = run.model_copy(
                deep=True, update={"results": [r.model_copy(deep=True) for r in old.results]}
            )

    def checkpoint(self, run: EvaluationRun, case_id: str) -> CaseProgress:
        return self._progress.get((run.project_id, run.id, case_id), CaseProgress()).model_copy(
            deep=True
        )

    def save_checkpoint(self, run: EvaluationRun, case_id: str, progress: CaseProgress) -> None:
        with self._lock:
            self._owned(run)
            self._progress[(run.project_id, run.id, case_id)] = progress.model_copy(deep=True)

    def save_result(self, run: EvaluationRun, result: ReferenceResult) -> None:
        with self._lock:
            old = self._owned(run)
            if not any(r.case_id == result.case_id for r in old.results):
                old.results.append(result.model_copy(deep=True))

    def budget(self, run: EvaluationRun) -> None:
        with self._lock:
            old = self._owned(run)
            old.scanned_bytes, old.reserved_bytes = run.scanned_bytes, run.reserved_bytes
            old.unknown_bytes = run.unknown_bytes
            old.model_spent_micros = run.model_spent_micros
            old.model_reserved_micros = run.model_reserved_micros
            old.model_unknown_micros = run.model_unknown_micros

    def stopped(self, run: EvaluationRun) -> bool:
        with self._lock:
            try:
                return self._owned(run).cancel_requested
            except EvaluationConflict:
                return True

    def cancel(self, project_id: str, run_id: str) -> None:
        with self._lock:
            run = self._runs[(project_id, run_id)]
            if run.status not in ACTIVE or run.cancel_requested:
                return
            run.cancel_requested = True
            if run.status != "running":
                run.status, run.finished_at = "cancelled", datetime.now(UTC)
            run.revision += 1

    def resume(self, project_id: str, run_id: str) -> None:
        with self._lock:
            run = self._runs[(project_id, run_id)]
            expire(run)
            if run.status != "interrupted" or run.cancel_requested:
                raise EvaluationConflict("중단된 평가만 이어서 실행할 수 있습니다.")
            self._available(project_id)
            run.status, run.error = "queued", ""
            run.lease_until = datetime.now(UTC) + timedelta(seconds=LEASE_SECONDS)
            run.revision += 1

    def fail_queued(self, project_id: str, run_id: str, error: str) -> bool:
        with self._lock:
            run = self._runs.get((project_id, run_id))
            if run is None or run.status != "queued":
                return False
            run.status, run.error, run.finished_at = "interrupted", error, datetime.now(UTC)
            run.revision += 1
            return True

    def review_result(
        self, project_id: str, run_id: str, case_id: str, revision: int, reason: str, user: str
    ) -> None:
        with self._lock:
            run = self._runs[(project_id, run_id)]
            if run.status != "completed" or run.revision != revision:
                raise EvaluationConflict("평가 결과가 바뀌었습니다. 다시 읽어 주세요.")
            if not any(r.case_id == case_id for r in run.results):
                raise EvaluationConflict("평가 결과를 찾을 수 없습니다.")
            run.results = [
                reviewed(r, reason, user) if r.case_id == case_id else r for r in run.results
            ]
            run.revision += 1

    def latest_review(self, project_id: str, token: str) -> EvaluationRun | None:
        found = [
            r
            for (p, _), r in self._runs.items()
            if p == project_id and r.impact_token == token and r.compare
        ]
        return (
            self.get_run(project_id, max(found, key=lambda r: r.created_at).id) if found else None
        )

    def runs(self, project_id: str, limit: int = 30) -> list[EvaluationSummary]:
        with self._lock:
            found = sorted(
                (r for (p, _), r in self._runs.items() if p == project_id),
                key=lambda r: r.created_at,
                reverse=True,
            )[:limit]
            for run in found:
                expire(run)
            return [summary(r) for r in found]
