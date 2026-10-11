"""A durable agent task and any number of observers of its filtered display record."""

import asyncio
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from mcp_contract.agent import ModelTools

from application.questions.agent_loop import AgentLoop, AgentModel, untrusted
from application.questions.agent_models import ENDED, AgentTurn, view
from application.questions.agent_service import AgentService
from application.questions.agent_store import TurnChanged
from application.refusals import Refused
from knoria_answerer.stream import Services
from knoria_api.agent_intake import AgentBinding
from knoria_api.auth import Principal
from knoria_api.mcp_bridge import project_client
from knoria_api.questions import get_question

_RUNNING: dict[str, asyncio.Task[None]] = {}
log = logging.getLogger(__name__)


@dataclass
class AgentServices:
    base: Services
    model: AgentModel

    @property
    def agent(self) -> AgentService:
        result: AgentService = self.base.api.state.agent_service
        return result


async def _work(services: AgentServices, turn: AgentTurn) -> None:
    ended = services.base.busy()
    binding = AgentBinding(services.agent, turn)
    try:
        async with project_client(
            services.base.api, Principal(turn.user, turn.user), turn.project_id, agent=binding
        ) as client:
            loop: AgentLoop

            async def check(t: AgentTurn) -> None:
                await loop.check(t)

            async def checkpoint(t: AgentTurn) -> None:
                await loop.checkpoint(t)

            def bind(call: Any) -> None:
                binding.call = call

            tools = ModelTools(
                client, bind, check, checkpoint, poll_seconds=services.base.poll_seconds
            )
            loop = AgentLoop(services.agent, services.model, tools)
            if not turn.messages:
                history = await client.data("conversation", turn.conversation_id)
                previous = [
                    {
                        "question": q["question"],
                        "answer": (q.get("answer") or {}).get("message", "")[:2000],
                    }
                    for q in history["questions"]
                    if q["id"] != turn.id and not q.get("withheld")
                ][-6:]
                turn.messages = [
                    {
                        "role": "user",
                        "content": [
                            {"text": untrusted({"earlier_conversation": previous})},
                            {"text": turn.question},
                        ],
                    }
                ]
            await loop.run(turn)
    except Exception:
        log.exception("agent.session_failed turn=%s", turn.id)
        turn.status, turn.error = "failed", "에이전트 연결을 완료하지 못했습니다."
        turn.finished_at = datetime.now(UTC)
        try:
            await asyncio.to_thread(services.agent.cancel_children, turn)
            await asyncio.to_thread(services.agent.save, turn)
        except TurnChanged, Refused:
            pass
    finally:
        ended()


def launch(services: AgentServices, turn: AgentTurn) -> None:
    task = asyncio.create_task(_work(services, turn))
    _RUNNING[turn.id] = task

    def ended(done: asyncio.Task[None]) -> None:
        if _RUNNING.get(turn.id) is done:
            _RUNNING.pop(turn.id, None)
        if not done.cancelled():
            done.exception()  # retrieve errors even after the observer disconnected

    task.add_done_callback(ended)


async def stream(
    services: AgentServices, user: str, project: str, turn_id: str
) -> AsyncIterator[dict[str, Any]]:
    if not services.base.api.state.agent_chat:
        # Off (KNORIA_AGENT_CHAT=0): no turn is run, resumed or sent to a model here.
        yield {
            "type": "error",
            "code": "agent.off",
            "status": 409,
            "message": "에이전트 챗봇은 아직 기본 경로로 켜지지 않았습니다.",
        }
        return
    try:
        turn = await asyncio.to_thread(services.agent.get, project, turn_id, user)
        claimed = await asyncio.to_thread(services.agent.claim, turn)
        if claimed is not None:
            launch(services, claimed)
        api = services.base.api
        principal = Principal(user, user)
        shown = await asyncio.to_thread(
            get_question, project, turn_id, principal, api.state.projects, api.state.questions
        )
        yield {
            "type": "accepted",
            "question_id": turn_id,
            "question": shown.model_dump(mode="json"),
            "model_id": turn.model_id,
            "model_fell_back": False,
        }
        revision = -1
        while True:
            turn = await asyncio.to_thread(services.agent.get, project, turn_id, user)
            shown = await asyncio.to_thread(
                get_question, project, turn_id, principal, api.state.projects, api.state.questions
            )
            if revision != turn.revision:
                yield {
                    "type": "agent_turn",
                    "turn": view(turn, withheld=shown.withheld).model_dump(mode="json"),
                }
                revision = turn.revision
            if turn.status in ENDED:
                yield {
                    "type": "answer",
                    "question_id": turn_id,
                    "question": shown.model_dump(mode="json"),
                    "answer": shown.answer.model_dump(mode="json") if shown.answer else None,
                }
                yield {"type": "done", "question_id": turn_id}
                return
            if turn.lease_until and turn.lease_until < datetime.now(UTC):
                reclaimed = await asyncio.to_thread(services.agent.claim, turn)
                if reclaimed:
                    launch(services, reclaimed)
            yield {"type": "working"}
            await asyncio.sleep(max(services.base.poll_seconds, 0.1))
    except (Refused, TurnChanged) as error:
        yield {
            "type": "error",
            "code": "agent.refused",
            "status": error.status_code if isinstance(error, Refused) else 409,
            "message": error.detail
            if isinstance(error, Refused)
            else "다른 실행이 이 턴을 처리 중입니다.",
        }
