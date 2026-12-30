"""Questions: asked through the API, answered in the worker.

A question takes a model call and an Athena query, often longer than an HTTP request
may last, so POST records it and starts the worker; the client polls GET. The answerer
(knoria_answerer) takes a question in the same way and streams its answer instead.
Each question is answered against the knowledge version active when it runs, with
the words its asker taught that still wait for review: a word taught in a
conversation is a pending change for everyone else, applied with others as one
version by an editor.
"""

import logging
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from functools import partial
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from application.analysis.deadlines import START_FAILED
from application.knowledge.evaluation_models import ReferenceCase
from application.knowledge.evaluation_store import EvaluationConflict
from application.knowledge.evaluation_validation import validate_reference
from application.knowledge.views import view_of
from application.projects.access import Role, require, require_whole_data
from application.projects.repository import ProjectRepository
from application.questions.answer_grounding import presented_source_question
from application.questions.answer_scope import (
    Relations,
    batch_reads,
    case_readable,
    field_receipts,
    fields_readable,
    relations,
    within_scope,
)
from application.questions.conversation_deletion import (
    ConversationDeleted,
    ConversationDeletions,
    delete_conversation,
)
from application.questions.fallthroughs import FallthroughReport, report
from application.questions.local_time import LOCAL_ZONE
from application.questions.population_presentation import population_snapshot, with_population
from application.questions.question_intake import (
    ClarificationReply,
    QuestionInput,
    asked,
    cancel_question,
    conversation_or_404,
    replied,
)
from application.questions.question_models import QuestionModel, described
from application.questions.question_runner import QuestionRunner
from application.questions.question_starters import QuestionStarter, comparing
from application.questions.question_store import (
    Conversation,
    ConversationRepository,
    OntopRun,
    Question,
    QuestionRepository,
    update,
)
from application.questions.verified_examples import kept_case
from application.questions.verified_reference import reference_of, unpaired
from application.questions.verified_store import VerifiedQuery
from application.refusals import Refused
from core.query.evaluate import NotReadOnly, read_only_tables
from core.query.shapes import merge_shapes
from core.query.terms import term_from_assumption
from knoria_api.auth import CurrentPrincipal
from knoria_api.knowledge import Knowledge
from knoria_api.projects import Repository as ProjectRepo

log = logging.getLogger(__name__)


class QuestionList(BaseModel):
    questions: list[Question]


class ConversationList(BaseModel):
    conversations: list[Conversation]


class ConversationRename(BaseModel):
    title: str = Field(min_length=1, max_length=120)

    @field_validator("title", mode="before")
    @classmethod
    def trim_title(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


def _questions(request: Request) -> QuestionRepository:
    kept: QuestionRepository = request.app.state.questions
    return kept


def _conversations(request: Request) -> ConversationRepository:
    kept: ConversationRepository = request.app.state.conversations
    return kept


def _starter(request: Request) -> QuestionStarter:
    kept: QuestionStarter = request.app.state.question_starter
    return kept


Questions = Annotated[QuestionRepository, Depends(_questions)]

Conversations = Annotated[ConversationRepository, Depends(_conversations)]

Starter = Annotated[QuestionStarter, Depends(_starter)]


def _runner(request: Request) -> QuestionRunner:
    kept: QuestionRunner = request.app.state.question_runner
    return kept


Runner = Annotated[QuestionRunner, Depends(_runner)]

router = APIRouter(prefix="/projects/{project_id}", tags=["questions"])

# What a member is told when what they ask of an answer reads data their scope no longer
# covers (answer_scope): the answer itself is served withheld.
NARROWED = "이 답이 읽은 데이터를 지금 권한으로는 볼 수 없습니다."


def source_presentation(request: Request) -> Callable[[Question, str], Question]:
    state = request.app.state
    if hasattr(state, "agent_service"):
        return lambda question, user: state.agent_service.presented(question, user)
    if hasattr(state, "agent_turns_reader"):
        return lambda question, user: presented_source_question(
            question,
            user,
            state.agent_turns_reader,
            state.documents,
            state.document_access,
        )
    return lambda question, _user: question


Presentation = Annotated[Callable[[Question, str], Question] | None, Depends(source_presentation)]


def _seen(
    projects: ProjectRepository,
    relations: Callable[[str], Relations],
    user: str,
    question: Question,
) -> Question:
    """The question as `user` may see it now: held to their scope as it is (answer_scope),
    the tables its SQL read named as the project's knowledge names them. Every question a
    route here returns is."""
    return within_scope(
        question,
        projects.scope_of(question.project_id, user),
        relations(question.project_id),
    )


def _collected(projects: ProjectRepository, question: Question) -> Mapping[str, str]:
    """Which documents the collections granted the question's asker hold (DataScope.
    collected): none of one who is a member no more."""
    try:
        return projects.scope_of(question.project_id, question.asked_by).collected
    except Refused:
        return {}


def _whole(
    projects: ProjectRepository,
    relations: Callable[[str], Relations],
    user: str,
    question: Question,
) -> Question:
    """The question, when `user` may still see its answer; else refused (403)."""
    if _seen(projects, relations, user, question).withheld:
        raise HTTPException(403, NARROWED)
    return question


def _start(questions: QuestionRepository, starter: QuestionStarter, question: Question) -> Question:
    """The worker started on a question recorded running (question_intake). One that will
    not start fails it, unless the worker begun before it was asked has it already
    (application.questions.ahead)."""
    try:
        starter.start(question)
    except Exception:
        log.exception("_start failed")
        failed = update(
            questions,
            question.project_id,
            question.id,
            lambda q: (
                q.model_copy(update={"status": "failed", "error": START_FAILED})
                if q.status == "running" and (q.lease is None or q.lease.until <= datetime.now(UTC))
                else None
            ),
        )
        if failed is not None or questions.get(question.project_id, question.id) is None:
            raise
    return questions.get(question.project_id, question.id) or question


@router.get("/conversations")
def list_conversations(
    project_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    conversations: Conversations,
) -> ConversationList:
    require(projects, project_id, principal.sub, Role.VIEWER)
    return ConversationList(conversations=conversations.of_user(project_id, principal.sub))


@router.patch("/conversations/{conversation_id}")
def rename_conversation_route(
    project_id: str,
    conversation_id: str,
    body: ConversationRename,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    conversations: Conversations,
) -> Conversation:
    _, role = require(projects, project_id, principal.sub, Role.VIEWER)
    conversation = conversations.get(project_id, conversation_id)
    if conversation is None:
        raise HTTPException(404, "대화를 찾을 수 없습니다.")
    if conversation.created_by != principal.sub and not role.allows(Role.OWNER):
        raise HTTPException(
            403, "대화를 시작한 사람이나 프로젝트 소유자만 이름을 바꿀 수 있습니다."
        )
    renamed = conversations.rename(project_id, conversation_id, body.title)
    if renamed is None:
        raise HTTPException(404, "대화를 찾을 수 없습니다.")
    return renamed


@router.delete("/conversations/{conversation_id}")
def delete_conversation_route(
    project_id: str,
    conversation_id: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    conversations: Conversations,
    questions: Questions,
    runner: Runner,
) -> ConversationDeleted:
    """Delete a conversation, its turns and the answers in it (conversation_deletion): its
    starter, or an owner. What the project learned from it is kept, and said: examples and
    reference cases saved from its answers (with the questions they name, taken out of
    it), and the words it taught. Refused while one of its answers is being made; run
    again, it finishes what a deletion stopped part way left."""
    deletions: ConversationDeletions = request.app.state.conversation_deletions
    return delete_conversation(
        projects,
        conversations,
        questions,
        request.app.state.agent_service.turns,
        runner.verified,
        request.app.state.evaluations,
        deletions,
        project_id,
        conversation_id,
        principal.sub,
    )


@router.get("/conversations/{conversation_id}/questions")
def conversation_questions(
    project_id: str,
    conversation_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    conversations: Conversations,
    questions: Questions,
    runner: Runner,
    presentation: Presentation = None,
) -> QuestionList:
    require(projects, project_id, principal.sub, Role.VIEWER)
    conversation_or_404(conversations, project_id, conversation_id, principal.sub)
    held = questions.in_conversation(project_id, conversation_id)
    # One coherent scope for this response, revalidated after presentation below.
    # Neither permission state nor relation names are reused by a later request.
    scope = projects.scope_of(project_id, principal.sub)
    project_relations = runner.relations(project_id)
    names = batch_reads(project_relations)

    def presented(question: Question) -> Question:
        source = presentation(question, principal.sub) if presentation else question
        return within_scope(
            source,
            scope
            if source.project_id == project_id
            else projects.scope_of(source.project_id, principal.sub),
            names if source.project_id == project_id else runner.relations(source.project_id),
        )

    if len(held) < 2:
        shown = [presented(question) for question in held]
    else:
        # Source guards still run for every item. Independent reads overlap;
        # map preserves conversation order even when later checks finish first.
        with ThreadPoolExecutor(max_workers=min(4, len(held))) as pool:
            shown = list(pool.map(presented, held))
    annotated = with_population(
        shown,
        lambda project, version: population_snapshot(
            runner.knowledge,
            runner.artifacts,
            project,
            version,
            projects.scope_of(project, principal.sub),
        ),
    )
    # Document/source grants can change independently of DataScope while metadata
    # loads. Recheck only guarded rows, keeping any annotation on the served copy.
    if presentation:
        annotated = [
            presentation(question, principal.sub) if question.source_access_guard else question
            for question in annotated
        ]
    # A scope or membership change during a slow source/metadata read must apply
    # to the whole response, including rows presented before that change.
    require(projects, project_id, principal.sub, Role.VIEWER)
    latest_scope = projects.scope_of(project_id, principal.sub)
    # Any document could have changed during population reads. Recheck once for
    # every source-guarded result in the batch, using a fresh request-local view.
    latest_names = batch_reads(project_relations)
    annotated = [
        within_scope(question, latest_scope, latest_names)
        if latest_scope != scope
        or (presentation and question.source_access_guard)
        or (question.answer and field_receipts(question.answer.document_definitions))
        or (
            question.calculation_preview
            and field_receipts(question.calculation_preview.answer.document_definitions)
        )
        else question
        for question in annotated
    ]
    return QuestionList(questions=annotated)


@router.post("/questions", status_code=202)
def ask(
    project_id: str,
    body: QuestionInput,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    questions: Questions,
    conversations: Conversations,
    starter: Starter,
    runner: Runner,
    request: Request,
) -> Question:
    """Ask a question, answered by the model its asker picked (`model_id`, one of the
    choices; another or none: the default)."""
    question = asked(
        projects,
        knowledge,
        conversations,
        questions,
        project_id,
        principal.sub,
        body,
        runner.pick(body.model_id).model_id,
    )
    request.state.question_id = question.id
    return _seen(projects, runner.relations, principal.sub, _start(questions, starter, question))


@router.post("/questions/{question_id}/reply", status_code=202)
def reply(
    project_id: str,
    question_id: str,
    body: ClarificationReply,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    questions: Questions,
    conversations: Conversations,
    starter: Starter,
    runner: Runner,
) -> Question:
    """Answer a clarification: the answer becomes a term, and the question is asked again.

    The term waits for an editor's review before anyone else's questions use it, so a
    viewer may teach one too.
    """
    again = replied(
        projects,
        conversations,
        questions,
        project_id,
        question_id,
        principal.sub,
        body,
        runner.pick(body.model_id).model_id if body.model_id else "",
        names=runner.relations(project_id),
    )
    return _seen(projects, runner.relations, principal.sub, _start(questions, starter, again))


class QuestionOptions(BaseModel):
    """What the composer offers: the models a question may be answered with (the
    default first), and whether a running question may be stopped."""

    models: list[QuestionModel]
    default_model: str
    stop: bool
    time_zone: str = LOCAL_ZONE.key
    agent_chat: bool = False


@router.get("/question-options")
def question_options(
    project_id: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    runner: Runner,
) -> QuestionOptions:
    require(projects, project_id, principal.sub, Role.VIEWER)
    from knoria_api.chat_capabilities import project_agent_enabled

    return QuestionOptions(
        models=described(runner.choices),
        default_model=runner.model_id,
        stop=request.app.state.stop_questions,
        agent_chat=project_agent_enabled(request.app, project_id, principal.sub),
    )


@router.post("/questions/{question_id}/cancel")
def cancel(
    project_id: str,
    question_id: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    questions: Questions,
    runner: Runner,
) -> Question:
    """Stop a question while it is answered (cancel_question): its asker, or an owner.
    Answered or ended already, it is returned as it is."""
    if not request.app.state.stop_questions:
        raise HTTPException(409, "질문 중지가 아직 켜지지 않았습니다.")
    stopped = cancel_question(projects, questions, project_id, question_id, principal.sub)
    return _seen(projects, runner.relations, principal.sub, stopped)


class RememberInput(BaseModel):
    assumption: int


@router.post("/questions/{question_id}/remember")
def remember(
    project_id: str,
    question_id: str,
    body: RememberInput,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    questions: Questions,
    runner: Runner,
) -> Question:
    """Confirm how an answer read one of the question's words: it becomes a term, for review."""
    require(projects, project_id, principal.sub, Role.VIEWER)
    question = questions.get(project_id, question_id)
    if question is None or question.asked_by != principal.sub:
        raise HTTPException(404, "질문을 찾을 수 없습니다.")
    seen = _seen(projects, runner.relations, principal.sub, question)
    if seen.withheld:
        raise HTTPException(403, NARROWED)
    # Confirmed as its asker is served it (answer_scope): an assumption made within a
    # scope theirs no longer covers is not served, and is not there to confirm, as an
    # index beyond them is not (how many there were is not said either).
    spec = seen.answer.spec if seen.answer else None
    assumed = spec.assumed_terms if spec else []
    if not 0 <= body.assumption < len(assumed):
        raise HTTPException(422, "없는 판단입니다.")
    if body.assumption in question.remembered:
        return _seen(projects, runner.relations, principal.sub, question)
    snapshot = runner.snapshot(project_id)
    term = term_from_assumption(
        assumed[body.assumption],
        snapshot,
        source=f"conversation:{question.conversation_id}",
        added_by=principal.sub,
    )
    scope = projects.scope_of(project_id, principal.sub)
    read = runner.conversation_read(project_id, question.conversation_id, scope)
    learned = runner.learn(snapshot, term, read)  # once: it proposes the term for review
    remembered = update(
        questions,
        project_id,
        question_id,
        lambda q: (
            None
            if body.assumption in q.remembered
            else q.model_copy(
                update={
                    "remembered": [*q.remembered, body.assumption],
                    "knowledge_added": learned,
                }
            )
        ),
    )
    return _seen(
        projects,
        runner.relations,
        principal.sub,
        remembered or questions.get(project_id, question_id) or question,
    )


@router.post("/questions/{question_id}/compare", status_code=202)
def compare(
    project_id: str,
    question_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    questions: Questions,
    starter: Starter,
    runner: Runner,
) -> Question:
    """Answer an answered question through Ontop as well, to see the two engines side by side."""
    require(projects, project_id, principal.sub, Role.VIEWER)
    question = questions.get(project_id, question_id)
    if question is None or question.asked_by != principal.sub:
        raise HTTPException(404, "질문을 찾을 수 없습니다.")
    if question.status != "answered":
        raise HTTPException(409, "답이 나온 질문만 비교할 수 있습니다.")
    question = _whole(projects, runner.relations, principal.sub, question)
    if comparing(question):
        return _seen(projects, runner.relations, principal.sub, question)
    asked = OntopRun(status="running", started_at=datetime.now(UTC))
    running = update(
        questions,
        project_id,
        question_id,
        lambda q: None if comparing(q) else q.model_copy(update={"ontop": asked}),
    )
    if running is None:
        return _seen(
            projects,
            runner.relations,
            principal.sub,
            questions.get(project_id, question_id) or question,
        )
    try:
        starter.compare(running)
    except Exception:
        log.exception("compare failed to start")
        failed = OntopRun(status="failed", message=START_FAILED)
        update(questions, project_id, question_id, lambda q: q.model_copy(update={"ontop": failed}))
        raise
    return _seen(
        projects, runner.relations, principal.sub, questions.get(project_id, question_id) or running
    )


def _keep_as_reference(
    request: Request, projects: ProjectRepository, sub: str, question: Question
) -> None:
    """The confirmed answer kept as a reference case with the values it gave
    (verified_reference), unless one made from this question is kept already. A member
    kept to part of the data confirms the example alone: a case names and runs every
    table it reads, which only those who read all the data see (require_whole_data)."""
    # Expected values in a registered evaluation have no live document-edition
    # guard. Keep the source-dependent confirmation in its guarded example alone.
    if question.answer and field_receipts(question.answer.document_definitions):
        return
    store = getattr(request.app.state, "evaluations", None)
    if store is None:
        return
    try:
        require_whole_data(projects, question.project_id, sub, Role.EDITOR)
    except Refused:
        return
    if any(
        c.origin_question == question.id and not c.archived
        for c in store.cases(question.project_id)
    ):
        return
    try:
        body = validate_reference(reference_of(question))
    except ValueError:
        log.warning("a confirmed answer was not kept as a reference case", exc_info=True)
        return
    now = datetime.now(UTC)
    case = ReferenceCase(
        **body.model_dump(),
        id=f"case-{uuid4().hex}",
        project_id=question.project_id,
        created_by=sub,
        updated_by=sub,
        updated_at=now,
    )
    try:
        store.save_case(case, 0)
    except EvaluationConflict:
        log.warning("a confirmed answer's reference case was saved twice", exc_info=True)


@router.post("/questions/{question_id}/verify")
def verify(
    project_id: str,
    question_id: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    questions: Questions,
    runner: Runner,
) -> Question:
    """An editor confirms an answer is right: it is kept as a case (verified_examples), the
    computation questions alike are written with, its spec where the QuerySpec computed it,
    else its SQL; and a reference case expecting the values it gave (_keep_as_reference).
    The same answer confirmed again, or by two editors at once, is one case: confirming it
    again keeps the case it was (its reference case kept, if none is), never one checked
    anew. A case no longer shown (its documents' definitions changed since, or kept before
    they were recorded; the knowledge computing it otherwise) is not brought back so: the
    question asked again is read with the knowledge and definitions as they are now, and
    that new answer confirmed is a case of its own. Its words in the project's languages
    and its search records are prepared in the worker after."""
    require(projects, project_id, principal.sub, Role.EDITOR)
    question = questions.get(project_id, question_id)
    if question is None:
        raise HTTPException(404, "질문을 찾을 수 없습니다.")
    found = question.answer
    if question.status != "answered" or found is None or not found.sql:
        raise HTTPException(409, "SQL로 답한 질문만 예시로 남깁니다.")
    if field_receipts(found.document_definitions) and not fields_readable(
        found.document_definitions,
        projects.scope_of(project_id, principal.sub),
        runner.relations(project_id),
    ):
        raise HTTPException(403, NARROWED)
    if question.verified_id:
        _keep_as_reference(request, projects, principal.sub, question)
        return _seen(projects, runner.relations, principal.sub, question)
    try:
        read_only_tables(found.sql)
    except NotReadOnly as error:
        raise HTTPException(409, f"예시로 남길 수 없는 SQL입니다: {error}") from error
    then = runner.whole_at(project_id, found.knowledge_version)
    case = kept_case(
        question,
        principal.sub,
        datetime.now(UTC),
        then,
        relations(then, artifacts=runner.artifacts)
        if then is not None
        else runner.relations(project_id),
        partial(view_of, runner.artifacts),
        _collected(projects, question),
    )
    kept = runner.verified.create(case)
    prepare = getattr(request.app.state, "prepare_case", None)
    if prepare is not None:
        try:
            prepare(project_id, kept.id)
        except Exception:  # kept; its words are prepared by the backfill then
            log.warning("a confirmed case's preparation did not start", exc_info=True)
    _keep_as_reference(request, projects, principal.sub, question)
    confirmed = update(
        questions,
        project_id,
        question_id,
        lambda q: None if q.verified_id else q.model_copy(update={"verified_id": kept.id}),
    )
    return _seen(
        projects,
        runner.relations,
        principal.sub,
        confirmed or questions.get(project_id, question_id) or question,
    )


class VerifiedList(BaseModel):
    verified: list[VerifiedQuery]
    # The examples no reference case is kept for (verified_reference.unpaired): confirmed
    # before cases were kept with them, or their case taken away.
    unpaired: list[str] = []


@router.get("/verified")
def list_verified(
    project_id: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    runner: Runner,
) -> VerifiedList:
    """The cases the editor may read: each made within a scope theirs covers, its SQL read
    within it (answer_scope.case_readable), as a case is shown to a writer."""
    require(projects, project_id, principal.sub, Role.EDITOR)
    scope = projects.scope_of(project_id, principal.sub)
    names = batch_reads(runner.relations(project_id))
    examples = [
        v
        for v in runner.verified.list(project_id)
        if fields_readable(v.document_definitions, scope, names)
        and case_readable(v.sql, v.answered_within, scope, names)
    ]
    store = getattr(request.app.state, "evaluations", None)
    _, alone = unpaired(store.cases(project_id) if store else [], examples)
    return VerifiedList(verified=examples, unpaired=alone)


@router.delete("/verified/{verified_id}", status_code=204)
def delete_verified(
    project_id: str,
    verified_id: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    runner: Runner,
) -> None:
    """An example that no longer holds (the knowledge changed under it) is taken away: its
    case, then its records in every language (a record left behind is no case's: a search
    reads the case again before showing it)."""
    require(projects, project_id, principal.sub, Role.EDITOR)
    case = runner.verified.get(project_id, verified_id)
    scope = projects.scope_of(project_id, principal.sub)
    names = runner.relations(project_id)
    if (
        case is None
        or not fields_readable(case.document_definitions, scope, names)
        or not case_readable(case.sql, case.answered_within, scope, names)
    ):
        raise HTTPException(404, "예시를 찾을 수 없습니다.")
    runner.verified.delete(project_id, verified_id)
    index = getattr(request.app.state, "case_index", None)
    if index is not None and case.indexed:
        try:
            index.drop(case.indexed)
        except Exception:
            log.warning("a deleted case's records were not dropped", exc_info=True)


# The newest questions a report of the ones passed on reads.
_REPORTED = 500


@router.get("/fallthroughs")
def fallthroughs(
    project_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    questions: Questions,
    runner: Runner,
    merge: bool = False,
) -> FallthroughReport:
    """The questions the QuerySpec passed on, gathered by why. Editors: it shows other
    members' questions. `merge`: shape names that mean one shape gathered by the model."""
    require(projects, project_id, principal.sub, Role.EDITOR)
    scope = projects.scope_of(project_id, principal.sub)
    names = runner.relations(project_id)
    return report(
        [
            q
            for q in questions.list(project_id, _REPORTED)
            if not q.answer or fields_readable(q.answer.document_definitions, scope, names)
        ],
        merge=(lambda shapes: merge_shapes(shapes, runner.model_client(), runner.model_id))
        if merge
        else None,
    )


@router.get("/questions/{question_id}")
def get_question(
    project_id: str,
    question_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    questions: Questions,
    runner: Runner,
    presentation: Presentation = None,
) -> Question:
    """The question as its asker may see it now: everything of its answer that is given to them
    is given by this reading (its whole result's file too: full_results.py)."""
    require(projects, project_id, principal.sub, Role.VIEWER)
    question = questions.get(project_id, question_id)
    if question is None or question.asked_by != principal.sub:
        raise HTTPException(404, "질문을 찾을 수 없습니다.")
    if presentation:
        question = presentation(question, principal.sub)
    names = runner.relations(question.project_id)
    before = within_scope(question, projects.scope_of(question.project_id, principal.sub), names)
    [shown] = with_population(
        [before],
        lambda project, version: population_snapshot(
            runner.knowledge,
            runner.artifacts,
            project,
            version,
            projects.scope_of(project, principal.sub),
        ),
    )
    if presentation and shown.source_access_guard:
        shown = presentation(shown, principal.sub)
    require(projects, project_id, principal.sub, Role.VIEWER)
    # The metadata read can outlast a scope change even when it adds no fact or fails.
    # Keep names request-local, but always read permission state again before returning.
    return within_scope(shown, projects.scope_of(shown.project_id, principal.sub), names)
