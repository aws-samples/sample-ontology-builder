"""Agent turns are checkpoints plus ordinary Question records for existing readers."""

import hashlib
from datetime import date, datetime
from typing import Any, Literal, Self

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator, model_validator

from application.questions.answer_grounding import PROCEDURE_ASKED
from application.questions.local_time import LOCAL_ZONE
from application.questions.question_intake import ClarificationReply, QuestionInput
from application.questions.question_store import (
    AnsweredScope,
    KnowledgeAdded,
    Question,
    QuestionStatus,
    TermAnswer,
)
from core.query.answer import Answer
from core.query.scope_selection import ScopeSelection
from core.query.spec import Clarification, Option
from core.response_language import ResponseLanguage

PROMPT_VERSION = "agent-chat-14"
TurnStatus = Literal["queued", "running", "waiting", "completed", "cancelled", "failed"]
CallStatus = Literal["planned", "waiting", "running", "completed", "failed"]
ENDED = frozenset({"completed", "cancelled", "failed"})
Phase = Literal["understand", "knowledge", "documents", "query", "review", "compose", "wait"]


class TurnProgress(BaseModel):
    """Host-observed work, never model reasoning or customer text."""

    sequence: int
    phase: Phase
    call_id: str = ""
    stage: str = ""
    step: str = ""


# What the person is told the turn is doing (agent_steps): a stable code per step, its
# sentence made from fixed templates (agent_steps.TEMPLATES).
StepCode = Literal[
    "understanding",
    "retrying_model",
    "checking_definition",
    "choosing_service",
    "reading_documents",
    "reading_data",
    "waiting_for_data",
    "reviewing_results",
    "composing",
    "checking_answer",
    "coverage_repair",
    "preparing_knowledge",
    "searching_schema",
    "interpreting_question",
    "checking_data_dates",
    "running_query",
    "verifying_result",
    "finding_evidence",
]


class TurnStep(BaseModel):
    """One step of a turn as the person is told it: host-observed, its words only labels
    the person can already see (agent_steps.words), never model text or an id."""

    sequence: int
    step: StepCode
    call_id: str = ""
    words: dict[str, str | int] = {}
    started_at: datetime
    finished_at: datetime | None = None


class ReadyPart(BaseModel):
    """A data question of the turn whose result nothing left in the turn can change
    (agent_steps.settled): shown before the final answer. Its rows are read at the
    stream through the public question filter, never kept here."""

    part_id: str
    call_id: str
    index: int = 0
    of: int = 1
    ready_at: datetime


class CalculationReady(BaseModel):
    """A checked calculation still owned by its running evidence-gathering worker."""

    part_id: str
    call_id: str
    preview_id: str
    ready_at: datetime


class NarrationLine(BaseModel):
    """A sentence the person is told and kept as the turn works (agent_steps.narrate):
    the agent's own words before a tool call (source agent, its `text`), or a fact the
    host decided of a data result (source host, a fixed template filled with `words`)."""

    sequence: int
    source: Literal["agent", "host"]
    kind: str = ""
    call_id: str = ""
    text: str = ""
    words: dict[str, str | int] = {}
    at: datetime


class CurrentPlan(BaseModel):
    """A running calculation's latest public plan, replaced rather than narrated."""

    question_id: str
    revision: int = 0
    attempt: int = 0
    stage: str = ""
    step: str = ""
    measures: list[str] = []
    groups: list[str] = []
    filters: list[str] = []
    relationships: list[str] = []
    period: str = ""


class DocumentPassage(BaseModel):
    """A passage a document tool returned the turn (agent_evidence.kept_from): where it
    is in which document, and its words, as the tool gave them. The turn keeps the ones
    its final answer cites (agent_evidence.cited); a reader is shown those of documents
    they may see now (view)."""

    document_id: str
    document_name: str = ""
    collection_id: str = ""
    path: str = ""
    section: str = ""
    page: int | None = None
    segment: int | None = None
    last_modified: str = ""
    text: str = ""
    # The page it was read from, for a document a web source wrote (http(s) only).
    source_url: str = ""
    uri: str = ""
    via: Literal["search_documents", "get_document_evidence"]


class PublishedSection(BaseModel):
    """Complete source paragraph whose references and live access were checked."""

    id: str
    index: int
    text: str
    kinds: list[Literal["source", "project", "calculation"]]
    references: list[dict[str, Any]]


class BeginAnswerInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Whether the person asks for a procedure (answer_grounding.PROCEDURE_ASKED).
    procedure_asked: bool = Field(default=False, description=PROCEDURE_ASKED)


class ChoiceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = Field(
        min_length=1, max_length=120, description="The candidate's label, as tool results give it"
    )
    description: str = Field(
        min_length=1,
        max_length=500,
        description="One line, in the person's language, on what it counts or says",
    )
    ref: str = Field(
        min_length=1,
        max_length=300,
        description=(
            "The metric id, term, concept name or document id this option stands for, "
            "exactly as a tool result in this turn gave it. Never shown to the person"
        ),
    )


class ClarifyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["term", "choice"] = Field(
        description=(
            "term: which meaning a business word of the person's has (they may keep their "
            "answer as a term of the knowledge, for review); choice: which document, service "
            "or item this question is about (for this question only)"
        )
    )
    term: str = Field(min_length=1, max_length=100, description="The person's word, as written")
    question: str = Field(
        min_length=1, max_length=500, description="The question to the person, in their language"
    )
    options: list[ChoiceInput] = Field(min_length=2, max_length=6)

    def clarification(self) -> Clarification:
        return Clarification(
            kind=self.kind,
            term=self.term,
            question=self.question,
            options=[
                Option(label=o.label, description=o.description, meaning=o.description)
                for o in self.options
            ],
        )


class ChoiceGround(BaseModel):
    """What one option of the agent's own clarification stands for: an id one of the turn's
    tool results gave (agent_choices.grounds), never shown to the person."""

    ref: str
    kind: Literal["metric", "term", "concept", "document"]
    table: str = ""
    column: str = ""


class ClarificationBatchItem(BaseModel):
    """One explicit choice and the exact pending question the person reviewed."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    question_id: str = Field(min_length=1, max_length=240)
    knowledge_version: int = Field(ge=0)
    clarification: Clarification
    scope_selection: ScopeSelection | None = None
    reply: ClarificationReply

    @model_validator(mode="after")
    def bounded(self) -> Self:
        if len(self.model_dump_json().encode()) > 32_000:
            raise ValueError("A clarification reply item is too large")
        return self


class TurnInput(QuestionInput):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(min_length=16, max_length=80, pattern=r"^[a-zA-Z0-9_-]+$")
    reply_to: str = Field(default="", max_length=240)
    reply: ClarificationReply | None = None
    reply_batch: list[ClarificationBatchItem] = Field(default_factory=list, max_length=16)

    @field_validator("conversation_id")
    @classmethod
    def new_conversation(cls, value: str | None) -> str | None:
        return value or None

    @model_validator(mode="after")
    def valid_batch(self) -> Self:
        if not self.reply_batch:
            return self
        if len(self.reply_batch) < 2:
            raise ValueError("A reply batch needs at least two pending questions")
        if len({item.question_id for item in self.reply_batch}) != len(self.reply_batch):
            raise ValueError("A pending question can occur only once in a reply batch")
        first = self.reply_batch[0]
        if self.reply_to != first.question_id or self.reply != first.reply:
            raise ValueError("The first batch reply must match the reply anchor")
        if sum(len(item.model_dump_json().encode()) for item in self.reply_batch) > 128_000:
            raise ValueError("The clarification reply batch is too large")
        return self


class AgentLimits(BaseModel):
    model_calls: int = Field(default=8, ge=1, le=20)
    tool_calls: int = Field(default=12, ge=1, le=30)
    asks: int = Field(default=3, ge=1, le=6)
    seconds: int = Field(default=900, ge=1, le=1200)
    # A wire-size bound, independent of tokenization and the model's context window. The
    # instructions and the tools' schemas take 40,000 of it before a word is read, and it is
    # compacted from 80%: at 96,000 the fourth full result took the documents and definitions
    # of a turn from it, and its answer said it could not read them (2026-12-31). No turn may
    # hold more than 160,000: a runner of an earlier release reads no such turn.
    context_bytes: int = Field(default=160_000, ge=1000, le=160_000)
    result_bytes: int = Field(default=12_000, ge=256, le=24_000)
    output_tokens: int = Field(default=2048, ge=128, le=4096)
    admission_wait_seconds: int = Field(default=120, ge=1, le=300)


class ToolCall(BaseModel):
    id: str
    name: str
    arguments: dict[str, Any]
    # Only newly admitted first research calls require the private action note.
    # Persisted calls from an older release resume under their original contract.
    commentary_required: bool = False
    # Kept apart from shared MCP arguments so an older runner can resume the call.
    commentary: str | None = Field(default=None, exclude_if=lambda value: value is None)
    status: CallStatus = "planned"
    question_id: str = ""
    started_at: datetime | None = None
    finished_at: datetime | None = None
    elapsed_ms: int = 0
    # Private, bounded model evidence. Never returned by the turn API.
    result: dict[str, Any] | None = None


def _first_suffix(turn_id: str) -> str:
    """Separate from all model-assigned tool IDs, even one named after this slot."""
    return hashlib.sha256(f":{turn_id}".encode()).hexdigest()[:16]


def asked_first(question: Question) -> bool:
    """Whether the answerer started a worker for this exact question ahead of its ask."""
    turn = question.agent_turn_id
    return bool(turn) and question.id.endswith(f"-{_first_suffix(turn)}")


class AgentTurn(BaseModel):
    response_language: ResponseLanguage | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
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
    source_revisions: dict[str, dict[str, Any]] = Field(
        default_factory=dict, exclude_if=lambda value: not value
    )
    collection_revisions: dict[str, str] = Field(default_factory=dict, exclude_if=lambda v: not v)
    graph_manifest: str = Field(default="", exclude_if=lambda v: not v)
    graph_references: dict[str, dict[str, Any]] = Field(
        default_factory=dict, exclude_if=lambda v: not v
    )
    answer_sections: list[dict[str, Any]] = Field(default_factory=list, exclude_if=lambda v: not v)
    published_sections: list[PublishedSection] = Field(
        default_factory=list, exclude_if=lambda v: not v
    )
    composition_pending: bool = Field(default=False, exclude_if=lambda v: not v)
    # A research call was sent back once for its action note (agent.commentary_required):
    # the turn's later calls go on without one rather than spend model calls on it again.
    commentary_rejected: bool = Field(default=False, exclude_if=lambda v: not v)
    composition_id: str = Field(default="", exclude_if=lambda v: not v)
    # The texts the turn's data results that came back with rows compared a column with
    # (outside_parts.found_values): a later card asking of rows outside the default for
    # one of them is settled (its results leave the calls once in the transcript).
    found_values: list[str] = Field(default_factory=list, exclude_if=lambda v: not v)
    # What the turn's data results answered (their messages, else rows: answered_text), in
    # order: said beside a later data question's ask, which ends the turn (its results
    # leave the calls once in the transcript).
    answered_texts: list[str] = Field(default_factory=list, exclude_if=lambda v: not v)
    answer_coverage: dict[str, Any] = Field(default_factory=dict, exclude_if=lambda v: not v)
    coverage_checks: int = Field(default=0, exclude_if=lambda v: not v)
    coverage_repair_attempted: bool = Field(default=False, exclude_if=lambda v: not v)
    completion_ready: bool = Field(default=False, exclude_if=lambda v: not v)
    answer_check_pending: bool = Field(default=False, exclude_if=lambda v: not v)
    answer_check_call: str = Field(default="", exclude_if=lambda v: not v)
    answer_reference_retries: int = Field(default=0, exclude_if=lambda v: not v)
    # The turn is at a limit (its context, or the model or tool calls it has left): the
    # next response answers from what was gathered, with no further tool. Read under its
    # first name too, which a turn checkpointed by the release before may carry.
    # The host's final compose: "due" when the next response is made to call
    # compose_answer (the model ignored wrap_up), "sent" once it was asked.
    final_compose: Literal["", "due", "sent"] = Field(default="", exclude_if=lambda v: not v)
    wrap_up: bool = Field(
        default=False,
        validation_alias=AliasChoices("wrap_up", "context_wrap_up"),
        exclude_if=lambda v: not v,
    )
    # The documents' share of the turn is spent while no data question has run: the
    # room left is kept for one (agent_loop.DATA_ROOM); document tools are not run.
    documents_spent: bool = Field(default=False, exclude_if=lambda v: not v)
    # The answer composed before a coverage repair: the turn's answer, its missing parts
    # said, when the repair cannot land (agent_loop._answer_gathered).
    composed_fallback: dict[str, Any] = Field(default_factory=dict, exclude_if=lambda v: not v)
    # Legacy readers see scope=EVERYTHING and safely withhold independently granted
    # source answers from scoped readers; current readers recheck the original scope.
    source_scope: AnsweredScope | None = Field(default=None, exclude_if=lambda v: v is None)
    status: TurnStatus = "queued"
    finished_at: datetime | None = None
    cancel_requested: bool = False
    # Its end is written but stopping its data questions and showing that end are not
    # yet done (AgentService.settle): whoever reads it next finishes them, and until then
    # it keeps its person's slot.
    cleanup_pending: bool = Field(default=False, exclude_if=lambda v: not v)
    revision: int = 0
    lease: str = ""
    lease_until: datetime | None = None
    messages: list[dict[str, Any]] = []
    calls: list[ToolCall] = []
    question_ids: list[str] = []
    # The conversation's earlier data results this turn was given (agent_figures), each
    # with the knowledge version it was computed on: it may read them again by these ids,
    # and its words of them are held to them.
    earlier_results: dict[str, int | None] = Field(default_factory=dict, exclude_if=lambda v: not v)
    text: str = ""
    # The current response in progress. Kept separately from a completed answer.
    draft: str = ""
    progress: list[TurnProgress] = []
    # The person's view of the same work (agent_steps): the current step is the last.
    steps: list[TurnStep] = Field(default_factory=list, exclude_if=lambda v: not v)
    # The data results shown before the final answer, in the order they settled.
    ready: list[ReadyPart] = Field(default_factory=list, exclude_if=lambda v: not v)
    # The sentences the person is told as the turn works, accumulated (agent_steps).
    narration: list[NarrationLine] = Field(default_factory=list, exclude_if=lambda v: not v)
    current_plans: list[CurrentPlan] = Field(default_factory=list, exclude_if=lambda v: not v)
    calculation_previews: list[CalculationReady] = Field(
        default_factory=list, exclude_if=lambda v: not v
    )
    # The document passages the tools returned (agent_evidence.kept_from), bounded; once
    # the turn ends, those its answer cites (agent_evidence.cited), else none.
    document_evidence: list[DocumentPassage] = Field(
        default_factory=list, exclude_if=lambda v: not v
    )
    # When the person had a first useful result: the first ready part, else the answer.
    first_result_at: datetime | None = Field(default=None, exclude_if=lambda v: v is None)
    # Private feedback history: preview certificates are cleared or withdrawn, but
    # their readiness times remain observations, never proof of a settled result.
    response_preview_at: list[datetime] = Field(default_factory=list, exclude_if=lambda v: not v)
    # Private, durable at-most-once metric markers; never included in TurnView.
    response_timing_reported: bool = Field(default=False, exclude_if=lambda v: not v)
    display_timing_reported: bool = Field(default=False, exclude_if=lambda v: not v)
    error: str = ""
    model_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    model_usd: float | None = 0
    limits: AgentLimits = Field(default_factory=AgentLimits)
    prompt_version: str = PROMPT_VERSION
    reply_to: str = ""
    reply: ClarificationReply | None = None
    reply_batch: list[ClarificationBatchItem] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )
    reply_applied: bool = False
    clarification: Clarification | None = None
    # What each option of `clarification` stands for, in its order (agent_choices).
    choices: list[ChoiceGround] = []
    # A choice about an agent's original request, rather than the data engine's term reply.
    continuation_of: str = ""
    calendar_day: date | None = None
    # The word the person's answer to the agent's own term clarification taught: kept for
    # review when they said remember (a pending change), else applied to this turn alone.
    knowledge_added: KnowledgeAdded | None = None
    applied_answer: KnowledgeAdded | None = None

    @property
    def holds_slot(self) -> bool:
        """Running or about to, or ended with its cleanup still to finish."""
        return self.status not in ENDED or self.cleanup_pending

    @property
    def reference_day(self) -> date:
        return self.calendar_day or self.created_at.astimezone(LOCAL_ZONE).date()

    def advance(self, phase: Phase, call_id: str = "", *, stage: str = "", step: str = "") -> bool:
        from application.questions.agent_steps import follow

        follow(self, phase, call_id, stage=stage, step=step)
        last = self.progress[-1] if self.progress else None
        if last and (last.phase, last.call_id, last.stage, last.step) == (
            phase,
            call_id,
            stage,
            step,
        ):
            return False
        self.progress = [
            *self.progress,
            TurnProgress(
                sequence=last.sequence + 1 if last else 1,
                phase=phase,
                call_id=call_id,
                stage=stage,
                step=step,
            ),
        ][-128:]
        return True

    def result_ids(self) -> list[str]:
        # Checkpointed before intake: even a child arriving before the next poll is
        # already associated with this turn.
        return list(
            dict.fromkeys(
                [*self.question_ids, *(c.question_id for c in self.calls if c.question_id)]
            )
        )

    def question_id_for(self, call_id: str) -> str:
        suffix = hashlib.sha256(f"{self.id}:{call_id}".encode()).hexdigest()[:16]
        return f"question-{self.created_at:%Y%m%d%H%M%S%f}-{suffix}"

    @property
    def first_question_id(self) -> str:
        """A worker can look for this ID before the first response names its tools."""
        return f"question-{self.created_at:%Y%m%d%H%M%S%f}-{_first_suffix(self.id)}"

    @property
    def opening(self) -> bool:
        """An original question, with no reply, recovery or earlier tool invocation."""
        return not (
            self.knowledge_version is None
            or self.model_calls
            or self.messages
            or self.calls
            or self.reply_to
            or self.reply
            or self.reply_batch
            or self.continuation_of
            or self.cancel_requested
            or self.source_scope
            or self.source_revisions
            or self.collection_revisions
        )

    def display(self) -> Question:
        """Only existing fields/statuses: an old release can read every displayed turn."""
        status: QuestionStatus = (
            "cancelled"
            if self.status == "cancelled"
            else "failed"
            if self.status == "failed"
            else "needs_clarification"
            if self.status == "completed" and self.clarification is not None
            else "chat"
            if self.status == "completed"
            else "running"
        )
        return Question(
            id=self.id,
            project_id=self.project_id,
            conversation_id=self.conversation_id,
            question=self.question,
            response_language=self.response_language,
            asked_by=self.user,
            asked_at=self.created_at,
            status=status,
            model_id=self.model_id,
            reference_day=self.reference_day,
            term_answer=TermAnswer(
                question_id=self.reply_to,
                option=self.reply.option,
                text=self.reply.text,
                scope_selection_id=self.reply.scope_selection_id,
                selected_parts=self.reply.selected_parts,
            )
            if self.reply_to and self.reply
            else None,
            finished_at=self.finished_at,
            knowledge_added=self.knowledge_added,
            applied_answer=self.applied_answer,
            cancel_requested=self.cancel_requested,
            answered_within=self.scope,
            source_access_guard=self.source_scope is not None,
            parts=self.result_ids(),
            error=self.error if status == "failed" else "",
            answer=Answer(
                question=self.question,
                status="needs_clarification" if self.clarification else "chat",
                message=self.text,
                clarification=self.clarification,
                knowledge_version=self.knowledge_version or 0,
                coverage=self.answer_coverage,
            )
            if status in {"chat", "needs_clarification"}
            else None,
        )


class CallView(BaseModel):
    id: str
    name: str
    status: CallStatus
    elapsed_ms: int


class NarrationView(BaseModel):
    """A narration line as served with its turn (docs/engineering/agents.md): its
    sentence in the turn's language, as the stream's `narration` event said it."""

    sequence: int
    source: Literal["agent", "host"]
    kind: str = ""
    text: str
    # When it was said, on the server's clock (the steps' `started_at` too), so a reopened
    # turn places each line under the step it was said in. None: not recorded.
    at: datetime | None = None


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
    revision: int = 0
    draft: str = ""
    progress: list[TurnProgress] = []
    # The same scoped step history served by SSE, available when reopening a finished turn.
    progress_detail: dict[str, Any] | None = None
    withheld: str = ""
    # What the turn told the person as it worked, kept after it ends (agent_steps).
    narration: list[NarrationView] = []
    current_plans: list[CurrentPlan] = []
    calculation_previews: list[CalculationReady] = []
    # The document passages its answer cites, of documents its reader may see now.
    document_evidence: list[DocumentPassage] = []
    published_sections: list[PublishedSection] = []


def view(
    turn: AgentTurn, *, withheld: str = "", readable_documents: set[str] | None = None
) -> TurnView:
    """`readable_documents`: the documents its reader may see now (AgentService
    .documents_readable); None shows no document passage."""
    from application.questions.agent_steps import progress_event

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
                "revision",
            }
        ),
        calls=[]
        if withheld
        else [
            CallView(**call.model_dump(include={"id", "name", "status", "elapsed_ms"}))
            for call in turn.calls
        ],
        question_ids=[] if withheld else turn.result_ids(),
        draft="" if withheld or turn.cancel_requested or turn.status in ENDED else turn.draft,
        progress=[] if withheld else turn.progress,
        progress_detail=(
            progress_event(
                turn, now=turn.finished_at, readable_documents=readable_documents or set()
            )
            if not withheld and turn.status in ENDED
            else None
        ),
        withheld=withheld,
        narration=[] if withheld else narration_views(turn),
        current_plans=(
            [] if withheld or turn.cancel_requested or turn.status in ENDED else turn.current_plans
        ),
        calculation_previews=(
            []
            if withheld or turn.cancel_requested or turn.status in ENDED
            else turn.calculation_previews
        ),
        document_evidence=passages_shown(turn, readable_documents) if not withheld else [],
        published_sections=[]
        if withheld or turn.cancel_requested or turn.status in {"failed", "cancelled"}
        else turn.published_sections,
    )


def passages_shown(turn: AgentTurn, readable: set[str] | None) -> list[DocumentPassage]:
    """The passages its ended answer cites whose document `readable` holds."""
    if turn.status != "completed" or turn.clarification is not None or not readable:
        return []
    return [p for p in turn.document_evidence if p.document_id in readable]


def narration_views(turn: AgentTurn) -> list[NarrationView]:
    """The turn's narration lines, each said in its language (agent_steps.narration_text)."""
    from application.questions.agent_steps import PLAN_KINDS, narration_text

    language = turn.response_language or "ko"
    return [
        NarrationView(
            sequence=line.sequence,
            source=line.source,
            kind=line.kind,
            text=text,
            at=line.at,
        )
        for line in turn.narration
        if line.kind not in PLAN_KINDS and (text := narration_text(line, language))
    ]
