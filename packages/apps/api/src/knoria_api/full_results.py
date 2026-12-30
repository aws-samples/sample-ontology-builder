"""A cut answer's whole result, asked for, watched, stopped and downloaded by the one who asked
(application.questions.full_result). The file is made in the worker; its address is given here,
once the answer is read again as the screen reads it (questions.get_question): never of another
person's question, nor of an answer withheld from its asker now."""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, StringConstraints

from application.analysis.deadlines import START_FAILED
from application.questions import full_result
from application.questions.full_result import FullResultFiles, FullResultState, NotGiven
from application.questions.question_store import Question
from core.query.firewall import DataScope
from knoria_api.auth import CurrentPrincipal
from knoria_api.projects import Repository as ProjectRepo
from knoria_api.questions import (
    NARROWED,
    Presentation,
    Questions,
    Runner,
    Starter,
    get_question,
)

log = logging.getLogger(__name__)


def _files(request: Request) -> FullResultFiles:
    kept: FullResultFiles = request.app.state.full_result_files
    return kept


Files = Annotated[FullResultFiles, Depends(_files)]
Title = Annotated[str, StringConstraints(max_length=300)]

router = APIRouter(
    prefix="/projects/{project_id}/questions/{question_id}/full-result", tags=["questions"]
)


class FullResultInput(BaseModel):
    # The columns' titles as the screen shows them, in its reader's language (a metric's or a
    # column's label): the file has the same. Empty: the answer's own.
    columns: list[Title] = Field(default=[], max_length=1000)


def _readable(
    project_id: str,
    question_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    questions: Questions,
    runner: Runner,
    presentation: Presentation = None,
) -> tuple[Question, DataScope]:
    """The stored question, seen to be read by its asker still, and the scope they read within."""
    shown = get_question(
        project_id, question_id, principal, projects, questions, runner, presentation
    )
    if shown.withheld:
        raise HTTPException(403, NARROWED)
    kept = questions.get(project_id, question_id)
    if kept is None:
        raise HTTPException(404, "질문을 찾을 수 없습니다.")
    if shown.status != "answered" or shown.answer is None:
        raise HTTPException(409, "답이 나온 질문만 전체 결과를 받을 수 있습니다.")
    return kept, projects.scope_of(project_id, principal.sub)


Readable = Annotated[tuple[Question, DataScope], Depends(_readable)]


@router.post("", status_code=202)
def ask_full_result(
    body: FullResultInput,
    read: Readable,
    questions: Questions,
    starter: Starter,
    files: Files,
) -> FullResultState:
    """Make the file of every row of an answer the screen cut, or give the one made within the
    hour: asked for twice, it is made once. Refused (409, why) where nothing proves that the
    answer's SQL gives them all."""
    question, scope = read
    answer = question.answer
    if body.columns and answer is not None and len(body.columns) != len(answer.columns):
        raise HTTPException(422, "열 이름의 수가 답의 열과 다릅니다.")
    try:
        asked, new = full_result.ask(questions, question, scope, body.columns)
    except NotGiven as error:
        raise HTTPException(409, str(error)) from error
    if new:
        try:
            starter.full_result(asked)
        except Exception:
            log.exception("full_result failed to start")
            full_result.not_started(questions, asked, START_FAILED)
        asked = questions.get(asked.project_id, asked.id) or asked
    return full_result.state_of(asked, scope, files)


@router.get("")
def full_result_state(read: Readable, files: Files) -> FullResultState:
    """How the file is coming along, and once it is made, an address that downloads it for a few
    minutes. `none`: not asked for, or no longer given."""
    question, scope = read
    return full_result.state_of(question, scope, files)


@router.delete("")
def stop_full_result(read: Readable, questions: Questions, files: Files) -> FullResultState:
    """Stop making it: its query is stopped with it. One made already is left as it is."""
    question, scope = read
    return full_result.state_of(full_result.stop(questions, question), scope, files)
