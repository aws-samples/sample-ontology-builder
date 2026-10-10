"""Stream JSON records into flat tables; arrays retain their own parent and ordinal.

The writer receives JSON lines keyed by stable physical column names. Human column
names are decided after the whole schema is known, so a late naming collision cannot
change rows already written. No AWS, temporary-file ownership, or HTTP lives here.
"""

import decimal
import gzip
import hashlib
import io
import json
import re
import zlib
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from typing import Any, BinaryIO

import ijson
from pydantic import BaseModel, ConfigDict, Field

from core.sources.csv_files import ColumnType, CsvColumn, CsvTableSpec, safe_identifier
from core.sources.json_types import JsonFormatError, cell, extended

_PURE = ijson.get_backend("python")

ROW_ID = "_record_id"
PARENT_ID = "_parent_id"
POSITION = "_index"
VALUE_KIND = "_value_kind"
SYSTEM = {ROW_ID, PARENT_ID, POSITION, VALUE_KIND}


@dataclass(frozen=True)
class JsonLimits:
    bytes: int = 1024**3
    # A record is built whole before its rows are written: these two bound its memory
    # (2026-10-10: 15 MB of `{},` took 1 GiB RSS in Python objects).
    record_bytes: int = 4 * 1024**2
    record_values: int = 200_000
    output_bytes: int = 2 * 1024**3
    rows: int = 10_000_000
    columns: int = 512
    total_columns: int = 2048
    field_name_bytes: int = 1024
    tables: int = 128
    depth: int = 32


JSON_LIMITS = JsonLimits()
# A column's JSON path as its source name, cut to this: 32 levels of 1 KiB names would
# otherwise go whole into the preview, the manifest and the catalog's description.
SOURCE_NAME_CHARS = 512
# Python refuses an int of more than 4300 digits (sys.int_max_str_digits). Raised inside
# yajl2_c's number callback, that ValueError kills the process (exit 139), so a run of
# digits this long is refused in the bytes, before the parser sees it.
MAX_DIGITS = 4000
_LONG_DIGITS = re.compile(rb"[0-9]{%d}" % MAX_DIGITS)
_LEADING_DIGITS = re.compile(rb"[0-9]*")


class JsonImport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    table_key: str = Field(pattern=r"^t_[0-9a-f]{24}$")
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    manifest_key: str = ""
    # A folder of one upload's prepared data: deleted with all its versions when the file
    # is (AwsCsvWarehouse.delete_prefix), so never empty and never json-prepared/ itself.
    prepared_prefix: str = Field(pattern=r"^json-prepared/[^/]+/(?:[^/]+/)+$")


class JsonTable(BaseModel):
    key: str
    path: list[str]
    parent: str | None = None
    spec: CsvTableSpec
    raw_columns: list[str]
    rows: int
    samples: list[list[str | None]]


class JsonManifest(BaseModel):
    version: int = 1
    records: int
    tables: list[JsonTable]
    bytes_read: int
    bytes_written: int
    data_sha256: str

    def revision(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()


class _Prefix(io.RawIOBase):
    def __init__(self, first: bytes, stream: BinaryIO):
        self.first = first
        self.stream = stream

    def readable(self):
        return True

    def read(self, size=-1):
        if size == 0:
            return b""
        if size < 0:
            size = 65536
        prefix, self.first = self.first[:size], self.first[size:]
        return prefix + self.stream.read(size - len(prefix))

    def readinto(self, buffer):
        data = self.read(len(buffer))
        buffer[: len(data)] = data
        return len(data)


class _Limited(_Prefix):
    def __init__(self, stream: BinaryIO, limits: JsonLimits):
        super().__init__(b"", stream)
        self.limits = limits
        self.total = 0
        self.record = 0
        # The digits the bytes read so far end with: a run goes on across reads.
        self.digits = 0

    def read(self, size=-1):
        data = super().read(min(size, 65536) if size >= 0 else 65536)
        self.total += len(data)
        self.record += len(data)
        if self.total > self.limits.bytes:
            raise JsonFormatError("압축을 해제한 JSON 파일이 크기 상한을 넘었습니다.")
        if self.record > self.limits.record_bytes:
            raise JsonFormatError("JSON 레코드 하나가 크기 상한을 넘었습니다.")
        self._count_digits(data)
        return data

    def _count_digits(self, data: bytes) -> None:
        leading = _LEADING_DIGITS.match(data)
        assert leading is not None  # [0-9]* matches every input
        if self.digits + leading.end() >= MAX_DIGITS or _LONG_DIGITS.search(data):
            # Bytes, not tokens: a run inside a string is refused too.
            raise JsonFormatError(
                f"JSON에 {MAX_DIGITS:,}자리 이상 이어진 숫자열이 있습니다."
                " 문자열 안의 숫자열도 이 상한에 걸립니다."
            )
        if leading.end() == len(data):
            self.digits += len(data)
        else:
            self.digits = len(data) - len(data.rstrip(b"0123456789"))


def is_json(name: str, first: bytes) -> bool:
    """Whether the file upload prepares a file as JSON: by its name, gzip, or its first
    bytes parsing as JSON (a CSV whose header begins `[Date],` does not)."""
    return (
        name.lower().endswith((".json", ".jsonl", ".ndjson", ".gz"))
        or first.startswith(b"\x1f\x8b")
        or parses_as_json(first)
    )


SNIFF_BYTES = 65536


def parses_as_json(first: bytes) -> bool:
    """Whether a file's first bytes (gzip's, decompressed) are an object, an array or JSON
    lines as far as they go. Parsed in pure Python: a sample's oddities cannot crash it."""
    sample = first[:SNIFF_BYTES]
    if sample.startswith(b"\x1f\x8b"):
        try:
            sample = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(sample, SNIFF_BYTES)
        except zlib.error:
            return False
    sample = sample.removeprefix(b"\xef\xbb\xbf")
    if not sample.lstrip().startswith((b"{", b"[")):
        return False
    try:
        sample.decode("utf-8")
    except UnicodeDecodeError as error:
        if error.start < len(sample) - 3:
            return False  # not UTF-8, so not JSON
        sample = sample[: error.start]  # a character cut by the sample's end
    try:
        for _ in _PURE.basic_parse(io.BytesIO(sample), multiple_values=True):
            pass
    except ijson.IncompleteJSONError:
        return True  # JSON as far as the sample goes
    except ijson.JSONError:
        return False
    return True


def _bounded(
    events: Iterator[tuple[str, Any]], limits: JsonLimits, level: int
) -> Iterator[tuple[str, Any]]:
    """The parser's events, refused at the first that crosses a record's depth, value
    count, field name or duplicate field: before the record is built in memory. A record
    starts at nesting `level` (1 inside a top-level array, 0 for JSON Lines)."""
    depth = values = 0
    # The field names seen in each open object (None for an array), innermost last.
    open_keys: list[set[str] | None] = []
    for event in events:
        kind = event[0]
        if kind == "map_key":
            key = event[1]
            if len(key.encode("utf-8")) > limits.field_name_bytes:
                raise JsonFormatError("JSON 필드 이름이 길이 상한을 넘었습니다.")
            seen = open_keys[-1]
            assert seen is not None  # the parser gives a key inside an object alone
            if key in seen:
                raise JsonFormatError("같은 JSON 객체에 중복된 필드 이름이 있습니다.")
            seen.add(key)
        elif kind in ("end_map", "end_array"):
            depth -= 1
            open_keys.pop()
        else:
            if depth == level:
                values = 0  # a new record
            if depth >= level:
                values += 1
                if values > limits.record_values:
                    raise JsonFormatError("JSON 레코드 하나의 값 개수가 상한을 넘었습니다.")
            if kind in ("start_map", "start_array"):
                depth += 1
                # The record itself is depth 0, as the rows' walk counts it.
                if depth - level - 1 > limits.depth:
                    raise JsonFormatError("JSON 중첩 깊이가 상한을 넘었습니다.")
                open_keys.append(set() if kind == "start_map" else None)
        yield event


def _values_at(events: Iterator[tuple[str, Any]], level: int) -> Iterator[Any]:
    """The values at nesting `level` of basic_parse's events, each built whole."""
    depth = 0
    builder: ijson.ObjectBuilder | None = None
    for kind, value in events:
        opens, closes = kind in ("start_map", "start_array"), kind in ("end_map", "end_array")
        if builder is None and depth == level and not closes:
            if not opens:
                yield value  # a scalar record, refused by the caller
                continue
            builder = ijson.ObjectBuilder()
        if builder is not None:
            builder.event(kind, value)
        depth += opens - closes
        if builder is not None and depth == level:
            yield builder.value
            builder = None


def _records(stream: BinaryIO, limits: JsonLimits) -> tuple[Iterator[Any], _Limited]:
    raw = io.BufferedReader(_Prefix(b"", stream))
    prefix = raw.peek(2)[:2]
    decoded = gzip.GzipFile(fileobj=raw) if prefix == b"\x1f\x8b" else raw
    limited = _Limited(decoded, limits)
    beginning = limited.read(3)
    if beginning == b"\xef\xbb\xbf":
        beginning = b""
    while not beginning.strip():
        next_byte = limited.read(1)
        if not next_byte:
            raise JsonFormatError("JSON 파일이 비어 있습니다.")
        beginning += next_byte
        if len(beginning) > 65536:
            raise JsonFormatError("JSON 레코드 앞의 공백이 너무 깁니다.")
    array = beginning.lstrip().startswith(b"[")
    reader = _Prefix(beginning, limited)
    # basic_parse: parse's events carry their path, a string as long as the nesting, made
    # for a whole read before any is bounded (64 KB of `[` took 5 GB, 2026-10-10).
    level = 1 if array else 0
    events = _bounded(ijson.basic_parse(reader, multiple_values=not array), limits, level)
    items = _values_at(events, level)

    def records():
        try:
            for record in items:
                limited.record = 0
                if not isinstance(record, dict):
                    raise JsonFormatError("JSON의 각 레코드는 객체여야 합니다.")
                yield record
        except JsonFormatError:
            raise
        except (
            ijson.JSONError,
            UnicodeError,
            EOFError,
            OSError,
            ValueError,
            OverflowError,
            # A number Decimal cannot hold (1e999999999999999999999): the parser's own.
            decimal.DecimalException,
        ):
            raise JsonFormatError(
                "JSON 또는 gzip을 끝까지 읽지 못했습니다. 파일 형식을 확인해 주세요."
            ) from None

    return records(), limited


@lru_cache(maxsize=8192)
def _digest(path: tuple[str, ...]) -> str:
    return hashlib.sha256(json.dumps(path, ensure_ascii=False).encode()).hexdigest()[:24]


def _raw(path: tuple[str, ...]) -> str:
    return "c_" + _digest(path)


def _record_key(value: str) -> str:
    # Compact deterministic keys. The prefix keeps an all-digit hash from being
    # mistaken for a numeric business identifier during relationship analysis.
    return "j" + hashlib.blake2b(value.encode(), digest_size=16).hexdigest()


@dataclass
class _Column:
    path: tuple[str, ...]
    kinds: set[ColumnType] = field(default_factory=set)
    double_safe: bool = True

    def observe(self, kind: ColumnType, value: str | None, safe: bool) -> None:
        if value is not None:
            self.kinds.add(kind)
            self.double_safe &= safe

    def kind(self) -> ColumnType:
        if self.kinds == {"bigint", "double"} and self.double_safe:
            return "double"
        return next(iter(self.kinds)) if len(self.kinds) == 1 else "string"


@dataclass
class _Table:
    path: tuple[str, ...]
    parent: str | None
    columns: dict[str, _Column] = field(default_factory=dict)
    rows: int = 0
    samples: list[dict[str, str | None]] = field(default_factory=list)

    @property
    def key(self) -> str:
        return "t_" + _digest(self.path)


def prepare_json(
    stream: BinaryIO,
    file_name: str,
    namespace: str,
    write: Callable[[str, bytes], None],
    *,
    limits: JsonLimits = JSON_LIMITS,
) -> JsonManifest:
    """Read the whole file. `write(table_key, line)` stages data outside this pure layer."""
    tables: dict[tuple[str, ...], _Table] = {}
    rows = written = 0
    digest = hashlib.sha256()

    def table(path: tuple[str, ...], parent: str | None) -> _Table:
        if path not in tables:
            if len(tables) >= limits.tables:
                raise JsonFormatError("JSON에서 생성되는 테이블 수가 상한을 넘었습니다.")
            tables[path] = _Table(path, parent)
        return tables[path]

    def scalar(t: _Table, row: dict, path: tuple[str, ...], value: Any) -> None:
        raw = _raw(path)
        if raw not in t.columns:
            if len(t.columns) >= limits.columns - (4 if t.parent else 1):
                raise JsonFormatError("JSON 테이블의 컬럼 수가 상한을 넘었습니다.")
            if sum(len(other.columns) for other in tables.values()) >= limits.total_columns:
                raise JsonFormatError("JSON 파일의 전체 컬럼 수가 상한을 넘었습니다.")
            t.columns[raw] = _Column(path)
        text, kind, safe = cell(value)
        t.columns[raw].observe(kind, text, safe)
        row[raw] = text

    def walk(t: _Table, row: dict, path: tuple[str, ...], value: Any, depth: int) -> None:
        if depth > limits.depth:
            raise JsonFormatError("JSON 중첩 깊이가 상한을 넘었습니다.")
        value = extended(value)
        if isinstance(value, dict):
            if not value:
                # Keep an empty object's existence instead of dropping its field.
                scalar(t, row, (*path, "[empty-object]"), True)
            for key, inner in value.items():
                walk(t, row, (*path, "k:" + key), inner, depth + 1)
        elif isinstance(value, list):
            child_path = (*t.path, *path, "[]")
            child = table(child_path, t.key)
            scalar(t, row, (*path, "[length]"), len(value))
            for index, inner in enumerate(value):
                child_id = _record_key(f"{row[ROW_ID]}:{child.key}:{index}")
                emit(child, inner, child_id, row[ROW_ID], index, depth + 1)
        else:
            scalar(t, row, path, value)

    def emit(
        t: _Table, value: Any, row_id: str, parent: str | None, index: int, depth: int
    ) -> None:
        nonlocal rows, written
        rows += 1
        if rows > limits.rows:
            raise JsonFormatError("JSON에서 생성되는 행 수가 상한을 넘었습니다.")
        row: dict[str, str | None] = {ROW_ID: row_id}
        if parent is not None:
            row[PARENT_ID], row[POSITION] = parent, str(index)
        value = extended(value)
        if parent is not None:
            row[VALUE_KIND] = (
                "null"
                if value is None
                else "object"
                if isinstance(value, dict)
                else "array"
                if isinstance(value, list)
                else "string"
                if isinstance(value, str)
                else "boolean"
                if isinstance(value, bool)
                else "timestamp"
                if isinstance(value, datetime)
                else "number"
            )
        if isinstance(value, dict):
            for key, inner in value.items():
                walk(t, row, ("k:" + key,), inner, depth + 1)
        else:
            walk(t, row, ("k:value",), value, depth + 1)
        data = (json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n").encode()
        digest.update(t.key.encode())
        digest.update(data)
        written += len(data)
        if written > limits.output_bytes:
            raise JsonFormatError("변환된 JSON 데이터가 임시 저장 상한을 넘었습니다.")
        write(t.key, data)
        t.rows += 1
        if len(t.samples) < 3:
            t.samples.append({k: v[:160] if isinstance(v, str) else v for k, v in row.items()})

    root = table((), None)
    count = 0
    try:
        records, reader = _records(stream, limits)
        for count, record in enumerate(records, 1):
            row_id = _record_key(f"{namespace}:{count}")
            emit(root, record, row_id, None, count - 1, 0)
    except RecursionError:
        raise JsonFormatError("JSON 중첩 깊이가 상한을 넘었습니다.") from None
    except OSError, EOFError:
        raise JsonFormatError("gzip 파일을 끝까지 읽지 못했습니다.") from None
    if not count:
        raise JsonFormatError("JSON 배열에 레코드가 없습니다.")
    stem = file_name.rsplit("/", 1)[-1]
    for suffix in (".gz", ".jsonl", ".ndjson", ".json"):
        if stem.lower().endswith(suffix):
            stem = stem[: -len(suffix)]
    result = []
    names = set()
    for t in tables.values():
        base = safe_identifier(
            "_".join([stem, *(p.removeprefix("k:") for p in t.path if p != "[]")]), "table"
        )
        name = base if base not in names else base[:100] + "_" + t.key[2:14]
        names.add(name)
        specs = [CsvColumn(name=ROW_ID, type="string", source_name="JSON record key")]
        raw_columns = [ROW_ID]
        if t.parent is not None:
            specs += [
                CsvColumn(name=PARENT_ID, type="string", source_name="Parent JSON record key"),
                CsvColumn(name=POSITION, type="bigint", source_name="Array position (zero based)"),
                CsvColumn(name=VALUE_KIND, type="string", source_name="JSON array element type"),
            ]
            raw_columns += [PARENT_ID, POSITION, VALUE_KIND]
        assigned = set(SYSTEM)
        for raw, column in sorted(t.columns.items(), key=lambda entry: entry[1].path):
            path = column.path
            shown = [
                p.removeprefix("k:")
                if p.startswith("k:")
                else "count"
                if p == "[length]"
                else "empty_object"
                for p in path
            ]
            candidate = safe_identifier("_".join(shown), "column")
            if candidate in assigned:
                candidate = candidate[:100] + "_" + raw[2:14]
            assigned.add(candidate)
            origin = json.dumps([p[2:] for p in path if p.startswith("k:")], ensure_ascii=False)
            if path[-1] == "[length]":
                origin += " (array length)"
            elif path[-1] == "[empty-object]":
                origin += " (empty object)"
            specs.append(
                CsvColumn(
                    name=candidate, type=column.kind(), source_name=origin[:SOURCE_NAME_CHARS]
                )
            )
            raw_columns.append(raw)
        result.append(
            JsonTable(
                key=t.key,
                path=list(t.path),
                parent=t.parent,
                spec=CsvTableSpec(table_name=name, columns=specs),
                raw_columns=raw_columns,
                rows=t.rows,
                samples=[[sample.get(raw) for raw in raw_columns] for sample in t.samples],
            )
        )
    return JsonManifest(
        records=count,
        tables=result,
        bytes_read=reader.total,
        bytes_written=written,
        data_sha256=digest.hexdigest(),
    )
