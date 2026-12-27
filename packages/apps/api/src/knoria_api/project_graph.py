"""Versioned project-graph exploration, independent of SQL knowledge publication."""

from datetime import UTC, datetime
from functools import partial
from typing import Any, Literal, cast

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from application.knowledge.project_graph_store import GraphChanged
from application.knowledge.views import view_of
from application.projects.access import Role, require, require_whole_data
from core.languages import Language
from knoria_api.auth import CurrentPrincipal
from knoria_api.documents import permitted_document
from knoria_api.projects import Repository as ProjectRepo

router = APIRouter(prefix="/projects/{project_id}/knowledge/project-graph", tags=["knowledge"])


@router.get("")
def graph(
    project_id: str,
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    manifest: str = Query("", max_length=64),
    query: str = Query("", max_length=300),
    kind: str = Query("", max_length=40),
    node: str = Query("", max_length=500),
    offset: int = Query(0, ge=0),
    limit: int = Query(60, ge=1, le=100),
    origin: Literal["", "document", "web", "database"] = "",
    perspective: Literal["business", "data", "api"] = "business",
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    try:
        return cast(
            dict[str, Any],
            request.app.state.project_graph.read(
                project_id,
                principal.sub,
                manifest=manifest,
                query=query,
                kind=kind,
                node=node,
                offset=offset,
                limit=limit,
                origin=origin,
                perspective=perspective,
            ),
        )
    except (KeyError, LookupError) as error:
        raise HTTPException(404, "지식 또는 자료를 찾을 수 없습니다.") from error
    except GraphChanged as error:
        raise HTTPException(409, "자료가 바뀌었습니다. 새 지식을 불러오세요.") from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/documents")
def document_map(
    project_id: str,
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, Any]:
    """The project's documents and the data they name as one map, and what connects two
    documents (core.project_graph.document_map), as the reader may see them."""
    response.headers["Cache-Control"] = "no-store"
    require(projects, project_id, principal.sub, Role.VIEWER)
    try:
        return cast(
            dict[str, Any], request.app.state.project_graph.document_map(project_id, principal.sub)
        )
    except (KeyError, LookupError) as error:
        raise HTTPException(404, "지식 또는 자료를 찾을 수 없습니다.") from error
    except GraphChanged as error:
        raise HTTPException(409, "자료가 바뀌었습니다. 새 지식을 불러오세요.") from error


@router.get("/documents/{document_id}")
def document_connections(
    project_id: str,
    document_id: str,
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    language: Language = "ko",
) -> dict[str, Any]:
    """What one document is connected to: the data it names and the documents that name
    the same data, things or terms (core.project_graph.document_links), its definitions as
    compared with the data's metrics, and of a term worded otherwise in another document,
    whether the two mean the same once someone has asked (`compare_meaning`)."""
    response.headers["Cache-Control"] = "no-store"
    state = request.app.state
    document = permitted_document(
        projects, project_id, principal.sub, state.documents, document_id, state.document_access
    )
    found = _connections(state, project_id, principal.sub, document_id)
    _versioned(state, project_id, [found["document"], *found["documents"]])
    for connected in found["documents"]:
        for reason in connected["reasons"]:
            if reason["kind"] == "term" and reason["wording"] == "different":
                meaning = state.term_meanings.known(project_id, *_worded(reason), language)
                reason["meaning"] = meaning.model_dump() if meaning else None
    metrics, review = definitions_compared(state, projects, document, principal.sub)
    return {**found, "metrics": metrics, **({"calculation_review": review} if review else {})}


def _versioned(state: Any, project_id: str, documents: list[dict[str, Any]]) -> None:
    """Each document named its published analysis's version (analysis_version): what an
    agent's turn reading it pins (mcp_contract.agent), and checks again before its answer
    is shown, as of a document it searched."""
    ids = [d.get("document_id") or d.get("id") for d in documents]
    versions = {
        d.id: d.analysis_version
        for d in state.documents.get_many(project_id, [i for i in ids if i])
        if d.analysis_version is not None
    }
    for shown, id in zip(documents, ids, strict=True):
        if id in versions:
            shown["analysis_version"] = versions[id]


def _connections(state: Any, project_id: str, user: str, document_id: str) -> dict[str, Any]:
    try:
        return cast(
            dict[str, Any], state.project_graph.document_connections(project_id, user, document_id)
        )
    except (KeyError, LookupError) as error:
        raise HTTPException(404, "지식 또는 자료를 찾을 수 없습니다.") from error
    except GraphChanged as error:
        raise HTTPException(409, "자료가 바뀌었습니다. 새 지식을 불러오세요.") from error


def _worded(reason: dict[str, Any]) -> tuple[str, str, str]:
    return reason["own"]["label"], reason["own"]["text"], reason["other"][0]["text"]


@router.get("/data")
def data_connections(
    project_id: str,
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    table: str = Query("", max_length=300),
    metric: str = Query("", max_length=300),
) -> dict[str, Any]:
    """The documents about one table or one metric of the active knowledge, as the reader
    may see both (document_links.documents_about); of a metric, each document's
    definitions of it as compared when the document was registered."""
    from application.knowledge.document_definitions import compared_in
    from application.knowledge.knowledge_store import load_snapshot
    from core.knowledge.document_definitions import name_stems, names_metric
    from core.project_graph.model import graph_id

    response.headers["Cache-Control"] = "no-store"
    require(projects, project_id, principal.sub, Role.VIEWER)
    if bool(table) == bool(metric):
        raise HTTPException(422, "테이블이나 지표 하나를 지정하세요.")
    state = request.app.state
    active = state.knowledge.active(project_id)
    if active is None:
        raise HTTPException(404, "지식 또는 자료를 찾을 수 없습니다.")
    snapshot = view_of(
        state.artifacts,
        load_snapshot(state.artifacts, active),
        # The scope the request is read in (an agent's turn's, as it recorded it).
        projects.scope_of(project_id, principal.sub),
    )
    if table:
        if not any(t.id == table for t in snapshot.tables):
            raise HTTPException(404, "지식 또는 자료를 찾을 수 없습니다.")
        node, tables, stems, names = graph_id(project_id, "table", table), {table}, set(), None
    else:
        found = next((m for m in snapshot.metrics if m.id == metric), None)
        if found is None:
            raise HTTPException(404, "지식 또는 자료를 찾을 수 없습니다.")
        node, tables, stems = (
            graph_id(project_id, "metric", metric),
            set(),
            name_stems(found, snapshot),
        )

        names = partial(names_metric, snapshot, found)

    try:
        read = cast(
            dict[str, Any],
            state.project_graph.data_connections(
                project_id, principal.sub, node, tables=tables, stems=stems, names=names
            ),
        )
    except (KeyError, LookupError) as error:
        raise HTTPException(404, "지식 또는 자료를 찾을 수 없습니다.") from error
    except GraphChanged as error:
        raise HTTPException(409, "자료가 바뀌었습니다. 새 지식을 불러오세요.") from error
    _versioned(state, project_id, read["documents"])
    if metric:
        # What each document's definition of it was found against it, when registered.
        for connected in read["documents"][:20]:
            document = state.documents.get(project_id, connected["document_id"])
            if document is None:
                continue
            connected["compared"] = [
                {
                    "word": d.word,
                    "meaning": d.meaning,
                    **_forms(d.i18n),
                    "verdict": verdict,
                    "reason": d.reasons.get(metric, ""),
                }
                for item in compared_in(state.expansion_registry, document)
                for d in [item["definition"]]
                for verdict, ids in (
                    ("different", d.metrics),
                    ("equivalent", d.equivalent),
                    ("pending", d.pending),
                )
                if metric in ids
            ]
        # A document defining it otherwise first: what a reader should look at.
        read["documents"].sort(
            key=lambda d: not any(c["verdict"] == "different" for c in d.get("compared", []))
        )
    return read


class MeaningAsked(BaseModel):
    other: str = Field(min_length=1, max_length=200)
    term: str = Field(min_length=1, max_length=200)
    language: Language = "ko"
    # The two statements compared (their graph nodes, as the connections show them): of a
    # term the other document states twice in other words, the pair the reader asked of.
    own: str = Field(default="", max_length=500)
    theirs: str = Field(default="", max_length=500)


@router.post("/documents/{document_id}/meanings")
def compare_meaning(
    project_id: str,
    document_id: str,
    body: MeaningAsked,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, Any]:
    """Whether this document's and another's definitions of a term mean the same, asked of
    the model once (term_meanings). Both definitions are those the reader's own read of
    the connections shows: never words a caller sends."""
    state = request.app.state
    for id in (document_id, body.other):
        permitted_document(
            projects, project_id, principal.sub, state.documents, id, state.document_access
        )
    found = _connections(state, project_id, principal.sub, document_id)
    reason = next(
        (
            r
            for d in found["documents"]
            if d["document_id"] == body.other
            for r in d["reasons"]
            if r["kind"] == "term"
            and r["wording"] == "different"
            and r["own"]["label"] == body.term
            and (not body.own or r["own"]["id"] == body.own)
            and (not body.theirs or r["other"][0]["id"] == body.theirs)
        ),
        None,
    )
    if reason is None:
        raise HTTPException(404, "두 문서에 다르게 적힌 그 용어가 없습니다.")
    try:
        meaning = state.term_meanings.compare(project_id, *_worded(reason), body.language)
    except ValueError as error:
        raise HTTPException(502, "뜻을 비교하지 못했습니다. 다시 시도해 주세요.") from error
    return {"meaning": meaning.model_dump()}


def _forms(forms: dict[str, Any]) -> dict[str, Any]:
    """An item's words in the project's other languages, as prepared (label: its word or
    name; description: its meaning), for the screen to show in the reader's."""
    shown = {
        lang: {"label": form.label, "description": form.description}
        for lang, form in forms.items()
        if form.label or form.description
    }
    return {"i18n": shown} if shown else {}


def definitions_compared(
    state: Any, projects: Any, document: Any, user: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The document's definitions as compared with the data's metrics when it was
    registered (document_definitions.compared_in), each metric as the reader may see it
    in the active knowledge: one of a table outside their scope, or gone since, is left
    out (its verdict with it)."""
    from application.knowledge.document_definitions import compared_in
    from application.knowledge.knowledge_store import load_snapshot
    from core.query.firewall import EVERYTHING

    active = state.knowledge.active(document.project_id)
    if active is None:
        return [], []
    scope = projects.scope_of(document.project_id, user)
    owner = scope == EVERYTHING and projects.role_of(document.project_id, user) == Role.OWNER
    snapshot = view_of(state.artifacts, load_snapshot(state.artifacts, active), scope)
    found = compared_in(state.expansion_registry, document, review=snapshot if owner else None)
    review = []
    metrics = {m.id: m for m in snapshot.metrics}
    terms = {t.term for t in snapshot.terms}
    shown = []
    for item in found:
        d = item["definition"]
        if owner and item.get("questions"):
            review.append(
                {
                    "word": d.word,
                    "quote": d.quotes[0] if d.quotes else "",
                    "questions": item["questions"],
                }
            )
        compared = [
            {
                "metric": id,
                "label": metrics[id].label,
                **_forms(metrics[id].i18n),
                "verdict": verdict,
                "reason": d.reasons.get(id, ""),
            }
            for verdict, ids in (
                ("different", d.metrics),
                ("equivalent", d.equivalent),
                ("pending", d.pending),
            )
            for id in ids
            if id in metrics
        ]
        others = [t for t in d.terms if t in terms]
        if not compared and not others:
            continue
        shown.append(
            {
                "word": d.word,
                "meaning": d.meaning,
                **_forms(d.i18n),
                "quote": d.quotes[0] if d.quotes else "",
                "compared": compared,
                "terms": others,
                "status": item["status"],
                "case_state": item["case_state"],
            }
        )
    # A definition the data defines otherwise first: what a reader should look at.
    shown.sort(key=lambda d: not any(c["verdict"] == "different" for c in d["compared"]))
    return shown, review


class WeightDecision(BaseModel, extra="forbid"):
    candidate: str = Field(min_length=1, max_length=180)
    token: str = Field(pattern="^[a-f0-9]{64}$")
    choice: Literal["once", "each", "clear"]


@router.post("/documents/{document_id}/weight")
def decide_weight(
    project_id: str,
    document_id: str,
    body: WeightDecision,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, str]:
    """Set or withdraw the weight of repeated links for one reviewed document average."""
    from application.knowledge.document_definitions import compared_in, usable_documents
    from application.knowledge.expansion_store import ExpansionConflict
    from application.knowledge.knowledge_store import load_snapshot
    from application.knowledge.weight_reviews import decide

    require_whole_data(projects, project_id, principal.sub, Role.OWNER)
    state = request.app.state
    document = permitted_document(
        projects, project_id, principal.sub, state.documents, document_id, state.document_access
    )
    registry = state.expansion_registry
    active = state.knowledge.active(project_id)
    if not active:
        raise HTTPException(409, "현재 적용된 지식이 없습니다.")
    view = load_snapshot(state.artifacts, active)
    offers = compared_in(registry, document, review=view)
    if not any(
        q.get("candidate") == body.candidate and q.get("token") == body.token
        for item in offers
        for q in item.get("questions", [])
    ):
        raise HTTPException(409, "검토할 계산 기준이 변경되었습니다. 다시 확인해 주세요.")
    try:
        decide(
            registry.records,
            view,
            document,
            body.candidate,
            body.token,
            body.choice,
            principal.sub,
            usable=usable_documents(state.document_reads, registry.records),
        )
    except ExpansionConflict as error:
        raise HTTPException(
            409, "현재 문서와 지식에서 이 계산 기준을 적용할 수 없습니다."
        ) from error
    return {"choice": body.choice}


class Rebuild(BaseModel):
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=8, ge=1, le=16)
    batch: str = Field(default="", max_length=64)


@router.post("/refresh")
def refresh(
    project_id: str,
    body: Rebuild,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    try:
        return cast(
            dict[str, Any],
            request.app.state.project_graph.refresh(
                project_id,
                limit=body.limit,
                offset=body.offset,
                batch=body.batch,
            ),
        )
    except GraphChanged as error:
        raise HTTPException(409, "자료가 바뀌어 연결 갱신을 다시 시작해야 합니다.") from error


class IdentityDecisionInput(BaseModel):
    # Two documents' namesakes the editor is shown (a candidate, or decided before), and
    # whether they are one thing, two, or undecided again.
    subject: str = Field(min_length=1, max_length=500)
    object: str = Field(min_length=1, max_length=500)
    judgment: Literal["confirmed", "distinct", "open"]


@router.post("/identities")
def decide_identity(
    project_id: str,
    body: IdentityDecisionInput,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, Any]:
    """An editor's word on two namesakes: shown as one, as two, or as a candidate again."""
    require(projects, project_id, principal.sub, Role.EDITOR)
    try:
        decision = request.app.state.project_graph.decide_identity(
            project_id,
            principal.sub,
            body.subject,
            body.object,
            body.judgment,
            datetime.now(UTC),
        )
    except (KeyError, LookupError) as error:
        raise HTTPException(404, "같은 이름의 후보를 찾을 수 없습니다.") from error
    except GraphChanged as error:
        raise HTTPException(409, "자료가 바뀌었습니다. 새 지식을 불러오세요.") from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return {"decision": decision}


class AccessGrant(BaseModel):
    target_kind: Literal["document", "collection"]
    target_id: str = Field(min_length=1, max_length=200)
    readers: list[str] = Field(max_length=200)
    reason: str = Field(min_length=1, max_length=1000)
    revision: int | None = Field(default=None, ge=1)


@router.put("/document-access")
def grant(
    project_id: str,
    body: AccessGrant,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, bool]:
    require(projects, project_id, principal.sub, Role.OWNER)
    state = request.app.state
    repository = (
        state.documents if body.target_kind == "document" else state.document_collection_records
    )
    if repository.get(project_id, body.target_id) is None:
        raise HTTPException(404, "자료를 찾을 수 없습니다.")
    state.document_access.set_grant(
        project_id,
        principal.sub,
        f"{body.target_kind}:{body.target_id}",
        body.readers,
        body.reason,
        body.revision,
    )
    return {"saved": True}
