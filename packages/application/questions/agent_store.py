"""Turn persistence; a separate per-user slot bounds the orchestration model."""

import builtins
import threading
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictStr, field_validator

from application.analysis.deadlines import START_FAILED
from application.questions.agent_models import ENDED, AgentTurn, TurnStatus
from application.refusals import Refused

# How long a taken-in turn may wait for a runner to start it (AgentService.claim). The
# web opens the turn's run right after taking it in, and a runtime waking for a new
# session starts it within seconds to tens of seconds; one unreachable then (the tab
# closed, the network dropped) never starts it, and nothing else will. Past this, the
# turn has failed to start (START_FAILED): every read of it says so and writes that end
# (AgentService.current), so the person is shown it failed and may ask again, and their
# next question takes the slot. Well within the turn's own deadline (AgentLimits.seconds,
# 15 minutes) and the question's (deadlines.QUESTION_DEADLINE), which bound a run, not
# a wait for one to begin.
CLAIM_SECONDS = 90
# How long past its lease a claimed turn's runner may stay silent before the next
# question may take the slot: a live runner renews its lease (two minutes, from each
# checkpoint) well within it, so a turn past it has no runner (an observer would
# reclaim it from the moment its lease ran out).
LEASE_GRACE_SECONDS = 60
UNFINISHED = "응답 서버가 이 질문을 끝내지 못해 다음 질문으로 넘어갔습니다."


class TurnChanged(Exception):
    pass


class TurnGuard(BaseModel):
    """Private admission/checkpoint fields; never an answer or a scope snapshot."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    id: StrictStr
    project_id: StrictStr
    user: StrictStr
    revision: int = Field(ge=0)
    lease: StrictStr
    cancel_requested: StrictBool
    status: TurnStatus
    cleanup_pending: StrictBool

    @field_validator("revision", mode="before")
    @classmethod
    def numeric_revision(cls, value: Any) -> Any:
        if isinstance(value, (bool, str)):
            raise ValueError("Guard revision must be numeric")
        return value

    @classmethod
    def of(cls, turn: AgentTurn) -> TurnGuard:
        return cls(**{name: getattr(turn, name) for name in cls.model_fields})


class TurnRepository(Protocol):
    def create(self, turn: AgentTurn) -> AgentTurn: ...
    def get(self, project_id: str, turn_id: str) -> AgentTurn | None: ...
    def requested(self, project_id: str, user: str, request_id: str) -> AgentTurn | None: ...
    def save(self, turn: AgentTurn) -> None: ...
    def active(self, user: str) -> AgentTurn | None:
        """The turn holding `user`'s one slot: not ended and before its deadline, or ended
        with its cleanup still to finish, however late (its deadline bounds a run, not a
        cleanup owed: the next intake finishes it, AgentService.settle)."""
        ...

    def list(
        self, project_id: str, conversation_id: str, user: str
    ) -> builtins.list[AgentTurn]: ...


def read_guard(
    turns: TurnRepository, project: str, turn_id: str, *, user: str | None = None
) -> TurnGuard | None:
    """Use the optional small read, falling back for older repositories or bad identity."""
    reader = getattr(turns, "guard", None)
    if callable(reader):
        found = reader(project, turn_id)
        if found is None:
            return None
        if (
            isinstance(found, TurnGuard)
            and (found.project_id, found.id) == (project, turn_id)
            and (user is None or found.user == user)
        ):
            return found
    full = turns.get(project, turn_id)
    return TurnGuard.of(full) if full is not None else None


def unstarted(turn: AgentTurn, now: datetime) -> bool:
    """No runner claimed `turn` within the claim window: a claim sets its lease and its
    running status, and a turn never returns to queued, so one still queued with no lease
    has never had a runner and has none."""
    return (
        turn.status == "queued"
        and turn.lease_until is None
        and turn.created_at + timedelta(seconds=CLAIM_SECONDS) <= now
    )


def stalled(turn: AgentTurn, now: datetime) -> str:
    """Why `turn` holds its person's slot with nothing running it, or "" if it may yet run:
    it was never started (`unstarted`), or the runner that claimed it renewed its lease
    (every checkpoint does) last more than the grace before now (it died: a runtime
    restart, a lost host)."""
    if turn.status in ENDED:
        return ""
    if turn.lease_until is None:
        return START_FAILED if unstarted(turn, now) else ""
    return UNFINISHED if turn.lease_until + timedelta(seconds=LEASE_GRACE_SECONDS) <= now else ""


def end_stalled(turns: TurnRepository, turn: AgentTurn, reason: str, now: datetime) -> bool:
    """Write `turn`'s end as failed with `reason`, its cleanup still to do
    (AgentService.settle), guarded by the revision read: a runner that claimed or renewed
    it since moved that on, so this write is refused (TurnChanged) and the live turn is
    left as it is. Taking the lease away refuses a runner that was alive after all, since
    a runner writes by its lease (AgentService.save). Whether written."""
    turn.status, turn.finished_at, turn.error = "failed", now, reason
    turn.cleanup_pending = True
    turn.lease = ""
    try:
        turns.save(turn)
    except TurnChanged:
        return False
    return True


def supersede_stalled(turns: TurnRepository, user: str, now: datetime) -> AgentTurn | None:
    """End the turn holding `user`'s slot if it is stalled, so their next question is
    taken in rather than refused until its deadline. Returns the turn ended, or None. A
    runner that claims or renews it meanwhile moves its revision, so this write of the
    earlier read is refused (TurnChanged) and the live turn keeps the slot; a runner that
    renews only after this write no longer holds the lease, so its own write is refused
    and it stops. Of two intakes
    ending the same turn, one write lands. Ending it releases the slot as any ended turn
    does (`save`); the slot's own write still admits one new turn."""
    held = turns.active(user)
    if held is not None and held.cleanup_pending:
        return held  # ended already; its cleanup was cut off (AgentService.settle)
    reason = stalled(held, now) if held is not None else ""
    if held is None or not reason:
        return None
    return held if end_stalled(turns, held, reason, now) else None


class InMemoryTurnRepository:
    def __init__(self) -> None:
        self._items: dict[tuple[str, str], AgentTurn] = {}
        self._lock = threading.RLock()

    def create(self, turn: AgentTurn) -> AgentTurn:
        with self._lock:
            old = self.requested(turn.project_id, turn.user, turn.request_id)
            if old:
                return old
            if self.active(turn.user) is not None:
                raise Refused(
                    429, "에이전트가 이전 질문을 처리 중입니다. 완료한 뒤 다시 질문하세요."
                )
            turn.revision = 1
            self._items[(turn.project_id, turn.id)] = turn.model_copy(deep=True)
            return turn

    def get(self, project_id: str, turn_id: str) -> AgentTurn | None:
        with self._lock:
            turn = self._items.get((project_id, turn_id))
            return turn.model_copy(deep=True) if turn else None

    def guard(self, project_id: str, turn_id: str) -> TurnGuard | None:
        with self._lock:
            turn = self._items.get((project_id, turn_id))
            return TurnGuard.of(turn) if turn is not None else None

    def requested(self, project_id: str, user: str, request_id: str) -> AgentTurn | None:
        with self._lock:
            return next(
                (
                    t.model_copy(deep=True)
                    for t in self._items.values()
                    if (t.project_id, t.user, t.request_id) == (project_id, user, request_id)
                ),
                None,
            )

    def save(self, turn: AgentTurn) -> None:
        with self._lock:
            old = self._items.get((turn.project_id, turn.id))
            if old is None or old.revision != turn.revision:
                raise TurnChanged()
            if len(turn.model_dump_json().encode()) > 340_000:
                raise ValueError("턴의 기록 한도에 도달했습니다.")
            turn.revision += 1
            self._items[(turn.project_id, turn.id)] = turn.model_copy(deep=True)

    def active(self, user: str) -> AgentTurn | None:
        with self._lock:
            now = datetime.now(UTC)
            return next(
                (
                    t.model_copy(deep=True)
                    for t in self._items.values()
                    if t.user == user and (t.cleanup_pending or (t.holds_slot and t.deadline > now))
                ),
                None,
            )

    def list(self, project_id: str, conversation_id: str, user: str) -> builtins.list[AgentTurn]:
        with self._lock:
            return sorted(
                [
                    t.model_copy(deep=True)
                    for t in self._items.values()
                    if (t.project_id, t.conversation_id, t.user)
                    == (project_id, conversation_id, user)
                ],
                key=lambda t: t.created_at,
            )

    def remove(self, project_id: str, turn_id: str) -> None:
        """Test stand-in only: a conversation's deletion (conversation_deletion)."""
        with self._lock:
            self._items.pop((project_id, turn_id), None)
