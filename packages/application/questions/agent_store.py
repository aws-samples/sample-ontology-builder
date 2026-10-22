"""Turn persistence; a separate per-user slot bounds the orchestration model."""

import builtins
import threading
from datetime import UTC, datetime, timedelta
from typing import Protocol

from application.questions.agent_models import ENDED, AgentTurn
from application.refusals import Refused

# How long a taken-in turn may wait for a runner to start it (AgentService.claim) before
# the person's next question may take their slot from it. The web opens the turn's run
# right after taking it in; a runtime that is unreachable then never starts it, and the
# turn would otherwise hold the slot to its deadline (15 minutes) with nothing running.
CLAIM_SECONDS = 90
UNSTARTED = "응답 서버가 이 질문을 시작하지 못해 다음 질문으로 넘어갔습니다."


class TurnChanged(Exception):
    pass


class TurnRepository(Protocol):
    def create(self, turn: AgentTurn) -> AgentTurn: ...
    def get(self, project_id: str, turn_id: str) -> AgentTurn | None: ...
    def requested(self, project_id: str, user: str, request_id: str) -> AgentTurn | None: ...
    def save(self, turn: AgentTurn) -> None: ...
    def active(self, user: str) -> AgentTurn | None:
        """The turn holding `user`'s one slot: not ended and before its deadline."""
        ...

    def list(
        self, project_id: str, conversation_id: str, user: str
    ) -> builtins.list[AgentTurn]: ...


def unstarted(turn: AgentTurn, now: datetime) -> bool:
    """No runner ever claimed `turn` (a claim sets its lease and running status, and a
    turn never returns to queued) and the claim window since it was taken in has passed."""
    return (
        turn.status == "queued"
        and turn.lease_until is None
        and turn.created_at + timedelta(seconds=CLAIM_SECONDS) <= now
    )


def supersede_unstarted(turns: TurnRepository, user: str, now: datetime) -> AgentTurn | None:
    """End the turn holding `user`'s slot if no runner started it within the claim window,
    so their next question is taken in rather than refused until its deadline. Returns
    the turn ended, or None. A runner that claims it meanwhile moves its revision, so this
    write of the earlier read is refused (TurnChanged) and the running turn keeps the slot;
    of two intakes ending the same turn, one write lands. Ending it releases the slot as
    any ended turn does (`save`); the slot's own write still admits one new turn."""
    held = turns.active(user)
    if held is None or not unstarted(held, now):
        return None
    held.status, held.finished_at, held.error = "failed", now, UNSTARTED
    try:
        turns.save(held)
    except TurnChanged:
        return None
    return held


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
                    if t.user == user and t.status not in ENDED and t.deadline > now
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
