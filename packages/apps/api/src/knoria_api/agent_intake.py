"""Private MCP intake with a host-owned, checkpointed call identity.

Not mounted on the public API. Remote MCP keeps its original routes and schemas.
"""

from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends

from application.questions.agent_models import AgentTurn, ToolCall
from application.questions.agent_service import AgentService
from application.questions.question_intake import ClarificationReply, QuestionInput, asked, replied
from application.questions.question_store import Question, update
from application.refusals import Refused
from knoria_api.auth import CurrentPrincipal
from knoria_api.knowledge import Knowledge
from knoria_api.projects import Repository as Projects
from knoria_api.questions import Conversations, Questions, Runner, Starter, _seen, _start

router = APIRouter(prefix="/projects/{project_id}")


@dataclass
class AgentBinding:
    service: AgentService
    turn: AgentTurn
    call: ToolCall | None = None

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


def _dispatch(
    q: Question,
    agent: AgentBinding,
    principal: CurrentPrincipal,
    projects: Projects,
    questions: Questions,
    starter: Starter,
) -> Question:
    live = agent.service.get(q.project_id, agent.turn.id, principal.sub)
    if live.cancel_requested or live.lease != agent.turn.lease:
        update(
            questions,
            q.project_id,
            q.id,
            lambda current: current.model_copy(update={"cancel_requested": True}),
        )
        raise Refused(409, "턴이 중지되어 질문을 시작하지 않았습니다.")
    if q.status == "running" and q.started_at is None:
        q = _start(questions, starter, q)
    return _seen(projects, principal.sub, q)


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
            }
        ),
        agent.turn.model_id,
        question_id=call.question_id,
        agent_turn_id=agent.turn.id,
        reference_day=agent.turn.reference_day,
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
    if agent.turn.reply_to != question_id or agent.turn.reply is None:
        raise Refused(403, "사용자가 답한 되묻기만 이어갈 수 있습니다.")
    q = replied(
        projects,
        conversations,
        questions,
        project_id,
        question_id,
        principal.sub,
        agent.turn.reply,
        agent.turn.model_id,
        again_id=call.question_id,
        agent_turn_id=agent.turn.id,
        reference_day=agent.turn.reference_day,
    )
    return _dispatch(q, agent, principal, projects, questions, starter)
