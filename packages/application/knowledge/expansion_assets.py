"""Portable, versioned semantic definitions; physical customer bindings never travel implicitly."""

import re
from datetime import UTC, datetime
from uuid import uuid4

from application.knowledge.expansion_models import DomainAsset
from core.knowledge.proposal_identity import fingerprint


def export_asset(
    snapshot, title: str, description: str, selected: dict[str, list[str]]
) -> DomainAsset:
    definitions = []
    concepts = set(selected.get("concepts", []))
    for concept in snapshot.concepts:
        if concept.name in concepts:
            definitions.append(
                {
                    "kind": "concept",
                    "name": concept.name,
                    "label": concept.label,
                    "description": concept.description,
                    "synonyms": concept.synonyms,
                }
            )
    for relation in snapshot.relation_types:
        if relation.name not in selected.get("relations", []):
            continue
        if not {relation.domain, relation.range} <= concepts:
            raise ValueError("Include both prerequisite concepts with the relationship")
        definitions.append(
            {
                "kind": "relation",
                "name": relation.name,
                "label": relation.label,
                "description": relation.description,
                "domain": relation.domain,
                "range": relation.range,
            }
        )
    for term in snapshot.terms:
        if term.term in selected.get("terms", []):
            definitions.append(
                {
                    "kind": "term",
                    "term": term.term,
                    "meaning": term.meaning,
                    "synonyms": term.synonyms,
                }
            )
    if not definitions:
        raise ValueError("Select semantic definitions to export")
    asset = DomainAsset(
        id="asset-" + uuid4().hex,
        version=1,
        title=title,
        description=description,
        definitions=definitions,
        expectations=[
            {"kind": value["kind"], "target": value.get("name", value.get("term"))}
            for value in definitions
        ],
        digest="",
        created_at=datetime.now(UTC),
    )
    return asset.model_copy(update={"digest": asset_digest(asset)})


def asset_digest(asset: DomainAsset) -> str:
    return fingerprint(asset.model_dump(mode="json", exclude={"digest"}))


def validate_asset(asset: DomainAsset) -> None:
    if asset_digest(asset) != asset.digest:
        raise ValueError("Asset content does not match its digest")
    if not asset.definitions or asset.version < 1 or not asset.id.strip():
        raise ValueError("Asset needs an identity, a positive version and definitions")
    if len(asset.parameters) != len(set(asset.parameters)):
        raise ValueError("Asset parameters must be distinct")
    if any(not re.fullmatch(r"[a-z][a-z0-9_]*", key) for key in asset.parameters):
        raise ValueError("Asset parameter names must be lower-case identifiers")
    for dependency in asset.dependencies:
        if set(dependency) != {"id", "version", "digest"} or not dependency["version"].isdigit():
            raise ValueError("Pin every dependency to an asset identity, version and digest")
    allowed = {
        "concept": {"kind", "name", "label", "description", "synonyms"},
        "relation": {"kind", "name", "label", "description", "domain", "range"},
        "term": {"kind", "term", "meaning", "synonyms"},
    }
    names = set()
    for definition in asset.definitions:
        kind = definition.get("kind")
        if kind not in allowed or set(definition) - allowed[kind]:
            raise ValueError("Asset contains unsupported fields or physical source bindings")
        name = definition.get("term" if kind == "term" else "name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Every asset definition needs a name")
        key = (kind, definition.get("name", definition.get("term")))
        if key in names:
            raise ValueError("Asset repeats a definition")
        names.add(key)
    placeholders = set(re.findall(r"\{\{([a-z][a-z0-9_]*)\}\}", str(asset.definitions)))
    if placeholders != set(asset.parameters):
        raise ValueError("Declare exactly the parameters used in definitions")
    for expectation in asset.expectations:
        if (
            set(expectation) != {"kind", "target"}
            or (expectation["kind"], expectation["target"]) not in names
        ):
            raise ValueError("Asset baseline must name an exported definition")
    concepts = {
        definition["name"] for definition in asset.definitions if definition["kind"] == "concept"
    }
    for definition in asset.definitions:
        if (
            definition["kind"] == "relation"
            and not {
                definition["domain"],
                definition["range"],
            }
            <= concepts
        ):
            raise ValueError("Asset relationship has missing prerequisites")


def instantiate(asset: DomainAsset, bindings: dict[str, str]) -> list[dict]:
    validate_asset(asset)
    if set(bindings) != set(asset.parameters) or any(
        not value.strip() for value in bindings.values()
    ):
        raise ValueError("Supply every declared parameter exactly once")

    def replace(value):
        if isinstance(value, str):
            return re.sub(r"\{\{([a-z][a-z0-9_]*)\}\}", lambda match: bindings[match[1]], value)
        if isinstance(value, list):
            return [replace(item) for item in value]
        if isinstance(value, dict):
            return {key: replace(item) for key, item in value.items()}
        return value

    concrete = asset.model_copy(
        update={
            "definitions": replace(asset.definitions),
            "parameters": [],
            "expectations": replace(asset.expectations),
        }
    )
    concrete = concrete.model_copy(update={"digest": asset_digest(concrete)})
    validate_asset(concrete)
    return concrete.definitions
