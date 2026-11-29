"""The business layer of the ontology, proposed: the few broader concepts people ask about
(단말, 라이선스, 서비스, 고객사) over the record kinds a database analysis finds, each with
the analysis's concepts that are a kind of it (Concept.broader, rdfs:subClassOf) and the
documents' kinds that are it.

An analysis names a concept for each kind of record its tables hold (a device record, a
JME license, a deleted device): what a question counts, but no word a person asks with
("라이선스는 몇 개?"), and nothing a document's product or license is an instance of. One
model call reads the concepts, the documents' kinds and the services and proposes that
layer; it is checked here (only given names, at most two broader concepts a concept) and
written as one pending change set: ConceptAdd for each broader concept, ConceptUpdate of
each narrower one's `broader`. A person applies it or not: the knowledge's words and its
hierarchy are a person's.
"""

import json
from collections import Counter
from collections.abc import Iterable
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from core.knowledge.edit import Change, ConceptAdd, ConceptUpdate
from core.knowledge.meanings import normalised
from core.knowledge.model import KnowledgeSnapshot
from core.prompts import text
from core.untrusted import BLOCK

PROMPT_VERSION = "knowledge-hierarchy-1"
TOOL = "record_hierarchy"
ANSWER_TOKENS = 12_000
# The concepts and document kinds the call reads at most, and the broader ones a concept
# is put under at most.
MOST_CONCEPTS = 400
MOST_KINDS = 60
MOST_BROADER = 2


class Broader(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{1,62}$")
    label: str
    synonyms: list[str] = []
    description: str = ""
    narrower: list[str] = []
    document_kinds: list[str] = []
    why: str = ""


class Hierarchy(BaseModel):
    broader: list[Broader] = []


class HierarchyFailed(RuntimeError):
    pass


def request(
    snapshot: KnowledgeSnapshot, kinds: Counter[str], examples: dict[str, list[str]], model: str
) -> dict[str, Any]:
    tables = {t.id: t.label or t.name for t in snapshot.tables}
    body = {
        "concepts": [
            {
                "name": c.name,
                "label": c.label,
                **({"description": c.description[:200]} if c.description else {}),
                "tables": sorted(
                    {tables.get(i.rsplit(".", 1)[0], "") for i in c.identifiers if "." in i} - {""}
                )[:4],
            }
            for c in snapshot.concepts[:MOST_CONCEPTS]
        ],
        "document_kinds": [
            {"name": k, "documents": n, "names": examples.get(k, [])[:5]}
            for k, n in kinds.most_common(MOST_KINDS)
        ],
        "services": sorted({t.term for t in snapshot.terms if t.describes_tables})[:40],
    }
    schema = Hierarchy.model_json_schema()
    schema.pop("title", None)
    return {
        "modelId": model,
        "system": [{"text": text("knowledge/hierarchy/system")}, BLOCK],
        "messages": [{"role": "user", "content": [{"text": json.dumps(body, ensure_ascii=False)}]}],
        "toolConfig": {
            "tools": [
                {
                    "toolSpec": {
                        "name": TOOL,
                        "description": "Record the broader business concepts.",
                        "inputSchema": {"json": schema},
                    }
                }
            ],
            "toolChoice": {"tool": {"name": TOOL}},
        },
        "inferenceConfig": {"maxTokens": ANSWER_TOKENS},
    }


def propose(
    snapshot: KnowledgeSnapshot,
    document_kinds: Iterable[tuple[str, str]],
    converse: Any,
    model: str,
) -> tuple[list[Change], dict[int, list[str]]]:
    """The changes proposing the business layer, and each one's evidence (why, and the
    document kinds that are it). `document_kinds`: (kind, a name a document gave one)."""
    kinds: Counter[str] = Counter()
    examples: dict[str, list[str]] = {}
    for kind, name in document_kinds:
        kinds[kind] += 1
        if name not in examples.setdefault(kind, []):
            examples[kind].append(name)
    found = _ask(snapshot, kinds, examples, converse, model)
    concepts = {c.name: c for c in snapshot.concepts}
    held = {normalised(n) for c in snapshot.concepts for n in (c.name, c.label, *c.synonyms)}
    under: dict[str, list[str]] = {}
    changes: list[Change] = []
    evidence: dict[int, list[str]] = {}
    for b in found.broader:
        narrower = [n for n in dict.fromkeys(b.narrower) if n in concepts and n != b.name]
        if not narrower:
            continue
        if b.name in concepts or normalised(b.label) in held:
            # One the knowledge holds already: its narrower ones go under it, nothing added.
            target = (
                b.name
                if b.name in concepts
                else next(
                    c.name for c in snapshot.concepts if normalised(c.label) == normalised(b.label)
                )
            )
        else:
            target = b.name
            changes.append(
                ConceptAdd(
                    name=b.name,
                    label=b.label,
                    synonyms=[s for s in dict.fromkeys(b.synonyms) if s and s != b.label][:12],
                    description=b.description[:300],
                    source=f"hierarchy:{PROMPT_VERSION}",
                )
            )
            evidence[len(changes) - 1] = [
                b.why[:200],
                *(f"document-kind:{k}" for k in b.document_kinds if k in kinds),
            ]
        for name in narrower:
            if target != name and len(under.setdefault(name, [])) < MOST_BROADER:
                under[name].append(target)
    parents = {c.name: list(c.broader) for c in snapshot.concepts}
    for name, broader in sorted(under.items()):
        kept = [b for b in broader if not _reaches(parents, b, name)]
        merged = list(dict.fromkeys([*concepts[name].broader, *kept]))
        if merged != concepts[name].broader:
            parents[name] = merged
            changes.append(ConceptUpdate(concept=name, broader=merged))
    return changes, evidence


def _ask(
    snapshot: KnowledgeSnapshot,
    kinds: Counter[str],
    examples: dict[str, list[str]],
    converse: Any,
    model: str,
) -> Hierarchy:
    error = ""
    for _ in range(2):
        response = converse(**request(snapshot, kinds, examples, model))
        for block in response["output"]["message"]["content"]:
            if "toolUse" in block:
                try:
                    return Hierarchy.model_validate(block["toolUse"]["input"])
                except ValidationError as invalid:
                    error = str(invalid)[:300]
        error = error or "no tool call"
    raise HierarchyFailed(f"the business layer was not proposed: {error}")


def _reaches(parents: dict[str, list[str]], start: str, goal: str) -> bool:
    """Whether `goal` is `start` or one of its broader concepts (a cycle if put under it)."""
    seen: set[str] = set()
    todo = [start]
    while todo:
        name = todo.pop()
        if name == goal:
            return True
        if name not in seen:
            seen.add(name)
            todo += parents.get(name, [])
    return False
