"""A durable agent task and any number of observers of its filtered display record."""

import asyncio
import logging
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import AsyncExitStack, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast

from mcp_contract.agent import ModelTools
from mcp_contract.documents import revision, version_revision

from application.documents.document_store import load_analysis
from application.observing import polling_watch
from application.questions.agent_loop import AgentLoop, AgentModel, untrusted
from application.questions.agent_models import ENDED, AgentTurn, TurnView, view
from application.questions.agent_service import AgentService
from application.questions.agent_store import TurnChanged
from application.questions.execution_trace import keep as keep_trace
from application.refusals import Refused
from core.knowledge.proposal_identity import fingerprint
from knoria_answerer.stream import Services
from knoria_api.agent_intake import AgentBinding
from knoria_api.auth import Principal
from knoria_api.mcp_bridge import project_client
from knoria_api.questions import get_question
from knoria_api.realtime import Runtime

_RUNNING: dict[str, asyncio.Task[None]] = {}
_OBSERVERS: dict[tuple[str, str], set[asyncio.Queue[TurnView]]] = {}
log = logging.getLogger(__name__)


def validate_sources(state: Any, turn: AgentTurn) -> None:
    """The host rechecks evidence at model, stream and final publication boundaries."""
    store = state.source_knowledge
    for collection_id, import_id in turn.collection_revisions.items():
        head = store.collections.get(turn.project_id, collection_id)
        imported = store.collections.get_import(turn.project_id, import_id)
        if (
            head is None
            or imported is None
            or imported.phase == "cancelled"
            or import_id not in {head.active_import, head.pending_import}
        ):
            raise Refused(409, "답변에 사용한 자료 묶음이 삭제되거나 철회되었습니다.")
    if not turn.source_revisions:
        return
    documents = {
        document.id: document
        for document in state.documents.get_many(turn.project_id, list(turn.source_revisions))
    }
    heads = {
        collection: store.collections.get(turn.project_id, collection)
        for collection in {doc.source.collection_id for doc in documents.values() if doc.source}
    }
    imports = {
        import_id: store.collections.get_import(turn.project_id, import_id)
        for import_id in {
            head.pending_import for head in heads.values() if head and head.pending_import
        }
    }

    access = getattr(state, "document_access", None)
    policy = access.policy(turn.project_id, turn.user) if access else None

    def validate(document_id: str) -> None:
        pin = turn.source_revisions[document_id]
        document = documents.get(document_id)
        if document is not None and policy is not None and not policy.allows(document):
            raise Refused(409, "답변에 사용한 자료의 읽기 권한이 바뀌었습니다.")
        if document is None or (document.source and not store.visible(document, heads, imports)):
            raise Refused(
                409, "답변에 사용한 자료가 삭제되거나 철회되었습니다. 다시 질문해 주세요."
            )
        if document.previous_publication:
            document = document.model_copy(
                update={
                    **document.previous_publication.model_dump(),
                    "sha256": document.previous_publication.sha256,
                    "file_version": document.previous_publication.file_version,
                    "status": "analyzed",
                }
            )
        version = pin.get("analysis_version")
        if pin.get("historical"):
            if (
                version is None
                or document.analysis_version is None
                or version > document.analysis_version
            ):
                raise Refused(409, "선택한 과거 자료 버전을 사용할 수 없습니다.")
            try:
                analysis = load_analysis(
                    state.document_files, turn.project_id, document_id, version
                )
            except Exception as error:
                raise Refused(409, "선택한 과거 자료 버전을 사용할 수 없습니다.") from error
            if fingerprint(analysis.model_dump(mode="json")) != pin.get("analysis_revision") or (
                not pin.get("claims_withheld") and store.blocked(document)
            ):
                raise Refused(409, "선택한 과거 자료의 내용이나 판단이 바뀌었습니다.")
            return
        publication = pin.get("publication_revision")
        stamp = (
            version_revision(document.model_dump(mode="json"), version)
            if (publication or pin.get("revision_kind") == "analysis") and version is not None
            else revision(document.model_dump(mode="json"))
        )
        if (
            (version is not None and document.analysis_version != version)
            or ((publication or pin.get("source_revision")) not in (None, stamp))
            or (not pin.get("claims_withheld") and store.blocked(document))
        ):
            raise Refused(
                409, "답변에 사용한 자료의 버전이나 판단이 바뀌었습니다. 다시 질문해 주세요."
            )

    # Metadata only, shared collection reads once, bounded parallel block checks.
    with ThreadPoolExecutor(max_workers=min(8, len(turn.source_revisions))) as pool:
        list(pool.map(validate, turn.source_revisions))


def earlier_context(
    state: Any, turn: AgentTurn, questions: list[dict[str, Any]]
) -> list[dict[str, str]]:
    """History stays on screen; only usable evidence enters a new model context."""
    result = []
    for question in reversed(questions[-6:]):
        previous = state.agent_service.turns.get(turn.project_id, question["id"])
        if previous is not None:
            if previous.user != turn.user or previous.conversation_id != turn.conversation_id:
                continue
            if any(
                id in turn.source_revisions and pin != turn.source_revisions[id]
                for id, pin in previous.source_revisions.items()
            ):
                continue
            if any(
                id in turn.collection_revisions and imported != turn.collection_revisions[id]
                for id, imported in previous.collection_revisions.items()
            ):
                continue
            candidate = turn.model_copy(
                update={
                    "source_revisions": {**previous.source_revisions, **turn.source_revisions},
                    "collection_revisions": {
                        **previous.collection_revisions,
                        **turn.collection_revisions,
                    },
                }
            )
            try:
                validate_sources(state, candidate)
            except Refused:
                continue
            turn.source_revisions = candidate.source_revisions
            turn.collection_revisions = candidate.collection_revisions
        result.append(
            {
                "question": question["question"],
                "answer": (question.get("answer") or {}).get("message", "")[:2000],
            }
        )
    return list(reversed(result))


async def changed(turn: AgentTurn) -> None:
    """Wake local observers without waiting for a polling interval.

    Only the public shape is queued. Each observer rechecks membership and the current
    widest scope before sending it. Bounded queues never hold up a disconnected reader's run.
    """
    shown = view(turn)
    for queue in _OBSERVERS.get((turn.project_id, turn.id), ()):
        if queue.full():
            queue.get_nowait()
        queue.put_nowait(shown)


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

            async def sources(t: AgentTurn) -> None:
                await asyncio.to_thread(validate_sources, services.base.api.state, t)

            loop = AgentLoop(
                services.agent,
                services.model,
                tools,
                changed=changed,
                validate_sources=sources,
                record_trace=lambda trace: keep_trace(services.base.api.state.artifacts, trace),
            )
            if not turn.messages:
                history = await client.data("conversation", turn.conversation_id)
                internal = {
                    part
                    for q in history["questions"]
                    if q.get("status") == "chat" and q.get("parts")
                    for part in q["parts"]
                }
                previous = await asyncio.to_thread(
                    earlier_context,
                    services.base.api.state,
                    turn,
                    [
                        q
                        for q in history["questions"]
                        if q["id"] != turn.id
                        and q["id"] not in internal
                        and not q.get("agent_turn_id")
                        and not q.get("parent_id")
                        and not q.get("withheld")
                    ],
                )
                turn.messages = [
                    {
                        "role": "user",
                        "content": [
                            {
                                "text": (
                                    f"Calendar reference day: {turn.reference_day} (Asia/Seoul). "
                                    "Resolve relative periods from this day. The data's newest "
                                    "date describes availability, not today's date."
                                )
                            },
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
    from knoria_api.chat_capabilities import project_agent_enabled

    updates: asyncio.Queue[TurnView] | None = None
    observers = AsyncExitStack()
    try:
        turn = await asyncio.to_thread(services.agent.get, project, turn_id, user)
        if not await asyncio.to_thread(project_agent_enabled, services.base.api, project, user):
            yield {
                "type": "error",
                "code": "agent.off",
                "status": 409,
                "message": "이 프로젝트에서 사용할 수 있는 질문 경로가 없습니다.",
            }
            return
        updates = asyncio.Queue(maxsize=32)
        _OBSERVERS.setdefault((project, turn_id), set()).add(updates)
        api = services.base.api
        principal = Principal(user, user)
        realtime = cast(Runtime | None, getattr(api.state, "realtime", None))
        watch = realtime.watch(principal, project) if realtime else polling_watch
        changes = await observers.enter_async_context(
            watch("agent_turn", turn_id, services.base.poll_seconds)
        )
        claimed = await asyncio.to_thread(services.agent.claim, turn)
        if claimed is not None:
            launch(services, claimed)
        shown = await asyncio.to_thread(
            get_question,
            project,
            turn_id,
            principal,
            api.state.projects,
            api.state.questions,
            api.state.question_runner,
            services.agent.presented,
        )
        yield {
            "type": "accepted",
            "question_id": turn_id,
            "question": shown.model_dump(mode="json"),
            "model_id": turn.model_id,
            "model_fell_back": False,
        }
        seen: tuple[int, str] | None = None
        pending: TurnView | None = None
        while True:
            turn = await asyncio.to_thread(services.agent.get, project, turn_id, user)
            shown = await asyncio.to_thread(
                get_question,
                project,
                turn_id,
                principal,
                api.state.projects,
                api.state.questions,
                api.state.question_runner,
                services.agent.presented,
            )
            readable = await asyncio.to_thread(services.agent.readable, turn)
            withheld = shown.withheld or ("" if readable else "access.narrowed")
            current = pending or (updates.get_nowait() if not updates.empty() else view(turn))
            pending = None
            if withheld or turn.cancel_requested or turn.status in {"failed", "cancelled"}:
                current = view(turn, withheld=withheld)
                while not updates.empty():
                    updates.get_nowait()
            if seen != (current.revision, withheld) and (
                seen is None or current.revision >= seen[0] or withheld
            ):
                yield {
                    "type": "agent_turn",
                    "turn": current.model_dump(mode="json"),
                }
                seen = (current.revision, withheld)
            if turn.status in ENDED and updates.empty():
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
            if not updates.empty():
                continue
            # Heartbeats keep the SSE alive without reading its full durable records.
            # A remote checkpoint, a local draft, or the existing lease/deadline wakes it.
            now = datetime.now(UTC)
            deadline = min(turn.deadline, turn.lease_until or turn.deadline)
            changed_task = asyncio.create_task(changes.wait((deadline - now).total_seconds()))
            local_task = asyncio.create_task(updates.get())
            try:
                while True:
                    done, _ = await asyncio.wait(
                        [changed_task, local_task],
                        timeout=services.base.heartbeat,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    if done:
                        if local_task in done:
                            pending = local_task.result()
                        if changed_task in done:
                            changed_task.result()
                        break
                    yield {"type": "working"}
            finally:
                for task in (changed_task, local_task):
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task
    except (Refused, TurnChanged) as error:
        yield {
            "type": "error",
            "code": "agent.refused",
            "status": error.status_code if isinstance(error, Refused) else 409,
            "message": error.detail
            if isinstance(error, Refused)
            else "다른 실행이 이 턴을 처리 중입니다.",
        }
    finally:
        await observers.aclose()
        if updates is not None:
            listeners = _OBSERVERS.get((project, turn_id))
            if listeners is not None:
                listeners.discard(updates)
                if not listeners:
                    _OBSERVERS.pop((project, turn_id), None)
