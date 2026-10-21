"""Small, additive progress records, independent of analysis results.

Queries are counted by their digest, including reads replayed in another publish round.
They are work completed, not a count of valid metrics. An open-ended phase has no
percentage: its total is known only when the phase ends.
"""

import hashlib
import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from threading import RLock
from typing import Literal, Protocol

from pydantic import BaseModel

from application.analysis.round_reads import RoundPaused
from core.analysis.athena import QueryResult

log = logging.getLogger(__name__)

Phase = Literal[
    "profile",
    "link",
    "interpret",
    "assemble",
    "partition_lag",
    "verify_metrics",
    "verify_keys",
    "time_semantics",
    "scope_values",
    "verify_exclusions",
    "verify_identities",
    "row_identities",
    "verify_changes",
    "definition_pairs",
    "scope_coverage",
    "publish",
]
PHASES: tuple[Phase, ...] = (
    "profile",
    "link",
    "interpret",
    "assemble",
    "partition_lag",
    "verify_metrics",
    "verify_keys",
    "time_semantics",
    "scope_values",
    "verify_exclusions",
    "verify_identities",
    "row_identities",
    "verify_changes",
    "definition_pairs",
    "scope_coverage",
    "publish",
)
# Phases this release reads and does not yet write: a release before it fails reading a
# step of a phase it does not know (its AnalysisStepProgress.phase). Written from the
# release after this one is deployed (2026-10-21: scope_coverage); emptied then.
UNWRITTEN: frozenset[Phase] = frozenset({"scope_coverage"})
Unit = Literal["tables", "queries", "version"]
UnitState = Literal["running", "failed", "completed"]
State = Literal["running", "waiting", "completed", "failed"]
RANK: dict[UnitState, int] = {"running": 0, "failed": 1, "completed": 2}


class AnalysisStepProgress(BaseModel):
    phase: Phase
    unit: Unit = "queries"
    state: State = "running"
    total: int | None = None
    started: int = 0
    completed: int = 0
    failed: int = 0
    revision: int = 1
    updated_at: datetime


class ProgressRepository(Protocol):
    def begin(
        self, project_id: str, run_id: str, phase: Phase, unit: Unit, total: int | None
    ) -> None: ...

    def record(
        self, project_id: str, run_id: str, phase: Phase, key: str, state: UnitState
    ) -> None: ...

    def finish(self, project_id: str, run_id: str, phase: Phase, state: State) -> None: ...

    def steps(self, project_id: str, run_id: str) -> list[AnalysisStepProgress]: ...


def counters(before: UnitState | None, after: UnitState) -> dict[str, int]:
    return {
        "started": int(before is None),
        "completed": int(after == "completed") - int(before == "completed"),
        "failed": int(after == "failed") - int(before == "failed"),
    }


class InMemoryProgressRepository:
    def __init__(self) -> None:
        self._steps: dict[tuple[str, str, Phase], AnalysisStepProgress] = {}
        self._units: dict[tuple[str, str, Phase, str], UnitState] = {}
        self._lock = RLock()

    def begin(
        self, project_id: str, run_id: str, phase: Phase, unit: Unit, total: int | None
    ) -> None:
        with self._lock:
            self._steps.setdefault(
                (project_id, run_id, phase),
                AnalysisStepProgress(
                    phase=phase, unit=unit, total=total, updated_at=datetime.now(UTC)
                ),
            )

    def record(
        self, project_id: str, run_id: str, phase: Phase, key: str, state: UnitState
    ) -> None:
        with self._lock:
            identity = (project_id, run_id, phase, key)
            before = self._units.get(identity)
            if before is not None and RANK[before] >= RANK[state]:
                return
            self._units[identity] = state
            step = self._steps[project_id, run_id, phase]
            self._steps[project_id, run_id, phase] = step.model_copy(
                update={
                    **{
                        name: getattr(step, name) + n for name, n in counters(before, state).items()
                    },
                    "state": "running",
                    "revision": step.revision + 1,
                    "updated_at": datetime.now(UTC),
                }
            )

    def finish(self, project_id: str, run_id: str, phase: Phase, state: State) -> None:
        with self._lock:
            step = self._steps[project_id, run_id, phase]
            if step.state == state:
                return
            self._steps[project_id, run_id, phase] = step.model_copy(
                update={
                    "state": state,
                    "revision": step.revision + 1,
                    "updated_at": datetime.now(UTC),
                }
            )

    def steps(self, project_id: str, run_id: str) -> list[AnalysisStepProgress]:
        with self._lock:
            return [
                self._steps[project_id, run_id, phase].model_copy()
                for phase in PHASES
                if (project_id, run_id, phase) in self._steps
            ]


class Reporter:
    """A run's observer. Failure to report must never fail or re-run its actual work."""

    def __init__(self, repo: ProgressRepository | None, project_id: str, run_id: str) -> None:
        self.repo, self.project_id, self.run_id = repo, project_id, run_id
        self.current: Phase = "assemble"

    def _call(self, method: str, *args: object) -> None:
        if self.repo is not None and args[0] not in UNWRITTEN:
            try:
                getattr(self.repo, method)(self.project_id, self.run_id, *args)
            except Exception:
                # No SQL, table names, model text or results in this diagnostic.
                log.warning("analysis.progress_unavailable run=%s method=%s", self.run_id, method)

    def begin(self, phase: Phase, unit: Unit = "queries", total: int | None = None) -> None:
        self.current = phase
        self._call("begin", phase, unit, total)

    def record(self, phase: Phase, key: str, state: UnitState) -> None:
        self._call("record", phase, hashlib.sha256(key.encode()).hexdigest(), state)

    def finish(self, phase: Phase, state: State = "completed") -> None:
        self._call("finish", phase, state)

    @contextmanager
    def phase(self, phase: Phase, unit: Unit = "queries") -> Iterator[None]:
        self.begin(phase, unit)
        try:
            yield
        except RoundPaused:
            self.finish(phase, "waiting")
            raise
        except BaseException:
            self.finish(phase, "failed")
            raise
        else:
            self.finish(phase)

    def query(self, query: Callable[[str], QueryResult]) -> Callable[[str], QueryResult]:
        def observed(sql: str) -> QueryResult:
            phase = self.current
            self.record(phase, sql, "running")
            try:
                result = query(sql)
            except RoundPaused:
                raise
            except BaseException:
                self.record(phase, sql, "failed")
                raise
            self.record(phase, sql, "completed")
            return result

        return observed
