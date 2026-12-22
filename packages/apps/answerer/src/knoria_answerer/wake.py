"""A person opened the chat: this runtime and the question worker woken before a question
needs them.

A session's first question waited for both to start, one after the other: its runtime
(AgentCore starts one per session and stops it when it is idle) and then the worker's
Lambda. The web asks for this as the chat opens (agentChat.ts, wakeAgent). No model is asked,
no data is queried and nothing of the project is said: only whether this is one of its
members, as of a turn.
"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from typing import Any

from application.refusals import Refused
from knoria_answerer.agent_stream import AgentServices
from knoria_answerer.stream import REFUSED

log = logging.getLogger(__name__)

# One wake holds for this long: a member asking again and again starts no more of them.
HOLDS_S = 60.0
_WOKEN: dict[str, float] = {}


async def wake(services: AgentServices, user: str, project: str) -> AsyncIterator[dict[str, Any]]:
    state = services.base.api.state
    try:
        await asyncio.to_thread(state.projects.scope_of, project, user)
    except Refused as error:
        yield {
            "type": "error",
            "code": REFUSED,
            "status": error.status_code,
            "message": error.detail,
        }
        return
    now = time.monotonic()
    if now - _WOKEN.get(project, -HOLDS_S) >= HOLDS_S:
        _WOKEN[project] = now
        try:
            await asyncio.to_thread(state.question_starter.wake, project)
        except Exception:
            # A help alone: the question starts the worker itself.
            log.exception("answerer.wake_failed")
    yield {"type": "done"}
