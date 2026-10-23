"""Keep a collection's proposals apart from other collections' and surface conflicting
definitions for review."""

import hashlib
import re
from copy import deepcopy

from core.documents.extract import Validated
from core.documents.model import Document, DocumentAnalysis
from core.knowledge.proposal_identity import (
    NORMALIZATION,
    alternative_key,
    fingerprint,
    source_family,
    word,
)


def scoped_name(scope: str, name: str) -> str:
    prefix = re.sub(r"[^a-z0-9_]", "_", scope.lower()).strip("_")[:18] or "bundle"
    if not prefix[0].isalpha():
        prefix = "p_" + prefix
    suffix = hashlib.sha256(f"{scope}:{name}".encode()).hexdigest()[:8]
    return f"{prefix}_{name[:33]}_{suffix}"


def scoped_parts(parts: list[Validated], document: Document) -> list[Validated]:
    if not document.source:
        return parts
    scope = document.source.collection_id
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
    scope = document.source.collection_id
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

    def add(kind, key, value, document, evidence, version):
        name = word(key) if kind == "term" else key
        identity = hashlib.sha256(f"{NORMALIZATION}:{kind}:{name}".encode()).hexdigest()[:24]
        alternative = alternative_key(kind, value)[:24]
        group = groups.setdefault(
            identity,
            {
                "id": identity,
                "kind": kind,
                "name": key,
                "alternatives": {},
                "normalization": NORMALIZATION,
                "spellings": [],
            },
        )
        if key not in group["spellings"]:
            group["spellings"].append(key)
        option = group["alternatives"].setdefault(
            alternative,
            {
                "id": alternative,
                "value": value,
                "variants": [],
                "evidence": [],
                "sources": [],
                "_grounding": set(),
            },
        )
        if value not in option["variants"]:
            option["variants"].append(value)
        pin = f"analysis-{version}/"
        refs = [f"document:{document.id}#{pin}segment-{e.segment}" for e in evidence]
        option["evidence"] = list(dict.fromkeys([*option["evidence"], *refs]))
        option["_grounding"].update(fingerprint(e.model_dump(mode="json")) for e in evidence)
        source = document.source
        descriptor = {
            "document_id": document.id,
            "analysis_version": version,
            "path": source.path if source else document.name,
            "original_family": source_family(document.sha256),
            "fingerprint": source.fingerprint
            if source
            else document.file_version or document.sha256,
        }
        if descriptor not in option["sources"]:
            option["sources"].append(descriptor)

    for document, analysis in items:
        for p in analysis.class_proposals:
            add(
                "concept",
                p.name,
                p.model_dump(exclude={"evidence", "i18n"}),
                document,
                p.evidence,
                analysis.version,
            )
        for p in analysis.relation_proposals:
            add(
                "relation",
                p.name,
                p.model_dump(exclude={"evidence", "i18n"}),
                document,
                p.evidence,
                analysis.version,
            )
        for s in analysis.statements:
            if s.kind in {"definition", "metric"} and s.term.strip():
                add(
                    "term",
                    s.term.strip(),
                    {"term": s.term.strip(), "meaning": s.text},
                    document,
                    [s.evidence],
                    analysis.version,
                )
    return [
        {
            **g,
            "alternatives": [
                {
                    **{k: v for k, v in option.items() if k != "_grounding"},
                    "grounding": fingerprint(sorted(option["_grounding"])),
                    "original_families": len(
                        {
                            source["original_family"]
                            for source in option["sources"]
                            if source["original_family"]
                        }
                    ),
                    "unclassified_sources": sum(
                        not source["original_family"] for source in option["sources"]
                    ),
                }
                for option in g["alternatives"].values()
            ],
            "conflict": len(g["alternatives"]) > 1,
        }
        for g in groups.values()
    ]


def normalize_groups(groups: list[dict]) -> list[dict]:
    """Normalize an old import on read without rewriting its original proposal file."""
    found = {}
    for old in groups:
        kind = old["kind"]
        name = word(old["name"]) if kind == "term" else old["name"]
        id = hashlib.sha256(f"{NORMALIZATION}:{kind}:{name}".encode()).hexdigest()[:24]
        group = found.setdefault(
            id,
            {
                "id": id,
                "kind": kind,
                "name": old["name"],
                "normalization": NORMALIZATION,
                "spellings": [],
                "alternatives": {},
            },
        )
        for spelling in old.get("spellings", [old["name"]]):
            if spelling not in group["spellings"]:
                group["spellings"].append(spelling)
        for old_option in old["alternatives"]:
            value = old_option["value"]
            key = alternative_key(kind, value)[:24]
            option = group["alternatives"].setdefault(
                key,
                {
                    "id": key,
                    "value": deepcopy(value),
                    "variants": [],
                    "evidence": [],
                    "sources": [],
                    "_grounding": set(),
                },
            )
            if any(
                alternative_key(kind, variant)[:24] != key
                for variant in old_option.get("variants", [value])
            ):
                # Old normalization may have merged different literals. Its source
                # union cannot safely be attributed to either value on a later read.
                option["ambiguous_variants"] = True
            for variant in old_option.get("variants", [value]):
                if variant not in option["variants"]:
                    option["variants"].append(deepcopy(variant))
            option["evidence"] = list(dict.fromkeys([*option["evidence"], *old_option["evidence"]]))
            if old_option.get("grounding"):
                option["_grounding"].add(old_option["grounding"])
            for source in old_option.get("sources", []):
                if source not in option["sources"]:
                    option["sources"].append(deepcopy(source))
    return [
        {
            **group,
            "alternatives": [
                {
                    **{k: v for k, v in o.items() if k != "_grounding"},
                    "grounding": fingerprint(sorted(o["_grounding"])) if o["_grounding"] else "",
                }
                for o in group["alternatives"].values()
            ],
            "conflict": len(group["alternatives"]) > 1,
        }
        for group in found.values()
    ]
