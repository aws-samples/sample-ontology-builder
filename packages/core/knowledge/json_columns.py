"""The fields of a JSON text column as columns of their own, for the QuerySpec path.

A column known by its JSON fields (ColumnKnowledge.json_fields, core.analysis.json_text)
holds one object per row. The spec path reads a table's columns: here each field of a
text, a number (or a number written as text) or a boolean is one more column of its
table, in a view of the knowledge made for a question (with_field_columns) and never
stored. A condition, a breakdown or an aggregate names it as it names any column; the
compiler reads it from its JSON column (read_expr), so the SQL names only the column the
knowledge holds, and a person kept from that column sees neither it nor its fields
(firewall.visible runs before the view is made). A field holding a list is not a column:
no one value of a row is it (a position of a short list is a field of its own); a spec
naming one, to count its values as rows, is refused (list_named: json.list_rows).

A field column is named `<column>.<field name>` (`attrs.plan.tier`), or `<column><field
name>` where the name opens with a bracket (`attrs["a.b"]`). A column's fields never share
a name (json_text.path_name writes the path); a name two columns' fields would share (a
column's own name holding a dot) is none of theirs, and a field named as one of the
table's own columns is no column: one name, one path, and none chosen between.

Only the knowledge's own columns are what a query may name in SQL (firewall.
source_columns leaves the fields out): SQL naming a field as a column is refused.
"""

from pydantic import PrivateAttr
from sqlglot import exp

from core.analysis.interpret import ColumnRole
from core.analysis.json_text import FIELD_VALUES, JsonField, field_expr
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.sqltree import column as col

_KINDS: dict[str, tuple[str, ColumnRole]] = {
    "text": ("string", "dimension"),
    "boolean": ("string", "dimension"),
}
_NUMBER: tuple[str, ColumnRole] = ("double", "measure")


class FieldColumn(ColumnKnowledge):
    """A scalar projected into a question's in-memory catalog."""

    _document_citation: str = PrivateAttr(default="")


def field_name(source: ColumnKnowledge, field: JsonField) -> str:
    name = field.name
    return source.name + ("" if name.startswith("[") else ".") + name


def field_column(source: ColumnKnowledge, field: JsonField) -> ColumnKnowledge:
    """`field` of the JSON text column `source` as a column: a number (or one written as
    text) a measure, a text or a boolean ('true' or 'false') a dimension; its values
    listed when its profile measured them all (JsonField.values_complete), as a column's
    are. A field not profiled lists a text's or a boolean's when the objects read whole
    showed fewer than json_text keeps of one. What its values mean, where a document says
    it, are its labels, as a column's are."""
    type_, role = _NUMBER if field.reads_number else _KINDS[field.kind]
    listed = (
        field.values_complete
        if field.values_complete is not None
        else role == "dimension" and len(field.values) < FIELD_VALUES
    )
    label = source.label or source.name
    positions = any(isinstance(s, int) for s in field.path)
    counted = " (a list's positions counted from 0)" if positions else ""
    words, origin = source._field_descriptions.get(field.name, ("", ""))
    column = FieldColumn(
        name=field_name(source, field),
        type=type_,
        label=f"{label}: {field.name}",
        description=words,
        source_description=f"JSON field {field.name} of {source.name}{counted}"
        + (f" ({origin})" if origin else ""),
        role=role,
        values=list(field.values) if listed else [],
        empty_share=field.empty_share,
        value_labels=dict(source._field_labels.get(field.name, {})),
    )
    if origin.startswith("document:"):
        column._document_citation = origin
    return column


def _named(table: TableKnowledge) -> dict[str, list[tuple[ColumnKnowledge, JsonField]]]:
    """Profiled paths by their query name, excluding names owned by physical columns."""
    physical = set(own_columns(table))
    found: dict[str, list[tuple[ColumnKnowledge, JsonField]]] = {}
    for source in table.columns:
        for field in source.json_fields:
            name = field_name(source, field)
            if name not in physical:
                found.setdefault(name, []).append((source, field))
    return found


def field_columns(table: TableKnowledge) -> dict[str, tuple[ColumnKnowledge, JsonField]]:
    """The fields of `table` that are columns of the view (module doc), by name: each of
    a value, its name no other field's."""
    return {
        name: held[0]
        for name, held in _named(table).items()
        if len(held) == 1 and held[0][1].kind != "array"
    }


def field_of(table: TableKnowledge, name: str) -> tuple[ColumnKnowledge, JsonField] | None:
    """The JSON column of `table` and its field that `name` (`<column>.<field name>`) is;
    None for any other name."""
    return field_columns(table).get(name)


def list_named(table: TableKnowledge, name: str) -> bool:
    """Whether `name` names a field of `table` holding a list (module doc): its values,
    as rows of their own, are none of its row's."""
    held = _named(table).get(name, [])
    return len(held) == 1 and held[0][1].kind == "array"


def field_names(table: TableKnowledge) -> set[str]:
    """The names of `table`'s field columns (with_field_columns)."""
    return set(field_columns(table))


def own_columns(table: TableKnowledge) -> list[str]:
    """The names of the columns `table` holds in its source, in order: its field columns
    left out (SQL reading every column by name reads these)."""
    return [c.name for c in table.columns if not isinstance(c, FieldColumn)]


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
            field_column(source, field)
            for name, (source, field) in field_columns(table).items()
            if name not in names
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
