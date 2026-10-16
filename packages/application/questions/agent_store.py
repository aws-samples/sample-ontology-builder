"""Turn persistence; a separate per-user slot bounds the orchestration model."""

import builtins
import threading
from datetime import UTC, datetime
from typing import Protocol

from application.questions.agent_models import ENDED, AgentTurn
from application.refusals import Refused


class TurnChanged(Exception):
    pass


class TurnRepository(Protocol):
    def create(self, turn: AgentTurn) -> AgentTurn: ...
    def get(self, project_id: str, turn_id: str) -> AgentTurn | None: ...
    def requested(self, project_id: str, user: str, request_id: str) -> AgentTurn | None: ...
    def save(self, turn: AgentTurn) -> None: ...
    def list(
        self, project_id: str, conversation_id: str, user: str
    ) -> builtins.list[AgentTurn]: ...


class InMemoryTurnRepository:
    def __init__(self) -> None:
        self._items: dict[tuple[str, str], AgentTurn] = {}
        self._lock = threading.RLock()

    def create(self, turn: AgentTurn) -> AgentTurn:
        with self._lock:
            old = self.requested(turn.project_id, turn.user, turn.request_id)
            if old:
                return old
            if any(
                t.user == turn.user and t.status not in ENDED and t.deadline > datetime.now(UTC)
                for t in self._items.values()
            ):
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
