"""Conversations and the questions asked in them, answers included."""

import builtins
import json
import logging
import random
import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal, Protocol, Self

from pydantic import (
    BaseModel,
    Field,
    PrivateAttr,
    ValidationInfo,
    computed_field,
    field_validator,
    model_validator,
)
from pydantic.json_schema import SkipJsonSchema

from application.questions import later_specs
from core.knowledge.model import STORED, Assumption, TermKnowledge
from core.query.answer import Answer
from core.query.column_schema import ColumnSchema, read_schema
from core.query.firewall import EVERYTHING, DataScope
from core.query.notes import Note
from core.query.path import parallel_types
from core.query.row_scope import rows_read, rows_stored
from core.query.spec import QuerySpec
from core.response_language import ResponseLanguage

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py): worker, api,


log = logging.getLogger(__name__)

# DynamoDB refuses an item over 400 KB (its names and values in UTF-8 bytes). A question
# larger than this, its answer's rows and all, keeps its body in S3 and the item a key to
# it: stored at any size, rather than left running when its answer cannot be written.
INLINE_MOST = 350_000

# chat: not a question about the data (a greeting), replied to in words. split: asking
# independent computations, answered as its parts (Question.parts), each on its own.
# cancelled: stopped by its asker while it was answered (Question.cancel_requested).
QuestionStatus = Literal[
    "running",
    "answered",
    "needs_clarification",
    "clarified",
    "not_answerable",
    "failed",
    "chat",
    "split",
    "cancelled",
]


class QuestionChanged(Exception):
    """The question was written since it was read (its rev moved): read it again."""

    def __init__(self, project_id: str, question_id: str) -> None:
        super().__init__(f"question {question_id} of {project_id} was written since it was read")
        self.project_id, self.question_id = project_id, question_id


class LeaseLost(QuestionChanged):
    """The question is held by another run's lease now (claim): the run that read it,
    past its own, writes nothing of its answer."""


class ConversationMissing(Exception):
    """A question asked in a conversation that is not there: not written."""

    code = "question.conversation_missing"

    def __init__(self, project_id: str, conversation_id: str) -> None:
        super().__init__(f"[{self.code}] {project_id}: 대화 {conversation_id}가 없습니다.")
        self.project_id = project_id
        self.conversation_id = conversation_id


class Conversation(BaseModel):
    id: str
    project_id: str
    title: str
    created_by: str
    created_at: datetime
    updated_at: datetime


class TermAnswer(BaseModel):
    """How the user answered a clarification: one of its options, or in words."""

    question_id: str
    option: int | None = None
    text: str | None = None
    # Kept as a term of the knowledge (waiting for review) only when the user says so;
    # otherwise the answer serves this question alone.
    remember: bool = False
    scope_selection_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    selected_parts: list[int] | None = Field(default=None, exclude_if=lambda value: value is None)


class KnowledgeAdded(BaseModel):
    """A word the question taught: a pending change until an editor applies it."""

    term: str
    meaning: str
    change_id: str | None = None
    # Set on words taught before they waited for review: the version they went into.
    version: int | None = None
    # An answer to Knoria's proposals (core.knowledge.model.Assumption): the one agreed to
    # is this conversation's assumption, carried to its later questions; never taught.
    assumption: Assumption | None = Field(default=None, exclude_if=lambda value: value is None)
    # The structure the reply was minted into (core.query.held.HeldDefinition, as stored):
    # the conversation's later questions apply it as it was minted, with no model call.
    # Never served (it is the code's, not the reader's): stored as stored_json writes it.
    held: SkipJsonSchema[dict[str, Any] | None] = Field(default=None, exclude=True)
    # The documents whose words its meaning is in (core.knowledge.model.TermKnowledge.documents).
    documents: SkipJsonSchema[builtins.list[str]] = Field(default=[], exclude_if=lambda v: not v)

    @classmethod
    def of(cls, term: TermKnowledge, change_id: str | None = None) -> Self:
        """What a question keeps of the word it taught, or that was applied to it."""
        return cls(
            term=term.term,
            meaning=term.meaning,
            change_id=change_id,
            assumption=term.assumption,
            held=term.held,
            documents=term.documents,
        )


class AnsweredScope(BaseModel):
    """The data scope a question's answer was made within (core.query.firewall.DataScope,
    as it is stored): what its asker could read when the answer was computed, the reach
    of everything it says beside its SQL (its message, its reading of the question, a
    choice asked back). answer_scope shows it again only while the reader's scope now
    covers this one."""

    tables: builtins.list[str] | None = None  # None: every table
    denied_columns: builtins.list[str] = []
    no_star: builtins.list[str] = []
    # The rows it could read (core.query.row_scope.rows_stored); none: every row.
    rows: builtins.list[dict[str, Any]] = Field(default=[], exclude_if=lambda v: not v)
    # The documents it could be read with beside the data, as they were granted
    # (DataScope.documents: a document, a collection by its own name, not what it held).
    # None: every document (a reader of all of the data), or made before they were kept.
    documents: builtins.list[str] | None = Field(default=None, exclude_if=lambda v: v is None)

    @classmethod
    def of(cls, scope: DataScope) -> Self:
        return cls(
            tables=None if scope.tables is None else sorted(scope.tables),
            denied_columns=sorted(scope.denied_columns),
            no_star=sorted(scope.no_star),
            rows=rows_stored(scope.rows),
            documents=None if scope == EVERYTHING else sorted(scope.documents),
        )

    def as_scope(self) -> DataScope:
        """The scope kept. The documents a collection granted holds are not kept with it
        (DataScope.collected): its reader reads none of them until they are found again."""
        return DataScope(
            tables=None if self.tables is None else frozenset(self.tables),
            denied_columns=frozenset(self.denied_columns),
            no_star=frozenset(self.no_star),
            rows=rows_read(self.rows),
            documents=frozenset(self.documents or ()),
        )


class OntopRun(BaseModel):
    """The same question through the other engine: SPARQL over the mapping, SQL by Ontop."""

    status: Literal["running", "answered", "not_answerable", "failed"]
    sparql: str = ""
    sql: str = ""
    columns: list[str] = []
    # Each column's type as the engine said it, as an answer's (Answer.column_types).
    column_types: list[str] = []
    column_schema: ColumnSchema | None = Field(default=None, exclude_if=lambda value: value is None)
    rows: list[list[str | None]] = []
    message: str = ""
    # When it was asked for: past its deadline unanswered, it failed (deadlines.py).
    started_at: datetime | None = None
    # More rows than an answer shows: its rows are the first of them, not compared.
    truncated: bool = False
    # Whether its result equals the QuerySpec answer's, compared as in the evaluation.
    same_as_answer: bool | None = None
    elapsed_ms: int = 0
    # The scope it was asked within (AnsweredScope): what its asker could read when it
    # ran, the reach of its SPARQL and its message. None: compared before it was kept, or
    # not run (refused before it started). Never served (it names tables its reader may
    # not see): stored as the question's answered_within is (stored_json); answer_scope
    # shows what it said again only while the reader's scope covers this one.
    compared_within: AnsweredScope | None = Field(default=None, exclude=True)

    @field_validator("column_schema", mode="before")
    @classmethod
    def _read_column_schema(cls, value: object, info: ValidationInfo) -> ColumnSchema | None:
        return read_schema(info.data.get("columns", []), value)

    @model_validator(mode="after")
    def _types_parallel(self) -> Self:
        parallel_types(self.columns, self.column_types)
        if self.status != "answered":
            self.column_schema = None
        return self

    def model_copy(self, *, update: Mapping[str, Any] | None = None, deep: bool = False) -> Self:
        fields = dict(update or {})
        if {"columns", "sql"} & fields.keys() and "column_schema" not in fields:
            fields["column_schema"] = None
        result = super().model_copy(update=fields, deep=deep)
        result.column_schema = (
            read_schema(result.columns, result.column_schema)
            if result.status == "answered"
            else None
        )
        return result


class FullResult(BaseModel):
    """Every row of an answer the screen cut, read again and left in a file for its asker
    (application.questions.full_result): one run of it at a time, and what it made, kept for a
    while. Never served, as the question's lease is not: its reader is told its state by a
    route of its own, once they are seen to read the answer still."""

    # The run's own name: its file's too, and the one its writes hold the record by.
    id: str
    # cancelled: stopped by its asker. A run finds so at its next look, and stops its query.
    status: Literal["running", "ready", "failed", "cancelled"] = "running"
    # When it was asked for, then when its run began: its deadline counts from here.
    started_at: datetime
    begun: bool = False
    ended_at: datetime | None = None
    # What it is of: the SQL stored with the answer, the titles its columns are given, and the
    # data scope it is read within. Asked for again alike, it is given again.
    sql_sha256: str
    titles: list[str] = []
    within: AnsweredScope
    rows: int = 0
    size_bytes: int = 0
    # What its queries were billed, whether it was made or not.
    billed_bytes: int = 0
    # Why it was not made, as a job's error is kept: "[code] words".
    error: str = ""


class RunLease(BaseModel):
    """The one run answering a question now: claimed by it (claim), named by a token of
    its own that each of its writes names (holds), and held until `until`, past which
    the run has stopped for certain and another delivery may claim it again."""

    token: str
    until: datetime


class QuestionProgress(BaseModel):
    """A recorded progress transition, replayable without rerunning a model or query."""

    sequence: int
    stage: str
    step: str
    tried: list[str] = []


class PlannedMeasure(BaseModel):
    metric: str = ""
    # Its result column's name: what the person is shown of it once answered.
    label: str = ""


class PlannedCalculation(BaseModel):
    """What a running question's calculation is about to compute, kept as its SQL is about
    to run (spec_running.plans) and replaced by the next: its measures, its period (stated
    days, the latest data, or the whole period) and the default filters' terms it applies.
    Said to the person watching before the rows come (agent_steps.narrate_plan); served as
    what the question says beside its rows (answer_scope.SAID_QUESTION)."""

    measures: list[PlannedMeasure] = []
    start: date | None = None
    end: date | None = None
    latest: str = ""
    whole: bool = False
    default_filters: list[str] = []
    # Replaced with each validated plan, never a transcript of abandoned attempts.
    attempt: int = 0
    revision: int = 0
    groups: list[str] = []
    relationships: list[str] = []


def planned_of(spec: QuerySpec, notes: Sequence[Note], *, attempt: int = 0) -> PlannedCalculation:
    """`spec`, about to run, and the notes said of it so far, as planned."""
    said = {n.code: n.params for n in notes}
    terms = [str(n.params.get("term", "")) for n in notes if n.code == "scope.default_filter"]
    period = spec.period
    return PlannedCalculation(
        measures=[PlannedMeasure(metric=m.metric or "", label=m.label) for m in spec.measures][:12],
        start=period.start if period else None,
        end=period.end if period else None,
        latest="" if period else str(said.get("period.latest", {}).get("latest", "")),
        whole=period is None and "period.whole" in said,
        default_filters=list(dict.fromkeys(t for t in terms if t))[:6],
        attempt=attempt,
        groups=[dimension.label for dimension in spec.dimensions if dimension.label][:12],
        relationships=[
            f"{n.params.get('reference', '')}: {n.params['relationship']}".lstrip(": ")
            for n in notes
            if n.code == "join.selected" and n.params.get("relationship")
        ][:12],
    )


class QuestionSpend(BaseModel):
    """What a question spent that ended with no answer to carry it (failed): its model
    calls' tokens and its queries' billed bytes. A failure is no answer: kept beside its
    error, never as one."""

    tokens: dict[str, int] = {}
    billed_bytes: int = 0


class CalculationPreview(BaseModel):
    """A checked calculation while its worker still gathers auxiliary evidence."""

    id: str
    revision: int
    created_at: datetime
    expires_at: datetime
    # Filled by a fresh scoped read, never taken from the stored certificate. Readers
    # measure remaining life on their monotonic clock, not a possibly skewed wall clock.
    observed_at: datetime | None = Field(default=None, exclude_if=lambda value: value is None)
    answer: Answer


class PendingCalculation(CalculationPreview):
    """Private storage proof. Public reads construct CalculationPreview only."""

    run_token: str


class Question(BaseModel):
    response_language: ResponseLanguage | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    id: str
    project_id: str
    conversation_id: str = ""
    question: str
    asked_by: str
    asked_at: datetime
    status: QuestionStatus
    # While it runs: the path now trying (queryspec, ontop, direct), and its step
    # (interpret, retry, query, review; empty while a later path reads and runs).
    stage: str = ""
    step: str = ""
    # The paths tried before the one now trying that did not answer, in order.
    tried: list[str] = []
    # Stored with the same conditional write as its current step. Read separately by
    # the progress API, after the usual ownership/scope check; not a second answer DTO.
    progress: list[QuestionProgress] = Field(default_factory=list, exclude=True)
    # While it runs: what its calculation is about to compute (PlannedCalculation).
    planned: PlannedCalculation | None = Field(default=None, exclude_if=lambda value: value is None)
    # When the worker began it: its deadline counts from here, or from asked_at before
    # (an invoke can wait in Lambda's queue).
    started_at: datetime | None = None
    finished_at: datetime | None = None
    answer: Answer | None = None
    # Only within_scope fills the public field. Direct serialization of a stored
    # question never publishes an unprojected calculation or its run token.
    pending_calculation: PendingCalculation | None = Field(default=None, exclude=True)
    calculation_preview: CalculationPreview | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    error: str = ""
    # A failed question's spend (QuestionSpend); None: none, or it is on its answer.
    spent: QuestionSpend | None = Field(default=None, exclude_if=lambda value: value is None)
    # Asked again after the user answered a clarification: first the answer becomes a
    # term of the knowledge, then the question is answered with it.
    term_answer: TermAnswer | None = None
    knowledge_added: KnowledgeAdded | None = None
    # The answer to a clarification this question was answered with, kept nowhere else.
    applied_answer: KnowledgeAdded | None = None
    # Assumptions of the answer (by index) the user confirmed into terms.
    remembered: list[int] = []
    ontop: OntopRun | None = None
    # Its answer's whole result, made or being made into a file (FullResult). Never served.
    full_result: FullResult | None = Field(default=None, exclude=True)
    # The scope its answer was made within (AnsweredScope); None: answered before it was
    # kept, or not answered yet. Never served (it names tables its reader may not see):
    # the question store writes it (stored_json), as its lease.
    answered_within: AnsweredScope | None = Field(default=None, exclude=True)
    source_access_guard: bool = Field(default=False, exclude_if=lambda value: not value)
    # Confirmed right by an editor: the example it became.
    verified_id: str = ""
    # Its asker (or a member who read it) said the answer did not help (gap_queue): an
    # explicit signal only, with their words if they gave any. Additive: a release that
    # does not know it reads the question without it.
    feedback: Literal["down"] | None = Field(default=None, exclude_if=lambda value: value is None)
    feedback_reason: str = Field(default="", max_length=500, exclude_if=lambda value: not value)
    # A question split in parts (status split): the parts' ids, in order. A part: the
    # question it was split from. A part is asked at its question's time, in its
    # conversation, by its person: it reads that day and that history, and its scope.
    parts: list[str] = []
    parent_id: str = ""
    # Explicitly selected long splits keep a bounded waiting budget per queue position.
    part_index: int | None = Field(
        default=None, ge=0, le=15, exclude_if=lambda value: value is None
    )
    # A calculation requested inside an agent turn, not another message from its user.
    # Separate from parent_id, which belongs to the query engine's split/admission rules.
    agent_turn_id: str = ""
    # Such a calculation's person's own words (the turn's question and reply): a service
    # the agent wrote into it and the person never said is said so (service_choice).
    person_words: str = Field(default="", exclude_if=lambda value: not value)
    # Who its person said they are in the conversation ("I am <user>": asker.stated_asker):
    # asked back of the rows outside the default on every path (outside_default), never a
    # grant of access.
    asked_as: str = Field(default="", exclude_if=lambda value: not value)
    # All calculations of a turn use the day the person asked, even across midnight.
    reference_day: date | None = None
    # The model it is answered with, picked by its asker among Settings.model_choices
    # when it was taken in; "": asked before a model was picked, answered by the default.
    model_id: str = ""
    # Its asker stopped it while it ran (cancel_question): the answer loop stops at its
    # next path or query, and the question ends cancelled.
    cancel_requested: bool = False
    # The run answering it while it runs (claim): stored with it, never served.
    lease: RunLease | None = Field(default=None, exclude=True)
    # Served without its answer, and why: a code the screen says in its reader's words
    # (answer_scope.NARROWED: their scope no longer covers what it read). "": served as
    # it is. Set on what is served alone, never stored.
    withheld: str = ""
    # A digest of the effective data scope when this served copy had fields removed.
    # It carries no table names and never belongs to a stored question.
    projection_scope: str = Field(default="", exclude_if=lambda value: not value)
    # How many times it was written, as the store holds it: the item's own attribute,
    # never in the stored body nor what makes two questions the same (one owner). A put
    # names the rev it read, and one read before the last write is refused
    # (QuestionChanged). 0: not stored yet, or stored by a release before revs, which any
    # write may take. Kept by model_copy; a put that succeeds sets it on the question it
    # wrote, so its writer's next write names it.
    _rev: int = PrivateAttr(default=0)
    # A repository read observed a membership representation in this record.
    # Retained by copies so removing it still invokes the disabled-write guard.
    _membership_stored: bool = PrivateAttr(default=False)
    # Only the first intake write: it must still own its user's slot in that same
    # write. Not stored or served; a delayed intake cannot revive an evicted slot.
    _admitted: bool = PrivateAttr(default=False)
    # A copy one reader is served with some of it left out (answer_scope.within_scope:
    # withheld, or without what was said beside its rows): not the question, never
    # written (unwithheld). Kept by model_copy; not stored or served.
    _served: bool = PrivateAttr(default=False)

    @property
    def rev(self) -> int:
        return self._rev

    @computed_field  # type: ignore[prop-decorator]
    @property
    def revision(self) -> int:
        """The repository revision fences an old preview against a newer clear."""
        return self._rev

    def __eq__(self, other: object) -> bool:
        # The same question whichever write of the store it was read at.
        return isinstance(other, Question) and self.__dict__ == other.__dict__

    __hash__ = None  # type: ignore[assignment]

    def at_rev(self, rev: int) -> Self:
        """This question as the store's write `rev` holds it."""
        copied = self.model_copy()
        copied._rev = rev
        return copied


class QuestionRepository(Protocol):
    def reserve(self, question: Question) -> None:
        """Reserve a per-user slot before an interactive question is recorded or started."""

    def put(self, question: Question) -> None: ...
    def get(self, project_id: str, question_id: str) -> Question | None: ...
    def list(self, project_id: str, limit: int) -> builtins.list[Question]:
        """Newest first."""

    def in_conversation(self, project_id: str, conversation_id: str) -> builtins.list[Question]:
        """Oldest first."""


class ConversationRepository(Protocol):
    def put(self, conversation: Conversation) -> None: ...
    def get(self, project_id: str, conversation_id: str) -> Conversation | None: ...
    def rename(self, project_id: str, conversation_id: str, title: str) -> Conversation | None:
        """Change only the displayed title; later activity must preserve it."""

    def of_user(self, project_id: str, user: str) -> list[Conversation]:
        """Most recently active first."""


class InMemoryQuestionRepository:
    def __init__(self, *, membership_writes: bool = False) -> None:
        from application.questions.admission import InMemoryBookStore, QuestionAdmission

        self._questions: dict[tuple[str, str], Question] = {}
        self._membership_writes = membership_writes
        # A put's check of the rev and its write are one step, as DynamoDB's condition is:
        # two writers of one rev from two threads are one write and a refusal.
        self._lock = threading.Lock()
        self._admission_books = InMemoryBookStore()
        self._admission = QuestionAdmission(self, self._admission_books)

    def reserve(self, question: Question) -> None:
        self._admission.reserve(question)

    def put(self, question: Question) -> None:
        unwithheld(question)
        key = (question.project_id, question.id)

        def write() -> None:
            with self._lock:
                stored = self._questions.get(key)
                if stored is not None and stored.rev and stored.rev != question.rev:
                    raise QuestionChanged(question.project_id, question.id)
                if not self._membership_writes:
                    from application.questions.membership_writes import admit_write

                    admit_write(question, stored)
                from application.questions.membership_writes import representations

                question._rev += 1
                question._membership_stored = bool(representations(question))
                self._questions[key] = question.model_copy(deep=True)

        if question._admitted and question.rev == 0:
            self._admission_books.while_reserved(question, write)
        else:
            write()

    def get(self, project_id: str, question_id: str) -> Question | None:
        with self._lock:
            found = self._questions.get((project_id, question_id))
            return found.model_copy(deep=True) if found else None

    def settle_overdue(self, read: Question, settled: Question) -> bool:
        return settle_if_unchanged(self, read, settled)

    def list(self, project_id: str, limit: int) -> builtins.list[Question]:
        with self._lock:
            mine = [
                q.model_copy(deep=True) for (p, _), q in self._questions.items() if p == project_id
            ]
        return sorted(mine, key=lambda q: q.id, reverse=True)[:limit]

    def in_conversation(self, project_id: str, conversation_id: str) -> builtins.list[Question]:
        return sorted(
            (
                q.model_copy(deep=True)
                for (p, _), q in self._questions.items()
                if p == project_id and q.conversation_id == conversation_id
            ),
            key=lambda q: q.asked_at,
        )

    def remove(self, project_id: str, question_id: str) -> None:
        """Test stand-in only: a conversation's deletion (conversation_deletion)."""
        with self._lock:
            self._questions.pop((project_id, question_id), None)


class InMemoryConversationRepository:
    """The DynamoDB store's stand-in for tests, held to it by test_store_contract.py:
    a stand-in that fails it is wrong, not the store."""

    def __init__(self) -> None:
        self._items: dict[tuple[str, str], Conversation] = {}
        self._titles: dict[tuple[str, str], str] = {}

    def put(self, conversation: Conversation) -> None:
        key = (conversation.project_id, conversation.id)
        title = self._titles.get(key, conversation.title)
        self._items[key] = conversation.model_copy(update={"title": title})

    def get(self, project_id: str, conversation_id: str) -> Conversation | None:
        return self._items.get((project_id, conversation_id))

    def rename(self, project_id: str, conversation_id: str, title: str) -> Conversation | None:
        key = (project_id, conversation_id)
        conversation = self._items.get(key)
        if conversation is None:
            return None
        self._titles[key] = title
        renamed = conversation.model_copy(update={"title": title})
        self._items[key] = renamed
        return renamed

    def of_user(self, project_id: str, user: str) -> list[Conversation]:
        mine = [c for (p, _), c in self._items.items() if p == project_id and c.created_by == user]
        return sorted(mine, key=lambda c: c.updated_at, reverse=True)

    def remove(self, project_id: str, conversation_id: str) -> None:
        """Test stand-in only: a conversation's deletion (conversation_deletion)."""
        self._items.pop((project_id, conversation_id), None)
        self._titles.pop((project_id, conversation_id), None)


def settle_if_unchanged(questions: QuestionRepository, read: Question, settled: Question) -> bool:
    """`settled` written over the question as it was read, unless it has changed since (a
    repository's settle_overdue, in memory and in DynamoDB)."""
    try:
        questions.put(settled.at_rev(read.rev))
    except QuestionChanged:
        return False
    return True


def update(
    questions: QuestionRepository,
    project_id: str,
    question_id: str,
    change: Callable[[Question], Question | None],
    *,
    tries: int = 3,
) -> Question | None:
    """`change` applied to the question as it is now, and written: read again and applied
    again when it was written in between, `tries` times. `change` sets only the fields
    its step owns, from the question it is given (never an older copy of it); None
    writes nothing. The question as written (None: not there, or nothing to write)."""
    for attempt in range(tries):
        current = questions.get(project_id, question_id)
        if current is None:
            return None
        changed = change(current)
        if changed is None:
            return None
        try:
            questions.put(changed)
        except QuestionChanged:
            if attempt + 1 == tries:
                raise
            _pause(attempt)
            continue
        return changed
    return None


def claim(
    questions: QuestionRepository,
    project_id: str,
    question_id: str,
    holds_for: timedelta,
    *,
    tries: int = 6,
) -> Question | None:
    """The question claimed for one run of its answer: written running, begun now
    (started_at), with a lease of the run's own (RunLease) for `holds_for`, over the
    question as it was read (its rev), and only while it runs and no live lease holds
    it. Two deliveries of it, from any path, read it at one rev: one write is kept, and
    the other, read again, finds it held. A lease past its time (its run died) is taken
    again, the run that held it fenced off (holds). The question as claimed; None: not
    running, or held by another run."""
    token = uuid.uuid4().hex

    def claimed(question: Question) -> Question | None:
        now = datetime.now(UTC)
        held = question.lease is not None and question.lease.until > now
        if question.status != "running" or held:
            return None
        if question.lease is not None:
            log.warning("question.lease_reclaimed question=%s", question.id)
        lease = RunLease(token=token, until=now + holds_for)
        return question.model_copy(
            update={
                "started_at": now,
                "lease": lease,
                "pending_calculation": None,
                "calculation_preview": None,
            }
        )

    return update(questions, project_id, question_id, claimed, tries=tries)


def holds(question: Question, lease: RunLease) -> bool:
    """Whether `lease` is the one the question is held by: a run's write names it, and
    one whose lease was taken again (it ran past its time) writes nothing."""
    return question.lease is not None and question.lease.token == lease.token


def _pause(attempt: int) -> None:
    """Before reading again: longer each time, jittered (writers met each other)."""
    time.sleep(random.uniform(0, 0.05 * 2**attempt))


def as_served(question: Question, update: dict[str, Any]) -> Question:
    """`question` with `update`, as one reader is served it (answer_scope): never written."""
    served = question.model_copy(update=update)
    served._served = True
    return served


def unwithheld(question: Question) -> None:
    """Refused, a question as served to one reader (answer_scope): withheld, or with what
    it said beside its rows left out, it is not the question, only what one reader may
    see of it, and written it would lose what was left out."""
    if question.withheld or question.projection_scope or question._served:
        raise ValueError(f"question {question.id} as served to one reader is not written")


def question_folder(project_id: str, question_id: str) -> str:
    """Where a question's files are kept: its bodies too large for the table (each write's under
    its digest), and its answer's whole result. Its conversation's deletion erases it."""
    return f"projects/{project_id}/questions/{question_id}/"


def _as_kept(body: str) -> Question:
    return Question.model_validate_json(body, context=STORED)


def read_stored(body: str) -> Question:
    """The question as it is stored, one a later release wrote too: its answer without the
    specifications this one cannot read (later_specs), which `stored_json` writes back."""
    found, unread = later_specs.read(_as_kept, body)
    if found.answer is not None:
        found.answer._unread = {
            str(at[1]): value for at, value in unread.items() if at[0] == "answer"
        }
    return found


def stored_json(question: Question) -> str:
    """The question as it is stored: as served to a reader of all of its data, and what
    its served body leaves out: its run's lease, its progress (read by a route of its
    own), the file of its whole result, the scope its answer was made within and the one
    its comparison was asked within, its answer's plan_crash record (operators read the
    crash: knoria_ops fallthroughs), the spec as its writer wrote it, its conversation's
    definitions in hand and the documents' it was read with (a confirmed answer's reuse,
    verified_examples). A question as one reader is
    served it (answer_scope.within_scope: withheld, or with some of it left out) is never
    written (unwithheld): it is not the question, only what that reader may see of it.
    What its answer was read without (read_stored) is written as it was."""
    unwithheld(question)
    body = question.model_dump_json(exclude={"revision", "calculation_preview"})
    crash = question.answer.plan_crash if question.answer is not None else None
    written = question.answer.written if question.answer is not None else None
    defined = question.answer.conversation_definitions if question.answer is not None else {}
    documented = question.answer.document_definitions if question.answer is not None else None
    unread = question.answer._unread if question.answer is not None else {}
    compared = question.ontop.compared_within if question.ontop is not None else None
    taught = {
        name: added.held
        for name, added in (
            ("knowledge_added", question.knowledge_added),
            ("applied_answer", question.applied_answer),
        )
        if added is not None and added.held is not None
    }
    if (
        crash is None
        and written is None
        and not unread
        and not defined
        and documented is None
        and question.lease is None
        and question.answered_within is None
        and question.full_result is None
        and compared is None
        and not question.progress
        and question.pending_calculation is None
        and not taught
    ):
        return body
    data = json.loads(body)
    for name, held in taught.items():
        data[name]["held"] = held
    if crash is not None:
        data["answer"]["plan_crash"] = json.loads(crash.model_dump_json())
    if written is not None:
        data["answer"]["written"] = json.loads(written.model_dump_json())
    for name, value in unread.items():
        if data["answer"].get(name) is None:
            data["answer"][name] = value
    if defined:
        data["answer"]["conversation_definitions"] = dict(defined)
    if documented is not None:
        data["answer"]["document_definitions"] = dict(documented)
        if question.answer and question.answer.corrected_request:
            data["answer"]["corrected_request"] = question.answer.corrected_request
    if compared is not None:
        data["ontop"]["compared_within"] = json.loads(compared.model_dump_json())
    if question.lease is not None:
        data["lease"] = json.loads(question.lease.model_dump_json())
    if question.answered_within is not None:
        data["answered_within"] = json.loads(question.answered_within.model_dump_json())
    if question.full_result is not None:
        data["full_result"] = json.loads(question.full_result.model_dump_json())
    if question.progress:
        data["progress"] = [step.model_dump(mode="json") for step in question.progress]
    if question.pending_calculation is not None:
        data["pending_calculation"] = question.pending_calculation.model_dump(mode="json")
        preview_sources = question.pending_calculation.answer.document_definitions
        if preview_sources is not None:
            data["pending_calculation"]["answer"]["document_definitions"] = dict(preview_sources)
            preview_words = question.pending_calculation.answer.corrected_request
            if preview_words:
                data["pending_calculation"]["answer"]["corrected_request"] = preview_words
    return json.dumps(data, ensure_ascii=False)


def with_progress(
    question: Question,
    *,
    stage: str,
    step: str,
    tried: list[str],
    planned: PlannedCalculation | None = None,
) -> Question:
    """Keep transitions with the current step, bounded to the most recent 256.

    Repeated writes of a step do not invent events. Sequence numbers keep increasing
    when the bounded history fills; a reader can detect that earlier events expired.
    """
    progress = list(question.progress)
    tried = list(tried)
    changed_plan = (planned.model_dump(exclude={"revision"}) if planned is not None else None) != (
        question.planned.model_dump(exclude={"revision"}) if question.planned is not None else None
    )
    if (
        changed_plan
        or not progress
        or (
            progress[-1].stage,
            progress[-1].step,
            progress[-1].tried,
        )
        != (
            stage,
            step,
            tried,
        )
    ):
        progress.append(
            QuestionProgress(
                sequence=progress[-1].sequence + 1 if progress else 1,
                stage=stage,
                step=step,
                tried=tried,
            )
        )
    return question.model_copy(
        update={
            "stage": stage,
            "step": step,
            "tried": tried,
            "progress": progress[-256:],
            "planned": (
                planned.model_copy(update={"revision": progress[-1].sequence})
                if planned is not None
                else None
            ),
        }
    )


def new_id(kind: str) -> str:
    # Microseconds: two questions of one second still sort in the order they were asked.
    return f"{kind}-{datetime.now(UTC):%Y%m%d%H%M%S%f}-{uuid.uuid4().hex[:6]}"
