"""How a result's group values are shown: a group of no value (NULL or empty) as
NO_VALUE, never a blank cell, and a code column's labels (ValueLabel: a code table's, a
comment code list's, a document's) beside its code. The QuerySpec path lays its own
dimensions out (answer._render); a written SQL's (direct, Ontop) are read from its
outermost SELECT here: an output it groups by is a group, and one that is a column of a
table it reads, that column."""

from dataclasses import replace

import sqlglot
from sqlglot import exp

from core.analysis.athena import QueryResult
from core.knowledge.identifiers import physical_ids
from core.knowledge.model import KnowledgeSnapshot
from core.query.asked_words import READER
from core.query.column_schema import ColumnRole, ColumnSchema, read_schema
from core.query.notes import Note, note
from core.sqltree import UNREAD

# What a group of no value is shown as (group.no_value says it; the screen localises).
NO_VALUE = "(값 없음)"


# The header of a column the answer adds beside a group's, in the reader's language
# (READER, answer.answer): the name its value has, and which identifier it is. Said of the
# group's label as it is: "국가코드 이름" reads as the code's name, so no word of the label is
# cut off to guess the thing it names.
_ADDED = {
    "name": {"ko": "{label} 이름", "en": "{label} name", "ja": "{label}の名前"},
    "identifier": {"ko": "{label} 식별자", "en": "{label} identifier", "ja": "{label}の識別子"},
}


def _added(kind: str, label: str) -> str:
    said = _ADDED[kind]
    return said.get(READER.get(), said["ko"]).format(label=label)


def label_name(label: str) -> str:
    """The header of the name shown beside a group's code: "Moon phase name"."""
    return _added("name", label)


def label_identifier(label: str) -> str:
    """The header of which identifier a group's value is (the definition table's
    id.per_group): "Player identifier"."""
    return _added("identifier", label)


def headers_beside(kind: str, label: str) -> tuple[str, ...]:
    """The header of a group's name or identifier (`kind`) in each language: the answer
    before this one may have been read in another."""
    return tuple(said.format(label=label) for said in _ADDED[kind].values())


def column_labels(snapshot: KnowledgeSnapshot, table_id: str, column: str) -> dict[str, str]:
    """A column's value labels (each its display, else its meaning), none if it has none,
    nor when every label is its value itself: a list of a column's own values (an enum's
    members, 'Earthquake' labelled 'Earthquake') names nothing, and shown beside the
    column it repeated it as its "이름"."""
    table = next((t for t in snapshot.tables if t.id == table_id), None)
    found = next((c for c in table.columns if c.name == column), None) if table else None
    if found is None:
        return {}
    labels = {
        value: label.display or label.meaning
        for value, label in found.value_labels.items()
        if label.display or label.meaning
    }
    if all(shown.strip() == value.strip() for value, shown in labels.items()):
        return {}
    return labels


def no_value_notes(columns: list[str], rows: list[list[str | None]]) -> list[Note]:
    """group.no_value for each group column a group of no value was shown in."""
    named = [c for i, c in enumerate(columns) if any(i < len(r) and r[i] == NO_VALUE for r in rows)]
    return [note("group.no_value", column=c, shown=NO_VALUE) for c in named]


def document_label_notes(
    snapshot: KnowledgeSnapshot, columns: list[tuple[str, str, str]]
) -> list[Note]:
    """value.document_labels for each (shown name, table, column) whose labels a document
    gave (no code table or comment did): which document, source-based."""
    by, beside = snapshot._document_labels, snapshot._labels_beside_catalog
    return [
        note(
            "value.document_names" if key in beside else "value.document_labels",
            column=shown,
            document=by[key],
        )
        for shown, table, column in columns
        if (key := f"{table}.{column}") in by
    ]


def _groups(sql: str, snapshot: KnowledgeSnapshot) -> dict[int, tuple[str, str] | None]:
    """The outermost SELECT's outputs it groups by, by position: each the (table id,
    column) it is when a plain column of a table it reads, else none. None found when
    the SQL is not one grouped SELECT."""
    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
    except UNREAD:
        return {}
    if not isinstance(tree, exp.Select) or not tree.args.get("group"):
        return {}
    known = physical_ids(snapshot)
    read: dict[str, str] = {}
    for source in [tree.args.get("from_") or tree.args.get("from"), *tree.args.get("joins", [])]:
        found = source.this if source is not None else None
        if isinstance(found, exp.Table) and found.db:
            table_id = known.get(f"{found.db}.{found.name}".lower())
            if table_id:
                read[(found.alias_or_name).lower()] = table_id
    by = tree.args["group"].expressions
    said = {g.sql(dialect="trino") for g in by}
    places = {int(g.name) for g in by if isinstance(g, exp.Literal) and g.is_int}
    groups: dict[int, tuple[str, str] | None] = {}
    for index, projection in enumerate(tree.expressions):
        value = projection.this if isinstance(projection, exp.Alias) else projection
        alias = projection.alias_or_name
        if not (
            index + 1 in places
            or value.sql(dialect="trino") in said
            or (alias and exp.column(alias).sql(dialect="trino") in said)
        ):
            continue
        groups[index] = None
        if isinstance(value, exp.Column):
            table = read.get(value.table.lower()) if value.table else None
            if table is None and not value.table and len(read) == 1:
                table = next(iter(read.values()))
            if table is not None:
                groups[index] = (table, value.name)
    return groups


def shown(
    snapshot: KnowledgeSnapshot,
    sql: str,
    found: QueryResult,
    beside: set[int] | None = None,
) -> tuple[QueryResult, list[Note]]:
    """A written SQL's result as it is shown: each group column's label column beside it
    (a labelled code no other output names), its groups of no value as NO_VALUE, and the
    notes that say so. `beside`: the columns a label may go beside (an asked thing's,
    asked_outputs.labelled); None: any."""
    result, notes, _ = shown_with_schema(snapshot, sql, found, None, beside)
    return result, notes


def shown_with_schema(
    snapshot: KnowledgeSnapshot,
    sql: str,
    found: QueryResult,
    schema: ColumnSchema | None,
    beside: set[int] | None = None,
) -> tuple[QueryResult, list[Note], ColumnSchema | None]:
    """Insert labels and their roles with the same output transformation.

    Existing callers need no metadata. A name beside an unknown role stays unknown;
    naming a key does not retroactively prove every role in an arbitrary SQL result.
    `beside`: the columns a label may go beside; None: any (shown).
    """
    schema = read_schema(found.columns, schema)
    groups = _groups(sql, snapshot)
    if not groups:
        return found, [], schema
    named = {c.lower() for c in found.columns}
    labelled: dict[int, dict[str, str]] = {}
    said: list[tuple[str, str, str]] = []
    for index, origin in groups.items():
        if origin is None or index >= len(found.columns):
            continue
        if beside is not None and index not in beside:
            continue
        labels = column_labels(snapshot, *origin)
        name = label_name(found.columns[index])
        if labels and name.lower() not in named:
            labelled[index] = labels
            said.append((found.columns[index], *origin))
    columns: list[str] = []
    types: list[str] = []
    positions: dict[int, int] = {}
    typed = len(found.types) == len(found.columns)
    for index, column_name in enumerate(found.columns):
        positions[index] = len(columns)
        columns.append(column_name)
        types += [found.types[index]] if typed else []
        if index in labelled:
            columns.append(label_name(column_name))
            types += ["varchar"] if typed else []
    rows: list[list[str | None]] = []
    for row in found.rows:
        out: list[str | None] = []
        for index, value in enumerate(row):
            blank = index in groups and (value is None or value == "")
            out.append(NO_VALUE if blank else value)
            if index in labelled:
                out.append(labelled[index].get(value or "") if not blank else None)
        rows.append(out)
    result = replace(found, columns=columns, rows=rows, types=tuple(types) if typed else ())
    if schema is not None:
        roles = []
        for index, role in enumerate(schema.columns):
            roles.append(
                ColumnRole(role=role.role, of=positions[role.of])
                if role.of is not None
                else ColumnRole(role=role.role)
            )
            if index in labelled:
                roles.append(
                    ColumnRole(role="dimension_label", of=positions[index])
                    if role.role == "dimension"
                    else ColumnRole(role="unknown")
                )
        schema = ColumnSchema(columns=tuple(roles))
    return result, no_value_notes(columns, rows) + document_label_notes(snapshot, said), schema
