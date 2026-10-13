"""Keep product-scoped proposals separate and surface conflicting definitions for review."""

import hashlib
import json
import re

from core.documents.extract import Validated
from core.documents.model import Document, DocumentAnalysis


def scoped_name(scope: str, name: str) -> str:
    prefix = re.sub(r"[^a-z0-9_]", "_", scope.lower()).strip("_")[:18] or "bundle"
    if not prefix[0].isalpha():
        prefix = "p_" + prefix
    suffix = hashlib.sha256(f"{scope}:{name}".encode()).hexdigest()[:8]
    return f"{prefix}_{name[:33]}_{suffix}"


def scoped_parts(parts: list[Validated], document: Document) -> list[Validated]:
    if not document.source:
        return parts
    scope = document.source.product or document.source.collection_id
    classes = {p.name: scoped_name(scope, p.name) for part in parts for p in part.class_proposals}
    relations = {
        p.name: scoped_name(scope, p.name) for part in parts for p in part.relation_proposals
    }
    return [scoped_part(part, document, classes, relations) for part in parts]


def scoped_part(
    part: Validated,
    document: Document,
    class_names: dict[str, str] | None = None,
    relation_names: dict[str, str] | None = None,
) -> Validated:
    if not document.source:
        return part
    scope = document.source.product or document.source.collection_id
    classes = class_names or {p.name: scoped_name(scope, p.name) for p in part.class_proposals}
    relations = relation_names or {
        p.name: scoped_name(scope, p.name) for p in part.relation_proposals
    }
    return part.model_copy(
        update={
            "class_proposals": [
                p.model_copy(update={"name": classes[p.name]}) for p in part.class_proposals
            ],
            "relation_proposals": [
                p.model_copy(
                    update={
                        "name": relations[p.name],
                        "domain": classes.get(p.domain, p.domain),
                        "range": classes.get(p.range, p.range),
                    }
                )
                for p in part.relation_proposals
            ],
            "entities": [
                e.model_copy(
                    update={
                        "concept": classes.get(
                            e.concept,
                            scoped_name(scope, e.concept) if e.proposed_concept else e.concept,
                        )
                    }
                )
                for e in part.entities
            ],
            "relations": [
                r.model_copy(
                    update={
                        "predicate": relations.get(
                            r.predicate,
                            scoped_name(scope, r.predicate)
                            if r.proposed_predicate
                            else r.predicate,
                        )
                    }
                )
                for r in part.relations
            ],
        }
    )


def proposal_groups(items: list[tuple[Document, DocumentAnalysis]]) -> list[dict]:
    groups: dict[str, dict] = {}

    def add(kind, key, value, document, evidence):
        source = document.source
        if source and source.synthetic and kind == "term":
            return  # Synthetic business assertions do not become production definitions.
        product = source.product if source else ""
        identity = hashlib.sha256(f"{kind}:{product}:{key}".encode()).hexdigest()[:24]
        normalized = json.dumps(value, sort_keys=True, ensure_ascii=False)
        alternative = hashlib.sha256(normalized.encode()).hexdigest()[:24]
        group = groups.setdefault(
            identity,
            {"id": identity, "kind": kind, "name": key, "product": product, "alternatives": {}},
        )
        option = group["alternatives"].setdefault(
            alternative, {"id": alternative, "value": value, "evidence": [], "sources": []}
        )
        refs = [f"document:{document.id}#segment-{e.segment}" for e in evidence]
        option["evidence"] = list(dict.fromkeys([*option["evidence"], *refs]))
        descriptor = {
            "document_id": document.id,
            "analysis_version": document.analysis_version,
            "path": source.path if source else document.name,
            "source_url": source.source_url if source else "",
            "modified": source.modified if source else "",
            "api_version": source.api_version if source else "",
            "synthetic": bool(source and source.synthetic),
        }
        if descriptor not in option["sources"]:
            option["sources"].append(descriptor)

    for document, analysis in items:
        for p in analysis.class_proposals:
            add("concept", p.name, p.model_dump(exclude={"evidence"}), document, p.evidence)
        for p in analysis.relation_proposals:
            add("relation", p.name, p.model_dump(exclude={"evidence"}), document, p.evidence)
        for s in analysis.statements:
            if s.kind in {"definition", "metric"} and s.term.strip():
                add(
                    "term",
                    s.term.strip(),
                    {"term": s.term.strip(), "meaning": s.text},
                    document,
                    [s.evidence],
                )
    return [
        {
            **g,
            "alternatives": list(g["alternatives"].values()),
            "conflict": len(g["alternatives"]) > 1,
        }
        for g in groups.values()
    ]
