"""The fields of a JSON text column as columns of their own, for the QuerySpec path.

A column known by its JSON fields (ColumnKnowledge.json_fields, core.analysis.json_text)
holds one object per row. The spec path reads a table's columns: here each field of a
text, a number (or a number written as text) or a boolean is one more column of its
table, named `<column>.<field path>` (attrs.plan.tier), in a view of the knowledge made
for a question (with_field_columns) and never stored. A condition, a breakdown or an
aggregate names it as it names any column; the compiler reads it from its JSON column
(read_expr), so the SQL names only the column the knowledge holds, and a person kept from
that column sees neither it nor its fields (firewall.visible runs before the view is
made). A list field is not a column: no one value of a row is it.

Only the knowledge's own columns are what a query may name in SQL (firewall.
source_columns leaves the fields out): SQL naming a field as a column is refused.
"""

from sqlglot import exp

from core.analysis.json_text import FIELD_VALUES, NUMBER_KINDS, JsonField, field_expr
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.sqltree import column as col

_KINDS = {"text": ("string", "dimension"), "boolean": ("string", "dimension")}
_NUMBER = ("double", "measure")


def field_name(source: ColumnKnowledge, field: JsonField) -> str:
    return f"{source.name}.{field.name}"


def field_column(source: ColumnKnowledge, field: JsonField) -> ColumnKnowledge:
    """`field` of the JSON text column `source` as a column: a number (or one written as
    text) a measure, a text or a boolean ('true' or 'false') a dimension; its values
    listed when its profile measured them all (JsonField.values_complete), as a column's
    are. A field not profiled lists a text's or a boolean's when the objects read whole
    showed fewer than json_text keeps of one."""
    type_, role = _NUMBER if field.kind in NUMBER_KINDS else _KINDS[field.kind]
    listed = (
        field.values_complete
        if field.values_complete is not None
        else role == "dimension" and len(field.values) < FIELD_VALUES
    )
    label = source.label or source.name
    return ColumnKnowledge(
        name=field_name(source, field),
        type=type_,
        label=f"{label}: {field.name}",
        source_description=f"JSON field {field.name} of {source.name}",
        role=role,
        values=list(field.values) if listed else [],
    )


def field_of(table: TableKnowledge, name: str) -> tuple[ColumnKnowledge, JsonField] | None:
    """The JSON column of `table` and its field that `name` (`<column>.<field path>`) is;
    None for any other name."""
    for source in table.columns:
        if source.json_fields and name.startswith(source.name + "."):
            for field in source.json_fields:
                if field.kind != "array" and field_name(source, field) == name:
                    return source, field
    return None


def field_names(table: TableKnowledge) -> set[str]:
    """The names of `table`'s field columns (with_field_columns)."""
    return {field_name(c, f) for c in table.columns for f in c.json_fields if f.kind != "array"}


def own_columns(table: TableKnowledge) -> list[str]:
    """The names of the columns `table` holds in its source, in order: its field columns
    left out (SQL reading every column by name reads these)."""
    fields = field_names(table)
    return [c.name for c in table.columns if c.name not in fields]


def with_field_columns(snapshot: KnowledgeSnapshot) -> KnowledgeSnapshot:
    """The knowledge with each JSON column's fields as columns of its table, after its own
    (a field named as a column already is, is left out). The knowledge itself when no
    column holds fields."""
    if not any(c.json_fields for t in snapshot.tables for c in t.columns):
        return snapshot
    tables = []
    for table in snapshot.tables:
        names = {c.name for c in table.columns}
        added = [
            field_column(c, f)
            for c in table.columns
            for f in c.json_fields
            if f.kind != "array" and field_name(c, f) not in names
        ]
        tables.append(
            table.model_copy(update={"columns": [*table.columns, *added]}) if added else table
        )
    return snapshot.model_copy(update={"tables": tables})


def read_expr(table: TableKnowledge, name: str, alias: str | None) -> exp.Expr:
    """The column `name` of `table` (under `alias`) as SQL reads it: a field column from
    its JSON column, any other as itself."""
    found = field_of(table, name)
    if found is None:
        return col(alias, name)
    source, field = found
    return field_expr(col(alias, source.name), field)
