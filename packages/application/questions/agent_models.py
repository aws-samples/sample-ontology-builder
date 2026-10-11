"""Agent turns are checkpoints plus ordinary Question records for existing readers."""

import hashlib
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from application.questions.question_intake import ClarificationReply, QuestionInput
from application.questions.question_store import AnsweredScope, Question, QuestionStatus
from core.query.answer import Answer

PROMPT_VERSION = "agent-chat-1"
TurnStatus = Literal["queued", "running", "waiting", "completed", "cancelled", "failed"]
CallStatus = Literal["planned", "waiting", "running", "completed", "failed"]
ENDED = frozenset({"completed", "cancelled", "failed"})


class TurnInput(QuestionInput):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(min_length=16, max_length=80, pattern=r"^[a-zA-Z0-9_-]+$")
    reply_to: str = Field(default="", max_length=240)
    reply: ClarificationReply | None = None


class AgentLimits(BaseModel):
    model_calls: int = Field(default=8, ge=1, le=20)
    tool_calls: int = Field(default=12, ge=1, le=30)
    asks: int = Field(default=3, ge=1, le=6)
    seconds: int = Field(default=900, ge=1, le=1200)
    # A wire-size bound, independent of tokenization and the model's context window.
    context_bytes: int = Field(default=96_000, ge=1000, le=160_000)
    result_bytes: int = Field(default=12_000, ge=256, le=24_000)
    output_tokens: int = Field(default=2048, ge=128, le=4096)
    admission_wait_seconds: int = Field(default=120, ge=1, le=300)


class ToolCall(BaseModel):
    id: str
    name: str
    arguments: dict[str, Any]
    status: CallStatus = "planned"
    question_id: str = ""
    started_at: datetime | None = None
    finished_at: datetime | None = None
    elapsed_ms: int = 0
    # Private, bounded model evidence. Never returned by the turn API.
    result: dict[str, Any] | None = None


class AgentTurn(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: str
    project_id: str
    user: str
    request_id: str
    conversation_id: str
    question: str
    model_id: str
    created_at: datetime
    deadline: datetime
    scope: AnsweredScope
    knowledge_version: int | None = None
    status: TurnStatus = "queued"
    finished_at: datetime | None = None
    cancel_requested: bool = False
    revision: int = 0
    lease: str = ""
    lease_until: datetime | None = None
    messages: list[dict[str, Any]] = []
    calls: list[ToolCall] = []
    question_ids: list[str] = []
    text: str = ""
    error: str = ""
    model_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    model_usd: float | None = 0
    limits: AgentLimits = Field(default_factory=AgentLimits)
    prompt_version: str = PROMPT_VERSION
    reply_to: str = ""
    reply: ClarificationReply | None = None
    reply_applied: bool = False

    def question_id_for(self, call_id: str) -> str:
        suffix = hashlib.sha256(f"{self.id}:{call_id}".encode()).hexdigest()[:16]
        return f"question-{self.created_at:%Y%m%d%H%M%S%f}-{suffix}"

    def display(self) -> Question:
        """Only existing fields/statuses: an old release can read every displayed turn."""
        status: QuestionStatus = (
            "cancelled"
            if self.status == "cancelled"
            else "failed"
            if self.status == "failed"
            else "chat"
            if self.status == "completed"
            else "running"
        )
        return Question(
            id=self.id,
            project_id=self.project_id,
            conversation_id=self.conversation_id,
            question=self.question,
            asked_by=self.user,
            asked_at=self.created_at,
            status=status,
            model_id=self.model_id,
            finished_at=self.finished_at,
            cancel_requested=self.cancel_requested,
            answered_within=self.scope,
            parts=self.question_ids,
            error=self.error if status == "failed" else "",
            answer=Answer(
                question=self.question,
                status="chat",
                message=self.text,
                knowledge_version=self.knowledge_version or 0,
            )
            if status == "chat"
            else None,
        )


class CallView(BaseModel):
    id: str
    name: str
    status: CallStatus
    elapsed_ms: int


class TurnView(BaseModel):
    id: str
    conversation_id: str
    status: TurnStatus
    cancel_requested: bool
    created_at: datetime
    finished_at: datetime | None
    model_id: str
    calls: list[CallView]
    question_ids: list[str]
    model_calls: int
    input_tokens: int
    output_tokens: int
    model_usd: float | None
    withheld: str = ""


def view(turn: AgentTurn, *, withheld: str = "") -> TurnView:
    return TurnView(
        **turn.model_dump(
            include={
                "id",
                "conversation_id",
                "status",
                "cancel_requested",
                "created_at",
                "finished_at",
                "model_id",
                "model_calls",
                "input_tokens",
                "output_tokens",
                "model_usd",
            }
        ),
        calls=[]
        if withheld
        else [
            CallView(**call.model_dump(include={"id", "name", "status", "elapsed_ms"}))
            for call in turn.calls
        ],
        question_ids=[] if withheld else turn.question_ids,
        withheld=withheld,
    )
