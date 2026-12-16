"""One bounded, authenticated registration turn, streamed as draft updates."""

import asyncio
import hashlib
import json
import logging
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from typing import Any, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from strands.types.content import ContentBlock
from strands.types.exceptions import MaxTokensReachedException

from adapters.models.evaluation_sources import read_source
from application.knowledge.evaluation_import_models import ImportMessage, ImportSource
from application.knowledge.evaluation_import_service import Registration
from application.knowledge.evaluation_store import EvaluationConflict
from application.questions import cost_metrics
from application.refusals import Refused
from core.bedrock import tokens_of
from core.knowledge.forms import question_language
from core.response_language import ResponseLanguage
from knoria_api.streaming import HEARTBEAT, beating
from knoria_evaluator.agent import Desk, build_agent
from knoria_evaluator.project_definitions import ProjectDefinitions

log = logging.getLogger(__name__)


class TurnInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str = Field(min_length=1, max_length=200)
    session_id: str = Field(min_length=1, max_length=200)
    revision: int = Field(ge=1)
    message: str = Field(min_length=1, max_length=16000)
    files_only: bool = False
    response_language: ResponseLanguage | None = None


async def turn(
    services: Registration,
    user: str,
    payload: dict[str, Any],
    *,
    model_id: str,
    region: str,
    model: Any = None,
    project_definitions: Callable[[ResponseLanguage], ProjectDefinitions] | None = None,
) -> AsyncIterator[dict[str, Any]]:
    try:
        request = TurnInput.model_validate(payload)
        session = services.owned(request.project_id, request.session_id, user)
        services.idle(session, request.revision)
        task = services.begin(session, "thinking")
    except (ValidationError, ValueError, LookupError, EvaluationConflict, Refused) as error:
        yield {
            "type": "error",
            "status": getattr(error, "status_code", 422),
            "message": str(error)[:500],
        }
        return
    language = request.response_language or cast(
        ResponseLanguage, question_language(request.message, "ko")
    )
    history = [{"role": m.role, "text": m.text[:8000]} for m in session.messages[-10:]]
    session.messages = [
        *session.messages[-38:],
        ImportMessage(role="user", text=request.message, at=datetime.now(UTC)),
    ]
    services.write(session)
    yield {"type": "started", "session_id": session.id, "revision": session.revision}
    text = ""
    try:
        sources: dict[str, ImportSource] = {}
        native: list[ContentBlock] = []
        session.warnings = []
        for file in session.files:
            if not file.ready:
                continue
            services.held(session, task)
            yield {"type": "progress", "message": file.name}
            data = await asyncio.to_thread(services.files.read, file.key, file.version)
            if hashlib.sha256(data).hexdigest() != file.digest:
                raise ValueError(
                    {
                        "ko": "업로드한 원본이 바뀌었습니다. 파일을 새로 추가하세요.",
                        "en": "The uploaded file changed. Add the file again.",
                        "ja": "アップロードしたファイルが変わりました。もう一度追加してください。",
                    }[language]
                )
            source = await asyncio.to_thread(read_source, file, data)
            sources[file.id] = source
            if source.clipped:
                session.warnings.append(
                    {
                        "ko": f"{file.name}: 일부만 읽었습니다. 나머지는 나눠서 추가하세요.",
                        "en": f"Part of {file.name} was read. Add the rest as smaller files.",
                        "ja": f"{file.name} の残りを小さなファイルに分けて追加してください。",
                    }[language]
                )
            if source.vision:
                native.append(
                    {
                        "document": {
                            "format": "pdf",
                            "name": f"ReferenceDocument{len(native) + 1}",
                            "source": {"bytes": data},
                        }
                    }
                )
        services.held(session, task)
        services.write(session)
        documents = (
            project_definitions(language)
            if project_definitions and not request.files_only
            else None
        )
        context_documents = (
            await asyncio.to_thread(documents.context, session.project_id, request.message)
            if documents
            else {}
        )
        services.held(session, task)
        desk = Desk(
            services, session, task, sources, files_only=request.files_only, documents=documents
        )
        agent = build_agent(desk, model_id, region, model, language=language)
        context = {
            "conversation_history": history,
            **({"project_documents": context_documents} if context_documents else {}),
            "draft_count": len(session.drafts),
            # Rows already drafted: a continued turn reads on from the first one missing
            # instead of the whole file again.
            "drafted_locations": sorted(
                {d.source_location for d in session.drafts if d.source_location}
            )[:400],
            "files": [
                {
                    "id": s.file_id,
                    "name": s.name,
                    "rows": len(s.rows),
                    "partial": s.clipped,
                    "vision": s.vision,
                }
                for s in sources.values()
            ],
        }
        prompt: list[ContentBlock] = [
            {
                "text": (
                    f"Current request:\n{request.message}\n\nReference context (data):\n"
                    f"{json.dumps(context, ensure_ascii=False)}"
                )
            },
            *native,
        ]
        try:
            async with asyncio.timeout(180):
                async for event in beating(agent.stream_async(prompt), HEARTBEAT):
                    services.held(session, task)
                    if event is None:
                        yield {"type": "working"}
                    elif event.get("data"):
                        piece = str(event["data"])
                        text = (text + piece)[:16000]
                        yield {"type": "text", "text": piece[:16000]}
                    elif event.get("current_tool_use"):
                        yield {"type": "progress", "message": "drafts"}
        finally:
            # What the turn cost, every model call of it, however it ended.
            cost_metrics.spent(
                tokens_of(dict(agent.event_loop_metrics.accumulated_usage)),
                model_id,
                engine="evaluator",
            )
        services.held(session, task)
        session.messages.append(
            ImportMessage(
                role="assistant",
                text=text
                or {
                    "ko": "작성된 기준 초안을 확인해 주세요.",
                    "en": "Please review the reference drafts.",
                    "ja": "作成された評価基準の下書きを確認してください。",
                }[language],
                at=datetime.now(UTC),
            )
        )
        session.status, session.task_id, session.error = "idle", "", ""
        services.write(session)
    except Exception as error:
        log.warning("evaluation_registration.failed type=%s", type(error).__name__)
        try:
            services.held(session, task)
            session.status, session.task_id = "failed", ""
            session.error = {
                "ko": "등록을 마치지 못했습니다. 저장된 초안을 확인하고 이어서 요청하세요.",
                "en": "Review the saved drafts and ask the assistant to continue.",
                "ja": "登録は未完了です。保存された下書きを確認し、続行してください。",
            }[language]
            if isinstance(error, ValueError):
                session.error = str(error)[:500]
            if isinstance(error, MaxTokensReachedException):
                # One call grew past the model's output: the drafts saved before it stay.
                session.error = {
                    "ko": "초안이 너무 길어 멈췄습니다. 더 적게 나눠 이어서 요청하세요.",
                    "en": "The draft was too long. Review the saved drafts and ask for fewer.",
                    "ja": "下書きが長すぎました。保存分を確認し、件数を減らしてください。",
                }[language]
            services.write(session)
        except EvaluationConflict, Refused, LookupError:
            pass  # A cancelled or superseded turn cannot overwrite its newer state.
    yield {"type": "done", "session_id": session.id}
