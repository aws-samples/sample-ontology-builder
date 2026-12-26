"""The values of a JSON column's fields, profiled as a column's are.

json_text knows a column's fields from a few of its objects read whole: enough to see the
fields most rows hold, not every value each one holds. Here each field's text, as
json_extract_scalar reads it, is profiled by the column profile's own queries (profile.
reads_profile_sql over the table's sample, VALUES_PER_COLUMN values a field; a field of
few values read again over the pinned partition for those the sample missed, rare_
reads_sql), and the field is known by what that measures (measured):

- its values, listed as a column's are (knowledge.assemble): every one, when its profile
  saw all of them and they are few and short. A condition's value, or a value a figure
  maps to a number, is then checked against them.
- a field of text whose values are numbers (`{"fee": "12.5"}`, or numbers and such text
  mixed) is numeric_text (JsonField.numeric_text, numbers_as_text): read as a number is,
  a value that is none NULL.
"""

import json
import re
from collections.abc import Iterable, Mapping, Sequence

from core.analysis.json_text import JsonField, scalar_expr, written_path
from core.analysis.profile import (
    ROWS_KEY,
    ColumnProfile,
    FieldProfile,
    column_profile_of,
    dominant,
    empty_share,
)
from core.sqltree import column, render

# The fields one profile query reads: each returns one row (its values packed in it), and
# the query names each field's path twice (its key and its read).
FIELDS_PER_QUERY = 200
# A value written as a JSON number is (RFC 8259): what a number written as text is. A
# leading zero (`007`, `02134`) is a code's, not a number's: no JSON number is written so.
_JSON_NUMBER = re.compile(r"-?(0|[1-9][0-9]*)(\.[0-9]+)?([eE][+-]?[0-9]+)?")
# The type of the text a field is read as (json_extract_scalar's).
_SCALAR_TYPE = "varchar"


def field_key(column_name: str, field: JsonField) -> str:
    """A field's key in its profile's query and rows: its column and path as JSON (one
    field each, where `a.b` of a column and `b` of a column `a.` would be one name)."""
    path = written_path(field.path)
    return json.dumps([column_name, *path], ensure_ascii=False, separators=(",", ":"))


def profiled_fields(
    columns: Iterable[tuple[str, Sequence[JsonField]]],
) -> dict[str, tuple[str, JsonField]]:
    """The fields to profile, by key (field_key): each of a value (a list is no value),
    with the JSON column it is read from."""
    return {
        field_key(name, f): (name, f)
        for name, fields in columns
        for f in fields
        if f.kind != "array"
    }


def field_reads(asked: Mapping[str, tuple[str, JsonField]]) -> list[tuple[str, str]]:
    """Each field's key and the SQL reading its text from its column (reads_profile_sql)."""
    return [(key, render(scalar_expr(column(None, name), f))) for key, (name, f) in asked.items()]


def field_profiles(
    rows: Iterable[list[str | None]], asked: Mapping[str, tuple[str, JsonField]], per_column: int
) -> list[FieldProfile]:
    """reads_profile_sql's rows of the fields `asked` as their profiles, in order. A field
    with no value in the sample returns no row: it holds none there."""
    found = {
        row[0]: column_profile_of(row, {}, per_column)
        for row in rows
        if row[0] in asked and row[0] != ROWS_KEY
    }
    profiles = []
    for key, (name, f) in asked.items():
        profile = found.get(key)
        measured = (
            profile.model_dump(exclude={"name", "type"})
            if profile is not None
            else {"non_null": 0, "distinct": 0, "values_complete": True, "values": []}
        )
        profiles.append(FieldProfile(name=name, type=_SCALAR_TYPE, path=f.path, **measured))
    return profiles


def number_text(value: str) -> bool:
    """Whether `value` is written as a JSON number is (12, -0.5, 1e3; not 007 nor 1,000)."""
    return _JSON_NUMBER.fullmatch(value) is not None


def numbers_as_text(profile: ColumnProfile) -> bool:
    """Whether a field's values are numbers, measured as a column's shape is (profile.
    dominant: of its listed values, by value and, where all are listed, by row): its
    text that is no number (a placeholder such as `n/a`) is then read as NULL. An empty
    text is no value: the profile counts none (its length is 0).

    Measured (2026-12-05) on the 103 text fields of the JSON columns of 19 sample
    databases, over every row: each field's share of number texts was 0 (92 fields) or 1
    (11), none between, and none held an empty text. The share the profile already
    reads a column's shape by (DOMINANT_SHARE, 0.9) parts them alike, and leaves room for
    a placeholder a real field writes among its numbers."""
    return dominant(profile, number_text)


def measured(
    field: JsonField, profile: ColumnProfile | None, listed: list[str] | None, rows: int = 0
) -> JsonField:
    """`field` known by its profile (None: not profiled, the field as its objects showed
    it): numeric_text where its text holds numbers (numbers_as_text), its values all of them
    when `listed` (knowledge.assemble's listing of the profile: None, not listed), and the
    share of the `rows` its sample read that hold none (0: not known)."""
    if profile is None:
        return field
    known = {
        "numeric_text": field.kind == "text" and numbers_as_text(profile),
        "empty_share": empty_share(profile, rows),
    }
    if listed is None:
        return field.model_copy(update={**known, "values_complete": False})
    return field.model_copy(update={**known, "values_complete": True, "values": listed})
