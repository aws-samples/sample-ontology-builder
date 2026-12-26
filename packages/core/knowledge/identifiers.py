"""Versioned identifiers. Physical names and equal key values are not identity proof."""

import hashlib
import json
import re
from collections import Counter
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel

if TYPE_CHECKING:
    from core.knowledge.model import KnowledgeSnapshot, TableKnowledge

IdentifierFormat = Literal["legacy", "scoped-v1"]
TABLE_ID = re.compile(r"table_[0-9a-f]{32}")
# The identifier_manifest of knowledge scoped from its project's first version: nothing was
# migrated, so no manifest exists to name. Never an artifact key; readers (validate_read,
# in this release and those before it) only require the field to be set.
FIRST_VERSION_SCOPED = "first-version:scoped-v1"


def column_parts(value: str) -> tuple[str, str]:
    """New table IDs contain no dots; the rest is the column, including field paths."""
    table, separator, column = value.partition(".")
    if separator and TABLE_ID.fullmatch(table):
        return table, column
    if not separator:
        return "", value
    table, column = value.rsplit(".", 1)
    return table, column


def physical_ids(snapshot: KnowledgeSnapshot) -> dict[str, str]:
    """Only unambiguous physical SQL names; never choose an arbitrary source."""
    found: dict[str, list[str]] = {}
    for table in snapshot.tables:
        found.setdefault(f"{table.database}.{table.name}".lower(), []).append(table.id)
    return {name: ids[0] for name, ids in found.items() if len(ids) == 1}


def table_names(table: TableKnowledge) -> list[str]:
    """The names a table is written by: its id, and the one its source has for it, which is
    what SQL writes. One name, where they are one."""
    return list(dict.fromkeys([table.id, f"{table.database}.{table.name}"]))


def written_ids(snapshot: KnowledgeSnapshot) -> dict[str, str]:
    """Each table's id by the names a writer names it by (canonical_tables): its own, with its
    database before it, in small letters too, and what it was called before. A name two tables
    have is of neither."""
    names = [
        (name, table.id)
        for table in snapshot.tables
        for name in (table.name, f"{table.database}.{table.name}")
    ]

    def alone(each: list[tuple[str, str]]) -> dict[str, str]:
        times = Counter(name for name, _ in each)
        return {name: i for name, i in each if times[name] == 1}

    return {
        **alone([(name.lower(), i) for name, i in names]),
        **alone(names),
        **snapshot.table_aliases,
    }


def on_source(snapshot: KnowledgeSnapshot, source_id: str) -> KnowledgeSnapshot:
    """A runtime view for SQL which is already bound to one source, never for storage."""
    return snapshot.model_copy(
        update={
            "tables": [table for table in snapshot.tables if table.source_id == source_id],
        }
    )


def canonical_tables[T: BaseModel](model: T, aliases: dict[str, str]) -> T:
    """Resolve typed table references in saved requests; literal values remain exact."""
    if not aliases:
        return model
    updates = {}
    for field in type(model).model_fields:
        value = getattr(model, field)
        if field == "table" and isinstance(value, str):
            updates[field] = aliases.get(value, value)
        elif isinstance(value, BaseModel):
            updates[field] = canonical_tables(value, aliases)
        elif isinstance(value, list):
            updates[field] = [
                canonical_tables(item, aliases) if isinstance(item, BaseModel) else item
                for item in value
            ]
    return model.model_copy(update=updates)


def segment(value: str) -> str:
    """A reversible UTF-8 segment in a namespace the legacy encoder cannot produce."""
    return "v1/" + value.encode("utf-8").hex()


def unsegment(value: str) -> str:
    if not re.fullmatch(r"v1/(?:[0-9a-f]{2})*", value):
        raise ValueError("Not a canonical identifier segment")
    return bytes.fromhex(value[3:]).decode("utf-8")


def binding_key(concept: str, table: str, columns: list[str]) -> str:
    return json.dumps([concept, table, columns], ensure_ascii=False, separators=(",", ":"))


def independent_scope(project: str, concept: str, table: str, columns: list[str]) -> str:
    body = json.dumps([project, concept, table, columns], ensure_ascii=False).encode()
    return "identity-" + hashlib.sha256(body).hexdigest()


def validate_read(snapshot: KnowledgeSnapshot) -> None:
    if snapshot.identifier_format == "legacy":
        return
    if snapshot.schema_version < 3 or not snapshot.identifier_manifest:
        raise ValueError("Scoped identifiers require schema 3 and their migration manifest")
    tables = {t.id for t in snapshot.tables}
    if any(TABLE_ID.fullmatch(table) is None for table in tables):
        raise ValueError("Scoped tables require registered internal identifiers")
    if len(tables) != len(snapshot.tables):
        raise ValueError("Scoped table identifiers must be unique")
    if any(target not in tables for target in snapshot.table_aliases.values()):
        raise ValueError("A historical table alias has no target")
    if any(old in tables and old != target for old, target in snapshot.table_aliases.items()):
        raise ValueError("A historical alias cannot redirect a current table identifier")
    shapes: dict[tuple[str, str], int] = {}
    for concept in snapshot.concepts:
        for binding in concept.bindings:
            if not binding.aligned:
                continue
            if not binding.identity_scope:
                raise ValueError("A scoped concept binding has no identity scope")
            key = (concept.name, binding.identity_scope)
            size = shapes.setdefault(key, len(binding.columns))
            if size != len(binding.columns):
                raise ValueError("One identity scope cannot have incompatible key shapes")
