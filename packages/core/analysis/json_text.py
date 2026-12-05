"""Text columns that hold JSON objects, read as their fields.

A CSV upload or a database's text column often writes a record's attributes as one JSON
object per row (`{"autopay": "Yes", "plan": {"tier": "High"}}`). Profiled as text, the
column is one opaque value per row (and a value past profile.MAX_VALUE_LENGTH is not
even listed). Here a sample of its values is read whole (json_sample_sql) and, when most
of them are JSON objects, the column is known by its fields (json_fields): each one's
path from the object's root, the kind of value it holds and a few of its values.

A field is read in SQL by json_extract_scalar over its column (field_sql): a text, a
boolean ('true'/'false') or a number cast to DOUBLE; a list by json_extract. Who may not
read the column reads none of its fields: the SQL names the column, and the firewall
checks the column it names.

Each field's values are then profiled as a column's are (core.analysis.json_values): that
profile says whether its values are all listed, and finds a field of text that holds
numbers (numeric_text), read as a number is.
"""

import json
import re
from collections.abc import Iterable, Sequence
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlglot import exp

from core.sources.catalog import Column, Table
from core.sqltree import column, fragment, render, string

# The rows a sample reads, and the values of each column it returns: enough to see the
# fields most rows hold and a few of their values.
JSON_SAMPLE_ROWS = 1000
JSON_VALUES_PER_COLUMN = 40
# Columns asked per query: each returns at most JSON_VALUES_PER_COLUMN rows, within the
# rows a query returns (run_query's max_rows, 5,000).
JSON_COLUMNS_PER_QUERY = 100
# A value longer than this is not read: a document, not a record's attributes.
MAX_JSON_LENGTH = 20_000
# A column is JSON when at least this share of its sampled non-null values parse as
# objects, and at least JSON_MIN_OBJECTS do.
JSON_OBJECT_SHARE = 0.8
JSON_MIN_OBJECTS = 2
# How deep a path goes, how many fields a column keeps (those most samples hold), and the
# values kept of each.
MAX_FIELD_DEPTH = 4
MAX_FIELDS = 80
FIELD_VALUES = 12
FIELD_VALUE_LENGTH = 100

_TEXT_TYPES = ("string", "varchar", "char", "text")
_PLAIN_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

FieldKind = Literal["text", "number", "boolean", "array"]


class JsonField(BaseModel):
    """One field of the JSON objects a text column holds."""

    # The keys from the object's root, outermost first.
    path: list[str]
    kind: FieldKind
    # Of the sampled objects, how many hold it (a value, not null).
    seen: int
    # A few of its values as json_extract_scalar returns them ('true', '12.5'); every one,
    # when values_complete.
    values: list[str] = []
    # Whether `values` are all the values it holds, as its profile measured them (json_
    # values.measured: listed as a column's are); None when it was not profiled (only the
    # objects read whole showed it: knowledge from before field profiles, or a profile
    # read that failed).
    values_complete: bool | None = Field(default=None, exclude_if=lambda v: v is None)
    # A field of text whose values are numbers (`{"fee": "12.5"}`, or numbers and such text
    # mixed), as its profile measured them (json_values.numbers_as_text): read as a number
    # is, a value that is none NULL. A flag beside `kind`, not a kind of its own: `kind` is
    # what the JSON holds (text), and a release that knows no such flag reads the field as
    # the text it is (a kind it does not know it could not read at all).
    numeric_text: bool = Field(default=False, exclude_if=lambda v: not v)

    @property
    def reads_number(self) -> bool:
        """Whether the field is read as a number: one, or a number written as text."""
        return self.kind == "number" or (self.kind == "text" and self.numeric_text)

    @property
    def name(self) -> str:
        return ".".join(self.path)


def text_column(source: Column) -> bool:
    return source.type.lower().startswith(_TEXT_TYPES)


def json_candidates(table: Table, profiled: dict[str, Any], sample_rows: int) -> list[str]:
    """The text columns of `table` whose profile does not rule out JSON objects: a listed
    value opens an object, or at most half of the sampled rows had a value listed (one
    past the profile's length is not, and a JSON object mostly is). `profiled`: the
    profile's columns by name (core.analysis.profile.ColumnProfile)."""
    found = []
    for source in table.columns:
        profile = profiled.get(source.name)
        if not text_column(source) or profile is None:
            continue
        opens = any(v.value.lstrip().startswith("{") for v in profile.listed())
        if opens or profile.non_null * 2 <= sample_rows:
            found.append(source.name)
    return found


def sampled(rows: Iterable[Sequence[str | None]]) -> dict[str, tuple[int, int, list[str]]]:
    """json_sample_sql's rows by column: its non-null count, its object-opening count and
    the values returned."""
    found: dict[str, tuple[int, int, list[str]]] = {}
    for name, n, o, value in rows:
        if name is None or value is None:
            continue
        _, _, values = found.setdefault(name, (int(n or 0), int(o or 0), []))
        values.append(value)
    return found


def _kind(value: Any) -> FieldKind | None:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "text"
    if isinstance(value, list):
        return "array"
    return None  # null: holds nothing


def _scalar(value: Any) -> str:
    """The value as json_extract_scalar returns it."""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def json_fields(non_null: int, opening: int, values: Sequence[str]) -> list[JsonField]:
    """The fields of a column whose sampled non-null values (`non_null` of them,
    `opening` opening an object) are mostly JSON objects; `values` the ones read whole.
    Empty when they are not."""
    objects = []
    for value in values:
        try:
            parsed = json.loads(value)
        except ValueError:
            continue
        if isinstance(parsed, dict):
            objects.append(parsed)
    if len(objects) < JSON_MIN_OBJECTS or not values or not non_null:
        return []
    # The share of all its values that are objects, as far as the ones read show.
    if opening / non_null * len(objects) / len(values) < JSON_OBJECT_SHARE:
        return []
    kinds: dict[tuple[str, ...], set[FieldKind]] = {}
    seen: dict[tuple[str, ...], int] = {}
    shown: dict[tuple[str, ...], list[str]] = {}

    def walk(node: dict[str, Any], path: tuple[str, ...]) -> None:
        for key, value in node.items():
            here = (*path, str(key))
            if isinstance(value, dict):
                if len(here) < MAX_FIELD_DEPTH:
                    walk(value, here)
                continue
            kind = _kind(value)
            if kind is None:
                continue
            kinds.setdefault(here, set()).add(kind)
            seen[here] = seen.get(here, 0) + 1
            if kind != "array":
                listed = shown.setdefault(here, [])
                text = _scalar(value)
                fits = len(listed) < FIELD_VALUES and len(text) <= FIELD_VALUE_LENGTH
                if fits and text not in listed:
                    listed.append(text)

    for parsed in objects:
        walk(parsed, ())
    order = {path: i for i, path in enumerate(seen)}
    kept = sorted(seen, key=lambda p: (-seen[p], order[p]))[:MAX_FIELDS]
    fields = []
    for path in sorted(kept, key=lambda p: order[p]):
        held = kinds[path]
        # A field that is a number in some rows and text in others is read as text.
        kind: FieldKind = next(iter(held)) if len(held) == 1 else "text"
        if "array" in held and len(held) > 1:
            continue  # a list in some rows, a value in others: no one way to read it
        fields.append(
            JsonField(path=list(path), kind=kind, seen=seen[path], values=shown.get(path, []))
        )
    return fields


def json_path(path: Sequence[str]) -> str:
    """The JSONPath of a field: `$.a.b`, a key not a plain name bracketed (`$["a b"]`)."""
    parts = ["$"]
    for key in path:
        if _PLAIN_KEY.fullmatch(key):
            parts.append(f".{key}")
        else:
            parts.append("[" + json.dumps(key, ensure_ascii=False) + "]")
    return "".join(parts)


def scalar_expr(ref: exp.Expr, field: JsonField) -> exp.Expr:
    """`field` read from the JSON text `ref` as the text json_extract_scalar returns: NULL
    where the text is no JSON, holds no such field, or holds an object or a list there."""
    return fragment("json_extract_scalar(:r, :p)", r=ref, p=string(json_path(field.path)))


def field_expr(ref: exp.Expr, field: JsonField) -> exp.Expr:
    """`field` read from the JSON text `ref`: a list as JSON, a number or a number written
    as text as a DOUBLE (NULL where a row's is not one), anything else as text."""
    if field.kind == "array":
        return fragment("json_extract(:r, :p)", r=ref, p=string(json_path(field.path)))
    if field.reads_number:
        return fragment("try_cast(:s AS DOUBLE)", s=scalar_expr(ref, field))
    return scalar_expr(ref, field)


def field_sql(column_name: str, field: JsonField, alias: str | None = None) -> str:
    """The Trino SQL reading `field` of the JSON text in `column_name` (of `alias`)."""
    return render(field_expr(column(alias, column_name), field))


def fields_shown(
    column_name: str, fields: Sequence[JsonField], alias: str = "t"
) -> list[dict[str, Any]]:
    """The fields of a JSON column as a catalog shows them to a model writing SQL: each
    one's path, kind (a number written as text is a number: its SQL reads one), a few
    values and the SQL reading it (over `alias`)."""
    return [
        {
            "field": f.name,
            "type": "number" if f.reads_number else f.kind,
            **({"values": f.values[:8]} if f.values else {}),
            "sql": field_sql(column_name, f, alias),
        }
        for f in fields
    ]
