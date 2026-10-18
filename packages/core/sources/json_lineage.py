"""Read existing JSON manifests without changing their serialization or revision.

Column source names are relative to their table. The manifest's typed table path
supplies the missing array ancestry. A truncated source name is not guessed.
"""

import json

from core.source_context.model import FieldKind, PhysicalField, TableOrigin
from core.sources.catalog import Table
from core.sources.json_files import PARENT_ID, POSITION, SYSTEM, JsonManifest

# A flattened export's child table marks its rows with these; `value` holds a scalar
# element.
CHILD = {PARENT_ID, POSITION}
SCALAR = "value"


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
    """A database column's name is one literal key, not an inferred JSON path. A declared
    path meets it flattened and lower-cased (source_context.match.flattened)."""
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
        flattened=True,
    )


def _array_child(table: Table, root: Table, parent: Table) -> TableOrigin:
    """The child table a flattened export wrote for an array: `<root>_<keys>` is the
    array at `["k:<keys>", "[]"]`, as JSON lineage writes one; its columns are the
    element's keys, and a lone `value` column is the scalar element itself."""
    array = [f"k:{table.name[len(root.name) + 1 :]}", "[]"]
    columns = [*table.columns, *table.partition_keys]
    scalar = [c.name for c in columns if c.name not in SYSTEM] == [SCALAR]
    return TableOrigin(
        table=table.qualified_name,
        path=array,
        parent_table=parent.qualified_name,
        fields=[
            PhysicalField(
                table=table.qualified_name,
                column=c.name,
                type=c.type,
                **(
                    {"kind": "system"}
                    if c.name in SYSTEM
                    else {"path": array if scalar else [*array, f"k:{c.name}"]}
                ),
            )
            for c in columns
        ],
        flattened=True,
    )


def physical_catalogs(tables: list[Table]) -> dict[str, list[TableOrigin]]:
    """Each root table of a database with the array child tables a flattened document
    export wrote beside it, root first. A child is named its parent's name, `_` and the
    array's keys, and has `_parent_id` or `_index`; a table that does not is a root."""
    named = {(t.database, t.name.casefold()): t for t in tables}

    def child(table: Table) -> bool:
        return any(c.name.casefold() in CHILD for c in table.columns)

    def parent(table: Table) -> Table | None:
        name = table.name.casefold()
        found = [
            named[table.database, name[:at]]
            for at, char in enumerate(name)
            if char == "_" and (table.database, name[:at]) in named
        ]
        return max(found, key=lambda t: len(t.name), default=None) if child(table) else None

    def root(table: Table) -> Table:
        while (above := parent(table)) is not None:
            table = above
        return table

    groups: dict[str, list[TableOrigin]] = {}
    for table in sorted(tables, key=lambda t: (t.database, len(t.name), t.name)):
        above = parent(table)
        if above is None:
            groups[table.qualified_name] = [physical_catalog(table)]
        else:
            top = root(above)
            groups[top.qualified_name].append(_array_child(table, top, above))
    return groups
