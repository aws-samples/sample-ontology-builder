"""Conversations with the knowledge steward, as the API keeps them.

The steward runs as an agent on AgentCore Runtime and records each conversation here
(knoria_steward). The API lists and reads them, and turns a proposal into what it says:
sent for review as a pending change set, or, by an editor, applied as a new version
together with the waiting change sets it names, withdrawing those it replaces.
"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from application.knowledge.change_store import ChangeRepository, ChangeSet, new_change_set
from application.knowledge.chat_store import (
    ChatMessage,
    ChatProposal,
    ChatRepository,
    KnowledgeChat,
)
from application.knowledge.impact_reading import impact_token
from application.projects.access import Role, require, require_whole_data
from application.projects.repository import ProjectRepository
from application.questions.answer_scope import said_to
from core.knowledge.proposal_identity import fingerprint
from knoria_api.auth import CurrentPrincipal
from knoria_api.evaluation_review import ApplyReading, checked_evaluation
from knoria_api.knowledge import Knowledge
from knoria_api.knowledge_changes import (
    _active,
    _verify,
    applied_once,
    decided,
    pending_set,
    written,
)
from knoria_api.knowledge_evidence import service as evidence_service
from knoria_api.projects import Repository as ProjectRepo
from knoria_api.sources import Artifacts

router = APIRouter(prefix="/projects/{project_id}/knowledge/chats", tags=["knowledge"])


class ChatList(BaseModel):
    chats: list[KnowledgeChat]


class ChatReview(ApplyReading):
    pass


def _chats(request: Request) -> ChatRepository:
    kept: ChatRepository = request.app.state.knowledge_chats
    return kept


def _changes(request: Request) -> ChangeRepository:
    kept: ChangeRepository = request.app.state.knowledge_changes
    return kept


Chats = Annotated[ChatRepository, Depends(_chats)]
Changes = Annotated[ChangeRepository, Depends(_changes)]


def _mine(
    projects: ProjectRepository, chats: ChatRepository, project_id: str, chat_id: str, user: str
) -> KnowledgeChat:
    """The person's own conversation, while they may read all it was answered with."""
    chat = chats.get(project_id, chat_id)
    if (
        chat is None
        or chat.started_by != user
        or not said_to(chat.answered_within, projects.scope_of(project_id, user))
    ):
        raise HTTPException(404, "대화를 찾을 수 없습니다.")
    return chat


@router.get("")
def list_chats(
    project_id: str, principal: CurrentPrincipal, projects: ProjectRepo, chats: Chats
) -> ChatList:
    require(projects, project_id, principal.sub, Role.VIEWER)
    scope = projects.scope_of(project_id, principal.sub)
    mine = chats.list(project_id, principal.sub)
    return ChatList(chats=[chat for chat in mine if said_to(chat.answered_within, scope)])


@router.get("/{chat_id}")
def get_chat(
    project_id: str, chat_id: str, principal: CurrentPrincipal, projects: ProjectRepo, chats: Chats
) -> KnowledgeChat:
    require(projects, project_id, principal.sub, Role.VIEWER)
    return _mine(projects, chats, project_id, chat_id, principal.sub)


def _proposal(chat: KnowledgeChat, index: int) -> tuple[ChatMessage, ChatProposal]:
    message = chat.messages[index] if 0 <= index < len(chat.messages) else None
    if message is None or message.proposal is None:
        raise HTTPException(404, "제안을 찾을 수 없습니다.")
    return message, message.proposal


def _withdrawn(
    changes: ChangeRepository, chat: KnowledgeChat, proposal: ChatProposal, user: str, role: Role
) -> list[ChangeSet]:
    """The waiting change sets the proposal replaces, withdrawn; only an editor withdraws
    someone else's."""
    withdrawn = []
    for change_id in proposal.replaces:
        change = pending_set(changes, chat.project_id, change_id)
        if change.author != user and not role.allows(Role.EDITOR):
            raise HTTPException(403, "다른 사람의 제안은 편집 권한이 있어야 취소할 수 있습니다.")
        withdrawn.append(
            change.model_copy(
                update={"status": "discarded", "decided_by": user, "decided_at": datetime.now(UTC)}
            )
        )
    return withdrawn


def _new_set(
    chat: KnowledgeChat, proposal: ChatProposal, user: str, index: int
) -> ChangeSet | None:
    if not proposal.changes:
        return None
    # Named by the message it is of: sent twice at once, it is one change set, not two.
    return new_change_set(
        chat.project_id,
        proposal.changes,
        title=f"Knoria AI와의 대화: {proposal.summary}"[:120],
        author=user,
        base_version=chat.knowledge_version or 0,
        origin=f"chat:{chat.id}",
    ).model_copy(
        update={
            "id": "chat-" + fingerprint([chat.project_id, chat.id, index])[:24],
            "read_with": chat.read_with(index),
        }
    )


def _recorded(
    chats: ChatRepository, chat: KnowledgeChat, index: int, proposal: ChatProposal
) -> KnowledgeChat:
    message = chat.messages[index].model_copy(update={"proposal": proposal})
    updated = chat.model_copy(
        update={
            "messages": [*chat.messages[:index], message, *chat.messages[index + 1 :]],
            "updated_at": datetime.now(UTC),
        }
    )
    chats.put(updated)
    return updated


@router.post("/{chat_id}/messages/{index}/accept")
def accept_proposal(
    project_id: str,
    chat_id: str,
    index: int,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    chats: Chats,
    changes: Changes,
    request: Request,
) -> KnowledgeChat:
    """Send the proposal for review: its new changes become a pending change set, the
    ones it replaces are withdrawn, and the ones it applies keep waiting."""
    _, role = require(projects, project_id, principal.sub, Role.VIEWER)
    chat = _mine(projects, chats, project_id, chat_id, principal.sub)
    _, proposal = _proposal(chat, index)
    if proposal.decided:
        return chat
    intake = getattr(request.app.state, "expansion_intake", None)
    unified = (
        intake is not None
        and intake.mode == "review"
        and intake.reviewable(proposal.changes)
        and not proposal.applies
        and not proposal.replaces
    )
    if unified:
        require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    withdrawn = _withdrawn(changes, chat, proposal, principal.sub, role)
    change = _new_set(chat, proposal, principal.sub, index)
    if change and intake is not None:
        intake.conversation(
            project_id,
            chat_id,
            change.changes,
            change.base_version,
            principal.sub,
            str(index),
            legacy=bool(proposal.applies or proposal.replaces),
            read_with=change.read_with,
        )
    with decided(changes, withdrawn) as claims:
        for made in withdrawn:
            written(changes, made, claims[made.id])
            claims.pop(made.id)
    if change and not unified:
        changes.put(change)
    return _recorded(
        chats,
        chat,
        index,
        proposal.model_copy(
            update={"decided": "review", "change_id": change.id if change and not unified else None}
        ),
    )


@router.post("/{chat_id}/messages/{index}/apply")
def apply_proposal(
    project_id: str,
    chat_id: str,
    index: int,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    artifacts: Artifacts,
    chats: Chats,
    changes: Changes,
    review: ChatReview,
) -> KnowledgeChat:
    """An editor applies the proposal as one new version: the waiting change sets it
    names, then its own changes; the ones it replaces are withdrawn."""
    _, role = require(projects, project_id, principal.sub, Role.EDITOR)
    chat = _mine(projects, chats, project_id, chat_id, principal.sub)
    _, proposal = _proposal(chat, index)
    if proposal.decided:
        return chat
    intake = getattr(request.app.state, "expansion_intake", None)
    if (
        intake is not None
        and intake.mode == "review"
        and intake.reviewable(proposal.changes)
        and not proposal.applies
        and not proposal.replaces
    ):
        raise HTTPException(409, "제안을 검토함으로 보낸 뒤 정의와 근거를 확인해 주세요.")
    withdrawn = _withdrawn(changes, chat, proposal, principal.sub, role)
    waiting = sorted(
        (pending_set(changes, project_id, i) for i in dict.fromkeys(proposal.applies)),
        key=lambda s: (s.created_at, s.id),
    )
    change = _new_set(chat, proposal, principal.sub, index)
    sets = [*waiting, *([change] if change else [])]
    if any(s.origin.startswith(("document:", "collection:")) for s in sets):
        require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    # The waiting sets it applies and the ones it withdraws are held for this decision,
    # as an apply or a discard holds them (knowledge_changes.decided).
    with decided(changes, [*waiting, *withdrawn]) as claims:
        current = _active(knowledge, artifacts, project_id)
        if review.base_version != current.version:
            raise HTTPException(409, "검토한 뒤 지식이 바뀌었습니다. 다시 확인하세요.")
        source_revision = knowledge.source_revision(project_id)
        expected = impact_token(
            project_id,
            current.version,
            [c for s in waiting for c in s.changes] + proposal.changes,
            proposal.applies,
            source_revision=source_revision,
        )
        if review.impact_token != expected:
            raise HTTPException(409, "검토한 변경 내용이 달라졌습니다. 다시 확인하세요.")
        checked_evaluation(request, project_id, expected, review)
        applied = (
            applied_once(
                request.app.state.published,
                knowledge,
                artifacts,
                sets,
                principal.sub,
                _verify(request, projects, project_id, principal.sub),
                expected_base=review.base_version,
                evidence_review=evidence_service(request),
                source_revision=source_revision,
            )
            if sets
            else []
        )
        for made in [*applied, *withdrawn]:
            if made.id in claims:
                written(changes, made, claims[made.id])
                claims.pop(made.id)
            else:
                changes.put(made)  # its own new set: no one else knew of it
    return _recorded(
        chats,
        chat,
        index,
        proposal.model_copy(
            update={
                "decided": "applied",
                "change_id": change.id if change else None,
                "applied_version": applied[0].applied_version if applied else None,
            }
        ),
    )
