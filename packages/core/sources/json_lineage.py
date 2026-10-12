"""Read existing JSON manifests without changing their serialization or revision.

Column source names are relative to their table. The manifest's typed table path
supplies the missing array ancestry. A truncated source name is not guessed.
"""

import json

from core.source_context.model import FieldKind, PhysicalField, TableOrigin
from core.sources.catalog import Table
from core.sources.json_files import SYSTEM, JsonManifest


def field_path(text: str) -> tuple[list[str], FieldKind] | None:
    text = text.removeprefix("JSON path ").strip()
    try:
        value, end = json.JSONDecoder().raw_decode(text)
    except ValueError, TypeError:
        return None
    if not isinstance(value, list) or any(not isinstance(p, str) for p in value):
        return None
    suffix = text[end:].strip()
    kinds: dict[str, FieldKind] = {
        "": "value",
        "(array length)": "array_length",
        "(empty object)": "empty_object",
    }
    if suffix not in kinds:
        return None
    return [f"k:{part}" for part in value], kinds[suffix]


def from_manifest(
    manifest: JsonManifest, names: dict[str, str], catalog: dict[str, Table]
) -> list[TableOrigin]:
    """`names`: manifest table key -> captured database.table, scoped to one upload."""
    origins = []
    for prepared in manifest.tables:
        table_id = names.get(prepared.key)
        if table_id not in catalog:
            continue
        actual = {c.name: c for c in catalog[table_id].columns}
        fields = []
        complete = True
        for column in prepared.spec.columns:
            if column.name not in actual:
                complete = False
                continue
            if column.name in SYSTEM:
                fields.append(
                    PhysicalField(
                        table=table_id,
                        column=column.name,
                        type=actual[column.name].type,
                        kind="system",
                    )
                )
                continue
            found = field_path(column.source_name)
            if found is None:
                complete = False
                continue
            relative, kind = found
            fields.append(
                PhysicalField(
                    table=table_id,
                    column=column.name,
                    type=actual[column.name].type,
                    path=[*prepared.path, *relative],
                    kind=kind,
                )
            )
        origins.append(
            TableOrigin(
                table=table_id,
                path=prepared.path,
                parent_table=names.get(prepared.parent or ""),
                fields=fields,
                complete=complete,
            )
        )
    return origins


def from_catalog(table: Table, *, root: bool = True) -> TableOrigin:
    """A legacy capture proves root paths, but cannot recover a child's ancestry."""
    fields = []
    complete = root
    for column in table.columns:
        if column.name in SYSTEM:
            continue
        found = field_path(column.description)
        if found is None:
            complete = False
            continue
        path, kind = found
        if root:
            fields.append(
                PhysicalField(
                    table=table.qualified_name,
                    column=column.name,
                    type=column.type,
                    path=path,
                    kind=kind,
                )
            )
    return TableOrigin(table=table.qualified_name, fields=fields, complete=complete)


def physical_catalog(table: Table) -> TableOrigin:
    """A database column's name is one literal key, not an inferred JSON path."""
    return TableOrigin(
        table=table.qualified_name,
        fields=[
            PhysicalField(
                table=table.qualified_name,
                column=c.name,
                type=c.type,
                path=[f"k:{c.name}"],
            )
            for c in [*table.columns, *table.partition_keys]
        ],
    )
