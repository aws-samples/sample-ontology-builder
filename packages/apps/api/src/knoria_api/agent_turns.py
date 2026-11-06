"""Durable user turns, exposed through existing filtered Question records."""

from concurrent.futures import ThreadPoolExecutor
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from application.projects.access import Role, require
from application.questions.agent_models import AgentTurn, TurnInput, TurnView, view
from application.questions.agent_service import AgentService
from application.questions.question_intake import conversation_or_404
from application.questions.question_store import Question
from application.questions.response_metrics import DisplayTiming, display_finished
from knoria_api.auth import CurrentPrincipal
from knoria_api.projects import Repository as Projects
from knoria_api.questions import Questions, Runner, get_question

router = APIRouter(prefix="/projects/{project_id}/chat", tags=["agent-turns"])


def service(request: Request) -> AgentService:
    found: AgentService = request.app.state.agent_service
    return found


Service = Annotated[AgentService, Depends(service)]


class TurnAvailability(BaseModel):
    busy: bool


@router.get("/availability")
def availability(
    project_id: str,
    response: Response,
    principal: CurrentPrincipal,
    agent: Service,
    projects: Projects,
) -> TurnAvailability:
    # The slot is per person across projects; expose no other project's identifiers
    # or content. Admission remains atomic in create_turn, after this advisory read.
    require(projects, project_id, principal.sub, Role.VIEWER)
    response.headers["Cache-Control"] = "no-store"
    return TurnAvailability(busy=agent.slot_busy(principal.sub))


class TurnResponse(BaseModel):
    turn: TurnView
    question: Question


class TurnsResponse(BaseModel):
    turns: list[TurnView]


def _turn_response(
    turn: AgentTurn,
    principal: CurrentPrincipal,
    agent: Service,
    projects: Projects,
    questions: Questions,
    runner: Runner,
) -> TurnResponse:
    # Intake already returns the owned turn. Still read the public question through
    # its current membership/scope checks, and recheck every private field's access.
    question = get_question(
        turn.project_id, turn.id, principal, projects, questions, runner, agent.presented
    )
    withheld = question.withheld or ("" if agent.readable(turn) else "access.narrowed")
    return TurnResponse(
        turn=view(turn, withheld=withheld, readable_documents=agent.passages_readable(turn)),
        question=question,
    )


@router.get("/turns/{turn_id}")
def get_turn(
    project_id: str,
    turn_id: str,
    principal: CurrentPrincipal,
    agent: Service,
    projects: Projects,
    questions: Questions,
    runner: Runner,
) -> TurnResponse:
    turn = agent.get(project_id, turn_id, principal.sub)
    return _turn_response(turn, principal, agent, projects, questions, runner)


@router.post("/turns", status_code=202)
def create_turn(
    project_id: str,
    body: TurnInput,
    request: Request,
    principal: CurrentPrincipal,
    agent: Service,
    projects: Projects,
    questions: Questions,
    runner: Runner,
) -> TurnResponse:
    from knoria_api.chat_capabilities import project_agent_enabled

    require(projects, project_id, principal.sub, Role.VIEWER)
    if not project_agent_enabled(request.app, project_id, principal.sub):
        raise HTTPException(409, "에이전트 챗봇은 아직 기본 경로로 켜지지 않았습니다.")
    turn = agent.settle(agent.create(project_id, principal.sub, body))
    return _turn_response(turn, principal, agent, projects, questions, runner)


@router.get("/conversations/{conversation_id}/turns")
def list_turns(
    project_id: str,
    conversation_id: str,
    principal: CurrentPrincipal,
    agent: Service,
) -> TurnsResponse:
    require(agent.projects, project_id, principal.sub, Role.VIEWER)
    conversation_or_404(agent.conversations, project_id, conversation_id, principal.sub)
    held = agent.turns.list(project_id, conversation_id, principal.sub)

    def presented(turn: AgentTurn) -> TurnView:
        return view(
            turn,
            withheld="" if agent.readable(turn) else "access.narrowed",
            readable_documents=agent.passages_readable(turn),
        )

    if len(held) < 2:
        return TurnsResponse(turns=[presented(turn) for turn in held])
    # Source and passage authorization stays per turn, with no reused grant snapshot.
    with ThreadPoolExecutor(max_workers=min(4, len(held))) as pool:
        return TurnsResponse(turns=list(pool.map(presented, held)))


@router.post("/turns/{turn_id}/cancel")
def cancel_turn(
    project_id: str,
    turn_id: str,
    principal: CurrentPrincipal,
    agent: Service,
    projects: Projects,
    questions: Questions,
    runner: Runner,
) -> TurnResponse:
    agent.cancel(project_id, turn_id, principal.sub)
    return get_turn(project_id, turn_id, principal, agent, projects, questions, runner)


@router.post("/turns/{turn_id}/display-timing", status_code=204)
def display_timing(
    project_id: str,
    turn_id: str,
    body: DisplayTiming,
    principal: CurrentPrincipal,
    agent: Service,
) -> None:
    # The same central membership and ownership fence as normal turn reads.
    # No answer, scope, model text or metric name comes from the client.
    agent.guard(project_id, turn_id, principal.sub)
    display_finished(agent.turns, project_id, turn_id, principal.sub, body)
