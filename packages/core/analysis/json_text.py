"""Text columns that hold JSON objects, read as their fields.

A CSV upload or a database's text column often writes a record's attributes as one JSON
object per row (`{"autopay": "Yes", "plan": {"tier": "High"}}`). Profiled as text, the
column is one opaque value per row (and a value past profile.MAX_VALUE_LENGTH is not
even listed). Here a sample of its values is read whole (json_sample_sql) and, when most
of them are JSON objects, the column is known by its fields (json_fields): each one's
path from the object's root, the kind of value it holds and a few of its values. A key few
rows hold (the fee of an extra 3 orders in 100 ask for) is in none of a few values chosen by
hash: one more value is read for each key these do not show.

A field's path is its identity: the steps from the object's root (Step), each a key of an
object (its name, a `str`), a position in a list (an `int`, counted from 0 as JSONPath
counts: `[3]` is the fourth value), or a text read as the JSON it holds (AS_JSON: `{"flow":
"{\\"side\\": \\"buy\\"}"}`). Two fields are one only when their steps are: the key "3" is
not the position 3. Which paths a column holds the profile measures, from the objects it
reads whole (json_fields): a list that is a tuple (one length in every sampled row, at
most MAX_POSITIONS) is a record's parts, each position a field of its own (`bands[3]`);
any other list is a collection, known as a field holding a list (kind array) and never as
one value of a row. A text field whose value is a JSON object is read into (`flow->side`).
Reading a list's values as rows of their own (unnesting) is another operation, and no
field does it.

Each field has a name (path_name), what a person, a model and the knowledge's text call it,
written so that two paths never share one: a key after a dot (`plan.tier`), quoted in
brackets when it is empty or holds what a name is written with (`["a.b"]`: `.`, `[`, `]`,
`"` or `->`), a position in brackets (`[3]`), a text read as JSON as `->` (`flow->side`).
`{"a.b": 1, "a": {"b": 2}}` holds the fields `["a.b"]` and `a.b`.

A field is read in SQL by json_extract_scalar over its column (field_sql): a text, a
boolean ('true'/'false') or a number cast to DOUBLE; a list by json_extract. A path
through a text read as JSON reads that text first, and the field from it. NULL wherever a
row holds no such value: a key missing, a position past the list's end, JSON null, an
object or a list where a value is read, a key read of a list or a position of an object, a
text that is no JSON, a number written as text that is none (try_cast). Who may not read
the column reads none of its fields: the SQL names the column, and the firewall checks the
column it names.

Each field's values are then profiled as a column's are (core.analysis.json_values): that
profile says whether its values are all listed, and finds a field of text that holds
numbers (numeric_text), read as a number is.

Knowledge and profiles written before paths held anything but keys read as written: a
path of keys is the same list of names. A field whose path steps beyond keys is written
apart (written_apart, `json_fields_beyond_keys`), where a release reading keys only never
validates it and, the knowledge's, keeps it as it was (knowledge.model.Persisted).
"""

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, model_validator
from sqlglot import exp

from core.sources.catalog import Column, Table
from core.sqltree import column, fragment, render, string

# The rows a sample reads, as many as the columns' own does (profile.SAMPLE_ROWS), and the values
# of each column it returns, chosen by hash: enough to see the fields most rows hold and a few of
# their values.
JSON_SAMPLE_ROWS = 5000
JSON_VALUES_PER_COLUMN = 40
# The values returned beside these, for the keys the sample holds and none of these does: those
# most rows hold first. A key 3 rows in 100 hold is in none of 40 values 3 times in 10.
JSON_RARE_VALUES = 20
# Columns asked per query: each returns at most JSON_VALUES_PER_COLUMN + JSON_RARE_VALUES rows,
# within the rows a query returns (run_query's max_rows, 5,000).
JSON_COLUMNS_PER_QUERY = 80
# A value longer than this is not read: a document, not a record's attributes.
MAX_JSON_LENGTH = 20_000
# A column is JSON when at least this share of its sampled non-null values parse as
# objects, and at least JSON_MIN_OBJECTS do.
JSON_OBJECT_SHARE = 0.8
JSON_MIN_OBJECTS = 2
# How deep a path goes (its keys and positions), how many fields a column keeps (those
# most samples hold), and the values kept of each.
MAX_FIELD_DEPTH = 4
MAX_FIELDS = 80
FIELD_VALUES = 12
FIELD_VALUE_LENGTH = 100
# A list of one length in every sampled row holding one (none empty, two rows or more), at
# most this many values, is a tuple: a record's parts, each read by its position (a point's
# two coordinates, a reading per band). Any other is a collection (tags, a series): the
# value at its first or third position is no attribute of the row, nor one of its fields.
MAX_POSITIONS = 8

_TEXT_TYPES = ("string", "varchar", "char", "text")
# A key JSONPath writes after a dot; any other is bracketed and quoted.
_PLAIN_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# What a field's name is written with (path_name): a key holding any is quoted.
_NAME_SYNTAX = re.compile(r'[.\[\]"]|->')
# A key Trino's JSONPath reads as a position too: JsonExtract's ObjectFieldJsonExtractor
# reads `["3"]` and `[3]` alike, a key of an object and a position of a list, wherever
# Java's Integer.parseInt reads the key (a sign, then decimal digits of any script).
_JAVA_INT = re.compile(r"[+-]?\d+")
_JAVA_INT_MAX = 2**31 - 1
# The key a model's list is written apart under, after its own (written_apart).
BEYOND_KEYS = "_beyond_keys"

FieldKind = Literal["text", "number", "boolean", "array"]


class AsJson(BaseModel):
    """A step into a text that holds JSON: the text parsed, and its JSON read on. Written
    {"parse": "json"}."""

    model_config = ConfigDict(frozen=True)

    parse: Literal["json"] = "json"


AS_JSON = AsJson()
# One step of a field's path (module doc): a key, a position from 0, or a text as JSON.
Step = StrictStr | Annotated[StrictInt, Field(ge=0)] | AsJson


class JsonField(BaseModel):
    """One field of the JSON objects a text column holds."""

    # The steps from the object's root, outermost first: its identity (module doc).
    path: list[Step]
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
    # The share of its table's sampled rows with no value of it, as its profile measured them
    # (profile.empty_share): of an object without it, or of no object. None: not measured.
    empty_share: float | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def _a_path(self) -> JsonField:
        """A path starts at a key of the object; a text read as JSON is read on into."""
        if not self.path or not isinstance(self.path[0], str):
            raise ValueError(f"a field's path starts at a key of its object: {self.path}")
        for at, step in enumerate(self.path):
            after = self.path[at + 1] if at + 1 < len(self.path) else None
            if isinstance(step, AsJson) and (after is None or isinstance(after, AsJson)):
                raise ValueError(f"a text read as JSON is read on into: {self.path}")
        return self

    @property
    def reads_number(self) -> bool:
        """Whether the field is read as a number: one, or a number written as text."""
        return self.kind == "number" or (self.kind == "text" and self.numeric_text)

    @property
    def name(self) -> str:
        return path_name(self.path)

    @property
    def keys(self) -> list[str]:
        """The keys of its path: its positions and texts read as JSON left out."""
        return [s for s in self.path if isinstance(s, str)]


def keys_only(path: Iterable[Any]) -> bool:
    """Whether `path` holds keys only (a path as written: a step not a key is a number or
    a mapping): what a release from before positions reads."""
    return all(isinstance(s, str) for s in path)


def written_path(path: Sequence[Step]) -> list[Any]:
    """`path` as JSON writes it: a key a string, a position a number, AS_JSON a mapping."""
    return [s.model_dump() if isinstance(s, AsJson) else s for s in path]


def path_name(path: Sequence[Step]) -> str:
    """A field's name (module doc). Read back left to right it is one path: a key after
    a dot runs to the next `.`, `[` or `->`, none of which it holds, and a bracket holds
    digits (a position) or a quoted key (as JSON writes it)."""
    written = ""
    for step in path:
        if isinstance(step, AsJson):
            written += "->"
        elif isinstance(step, int):
            written += f"[{step}]"
        elif not step or _NAME_SYNTAX.search(step):
            written += "[" + json.dumps(step, ensure_ascii=False) + "]"
        else:
            written += ("." if written and not written.endswith("->") else "") + step
    return written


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
    the values returned, in the order they are."""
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


def _depth(path: tuple[Step, ...]) -> int:
    """How deep a path goes: its keys and positions (a text read as JSON is no level)."""
    return sum(1 for s in path if not isinstance(s, AsJson))


def _json_object(text: str) -> dict[str, Any] | None:
    """The object a text holds as JSON; None when it holds none."""
    if not text.lstrip().startswith("{"):
        return None
    try:
        parsed = json.loads(text)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def json_fields(non_null: int, opening: int, values: Sequence[str]) -> list[JsonField]:
    """The fields of a column whose sampled non-null values (`non_null` of them,
    `opening` opening an object) are mostly JSON objects; `values` the ones read whole,
    those chosen by hash first (json_sample_sql). Empty when they are not. Those of keys
    only first, then those beyond (positions, texts read as JSON), each in the order the
    objects first show them."""
    read = [_json_object(value) for value in values]
    objects = [parsed for parsed in read if parsed is not None]
    if len(objects) < JSON_MIN_OBJECTS or not non_null:
        return []
    # The share of all its values that are objects, as far as those chosen by hash show: one
    # read for a key they do not hold is no sample of the others.
    chosen = read[:JSON_VALUES_PER_COLUMN]
    parsing = sum(1 for parsed in chosen if parsed is not None) / len(chosen)
    if opening / non_null * parsing < JSON_OBJECT_SHARE:
        return []
    kinds: dict[tuple[Step, ...], set[FieldKind]] = {}
    seen: dict[tuple[Step, ...], int] = {}
    shown: dict[tuple[Step, ...], list[str]] = {}
    # The length of each list's non-empty values, row by row: its positions are fields
    # only when they are one, at most MAX_POSITIONS, in JSON_MIN_OBJECTS rows or more (one
    # row is no convention of the column).
    lengths: dict[tuple[Step, ...], list[int]] = {}

    def walk(value: Any, here: tuple[Step, ...]) -> None:
        if isinstance(value, dict):
            if _depth(here) < MAX_FIELD_DEPTH:
                for key, held in value.items():
                    walk(held, (*here, str(key)))
            return
        kind = _kind(value)
        if kind is None:
            return
        kinds.setdefault(here, set()).add(kind)
        seen[here] = seen.get(here, 0) + 1
        if isinstance(value, list):
            if value:
                lengths.setdefault(here, []).append(len(value))
            if len(value) <= MAX_POSITIONS and _depth(here) < MAX_FIELD_DEPTH:
                for at, held in enumerate(value):
                    walk(held, (*here, at))
            return
        listed = shown.setdefault(here, [])
        text = _scalar(value)
        fits = len(listed) < FIELD_VALUES and len(text) <= FIELD_VALUE_LENGTH
        if fits and text not in listed:
            listed.append(text)
        held_json = _json_object(value) if isinstance(value, str) else None
        if held_json is not None and _depth(here) < MAX_FIELD_DEPTH:
            walk(held_json, (*here, AS_JSON))

    for parsed in objects:
        walk(parsed, ())
    # A list in some rows and a value in others has no one way to be read, nor its
    # positions; the positions of a list that is no tuple are none.
    mixed = {p for p, held in kinds.items() if "array" in held and len(held) > 1}
    tuples = {
        p
        for p, held in lengths.items()
        if len(set(held)) == 1 and held[0] <= MAX_POSITIONS and len(held) >= JSON_MIN_OBJECTS
    }

    def readable(path: tuple[Step, ...]) -> bool:
        if path in mixed:
            return False
        for at, step in enumerate(path):
            if isinstance(step, int) and (path[:at] not in tuples or path[:at] in mixed):
                return False
        return True

    order = {path: i for i, path in enumerate(seen)}
    kept = sorted((p for p in seen if readable(p)), key=lambda p: (-seen[p], order[p]))
    fields = []
    for path in sorted(kept[:MAX_FIELDS], key=lambda p: (not keys_only(p), order[p])):
        held = kinds[path]
        # A field that is a number in some rows and text in others is read as text.
        kind: FieldKind = next(iter(held)) if len(held) == 1 else "text"
        fields.append(
            JsonField(path=list(path), kind=kind, seen=seen[path], values=shown.get(path, []))
        )
    return fields


def json_path(path: Sequence[str | int]) -> str:
    """The JSONPath of keys and positions (`$.a.b[3]`): a key not a plain name bracketed
    and quoted (`$["a b"]`), a position bracketed."""
    parts = ["$"]
    for step in path:
        if isinstance(step, AsJson):
            raise ValueError("a text read as JSON is no JSONPath step: json_read reads it")
        if isinstance(step, int):
            parts.append(f"[{step}]")
        elif _PLAIN_KEY.fullmatch(step):
            parts.append(f".{step}")
        else:
            parts.append("[" + json.dumps(step, ensure_ascii=False) + "]")
    return "".join(parts)


def _segments(path: Sequence[Step]) -> list[list[str | int]]:
    """The path's keys and positions, apart at each text read as JSON."""
    found: list[list[str | int]] = [[]]
    for step in path:
        if isinstance(step, AsJson):
            found.append([])
        else:
            found[-1].append(step)
    return found


def _position_like(key: str) -> bool:
    """Whether Trino's JSONPath reads the key `key` of a list as a position (_JAVA_INT):
    a key of a negative number meets none."""
    return _JAVA_INT.fullmatch(key) is not None and 0 <= int(key) <= _JAVA_INT_MAX


def _guards(text: exp.Expr, segment: Sequence[str | int]) -> list[exp.Expr]:
    """What makes Trino read `segment` of the JSON `text` as typed: a position only of a
    list, and a key it would read as a position (_position_like) only of no list. Each
    asks of the value it steps into (json_array_length: NULL of anything but a list)."""
    found = []
    for at, step in enumerate(segment):
        if isinstance(step, str) and not _position_like(step):
            continue
        held = "IS NOT NULL" if isinstance(step, int) else "IS NULL"
        found.append(
            fragment(
                f"json_array_length(json_extract(:r, :p)) {held}",
                r=text,
                p=string(json_path(segment[:at])),
            )
        )
    return found


def json_read(ref: exp.Expr, path: Sequence[Step], call: str) -> exp.Expr:
    """`path` read from the JSON text `ref` by `call` (json_extract_scalar, or json_extract
    for a list): each text read as JSON read first as the text it is, then its JSON."""
    text = ref
    segments = _segments(path)
    for at, segment in enumerate(segments):
        last = at == len(segments) - 1
        read = fragment(
            f"{call if last else 'json_extract_scalar'}(:r, :p)",
            r=text,
            p=string(json_path(segment)),
        )
        guards = _guards(text, segment)
        text = fragment("CASE WHEN :g THEN :v END", g=exp.and_(*guards), v=read) if guards else read
    return text


def scalar_expr(ref: exp.Expr, field: JsonField) -> exp.Expr:
    """`field` read from the JSON text `ref` as the text json_extract_scalar returns: NULL
    where the text is no JSON, holds no such field, or holds an object or a list there."""
    return json_read(ref, field.path, "json_extract_scalar")


def field_expr(ref: exp.Expr, field: JsonField) -> exp.Expr:
    """`field` read from the JSON text `ref`: a list as JSON, a number or a number written
    as text as a DOUBLE (NULL where a row's is not one), anything else as text."""
    if field.kind == "array":
        return json_read(ref, field.path, "json_extract")
    if field.reads_number:
        return fragment("try_cast(:s AS DOUBLE)", s=scalar_expr(ref, field))
    return scalar_expr(ref, field)


def field_sql(column_name: str, field: JsonField, alias: str | None = None) -> str:
    """The Trino SQL reading `field` of the JSON text in `column_name` (of `alias`)."""
    return render(field_expr(column(alias, column_name), field))


def fields_shown(
    column_name: str,
    fields: Sequence[JsonField],
    alias: str = "t",
    told: Mapping[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """The fields of a JSON column as a catalog shows them to a model writing SQL: each
    one's name (path_name: a position from 0), kind (a number written as text is a number:
    its SQL reads one), a few values, what is told of it (`told`, by name: what its values
    mean) and the SQL reading it (over `alias`)."""
    return [
        {
            "field": f.name,
            "type": "number" if f.reads_number else f.kind,
            **({"values": f.values[:8]} if f.values else {}),
            **(told or {}).get(f.name, {}),
            "sql": field_sql(column_name, f, alias),
        }
        for f in fields
    ]


def _path_of(item: Any) -> Iterable[Any]:
    """The path of a field or a field's profile, as a model or as written."""
    path = item.get("path") if isinstance(item, dict) else getattr(item, "path", None)
    return path if isinstance(path, list) else []


def written_apart(dumped: Any, name: str) -> Any:
    """A model's dump (`dumped`) with the entries of its list `name` whose path steps
    beyond keys (keys_only) under `name` + BEYOND_KEYS, after the rest: what a release
    reading paths of keys only reads past. As dumped when there are none."""
    if not isinstance(dumped, dict) or not isinstance(dumped.get(name), list):
        return dumped
    beyond = [d for d in dumped[name] if not keys_only(_path_of(d))]
    if not beyond:
        return dumped
    written = {k: v for k, v in dumped.items() if k != name}
    if kept := [d for d in dumped[name] if keys_only(_path_of(d))]:
        written[name] = kept
    return {**written, name + BEYOND_KEYS: beyond}


def read_apart(data: Any, name: str) -> Any:
    """A model's input (`data`) with its list `name` whole: the entries written apart
    (written_apart) after the rest, those of keys only first however it came."""
    if not isinstance(data, dict):
        return data
    held = [*(data.get(name) or []), *(data.get(name + BEYOND_KEYS) or [])]
    if not held:
        return data
    read = {k: v for k, v in data.items() if k != name + BEYOND_KEYS}
    read[name] = [
        *(i for i in held if keys_only(_path_of(i))),
        *(i for i in held if not keys_only(_path_of(i))),
    ]
    return read
