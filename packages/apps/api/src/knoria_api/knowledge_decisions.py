"""Independent decisions and their affected scope, not raw candidate/column counts."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from application.knowledge.expansion_basis import metric_decision_needed
from application.knowledge.expansion_store import Row
from application.knowledge.knowledge_store import KnowledgeVersion, load_snapshot
from application.projects.access import Role, require_whole_data
from core.knowledge.edit import MetricAdd
from core.knowledge.proposal_identity import fingerprint
from core.knowledge.registration import snapshot_decisions
from knoria_api.auth import CurrentPrincipal
from knoria_api.expansion import ReviewRoute
from knoria_api.projects import Repository as ProjectRepo

router = APIRouter(
    prefix="/projects/{project_id}/knowledge/decisions", tags=["knowledge"], route_class=ReviewRoute
)


def all_decisions(
    state: Any, project_id: str
) -> tuple[list[dict[str, Any]], KnowledgeVersion | None]:
    active: KnowledgeVersion | None = state.knowledge.active(project_id)
    snapshot = load_snapshot(state.artifacts, active) if active else None
    items = snapshot_decisions(snapshot) if snapshot else []
    represented = {item["id"] for item in items}
    after = ""
    while True:
        contexts, after_next = state.expansion_records.page(
            project_id, "DECISION_CONTEXT#", 100, after
        )

        def resolve(row: Row) -> dict[str, Any] | None:
            case_id = row.key.removeprefix("DECISION_CONTEXT#")
            case = state.expansion_registry.review(project_id, case_id)
            need = row.data.get("need") or {}
            if case.state not in {"open", "prepared", "deferred"} or not need:
                return None
            if set(need["affected"]) & represented:
                return None
            if snapshot is not None and case.kind == "metric.add":
                cursor = ""
                needed = False
                while True:
                    candidates, following = state.expansion_registry.candidates(
                        project_id, case_id, cursor
                    )
                    for candidate in candidates:
                        if candidate.status != "open":
                            continue
                        change = MetricAdd.model_validate_json(
                            state.artifacts.get_json(candidate.payload_key)
                        )
                        needed |= metric_decision_needed(change, snapshot)
                    if needed or following is None:
                        break
                    cursor = following
                if not needed:
                    return None
            return {
                "id": case_id,
                "title": need["question"],
                "reason": need["reason"],
                "members": need["members"],
                "kind": "registry",
                "priority": 2,
                "impact": need["impact"],
                "basis": fingerprint(
                    [row.data["decision_key"], case.revision, case.current_decision]
                ),
                "state": "deferred" if case.state == "deferred" else "open",
            }

        with ThreadPoolExecutor(max_workers=8) as pool:
            items.extend(item for item in pool.map(resolve, contexts) if item is not None)
        if after_next is None:
            break
        after = after_next
    # A person's pending changes remain visible. New automatic source publication
    # never inserts those change sets.
    for change in state.knowledge_changes.pending(project_id):
        items.append(
            {
                "id": "change:" + change.id,
                "title": change.title,
                "reason": "프로젝트 기준에 반영하기 위해 준비한 변경입니다.",
                "members": [],
                "kind": "pending",
                "priority": 2,
                "impact": "unknown",
                "basis": fingerprint(
                    change.model_dump(mode="json", exclude={"claimed_by", "claim_until"})
                ),
            }
        )
    items.sort(key=lambda item: (item["priority"], item["id"]))

    def with_state(item: dict[str, Any]) -> dict[str, Any]:
        stored = state.expansion_records.get(project_id, "DECISION_STATE#" + item["id"])
        same = stored and stored.data["basis"] == item["basis"]
        return {
            **item,
            "state": stored.data["state"] if same else item.get("state", "open"),
            "assignee": stored.data.get("assignee", "") if stored else "",
            "state_revision": stored.revision if stored else 0,
            "defer_reason": stored.data.get("reason", "") if same else "",
        }

    with ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(with_state, items)), active


@router.get("")
def decisions(
    project_id: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    offset: int = Query(0, ge=0),
    limit: int = Query(3, ge=1, le=100),
    include_deferred: bool = False,
    target: str = Query("", max_length=250),
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub)
    all_items, active = all_decisions(request.app.state, project_id)
    items = (
        all_items
        if include_deferred
        else [item for item in all_items if item["state"] != "deferred"]
    )
    if target:
        items = [
            item for item in items if target == item["id"] or target in item.get("aliases", [])
        ]
    return {
        "items": items[offset : offset + limit],
        "total": len(items),
        "all_total": len(all_items),
        "deferred": sum(item["state"] == "deferred" for item in all_items),
        "next": offset + limit if offset + limit < len(items) else None,
        "budget_exceeded": len(items) > 5,
        "canonical_version": active.version if active else None,
    }


@router.get("/states")
def decision_states(
    project_id: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub)
    items, _ = all_decisions(request.app.state, project_id)
    return {
        "states": {
            alias: {"state": item["state"], "revision": item["state_revision"]}
            for item in items
            for alias in item.get("aliases", [item["id"]])
        }
    }


class DecisionState(BaseModel):
    id: str = Field(max_length=250)
    basis: str = Field(min_length=64, max_length=64)
    revision: int = Field(ge=0)
    state: Literal["open", "deferred"]
    reason: str = Field(min_length=1, max_length=2000)
    assignee: str = Field(default="", max_length=200)


@router.put("/state")
def decision_state(
    project_id: str,
    body: DecisionState,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    state = request.app.state
    items, _ = all_decisions(state, project_id)
    selected = next((item for item in items if item["id"] == body.id), None)
    if selected is None or selected["basis"] != body.basis:
        raise HTTPException(409, "판단의 전제가 바뀌었습니다. 다시 확인하세요.")
    key = "DECISION_STATE#" + body.id
    history = f"DECISION_STATE_HISTORY#{body.id}#{body.revision + 1:012d}"
    data = {
        **body.model_dump(),
        "by": principal.sub,
        "updated_at": datetime.now(UTC).isoformat(),
    }
    state.expansion_records.transact(
        project_id,
        {
            key: body.revision or None,
            history: None,
        },
        {key: data, history: data},
    )
    return data
