"""The prompt screen (opened by a shortcut, for any signed-in person): the agents' own
instructions (core/prompts.SCREEN; the engine's logic is not changed here), read, edited
into a new stored set, measured by an evaluation with it
(evaluations' `prompt_set`), and applied to every function without a deploy.

A set is never changed: an edit stores a new one under its content's hash. Applying
moves the one pointer the functions read (core/prompts.live_id, within FRESH_SECONDS);
every application is kept with who made it. An application holds over the deployment it
was made on: the next deploy pins the repository's prompts again."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from application.prompt_store import Conflict, PromptStore
from core import prompts
from knoria_api.auth import CurrentPrincipal

router = APIRouter(prefix="/prompts", tags=["prompts"])

SetId = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
# One prompt's text at most: the largest is about 25,000 characters.
MOST_CHARS = 200_000


def store_of(request: Request) -> PromptStore:
    store: PromptStore = request.app.state.prompt_store
    return store


Store = Annotated[PromptStore, Depends(store_of)]


def _texts(set_id: str) -> dict[str, str]:
    try:
        return dict(prompts.stored_texts(set_id))
    except prompts.PromptSetError as error:
        raise HTTPException(404, "저장된 프롬프트 세트를 찾을 수 없습니다.") from error


class Application(BaseModel):
    set_id: str
    by: str = ""
    at: str = ""
    previous: str = ""


class PromptState(BaseModel):
    live: str
    deployed: str
    revision: int
    applied: Application | None
    history: list[Application]


@router.get("")
def state(principal: CurrentPrincipal, store: Store) -> PromptState:
    deployed = prompts.pinned_id()
    active = store.active()
    holds = bool(active) and active.get("base") == deployed
    return PromptState(
        live=prompts.live_id(),
        deployed=deployed,
        revision=int(active.get("revision", 0)),
        applied=Application(**_shown(active)) if holds else None,
        history=[Application(**_shown(item)) for item in store.applied()],
    )


def _shown(item: dict[str, Any]) -> dict[str, str]:
    return {k: str(item.get(k, "")) for k in ("set_id", "by", "at", "previous")}


class PromptSet(BaseModel):
    id: str
    # The prompts the screen shows and may change (core/prompts.SCREEN).
    texts: dict[str, str]
    # Of those, the ones whose text differs from the deployment's (the repository's).
    edited: list[str]


@router.get("/sets/{set_id}")
def read_set(set_id: SetId, principal: CurrentPrincipal) -> PromptSet:
    texts = {n: t for n, t in _texts(set_id).items() if n in prompts.SCREEN}
    deployed = _texts(prompts.pinned_id())
    return PromptSet(
        id=set_id,
        texts=texts,
        edited=sorted(name for name, body in texts.items() if deployed.get(name) != body),
    )


class Edit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base: SetId
    changes: dict[str, Annotated[str, Field(max_length=MOST_CHARS)]] = Field(
        min_length=1, max_length=60
    )


class Stored(BaseModel):
    id: str


@router.post("/sets", status_code=201)
def store_set(body: Edit, principal: CurrentPrincipal, store: Store) -> Stored:
    """A new set: `base` with the changed prompts, only those the screen may change
    (core/prompts.SCREEN). Each keeps the placeholders and included passages it had."""
    texts = _texts(body.base)
    refused = {
        name: why
        for name, text in body.changes.items()
        if (why := prompts.checked_edit(texts, name, text))
    }
    if refused:
        raise HTTPException(
            422, {"message": "고칠 수 없는 프롬프트가 있습니다.", "prompts": refused}
        )
    return Stored(id=store.store({**texts, **body.changes}))


class Apply(BaseModel):
    model_config = ConfigDict(extra="forbid")
    set_id: SetId
    # The application the person saw (PromptState.revision): another made since refuses.
    revision: int = Field(ge=0)


@router.post("/apply")
def apply(body: Apply, principal: CurrentPrincipal, store: Store) -> PromptState:
    """Apply a stored set to every function, or the deployment's own (its id) to go
    back to the repository's prompts. A set changing more than the screen's prompts (an
    operator's, scripts/ops/prompts.py) is applied by an operator, not here."""
    texts, deployed = _texts(body.set_id), _texts(prompts.pinned_id())
    if any(texts.get(n) != deployed.get(n) for n in {*texts, *deployed} - prompts.SCREEN):
        raise HTTPException(
            422, "이 화면에서 고칠 수 없는 프롬프트까지 바뀐 판본은 여기서 적용할 수 없습니다."
        )
    try:
        store.apply(body.set_id, prompts.pinned_id(), principal.sub, body.revision)
    except Conflict as error:
        raise HTTPException(
            409, "다른 사람이 먼저 프롬프트를 적용했습니다. 새로 불러온 뒤 다시 적용하세요."
        ) from error
    return state(principal, store)
