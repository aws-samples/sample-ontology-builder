"""Private MCP intake with a host-owned, checkpointed call identity.

Not mounted on the public API. Remote MCP keeps its original routes and schemas.
"""

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends

from application.projects.repository import ProjectRepository
from application.questions.agent_models import AgentTurn, ToolCall
from application.questions.agent_service import AgentService
from application.questions.question_intake import ClarificationReply, QuestionInput, asked, replied
from application.questions.question_runner import CANCELLED
from application.questions.question_store import Question, update
from application.questions.reply_batch import validate_batch_item
from application.refusals import Refused
from core.query.asker import stated_asker
from core.query.firewall import DataScope
from core.query.follow_up import refers_back
from core.query.question_limit import QUESTION_CHARACTERS
from knoria_api.auth import CurrentPrincipal
from knoria_api.knowledge import Knowledge
from knoria_api.projects import Repository as Projects
from knoria_api.questions import Conversations, Questions, Runner, Starter, _seen, _start

router = APIRouter(prefix="/projects/{project_id}")


class TurnScoped:
    """The projects as a turn's tool reads see them: its reader's scope is the one the turn
    records (AgentTurn.scope), never read again per request. Each check before a tool call
    (AgentService.rescoped) takes the reader's scope as it is and records it; every request
    of that call (each page of a paged read, an ask, its polls) is answered within that one,
    so what the model is given was read within the scope the turn says it read within. A
    scope changed meanwhile is the next check's: narrowed, it stops the turn before the
    model reads the result; widened, it is the one read within from there. Of a collection
    granted, the turn records its name: which documents it holds is read as it is now."""

    def __init__(self, projects: ProjectRepository, turn: AgentTurn) -> None:
        self._projects, self._turn = projects, turn

    def scope_of(self, project_id: str, sub: str) -> DataScope:
        if (project_id, sub) != (self._turn.project_id, self._turn.user):
            return self._projects.scope_of(project_id, sub)
        scope = self._turn.scope.as_scope()
        if any(target.startswith("collection:") for target in scope.documents):
            held = self._projects.scope_of(project_id, sub).collected
            scope = replace(scope, collected=held)
        return scope

    def __getattr__(self, name: str) -> Any:
        return getattr(self._projects, name)


@dataclass
class AgentBinding:
    service: AgentService
    turn: AgentTurn
    call: ToolCall | None = None

    def projects(self) -> ProjectRepository:
        """The repository the bridge's routes read for this turn (TurnScoped)."""
        return TurnScoped(self.service.projects, self.turn)

    def check(self, user: str, project: str) -> ToolCall:
        live = self.service.get(project, self.turn.id, user)
        if live.lease != self.turn.lease or live.cancel_requested:
            raise Refused(409, "이 턴은 중지되었거나 다른 실행이 처리하고 있습니다.")
        if not self.service.readable(live):
            raise Refused(403, "데이터 접근 범위가 바뀌었습니다.")
        call = next((c for c in live.calls if self.call and c.id == self.call.id), None)
        if call is None or not call.question_id:
            raise Refused(409, "기록된 도구 호출이 아닙니다.")
        return call


def binding() -> AgentBinding:
    raise Refused(403, "인증된 턴 실행 문맥이 필요합니다.")


Binding = Annotated[AgentBinding, Depends(binding)]


def _stopped(current: Question) -> Question | None:
    """A running question its turn's stop reached: ended cancelled when no worker
    started it, its stop recorded when one did; one no longer running stays as it is."""
    if current.status != "running":
        return None
    if current.started_at is not None:
        return current.model_copy(update={"cancel_requested": True})
    return current.model_copy(
        update={
            "status": "cancelled",
            "error": CANCELLED,
            "cancel_requested": True,
            "finished_at": datetime.now(UTC),
            "stage": "",
            "step": "",
            "tried": [],
            "pending_calculation": None,
            "calculation_preview": None,
        }
    )


def _dispatch(
    q: Question,
    agent: AgentBinding,
    principal: CurrentPrincipal,
    projects: Projects,
    questions: Questions,
    starter: Starter,
) -> Question:
    live = agent.service.get(q.project_id, agent.turn.id, principal.sub)
    if live.cancel_requested:
        # The turn was stopped: a question it asked and no worker started ends with it,
        # else it holds its asker's query slot until its deadline; one started is stopped.
        update(questions, q.project_id, q.id, _stopped)
        raise Refused(409, "턴이 중지되어 질문을 시작하지 않았습니다.")
    if live.lease != agent.turn.lease:
        # Another run holds the turn now: the question is its to start (asked again by
        # the same id), never stopped for it.
        raise Refused(409, "턴이 중지되어 질문을 시작하지 않았습니다.")
    if q.status == "running" and q.started_at is None:
        q = _start(questions, starter, q)
    return _seen(projects, agent.service.relations, principal.sub, q)


# The turns before this one whose words a calculation is read with (service_choice).
EARLIER_TURNS = 4
# The most characters of the person's words a calculation is read with: this turn's
# question and reply, each within the input limit, always whole; earlier turns' words
# beside them while they fit, the newest first, each whole or not at all.
PERSON_WORDS = 2 * QUESTION_CHARACTERS


def _earlier(service: AgentService, turn: AgentTurn) -> list[AgentTurn]:
    return [
        t
        for t in service.turns.list(turn.project_id, turn.conversation_id, turn.user)
        if t.id != turn.id and t.created_at < turn.created_at
    ][-EARLIER_TURNS:]


def _said(turns: list[AgentTurn]) -> list[str]:
    return [
        words for t in turns for words in [t.question, t.reply.text if t.reply else ""] if words
    ]


def person_words(service: AgentService, turn: AgentTurn) -> str:
    """What the person said in this conversation up to this turn: the last few turns'
    questions and replies, then this one's, oldest first, when this turn reads on from
    them (follow_up.refers_back, or a reply to a question asked back); else this turn's
    alone. A service they named earlier is theirs in a follow-up; an unrelated later
    question is read by its own words. One only the agent wrote never is. Nothing they
    wrote is cut: an earlier turn's words past PERSON_WORDS are left out whole."""
    earlier = _earlier(service, turn)
    if not (turn.reply or refers_back(turn.question)):
        earlier = []
    own = _said([turn])
    room = PERSON_WORDS - sum(len(words) + 1 for words in own)
    kept: list[str] = []
    for words in reversed(_said(earlier)):
        room -= len(words) + 1
        if room < 0:
            break
        kept.append(words)
    return "\n".join([*reversed(kept), *own]).strip()


def asked_as(service: AgentService, turn: AgentTurn) -> str:
    """Who the person said they are in this conversation, the latest said
    (asker.stated_asker), whether or not this turn reads on: words, never a grant."""
    return stated_asker("\n".join(_said([*_earlier(service, turn), turn])))


@router.post("/questions", status_code=202)
def ask(
    project_id: str,
    body: QuestionInput,
    principal: CurrentPrincipal,
    projects: Projects,
    knowledge: Knowledge,
    questions: Questions,
    conversations: Conversations,
    starter: Starter,
    runner: Runner,
    agent: Binding,
) -> Question:
    call = agent.check(principal.sub, project_id)
    q = asked(
        projects,
        knowledge,
        conversations,
        questions,
        project_id,
        principal.sub,
        body.model_copy(
            update={
                "conversation_id": agent.turn.conversation_id,
                "model_id": agent.turn.model_id,
                "response_language": agent.turn.response_language,
            }
        ),
        agent.turn.model_id,
        question_id=call.question_id,
        agent_turn_id=agent.turn.id,
        reference_day=agent.turn.reference_day,
        person_words=person_words(agent.service, agent.turn),
        asked_as=asked_as(agent.service, agent.turn),
    )
    return _dispatch(q, agent, principal, projects, questions, starter)


@router.post("/questions/{question_id}/reply", status_code=202)
def reply(
    project_id: str,
    question_id: str,
    body: ClarificationReply,
    principal: CurrentPrincipal,
    projects: Projects,
    questions: Questions,
    conversations: Conversations,
    starter: Starter,
    agent: Binding,
) -> Question:
    call = agent.check(principal.sub, project_id)
    item = next(
        (
            item
            for index, item in enumerate(agent.turn.reply_batch)
            if call.id == f"user-reply-{index}"
        ),
        None,
    )
    if agent.turn.reply_batch:
        if item is None or call.name != "reply" or item.question_id != question_id:
            raise Refused(403, "사용자가 답한 되묻기만 이어갈 수 있습니다.")
        original = questions.get(project_id, question_id)
        if (
            original is None
            or original.asked_by != principal.sub
            or original.conversation_id != agent.turn.conversation_id
        ):
            raise Refused(404, "이 대화의 확인 질문을 찾을 수 없습니다.")
        original = _seen(
            projects,
            agent.service.relations,
            principal.sub,
            agent.service.presented(original, principal.sub),
        )
        accepted = questions.get(project_id, call.question_id)
        replay = bool(
            accepted
            and accepted.asked_by == principal.sub
            and accepted.agent_turn_id == agent.turn.id
            and accepted.term_answer
            and accepted.term_answer.question_id == question_id
        )
        validate_batch_item(original, item, allow_clarified=replay)
        chosen = item.reply
    else:
        if agent.turn.reply_to != question_id or agent.turn.reply is None:
            raise Refused(403, "사용자가 답한 되묻기만 이어갈 수 있습니다.")
        chosen = agent.turn.reply
    q = replied(
        projects,
        conversations,
        questions,
        project_id,
        question_id,
        principal.sub,
        chosen.model_copy(update={"response_language": agent.turn.response_language}),
        agent.turn.model_id,
        again_id=call.question_id,
        agent_turn_id=agent.turn.id,
        reference_day=agent.turn.reference_day,
        names=agent.service.relations(project_id),
    )
    return _dispatch(q, agent, principal, projects, questions, starter)
