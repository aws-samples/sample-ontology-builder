"""Independent decisions and their affected scope, not raw candidate/column counts."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from application.knowledge.document_definitions import (
    card_view,
    decided_by_term,
    pending,
    usable_documents,
)
from application.knowledge.expansion_basis import canonical_snapshot
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import Row
from application.knowledge.held_edits import shown as held_shown
from application.knowledge.knowledge_store import KnowledgeVersion, load_snapshot
from application.knowledge.registration_review import case_view
from application.knowledge.review_sections import SECTIONS, placed, section_counts
from application.projects.access import Role, require_whole_data
from application.projects.repository import knowledge_languages
from core.knowledge.document_definitions import canonical, still_held, terms_named
from core.knowledge.held_edits import HeldCards
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.proposal_identity import fingerprint
from core.knowledge.registration import snapshot_decisions
from knoria_api.auth import CurrentPrincipal
from knoria_api.decision_groups import related_groups
from knoria_api.decision_reads import DecisionRecords, decision_artifacts
from knoria_api.expansion import ReviewRoute
from knoria_api.projects import Repository as ProjectRepo

router = APIRouter(
    prefix="/projects/{project_id}/knowledge/decisions", tags=["knowledge"], route_class=ReviewRoute
)


def all_decisions(
    state: Any, project_id: str
) -> tuple[list[dict[str, Any]], KnowledgeVersion | None]:
    lifecycle = getattr(state, "review_lifecycle", None)
    if lifecycle is not None:
        lifecycle.ensure_current(project_id)
    artifacts = decision_artifacts(state)
    # Overlap the immutable snapshot read with the registry partition reads.
    with ThreadPoolExecutor(max_workers=1) as reads:
        records_read = reads.submit(DecisionRecords, state.expansion_records, project_id)
        active: KnowledgeVersion | None = state.knowledge.active(project_id)
        snapshot = (
            load_snapshot(artifacts.for_snapshot(state.artifacts, active), active)
            if active
            else None
        )
        items = snapshot_decisions(snapshot) if snapshot else []
        normalized = (
            canonical_snapshot(snapshot, getattr(state, "identifiers", None)) if snapshot else None
        )
        represented = {item["id"] for item in items}
        # The project's languages, its base first: those a card's documents' words are read in.
        languages = knowledge_languages(state.projects, project_id)
        if normalized:
            represented.update(item["id"] for item in snapshot_decisions(normalized))
        records = records_read.result()
    registry = ExpansionRegistry(records, artifacts)
    # What the held edits' cards are read against, once for the whole list.
    held_cards = HeldCards(snapshot) if snapshot is not None else None
    after = ""
    while True:
        contexts, after_next = records.page(project_id, "DECISION_CONTEXT#", 100, after)

        def resolve(row: Row) -> dict[str, Any] | None:
            case_id = row.key.removeprefix("DECISION_CONTEXT#")
            case = case_view(
                registry,
                project_id,
                registry.review(project_id, case_id),
                normalized,
            )
            need = row.data.get("need") or {}
            if case.state not in {"open", "prepared", "deferred"} or not need:
                return None
            if set(need["affected"]) & represented:
                return None
            # A document's definition against the data's: both, cited (additive); settled
            # once a term of its word is kept for everyone (the knowledge-edit flow).
            if decided_by_term(snapshot, row.data):
                return None
            # A person's edit the source changed under: shown while the knowledge still
            # shows it (decided again, or its values back, it is settled).
            if not held_shown(snapshot, row.data, held_cards):
                return None
            definitions = card_view(snapshot, row.data, languages)
            if "definition" in row.data and definitions is None:
                return None  # its metric changed or went: nothing left to decide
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
                **({"definitions": definitions} if definitions else {}),
                # Its title and reason as code says them (registration.Said), for the
                # screen to say in the reader's language; none on what came before.
                **({"said": need["said"]} if need.get("said") else {}),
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
    blocked = _blocked_words(state, project_id, snapshot)
    for item in items:
        word = (item.get("definitions") or {}).get("word")
        item["blocked"] = bool(word and _canon(snapshot)(word) in blocked)
    items = placed(items)
    items.sort(key=_order)

    def with_state(item: dict[str, Any]) -> dict[str, Any]:
        stored = records.get(project_id, "DECISION_STATE#" + item["id"])
        same = stored if stored and stored.data["basis"] == item["basis"] else None
        return {
            **item,
            "state": same.data["state"] if same else item.get("state", "open"),
            "assignee": stored.data.get("assignee", "") if stored else "",
            "state_revision": stored.revision if stored else 0,
            "defer_reason": same.data.get("reason", "") if same else "",
        }

    return [with_state(item) for item in items], active


# The newest questions read for the cards they were asked back on, and how recent.
RECENT_QUESTIONS = 100
BLOCKED_WITHIN = timedelta(days=14)


def _canon(snapshot: KnowledgeSnapshot | None) -> Callable[[str], str]:
    return canonical(snapshot) if snapshot is not None else (lambda w: "".join(w.split()).lower())


def _blocked_words(state: Any, project_id: str, snapshot: KnowledgeSnapshot | None) -> set[str]:
    """The words recent questions were asked back on and not answered past: a card of one
    holds a person's question up now."""
    questions = getattr(state, "questions", None)
    if questions is None:
        return set()
    canon = _canon(snapshot)
    since = datetime.now(UTC) - BLOCKED_WITHIN
    found = set()
    for q in questions.list(project_id, RECENT_QUESTIONS):
        clarification = q.answer.clarification if q.answer else None
        if clarification is not None and q.asked_at >= since:
            found.add(canon(clarification.term))
    return found


def _order(item: dict[str, Any]) -> tuple[int, int, str]:
    """First the cards a recent question was asked back on; then the conflicts of a
    document's definition with the data's, confirmed; then the rest as each is ranked
    (the calculation alternatives not yet judged among them)."""
    group = 0 if item.get("blocked") else 1 if item.get("definitions") else 2
    return group, item["priority"], item["id"]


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
    search: str = Query("", max_length=200),
    grouped: bool = False,
    group: str = Query("", max_length=500),
    review_state: Literal["all", "open", "deferred", "blocked", "now", "in_flow", "quiet"] = "all",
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
    counts: dict[str, int] = {
        "all": len(all_items),
        "open": sum(item["state"] != "deferred" for item in all_items),
        "deferred": sum(item["state"] == "deferred" for item in all_items),
        "blocked": sum(
            bool(item.get("blocked")) and item["state"] != "deferred" for item in all_items
        ),
        **{
            s: sum(item.get("section") == s and item["state"] != "deferred" for item in all_items)
            for s in SECTIONS
        },
    }
    # Form stable navigation groups before filtering; never merge their state or basis.
    groups = related_groups(items) if grouped or group else []
    if group:
        items = next((entry["items"] for entry in groups if entry["id"] == group), [])
    if review_state != "all":
        items = [
            item
            for item in items
            if (
                item["state"] == "deferred"
                if review_state == "deferred"
                else item["state"] != "deferred"
                and (review_state != "blocked" or item.get("blocked"))
                and (review_state not in SECTIONS or item.get("section") == review_state)
            )
        ]
    if search.strip():
        terms = search.casefold().split()
        items = [
            item
            for item in items
            if all(
                term
                in " ".join([item["title"], item.get("reason", ""), *item["members"]]).casefold()
                for term in terms
            )
        ]
    decision_total = len(items)
    if grouped:
        visible = {item["id"] for item in items}
        rows = []
        for entry in groups:
            members = [item for item in entry["items"] if item["id"] in visible]
            if members:
                rows.append(
                    {
                        **members[0],
                        "group": {
                            "id": entry["id"],
                            "kind": entry["kind"],
                            "titles": [item["title"] for item in members],
                            "subjects": [
                                item["id"].removeprefix("metric:")
                                for item in members
                                if item["id"].startswith("metric:")
                            ]
                            if entry["kind"] == "calculations"
                            else [],
                            "count": len(members),
                            **(
                                {
                                    "preview": {
                                        "items": members[:20],
                                        "total": len(members),
                                        "next": 20 if len(members) > 20 else None,
                                    }
                                }
                                if len(members) > 1
                                else {}
                            ),
                            "members": sorted(
                                {member for item in members for member in item["members"]}
                            )
                            if entry["kind"] in {"comparisons", "calculations"}
                            else [],
                        },
                    }
                )
        items = rows
    return {
        "items": items[offset : offset + limit],
        "counts": counts,
        # The summary line: by where the cards came from, how many wait where.
        "sections_by_origin": section_counts(all_items),
        "grouped": grouped,
        "decision_total": decision_total,
        "total": len(items),
        "all_total": len(all_items),
        "deferred": sum(item["state"] == "deferred" for item in all_items),
        "next": offset + limit if offset + limit < len(items) else None,
        "budget_exceeded": decision_total > 5,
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


@router.get("/definitions")
def pending_definitions(
    project_id: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    query: str = Query("", max_length=200),
) -> dict[str, Any]:
    """Documents' definitions of words the data defines otherwise, not decided yet: a
    question saying one is asked which it means (query/definition_choice.py). `query`:
    those whose word or meaning says it."""
    require_whole_data(projects, project_id, principal.sub)
    state = request.app.state
    records = getattr(state, "expansion_records", None)
    if records is None:
        # A surface without the registry (the remote MCP backend): none it can read.
        return {"items": [], "total": 0}
    found = pending(records, project_id, usable=usable_documents(state.document_reads, records))
    active = state.knowledge.active(project_id) if found else None
    snapshot = load_snapshot(state.artifacts, active) if active else None
    words = query.strip().casefold()
    items = [
        d.model_dump(exclude={"candidate_id"})
        for d in still_held(snapshot, found)
        # A word a term kept for everyone defines is decided (decided_by_term); a formula
        # (named) conflicts with nothing: given the questions saying it, no decision.
        if not (snapshot and not d.terms and terms_named(snapshot, d.word))
        and not (
            (d.named or d.read_as_words) and not (d.metrics or d.pending or d.terms or d.usable)
        )
        and (not words or words in f"{d.word} {d.meaning}".casefold())
    ]
    return {"items": items[:50], "total": len(items)}


@router.get("/digest")
def document_digest_of(
    project_id: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    document: str = Query(..., min_length=1, max_length=200),
) -> dict[str, int]:
    """What one document's published analysis made of knowledge, as its summary says it
    ("이 문서로 정의 5개, 다른 이름 3개, 규칙 1개가 생겼어요. 확인이 필요한 건 1개예요."): its
    definitions and rules, the other names, lists and formulas kept for questions, and its
    cards by where they wait (review_sections)."""
    from application.documents.document_store import load_analysis
    from application.knowledge.document_definitions import definitions_of
    from application.knowledge.review_sections import document_digest

    require_whole_data(projects, project_id, principal.sub)
    state = request.app.state
    found = state.documents.get(project_id, document)
    if found is None:
        raise HTTPException(404, "문서를 찾을 수 없습니다.")
    if found.analysis_version is None:
        raise HTTPException(404, "아직 분석 결과가 없습니다.")
    analysis = load_analysis(state.document_files, project_id, document, found.analysis_version)
    stated = [d for d in definitions_of(found, analysis) if d.word]
    rules = sum(s.kind == "rule" and not s.term.strip() for s in analysis.statements)
    records = getattr(state, "expansion_records", None)
    kept = (
        [d for d in pending(records, project_id) if d.document_id == document]
        if records is not None
        else []
    )
    items, _ = all_decisions(state, project_id) if records is not None else ([], None)
    cards = [
        item
        for item in items
        if any(
            d.get("document_id") == document
            for d in (item.get("definitions") or {}).get("documents", [])
        )
    ]
    return document_digest(stated, rules, kept, cards)
