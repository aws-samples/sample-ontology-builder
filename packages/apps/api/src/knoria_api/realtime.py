"""Ticket issuance and host-side observer configuration. Browser tokens never enter a URL."""

import asyncio
import json
import uuid
from contextlib import AbstractAsyncContextManager, suppress
from typing import cast

from fastapi import APIRouter, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ValidationError

from adapters.persistence.realtime import DynamoTicketIssuer
from application.observing import ChangeWaiter, Watch
from application.realtime import (
    MAX_MESSAGE_BYTES,
    PROTOCOL,
    Change,
    Kind,
    Selection,
    TicketIssuer,
    Topic,
    issue_ticket,
)
from application.refusals import Refused
from application.settings import Settings
from knoria_api import realtime_client
from knoria_api.auth import CurrentPrincipal, Principal
from knoria_api.realtime_local import LocalRealtime
from knoria_api.realtime_local import observed as observed

router = APIRouter(prefix="/realtime", tags=["realtime"])


class TicketResult(BaseModel):
    url: str
    ticket: str
    expires_at: int


class Runtime:
    def __init__(self, tickets: TicketIssuer, url: str, local: LocalRealtime | None = None) -> None:
        self.tickets, self.url, self.local = tickets, url, local

    def issue(self, principal: Principal) -> tuple[str, int]:
        return issue_ticket(self.tickets, principal.sub, principal.expires_at)

    def watch(self, principal: Principal, project_id: str) -> Watch:
        def open(kind: str, id: str, seconds: float) -> AbstractAsyncContextManager[ChangeWaiter]:
            topic = Topic(kind=cast(Kind, kind), resource_id=id)
            if self.local is not None:
                return self.local.watch(principal.sub, project_id, topic, principal.expires_at)
            return realtime_client.watch(
                self.url, lambda: self.issue(principal), project_id, topic, seconds
            )

        return open


def attach(app: FastAPI, settings: Settings) -> None:
    state = app.state
    state.realtime = None
    if not settings.realtime:
        return
    if settings.realtime_table_name and settings.realtime_url.startswith("wss://"):
        state.realtime = Runtime(
            DynamoTicketIssuer(settings.realtime_table_name), settings.realtime_url
        )
    elif not settings.table_name:
        local = LocalRealtime(state.projects)
        state.realtime = Runtime(local.registry, "/api/realtime/socket", local)
        for name, kind in (
            ("projects", "access"),
            ("sources", "source"),
            ("analyses", "analysis"),
            ("analysis_progress", "analysis_progress"),
            ("questions", "question"),
            ("knowledge", "knowledge"),
            ("knowledge_chats", "knowledge_chat"),
            ("documents", "document"),
            ("csv_uploads", "upload"),
            ("evaluations", "evaluation"),
        ):
            if hasattr(state, name):
                setattr(state, name, observed(getattr(state, name), cast(Kind, kind), local))
    else:
        raise ValueError("Realtime requires its deployed table and wss endpoint.")


def local(app: FastAPI) -> LocalRealtime | None:
    runtime = cast(Runtime | None, getattr(app.state, "realtime", None))
    return runtime.local if runtime is not None else None


def knowledge_changed(app: FastAPI, project: str) -> None:
    runtime = local(app)
    if runtime is not None:
        runtime.emit(Change(id=uuid.uuid4().hex, project_id=project, kind="knowledge"))


@router.post("/ticket")
def ticket(request: Request, principal: CurrentPrincipal) -> TicketResult:
    runtime = cast(Runtime | None, getattr(request.app.state, "realtime", None))
    if runtime is None:
        raise HTTPException(503, "실시간 연결을 사용할 수 없습니다.")
    token, until = runtime.issue(principal)
    return TicketResult(url=runtime.url, ticket=token, expires_at=until)


@router.websocket("/socket")
async def socket(websocket: WebSocket) -> None:
    runtime = local(websocket.app)
    if runtime is None:
        await websocket.close(code=1008)
        return
    id = uuid.uuid4().hex
    queue = runtime.add(id)
    tasks: list[asyncio.Task[None]] = []
    try:
        runtime.service.connect(id, websocket.headers.get("sec-websocket-protocol", ""))
        await websocket.accept(subprotocol=PROTOCOL)

        async def read() -> None:
            while True:
                body = await websocket.receive_text()
                try:
                    if len(body.encode()) > MAX_MESSAGE_BYTES:
                        raise ValueError("size")
                    message = json.loads(body)
                    if isinstance(message, dict) and message.get("action") == "ping":
                        runtime.service.heartbeat(id)
                    else:
                        runtime.service.subscribe(id, Selection.model_validate(message))
                except ValueError, ValidationError, Refused:
                    runtime.send(id, {"type": "error", "status": 403})

        async def write() -> None:
            while True:
                message = await queue.get()
                if message is None:
                    await websocket.close(code=1008)
                    return
                await websocket.send_json(message)

        tasks = [asyncio.create_task(read()), asyncio.create_task(write())]
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    except Refused:
        await websocket.close(code=1008)
    except WebSocketDisconnect:
        pass
    finally:
        for task in tasks:
            task.cancel()
            with suppress(asyncio.CancelledError, WebSocketDisconnect):
                await task
        runtime.remove(id)
