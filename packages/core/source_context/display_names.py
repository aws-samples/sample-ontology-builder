"""Physical glossary declarations that explicitly identify or name a table's row entity."""

import re
from collections.abc import Mapping, Sequence
from typing import Any

from core.knowledge.model import KnowledgeSnapshot

# Accept a field's directly stated purpose, never a word occurring in an example,
# a negation, or a description of a different attribute (e.g. "class name").
_QUALIFIED = re.compile(r"""(?:full name:\s*['"][^'"]{1,120}['"]\.\s*explanation:\s*)?(.+)""", re.I)
_IDENTITY = re.compile(r"primary key\b", re.I)
_NAME = re.compile(
    r"(?:(?:a|the)\s+)?(?:descriptive\s+|display\s+)?(?:name or label|label or name|name|label)"
    r"\s+(?:for|of)\s+(?:this |the |each |an? )?([a-z][a-z -]{0,80}?)(?=\s*\(|[.,]|$)",
    re.I,
)


def declaration(words: str) -> tuple[str, str] | None:
    matched = _QUALIFIED.fullmatch(words.strip())
    if not matched:
        return None
    sentence = matched[1]
    if re.search(r"\b(not|never|foreign|except|unless|only if|candidate|proposed)\b", words, re.I):
        return None
    if _IDENTITY.match(sentence):
        return "key", ""
    title = _NAME.match(sentence)
    if not title or (
        title.end() < len(sentence) and sentence[title.end() :].lstrip()[:1] not in {"(", "."}
    ):
        return None
    return "name", title[1].strip().casefold()


def with_document_names(
    snapshot: KnowledgeSnapshot,
    edits: Sequence[dict[str, Any]],
    ordinary: Mapping[tuple[str, str], set[tuple[str, str]]] | None,
) -> KnowledgeSnapshot:
    if not ordinary or not any(t.repeated_names for t in snapshot.tables):
        return snapshot
    edited = {
        (snapshot.table_aliases.get(e.get("table"), e.get("table")), e.get("column"))
        for e in edits
        if e.get("kind") == "column.update"
    }
    join_columns = {
        place
        for j in snapshot.joins
        for child, parent in j.pairs
        for place in ((j.child_table, child), (j.parent_table, parent))
    }
    join_columns.update(
        (j.parent_table, col) for j in snapshot.joins for col, _ in j.parent_conditions
    )
    tables = []
    for table in snapshot.tables:
        tables.append(table)
        if (
            not table.key_verified
            or table.role not in {"dictionary", "dimension"}
            or len(table.key_columns) != 1
            or table.temporal_partition_keys
            or table.key_columns in table.counted_not_unique
            or "key" in table.unverified
            or table.source_id in snapshot.source_context
        ):
            continue
        key = table.key_columns[0]
        label = table.repeated_names.get(key)
        if (
            not label
            or key in table.names
            or (table.id, label) in edited
            or (table.id, key) in edited
            or (table.id, label) in join_columns
        ):
            continue
        columns = {c.name: c for c in table.columns}
        if (
            key not in columns
            or label not in columns
            or columns[key].role != "identifier"
            or columns[label].role not in {"attribute", "dimension"}
            or columns[label].code_domain
            or columns[label].value_labels
        ):
            continue
        if any(
            c.source_description.strip().casefold() not in {"", c.name.casefold()}
            for c in (columns[key], columns[label])
        ):
            continue
        keys = ordinary.get((table.id, key), set())
        names = ordinary.get((table.id, label), set())
        if len(keys) != 1 or len(names) != 1:
            continue
        ((key_words, key_source),) = keys
        ((name_words, name_source),) = names
        role = declaration(name_words)
        if (
            declaration(key_words) != ("key", "")
            or not role
            or role[0] != "name"
            or not key_source.startswith("document:")
            or not name_source.startswith("document:")
            or key_source.partition("/segment-")[0] != name_source.partition("/segment-")[0]
        ):
            continue
        # Both the stated role and row grain have to name this very entity. The
        # title's last word may qualify it (e.g. dark market, city market).
        entity = re.fullmatch(r"one ([a-z][a-z -]{0,60})", table.grain.strip().casefold())
        if not entity or not (role[1] == entity[1] or role[1].endswith(" " + entity[1])):
            continue
        expected_labels = {
            f"{entity[1]} name",
            f"{entity[1]} label",
            f"{role[1]} name",
            f"{role[1]} label",
        }
        if columns[label].label.strip().casefold() not in expected_labels:
            continue
        changed = table.model_copy(update={"names": {**table.names, key: label}})
        changed._name_declarations = {
            key: (key_words, key_source, key),
            label: (name_words, name_source, key),
        }
        tables[-1] = changed
    return (
        snapshot.model_copy(update={"tables": tables})
        if any(a is not b for a, b in zip(snapshot.tables, tables, strict=True))
        else snapshot
    )
