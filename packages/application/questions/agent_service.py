"""Turn intake, leases, cancellation and the existing readers' Question projection."""

import builtins
import hashlib
import logging
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from application.analysis.deadlines import START_FAILED
from application.knowledge.change_store import ChangeRepository
from application.knowledge.knowledge_store import KnowledgeRepository, same_knowledge
from application.projects.access import Role, require
from application.projects.repository import ProjectRepository
from application.questions.agent_choices import taught_term
from application.questions.agent_models import ENDED, AgentLimits, AgentTurn, TurnInput
from application.questions.agent_store import (
    TurnChanged,
    TurnGuard,
    TurnRepository,
    end_stalled,
    read_guard,
    stalled,
    supersede_stalled,
    unstarted,
)
from application.questions.answer_scope import NARROWED, Relations, within_scope
from application.questions.question_intake import conversation_or_404
from application.questions.question_models import claude_only, picked
from application.questions.question_store import (
    AnsweredScope,
    Conversation,
    ConversationMissing,
    ConversationRepository,
    KnowledgeAdded,
    Question,
    QuestionRepository,
    new_id,
    update,
)
from application.questions.question_terms import proposed
from application.questions.reply_batch import validate_batch_item
from application.refusals import Refused
from core.knowledge.model import TermKnowledge
from core.query.answer import Answer
from core.query.firewall import DataScope
from core.query.scope_selection import selected_parts

LEASE_SECONDS = 120
# A runner renews its lease once less than this is left of it: from any work it does, a
# checkpoint or not (a response being streamed but not yet shown, a data question waited
# on), so a live runner is never taken for a dead one (agent_store.stalled).
RENEW_SECONDS = LEASE_SECONDS // 2
log = logging.getLogger(__name__)


def renew_due(turn: AgentTurn, now: datetime) -> bool:
    return turn.lease_until is not None and turn.lease_until - now < timedelta(
        seconds=RENEW_SECONDS
    )


class AgentService:
    def __init__(
        self,
        turns: TurnRepository,
        projects: ProjectRepository,
        knowledge: KnowledgeRepository,
        conversations: ConversationRepository,
        questions: QuestionRepository,
        models: tuple[str, ...],
        limits: AgentLimits | None = None,
        changes: ChangeRepository | None = None,
        *,
        relations: Callable[[str], Relations],
    ) -> None:
        self.turns, self.projects, self.knowledge = turns, projects, knowledge
        # How each project's knowledge names the tables a question's SQL read
        # (QuestionRunner.relations): what a turn's question is held to its reader by.
        self.relations = relations
        self.conversations, self.questions = conversations, questions
        self.models, self.limits = claude_only(models), limits or AgentLimits()
        # Where a word taught by an answer to the agent's own clarification waits for
        # review (question_terms.proposed): the same pending changes the engine's go to.
        self.changes = changes
        self.source_readable: Callable[[AgentTurn], bool] = lambda _turn: True
        self.sections_readable: Callable[[AgentTurn], bool] = lambda _turn: False
        # Which of these documents the turn's reader may see now (agent_setup: their
        # document access); progress words name no other (agent_steps.progress_event).
        self.documents_readable: Callable[[AgentTurn, set[str]], set[str]] = lambda _turn, _ids: (
            set()
        )

    def slot_busy(self, user: str) -> bool:
        """Whether this person's slot blocks a new intake, without reclaiming it.

        Intake can settle a terminal cleanup or supersede a stalled runner. A status
        read must leave both to that write path, and cannot reserve future admission.
        """
        held = self.turns.active(user)
        return bool(
            held is not None and not held.cleanup_pending and not stalled(held, datetime.now(UTC))
        )

    def guard(self, project: str, turn_id: str, user: str) -> TurnGuard:
        """The same membership/ownership fence with no full answer transfer."""
        require(self.projects, project, user, Role.VIEWER)
        found = read_guard(self.turns, project, turn_id, user=user)
        if found is None or (found.project_id, found.id, found.user) != (project, turn_id, user):
            raise Refused(404, "턴을 찾을 수 없습니다.")
        if found.cleanup_pending:
            # Full get owns cleanup and may advance the stored revision.
            return TurnGuard.of(self.get(project, turn_id, user))
        return found

    def get(self, project: str, turn_id: str, user: str) -> AgentTurn:
        require(self.projects, project, user, Role.VIEWER)
        turn = self.turns.get(project, turn_id)
        if turn is None or turn.user != user:
            raise Refused(404, "턴을 찾을 수 없습니다.")
        return self.current(turn)

    def list(self, project: str, conversation_id: str, user: str) -> builtins.list[AgentTurn]:
        """The person's turns of a conversation, each as `get` reads it. The caller has
        checked their membership and the conversation."""
        return [self.current(turn) for turn in self.turns.list(project, conversation_id, user)]

    def current(self, turn: AgentTurn) -> AgentTurn:
        """`turn` as it is now: one never started within its claim window failed to start
        (START_FAILED), that end written as it is read, as a question past its deadline is
        (deadlines.Overdue keep), so its person's slot is freed and its cleanup runs; an
        ended one with its cleanup finished (`settle`). A turn a runner claimed is left to
        it: only its lease says when it has none (`stalled`, at the next intake)."""
        now = datetime.now(UTC)
        if unstarted(turn, now):
            ended = turn.model_copy(deep=True)
            if end_stalled(self.turns, ended, START_FAILED, now):
                log.warning("agent.turn_unstarted turn=%s", turn.id)
                turn = ended
            else:
                # A runner claimed it, or another reader ended it, since it was read.
                turn = self.turns.get(turn.project_id, turn.id) or turn
        return self.settle(turn)

    def readable(
        self, turn: AgentTurn, scope: DataScope | None = None, *, check_evidence: bool = True
    ) -> bool:
        return not self._withheld(turn, scope) and (
            not check_evidence
            or (
                (turn.source_scope is None or self.source_readable(turn))
                and (not turn.published_sections or self.sections_readable(turn))
            )
        )

    def unread(self, turn: AgentTurn, scope: DataScope | None = None) -> str:
        """Why a turn its reader may not see now (readable) is kept from them: for a document
        it was read with, where it is that alone, else for their data (answer_scope)."""
        return self._withheld(turn, scope) or NARROWED

    def _withheld(self, turn: AgentTurn, scope: DataScope | None) -> str:
        # Even a running turn has read context; check a message against the scope its
        # reads were made within, through the same filter that serves every question.
        probe = turn.display().model_copy(
            update={
                "answer": Answer(
                    question=turn.question,
                    status="chat",
                    message="scope check",
                    knowledge_version=turn.knowledge_version or 0,
                ),
                "answered_within": turn.source_scope or turn.scope,
            }
        )
        now = self.projects.scope_of(turn.project_id, turn.user) if scope is None else scope
        return within_scope(probe, now, self.relations(turn.project_id)).withheld

    def passages_readable(self, turn: AgentTurn) -> set[str]:
        """The documents of the turn's kept passages its reader may see now."""
        ids = {passage.document_id for passage in turn.document_evidence}
        return self.documents_readable(turn, ids) if ids else set()

    def presented(self, question: Question, user: str) -> Question:
        if not question.source_access_guard:
            return question
        turn = self.turns.get(question.project_id, question.id)
        if (
            turn is None
            or turn.user != user
            or turn.source_scope is None
            or not self.readable(turn)
        ):
            return question.model_copy(
                update={"answer": None, "parts": [], "withheld": "source.access"}
            )
        return question.model_copy(update={"answered_within": turn.source_scope})

    def rescoped(self, turn: AgentTurn, *, check_evidence: bool = True) -> bool:
        """Whether the turn may go on reading: its reader's scope now covers the one its
        reads so far were made within. A scope widened since is the one it reads within
        from here on, so what it says is held to that one (the widest it read within), as
        a question's answer is to the scope it was computed within (answered_within).
        The one recorded is the one its tools then read within (knoria_api.agent_intake
        TurnScoped), never read again per request: no change between this check and the
        next makes a read the record does not cover. The execution loop may check
        evidence once alongside this data-scope check; other callers keep both checks."""
        now = self.projects.scope_of(turn.project_id, turn.user)
        if not self.readable(turn, now, check_evidence=check_evidence):
            return False
        turn.scope = AnsweredScope.of(now)
        return True

    def create(self, project: str, user: str, body: TurnInput) -> AgentTurn:
        require(self.projects, project, user, Role.VIEWER)
        old = self.turns.requested(project, user, body.request_id)
        if old:
            self._same_request(old, body)
            if self.conversations.get(project, old.conversation_id) is None:
                # A crash between turn and conversation writes, or a deleted
                # conversation, must neither be resurrected nor hold the user's slot
                # forever. A concurrent intake still inside its claim window can finish.
                latest = self.turns.get(project, old.id) or old
                held = self.turns.active(user)
                if held is not None and held.id == latest.id:
                    reclaimed = supersede_stalled(self.turns, user, datetime.now(UTC))
                    if reclaimed is not None:
                        latest = self.settle(reclaimed)
                if latest.status in ENDED:
                    return self.settle(latest)
                raise Refused(
                    409, "이 요청의 대화 생성이 완료되지 않았습니다. 잠시 후 다시 시도하세요."
                )
            self.keep(old)
            # Read again: a newer writer (a supersede, a runner) may have moved the turn
            # on since `requested`. Its projection is written by that writer after its
            # own write; this read only fills one a crash left unwritten.
            latest = self.turns.get(project, old.id) or old
            if self.questions.get(project, old.id) is None:
                self.project(latest)
            return latest
        now = datetime.now(UTC)
        if body.conversation_id:
            conversation = conversation_or_404(
                self.conversations, project, body.conversation_id, user
            )
        else:
            conversation = Conversation(
                id=new_id("conversation"),
                project_id=project,
                title=body.question[:60],
                created_by=user,
                created_at=now,
                updated_at=now,
            )
        selected_model = body.model_id
        continuation_of = ""
        parent: AgentTurn | None = None
        calendar_day = None
        if body.reply_to:
            original = self.questions.get(project, body.reply_to)
            if original is not None:
                original = self.presented(original, user)
            if (
                original is None
                or original.asked_by != user
                or original.conversation_id != conversation.id
                or original.status != "needs_clarification"
                or original.withheld
                or body.reply is None
                or within_scope(
                    original, self.projects.scope_of(project, user), self.relations(project)
                ).withheld
            ):
                raise Refused(409, "이 대화에서 답할 수 있는 되묻기가 아닙니다.")
            if body.reply.scope_selection_id is not None:
                selection = original.answer.scope_selection if original.answer else None
                if selection is None:
                    raise Refused(422, "이 질문에는 선택할 조회 항목이 없습니다.")
                try:
                    selected_parts(
                        selection, body.reply.scope_selection_id, body.reply.selected_parts or []
                    )
                except ValueError as error:
                    raise Refused(422, str(error)) from error
            selected_model = selected_model or original.model_id
            calendar_day = original.reference_day
            parent = self.turns.get(project, body.reply_to)
            if parent is not None and parent.clarification is not None:
                if body.question != parent.question:
                    raise Refused(422, "선택한 기준은 원래 질문에 이어서 적용해야 합니다.")
                if not self.readable(parent):
                    raise Refused(409, "현재 권한으로 답할 수 있는 되묻기가 아닙니다.")
                if body.reply.option is None and not body.reply.text:
                    raise Refused(422, "선택지를 고르거나 직접 입력하세요.")
                if body.reply.option is not None and not 0 <= body.reply.option < len(
                    parent.clarification.options
                ):
                    raise Refused(422, "없는 선택지입니다.")
                continuation_of = parent.id
                calendar_day = parent.reference_day
        if body.reply_batch:
            if continuation_of:
                raise Refused(422, "에이전트 자체 확인 질문은 묶어서 답할 수 없습니다.")
            batch_scope = self.projects.scope_of(project, user)
            names = self.relations(project)
            family: tuple[str, str] | None = None
            for item in body.reply_batch:
                pending = self.questions.get(project, item.question_id)
                if (
                    pending is None
                    or pending.asked_by != user
                    or pending.conversation_id != conversation.id
                ):
                    raise Refused(404, "이 대화의 확인 질문을 찾을 수 없습니다.")
                pending = within_scope(self.presented(pending, user), batch_scope, names)
                validate_batch_item(pending, item)
                current_family = (
                    ("agent", pending.agent_turn_id)
                    if pending.agent_turn_id
                    else ("parent", pending.parent_id)
                )
                if not current_family[1] or (family is not None and current_family != family):
                    raise Refused(422, "같은 조회에서 나온 확인 질문만 함께 답할 수 있습니다.")
                family = current_family
        active = self.knowledge.active(project)
        if body.reply_batch and (
            active is None
            or any(
                not same_knowledge(self.knowledge, project, version, active.version)
                for version in {item.knowledge_version for item in body.reply_batch}
            )
        ):
            raise Refused(409, "지식이 바뀌었습니다. 확인할 항목을 다시 불러와 주세요.")
        turn = AgentTurn(
            id=new_id("question"),
            project_id=project,
            user=user,
            request_id=body.request_id,
            conversation_id=conversation.id,
            question=body.question,
            response_language=body.response_language,
            model_id=picked(self.models, selected_model).model_id,
            created_at=now,
            deadline=now + timedelta(seconds=self.limits.seconds),
            scope=AnsweredScope.of(self.projects.scope_of(project, user)),
            knowledge_version=active.version if active else None,
            limits=self.limits,
            reply_to=body.reply_to,
            reply=body.reply,
            reply_batch=body.reply_batch,
            continuation_of=continuation_of,
            calendar_day=calendar_day,
        )
        if parent is not None and continuation_of:
            turn.source_revisions = {
                document: dict(revision) for document, revision in parent.source_revisions.items()
            }
            turn.collection_revisions = dict(parent.collection_revisions)
            self.taught(turn, parent)
        # A question is never submitted twice (its request id, above); a turn no runner
        # started, or whose runner died, gives the person's slot to this one rather than
        # refuse it to its deadline. Its data questions stop after its end is written.
        superseded = supersede_stalled(self.turns, user, now)
        if superseded is not None:
            log.warning(
                "agent.turn_stalled turn=%s claimed=%s", superseded.id, bool(superseded.lease)
            )
            self.settle(superseded)
        # Validate the prepared request before it can reserve a slot. The second check
        # remains necessary: another intake may win the same request ID concurrently.
        self._same_request(turn, body)
        turn = self.turns.create(turn)
        # A simultaneous intake of the same request id may have won: it is held to this
        # request as an early retry is, so a turn of another conversation is never given.
        self._same_request(turn, body)
        if turn.conversation_id != conversation.id:
            # A simultaneous retry may have won with a different generated conversation.
            # Materialize its canonical conversation, never an orphan from this retry.
            conversation = self.conversations.get(project, turn.conversation_id) or Conversation(
                id=turn.conversation_id,
                project_id=project,
                title=turn.question[:60],
                created_by=user,
                created_at=turn.created_at,
                updated_at=turn.created_at,
            )
        # Agent orchestration has its own per-user slot. Only its data questions reserve
        # the existing two data-query slots; two parent turns cannot deadlock that book.
        self.conversations.put(conversation.model_copy(update={"updated_at": now}))
        self.keep(turn)
        self.project(turn)
        if continuation_of:
            update(
                self.questions,
                project,
                continuation_of,
                lambda q: q.model_copy(update={"status": "clarified"}),
            )
        return turn

    def _same_request(self, turn: AgentTurn, body: TurnInput) -> None:
        """Refuse `body` unless `turn`, taken in under its request id, is that request:
        the same words, reply, language, and the conversation and model it names (one it
        leaves unnamed is whichever the turn was given)."""
        if (
            turn.question != body.question
            or turn.response_language != body.response_language
            or turn.reply_to != body.reply_to
            or turn.reply != body.reply
            or turn.reply_batch != body.reply_batch
            or (body.conversation_id and turn.conversation_id != body.conversation_id)
            or (
                body.model_id is not None
                and turn.model_id != picked(self.models, body.model_id).model_id
            )
        ):
            raise Refused(409, "같은 요청 ID를 다른 질문에 사용할 수 없습니다.")

    def taught(self, turn: AgentTurn, parent: AgentTurn) -> None:
        """What the person's answer to `parent`'s term clarification teaches, said on
        `turn`: a word to keep for review when they said remember (its change id fixed
        by the turn: `keep` proposes it), else one applied to this turn alone. Only the
        person's reply teaches; the agent never proposes or publishes a word itself. A
        choice of document, item or service teaches none."""
        term = self._term(turn, parent)
        if term is None:
            return
        if not turn.reply or not turn.reply.remember or self.changes is None:
            turn.applied_answer = KnowledgeAdded.of(term)
            return
        suffix = hashlib.sha256(f"{turn.project_id}:{turn.id}".encode()).hexdigest()[:6]
        turn.knowledge_added = KnowledgeAdded.of(
            term, change_id=f"change-{turn.created_at:%Y%m%d%H%M%S%f}-{suffix}"
        )

    def keep(self, turn: AgentTurn) -> None:
        """The word `turn` says it keeps, proposed for review if it is not yet: once, for
        a request repeated after a crash between the turn's write and this one."""
        added = turn.knowledge_added
        if self.changes is None or added is None or not added.change_id:
            return
        if self.changes.get(turn.project_id, added.change_id) is not None:
            return
        parent = self.turns.get(turn.project_id, turn.continuation_of)
        term = self._term(turn, parent) if parent is not None else None
        if term is None:
            return
        active = self.knowledge.active(turn.project_id)
        proposed(
            self.changes,
            turn.project_id,
            active.version if active else 0,
            term,
            change_id=added.change_id,
        )

    @staticmethod
    def _term(turn: AgentTurn, parent: AgentTurn) -> TermKnowledge | None:
        if turn.reply is None or parent.clarification is None:
            return None
        return taught_term(
            parent.clarification,
            parent.choices,
            turn.reply,
            source=f"conversation:{turn.conversation_id}",
            added_by=turn.user,
        )

    def project(self, turn: AgentTurn) -> None:
        if self.projects.get(turn.project_id) is None:
            return
        projection = turn.display()
        old = self.questions.get(turn.project_id, turn.id)
        if old is None:
            self.questions.put(projection)
            return

        def merged(current: Question) -> Question:
            return projection.model_copy(
                update={
                    "cancel_requested": current.cancel_requested or turn.cancel_requested,
                    "status": "clarified"
                    if current.status == "clarified" and projection.status == "needs_clarification"
                    else projection.status,
                }
            ).at_rev(current.rev)

        # A private progress/call checkpoint usually leaves this projection unchanged.
        # Question equality ignores its write revision but includes protected fields
        # such as answered_within, which a public model_dump would leave out.
        if merged(old) == old:
            return
        update(
            self.questions,
            turn.project_id,
            turn.id,
            lambda current: None if (candidate := merged(current)) == current else candidate,
        )

    def claim(self, turn: AgentTurn) -> AgentTurn | None:
        now = datetime.now(UTC)
        if turn.status in ENDED or (turn.lease_until and turn.lease_until > now):
            return None
        turn.lease, turn.lease_until = uuid4().hex, now + timedelta(seconds=LEASE_SECONDS)
        turn.status = "running"
        try:
            self.turns.save(turn)
        except TurnChanged:
            return None
        self.project(turn)
        return turn

    def save(self, turn: AgentTurn, *, project: bool = True) -> None:
        # Reload cancellation, but do not let an old lease merge over a newer writer.
        latest = read_guard(self.turns, turn.project_id, turn.id, user=turn.user)
        if latest is None or latest.lease != turn.lease:
            raise TurnChanged()
        turn.cancel_requested |= latest.cancel_requested
        if turn.cancel_requested:
            turn.status, turn.text, turn.draft, turn.error = "cancelled", "", "", ""
            turn.published_sections = []
            turn.composition_pending = False
            turn.cleanup_pending = True
            turn.finished_at = turn.finished_at or datetime.now(UTC)
        turn.revision = latest.revision
        turn.lease_until = datetime.now(UTC) + timedelta(seconds=LEASE_SECONDS)
        self.turns.save(turn)
        if project or turn.cancel_requested:
            self.project(turn)

    def end(self, turn: AgentTurn) -> bool:
        """Write `turn`'s end as the runner holding it, and only then stop its data
        questions: the write is the ownership check (`save`: its lease, its revision). A
        runner whose lease another took over writes nothing and stops nothing, since the
        turn's children (fixed ids per call) are the new runner's now. An ended turn is
        never claimed again, so the children it stops are no one else's. An end already
        written is never written over: a cleanup error after a completed turn was saved
        (closing the runtime session) does not turn it failed.
        Whether written."""
        stored = self.turns.get(turn.project_id, turn.id)
        if stored is not None and stored.status in ENDED and stored.finished_at is not None:
            return False
        turn.cleanup_pending = turn.status in {"failed", "cancelled"}
        try:
            self.save(turn)
        except TurnChanged:
            return False
        self.settle(turn)
        return True

    def settle(self, turn: AgentTurn) -> AgentTurn:
        """Finish an ended turn's cleanup: stop its data questions, show its end, then
        say so (`cleanup_pending`, written with its end). Each step may be repeated (a
        child stopped once is left alone, a projection is of the stored end), so a
        cleanup cut off by an error is finished by the next reader of the turn: its
        person's next intake (it holds their slot until then) or a read of the turn. A
        turn not ended is never touched: its children are its live runner's."""
        if not turn.cleanup_pending or turn.status not in ENDED:
            return turn
        self.cancel_children(turn)
        if self.conversations.get(turn.project_id, turn.conversation_id) is not None:
            try:
                self.project(turn)
            except ConversationMissing as error:
                # The conversation can disappear between the read and the guarded
                # Question write. Do not hide failures about another conversation or
                # transient store failures, and never recreate a deleted conversation.
                if (error.project_id, error.conversation_id) != (
                    turn.project_id,
                    turn.conversation_id,
                ) or self.conversations.get(turn.project_id, turn.conversation_id) is not None:
                    raise
        turn.cleanup_pending = False
        with suppress(TurnChanged):  # another reader finished the same cleanup
            self.turns.save(turn)
        return turn

    def cancel_children(self, turn: AgentTurn) -> None:
        pending = list(
            dict.fromkeys(
                [*turn.question_ids, *(c.question_id for c in turn.calls if c.question_id)]
            )
        )
        seen: set[str] = set()
        while pending:
            question_id = pending.pop()
            if question_id in seen:
                continue
            seen.add(question_id)
            q = self.questions.get(turn.project_id, question_id)
            if q is None:
                continue  # Intake rechecks cancellation after recording this fixed ID.
            if q.asked_by != turn.user:
                raise Refused(403, "다른 사용자의 질문은 중지할 수 없습니다.")
            pending.extend(q.parts)
            # Cleanup still stops owned work after its user's membership was revoked.
            # IDs come only from this persisted turn, and ownership was checked above.
            update(
                self.questions,
                turn.project_id,
                question_id,
                lambda current: (
                    current.model_copy(
                        update={
                            "cancel_requested": True,
                            "pending_calculation": None,
                            "calculation_preview": None,
                        }
                    )
                    if current.status == "running"
                    and (
                        not current.cancel_requested
                        or current.pending_calculation is not None
                        or current.calculation_preview is not None
                    )
                    else None
                ),
            )

    def cancel(self, project: str, turn_id: str, user: str) -> AgentTurn:
        for _ in range(5):
            turn = self.get(project, turn_id, user)
            if turn.status in ENDED:
                return turn
            turn.cancel_requested = True
            now = datetime.now(UTC)
            # No runner holds it (never claimed, or its runner gone past its lease): no
            # one else will end it. A runner still alive past its lease stops at its next
            # check and writes the same end.
            if turn.lease_until is None or turn.lease_until <= now:
                turn.status, turn.finished_at = "cancelled", now
                turn.cleanup_pending = True
            try:
                self.turns.save(turn)
                break
            except TurnChanged:
                continue
        else:
            raise Refused(409, "턴 상태가 바뀌었습니다. 다시 중지해 주세요.")
        if turn.cleanup_pending:
            return self.settle(turn)
        # A runner still holds it: its person's stop reaches its data questions now, and
        # the runner writes the end at its next check.
        self.cancel_children(turn)
        self.project(turn)
        return turn
