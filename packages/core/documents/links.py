"""Which knowledge items the things a document names are: candidates found by words and
meaning (the knowledge index), judged by a model, kept with their provenance.

A document's reading types an entity with a knowledge concept only when it is an instance
of the data's records, and ties it to a row only by an exact key, code or term
(core.documents.resolve): on the largest project's documents (2026-11-29) none of 1,078 entities was
tied to the data, 8% typed with a knowledge concept, though most name a product, a field
or a table the knowledge holds under other words. Each entity's nearest knowledge items
(KnowledgeSearch.lookup) are put to a model with a few words of the document around it;
it says of each whether the entity is that item (`same`), one instance or narrower kind of
it (`kind_of`, a concept), or is spoken of by it (`related`), with a confidence. A judgement
of `same`/`kind_of` at ACCEPT or above is taken as the document's link to the knowledge
(an ABox fact about this document's words, said with its evidence); the rest are kept as
proposals. Nothing here changes the knowledge itself: a name that is one of an item's
other names is proposed to it, a person's to approve (docs/local/architecture/
ontology-12/GRAPH-LINKING-DESIGN.md).
"""

import json
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from core.languages import LANGUAGE_NAMES
from core.prompts import text
from core.untrusted import BLOCK

PROMPT_VERSION = "documents-links-1"
TOOL = "record_links"
# Entities one call judges, and candidates one entity is judged against.
BATCH = 20
CANDIDATES = 5
ANSWER_TOKENS = 8_000
# A judgement taken without a person: `same` or `kind_of` this sure or surer.
ACCEPT = 0.85

Relation = Literal["same", "kind_of", "related"]
Kind = Literal["concept", "term", "table", "column", "metric", "individual"]


class Candidate(BaseModel):
    """A knowledge item put to the judge: what it is, its names, what it says of itself."""

    kind: Kind
    id: str
    names: list[str]
    text: str = ""


class Entity(BaseModel):
    """A thing a document names, as the judge reads it."""

    ref: str
    name: str
    aliases: list[str] = []
    taken_for: str = ""
    context: str = ""
    candidates: list[Candidate]


class Judged(BaseModel):
    candidate: int = Field(description="candidates의 0부터 센 번호")
    relation: Relation
    confidence: float = Field(ge=0, le=1)
    why: str = ""


class JudgedEntity(BaseModel):
    ref: str
    links: list[Judged] = []


class Judgement(BaseModel):
    entities: list[JudgedEntity] = []


class Link(BaseModel):
    """A document entity's link to a knowledge item, as judged: taken (`accepted`) or a
    proposal waiting for a person, with what decided it."""

    entity: str
    kind: Kind
    item: str
    relation: Relation
    confidence: float
    why: str = ""
    status: Literal["accepted", "proposed"]


class DocumentLinks(BaseModel):
    """A document version's links to the knowledge, judged on one knowledge version: kept
    beside its analysis (links_key), written into its graph (core.documents.rdf)."""

    project_id: str
    document_id: str
    analysis_version: int
    knowledge_version: int | None
    model: str
    prompt_version: str = PROMPT_VERSION
    created_at: datetime
    links: list[Link] = []
    # Entities whose batch the model did not answer: judged again by the next run.
    unjudged: list[str] = []
    # The rows of the data some entities are (entity id -> [instance IRI, what matched]):
    # one judged a kind of a concept and found by its own names in the concept's identity
    # table (application.documents.entity_links.instances_of).
    instances: dict[str, list[str]] = Field(
        default_factory=dict, exclude_if=lambda value: not value
    )


class LinksFailed(RuntimeError):
    pass


Converse = Callable[..., dict[str, Any]]


def request(entities: Sequence[Entity], model: str, language: str) -> dict[str, Any]:
    schema = Judgement.model_json_schema()
    schema.pop("title", None)
    said = json.dumps(schema, ensure_ascii=False).replace("한국어", LANGUAGE_NAMES[language][1])
    body = {"entities": [e.model_dump(exclude_defaults=True) for e in entities]}
    return {
        "modelId": model,
        "system": [{"text": text("documents/links/system")}, BLOCK],
        "messages": [{"role": "user", "content": [{"text": json.dumps(body, ensure_ascii=False)}]}],
        "toolConfig": {
            "tools": [
                {
                    "toolSpec": {
                        "name": TOOL,
                        "description": "Record which knowledge items each entity is.",
                        "inputSchema": {"json": json.loads(said)},
                    }
                }
            ],
            "toolChoice": {"tool": {"name": TOOL}},
        },
        "inferenceConfig": {"maxTokens": ANSWER_TOKENS},
    }


def judge(
    entities: Sequence[Entity], converse: Converse, model: str, language: str = "ko"
) -> list[Link]:
    """The links of `entities` (one call): each judgement of one of its own candidates,
    taken at ACCEPT or above when it is `same` or `kind_of`, else proposed. A judgement of
    an entity or candidate not asked about is dropped. `same` of a concept: the document
    speaks of the kind itself under another name (a synonym the concept may take)."""
    if not entities:
        return []
    by_ref = {e.ref: e for e in entities}
    error = ""
    for _ in range(2):
        response = converse(**request(entities, model, language))
        for block in response["output"]["message"]["content"]:
            if "toolUse" not in block:
                continue
            try:
                found = Judgement.model_validate(block["toolUse"]["input"])
            except ValidationError as invalid:
                error = str(invalid)[:300]
                continue
            links: list[Link] = []
            for judged in found.entities:
                entity = by_ref.get(judged.ref)
                if entity is None:
                    continue
                for j in judged.links:
                    if not 0 <= j.candidate < len(entity.candidates):
                        continue
                    c = entity.candidates[j.candidate]
                    relation = j.relation
                    taken = relation in {"same", "kind_of"} and j.confidence >= ACCEPT
                    links.append(
                        Link(
                            entity=entity.ref,
                            kind=c.kind,
                            item=c.id,
                            relation=relation,
                            confidence=j.confidence,
                            why=j.why[:300],
                            status="accepted" if taken else "proposed",
                        )
                    )
            return _one_same(links)
        error = error or "no tool call"
    raise LinksFailed(f"the links were not judged: {error}")


def _one_same(links: list[Link]) -> list[Link]:
    """An entity is the same as one item at most: of two taken as `same`, both are left
    proposals (the judge was told no two are above 0.6; a person decides)."""
    taken: dict[str, int] = {}
    for link in links:
        if link.status == "accepted" and link.relation == "same":
            taken[link.entity] = taken.get(link.entity, 0) + 1
    return [
        link.model_copy(update={"status": "proposed"})
        if link.relation == "same" and taken.get(link.entity, 0) > 1
        else link
        for link in links
    ]
