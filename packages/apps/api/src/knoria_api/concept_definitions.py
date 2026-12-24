"""A concept defined in words, drafted for a person to confirm (core.knowledge.
concept_definitions): the sentence read onto the catalog the asker may read, one model
call. Nothing is kept here: the confirmed draft is a term.add of the change sets."""

from collections.abc import Sequence
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from application.knowledge.knowledge_search import KnowledgeSearch, hidden
from application.knowledge.views import view_of
from application.projects.access import Role, require
from application.projects.repository import knowledge_languages
from core.knowledge.concept_definitions import Draft, InferenceSaid, Search, draft, said
from core.knowledge.concept_inference import inferred
from core.knowledge.definition_structure import StructuredDefinition, structured
from core.knowledge.definitions_owl import definitions_graph, shapes_graph
from core.knowledge.model import KnowledgeSnapshot, TermKnowledge, structure_problems
from core.knowledge.quality_shapes import quality_shapes
from core.knowledge.rdf import ontology_graph
from knoria_api.auth import CurrentPrincipal
from knoria_api.knowledge import Knowledge
from knoria_api.knowledge_changes import _active
from knoria_api.projects import Repository as ProjectRepo
from knoria_api.sources import Artifacts

router = APIRouter(prefix="/projects/{project_id}/knowledge/definitions", tags=["knowledge"])


class DraftAsked(BaseModel):
    text: str = Field(min_length=2, max_length=1000)
    # The name the person wrote, when the sentence names none plainly.
    name: str = Field(default="", max_length=120)


@router.post("/draft")
def draft_definition(
    project_id: str,
    body: DraftAsked,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    artifacts: Artifacts,
) -> Draft:
    """The sentence as a concept's definition: its name, its structure on the catalog the
    asker may read (a table outside their scope is never offered to the model), what a
    question applies of it, and what it is a kind of."""
    require(projects, project_id, principal.sub, Role.VIEWER)
    whole = _active(knowledge, artifacts, project_id)
    snapshot = view_of(artifacts, whole, projects.scope_of(project_id, principal.sub))
    runner = request.app.state.question_runner
    # Each word looked for in the knowledge (exact, then words and meaning) before it is
    # made new: within what the asker may read, every hit checked against their view.
    index: KnowledgeSearch | None = getattr(runner, "knowledge_search", None)
    search: Search | None = None
    if index is not None:
        tables, columns = hidden(whole, snapshot)
        # An index behind the active version is asked up (a definition just kept is found
        # by the next draft), and searched as it is: the view drops what it no longer holds.
        if hasattr(runner, "index_current"):
            runner.index_current(project_id, whole.version)

        def search(text: str, kinds: Sequence[str]) -> list[tuple[str, str]]:
            return index.lookup(snapshot, text, kinds, hidden_tables=tables, hidden_columns=columns)

    def structure(
        catalog: KnowledgeSnapshot, tables: Sequence[str], word: str, meaning: str
    ) -> StructuredDefinition | None:
        client: Any = runner.model_client()
        return structured(client, runner.model_id, catalog, tables, word, meaning, named=True)

    try:
        return draft(snapshot, body.text, structure, body.name, search=search)
    except ValueError as error:
        raise HTTPException(502, "정의를 정리하지 못했습니다. 다시 시도해 주세요.") from error


# The name a definition being written is read under while it has none of its own.
SELF = "?"


class InferencesAsked(BaseModel):
    # The concepts defined in the draft, not applied yet (each in place of the one of its name
    # kept, a new one beside them; "?" one not named yet): read as they are now, never as
    # they were when first read.
    drafted: list[TermKnowledge] = Field(default=[], max_length=200)
    # The kept ones a drafted one defines again under another name for now ("?").
    replacing: list[str] = Field(default=[], max_length=200)


@router.post("/inferences")
def definition_inferences(
    project_id: str,
    body: InferencesAsked,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    artifacts: Artifacts,
) -> list[InferenceSaid]:
    """What the concepts defined say of one another (concept_inference), of those the asker
    may read with the draft's in place of those they define again: a kind of which, the
    same, or no thing at all. Offered; nothing is written."""
    require(projects, project_id, principal.sub, Role.VIEWER)
    # A drafted one the query cannot read (model.structure_problems) is read as nothing here,
    # never failing the rest (review N06): the edit refuses it, with its parts, when applied.
    drafted = [
        t for t in body.drafted if t.structure is None or not structure_problems(t.structure)
    ]
    snapshot = view_of(
        artifacts,
        _active(knowledge, artifacts, project_id),
        projects.scope_of(project_id, principal.sub),
    )
    # Defined again under another name for now ("?" while it is written): read in the place
    # of the one it replaces, under that one's name, so the concepts made of it are made of
    # it still (review M04), and said back as "?".
    again = body.replacing[0] if body.replacing else None
    if again is not None:
        drafted = [t.model_copy(update={"term": again}) if t.term == SELF else t for t in drafted]
    if drafted:
        replaced = {t.term.casefold() for t in drafted}
        snapshot = snapshot.model_copy(
            update={
                "terms": [
                    *(t for t in snapshot.terms if t.term.casefold() not in replaced),
                    *drafted,
                ]
            }
        )
    found = said(inferred(snapshot))
    if again is not None:
        back = again.casefold()

        def own(word: str) -> str:
            return SELF if word.casefold() == back else word

        found = [i.model_copy(update={"term": own(i.term), "other": own(i.other)}) for i in found]
    return found


@router.get("/export", response_class=PlainTextResponse)
def definitions_export(
    project_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    artifacts: Artifacts,
    form: Literal["owl", "shacl", "ontology", "quality"] = "owl",
) -> PlainTextResponse:
    """The knowledge as ontology, Turtle, of what the asker may read: the concepts defined
    (core.knowledge.definitions_owl) as OWL 2 DL classes and named things (owl), or the
    SHACL rows they require (shacl); the whole ontology (core.knowledge.rdf: the classes and
    their hierarchy, the tables and columns, the terms and metrics, as OWL and SKOS) for an
    ontology tool (ontology); or the SHACL shapes the project's graph is checked against
    each time it is loaded (core.knowledge.quality_shapes) (quality)."""
    require(projects, project_id, principal.sub, Role.VIEWER)
    snapshot = view_of(
        artifacts,
        _active(knowledge, artifacts, project_id),
        projects.scope_of(project_id, principal.sub),
    )
    if form == "ontology":
        graph = ontology_graph(snapshot)
    elif form == "quality":
        graph = quality_shapes(snapshot, list(knowledge_languages(projects, project_id)))
    else:
        graph = definitions_graph(snapshot) if form == "owl" else shapes_graph(snapshot)
    return PlainTextResponse(
        graph.serialize(format="turtle"),
        media_type="text/turtle",
        headers={"Content-Disposition": f'attachment; filename="definitions-{form}.ttl"'},
    )
