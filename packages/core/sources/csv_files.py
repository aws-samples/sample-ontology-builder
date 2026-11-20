"""CSV files as tables: detect the format, propose a schema, and build the SQL that turns
an uploaded file into a typed Parquet table through Athena.

Nothing here reads S3 or runs queries; callers pass bytes in and run the SQL out.
"""

import csv
import io
import re
import unicodedata
from collections.abc import Iterable
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from core.analysis.profile import ident, literal

ColumnType = Literal["string", "bigint", "double", "boolean", "date", "timestamp"]

# Korean spreadsheets are commonly saved as CP949; try it after UTF-8.
ENCODINGS = ("utf-8-sig", "cp949")
DELIMITERS = (",", "\t", ";", "|")
IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]{0,127}$")

_INT = re.compile(r"^[+-]?\d{1,18}$")
_FLOAT = re.compile(r"^[+-]?(\d+\.\d*|\.\d+|\d+)([eE][+-]?\d+)?$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2}(\.\d{1,9})?)?$")
_BOOLEAN = {"true", "false"}
# A number written with a leading zero is a code: 04524 as a number is 4524.
_LEADING_ZERO = re.compile(r"^[+-]?0\d")
# Digits a double holds exactly; more are rounded (two ids of 19 digits become one).
_DOUBLE_DIGITS = 15


class CsvFormatError(ValueError):
    """The file cannot be read as a CSV table; the message is shown to the user."""


class CsvColumn(BaseModel):
    name: str
    type: ColumnType
    # The header as written in the file, kept as the column description.
    source_name: str = ""

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        if not IDENTIFIER.match(value):
            raise ValueError(f"컬럼 이름 {value!r}은 영문 소문자·숫자·밑줄만 쓸 수 있습니다.")
        return value


class CsvTableSpec(BaseModel):
    table_name: str
    columns: list[CsvColumn] = Field(min_length=1)

    @field_validator("table_name")
    @classmethod
    def _table(cls, value: str) -> str:
        if not IDENTIFIER.match(value):
            raise ValueError(f"테이블 이름 {value!r}은 영문 소문자·숫자·밑줄만 쓸 수 있습니다.")
        return value

    @field_validator("columns")
    @classmethod
    def _unique(cls, columns: list[CsvColumn]) -> list[CsvColumn]:
        names = [c.name for c in columns]
        if len(set(names)) != len(names):
            raise ValueError("컬럼 이름이 겹칩니다.")
        return columns


class CsvPreview(BaseModel):
    encoding: str
    delimiter: str
    spec: CsvTableSpec
    rows: list[list[str]]


def safe_identifier(text: str, fallback: str) -> str:
    """ASCII snake case for Glue; non-ASCII headers fall back to a positional name."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    name = re.sub(r"[^a-z0-9]+", "_", ascii_text.lower()).strip("_")
    if not name:
        return fallback
    if name[0].isdigit():
        name = f"_{name}"
    return name[:128]


def decode(sample: bytes) -> tuple[str, str]:
    for encoding in ENCODINGS:
        try:
            return sample.decode(encoding), encoding
        except UnicodeDecodeError as error:
            # A multibyte character cut at the end of the sample is not a wrong encoding.
            if error.start >= len(sample) - 3:
                return sample[: error.start].decode(encoding), encoding
    raise CsvFormatError("UTF-8 또는 CP949로 읽을 수 없는 파일입니다.")


def _delimiter(text: str) -> str:
    try:
        return csv.Sniffer().sniff(text[:20_000], delimiters="".join(DELIMITERS)).delimiter
    except csv.Error:
        first = text.splitlines()[0] if text else ""
        return max(DELIMITERS, key=first.count)


def _digits(value: str) -> int:
    """Significant digits of a number as written."""
    mantissa = re.split(r"[eE]", value)[0]
    return len(mantissa.replace("+", "").replace("-", "").replace(".", "").lstrip("0"))


def infer_type(values: list[str]) -> ColumnType:
    """The column's type from its values. A number that type would change is kept as
    text: a leading zero (a zip, a phone number, a store code) or more digits than the
    type holds (an id of 19 digits)."""
    present = [v.strip() for v in values if v.strip()]
    if not present:
        return "string"
    numeric = all(_FLOAT.match(v) for v in present)
    if numeric and any(_LEADING_ZERO.match(v) for v in present):
        return "string"
    for pattern, kind in ((_INT, "bigint"), (_DATE, "date"), (_TIMESTAMP, "timestamp")):
        if all(pattern.match(v) for v in present):
            return kind  # type: ignore[return-value]
    if numeric:
        return "string" if any(_digits(v) > _DOUBLE_DIGITS for v in present) else "double"
    if all(v.lower() in _BOOLEAN for v in present):
        return "boolean"
    return "string"


def preview(sample: bytes, file_name: str, sample_rows: int = 200) -> CsvPreview:
    """Propose a table from the first bytes of a file. Its cut-off last line is dropped."""
    text, encoding = decode(sample)
    delimiter = _delimiter(text)
    lines = text.splitlines()
    if len(lines) > 1:
        lines = lines[:-1]
    reader = csv.reader(io.StringIO("\n".join(lines)), delimiter=delimiter)
    rows = [row for row in reader if any(cell.strip() for cell in row)]
    if not rows:
        raise CsvFormatError("비어 있는 파일입니다.")
    header, body = rows[0], rows[1 : sample_rows + 1]
    columns: list[CsvColumn] = []
    used: set[str] = set()
    for index, title in enumerate(header):
        name = safe_identifier(title, f"col_{index + 1}")
        while name in used:
            name = f"{name}_{index + 1}"
        used.add(name)
        values = [row[index] if index < len(row) else "" for row in body]
        columns.append(CsvColumn(name=name, type=infer_type(values), source_name=title.strip()))
    stem = file_name.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    return CsvPreview(
        encoding=encoding,
        delimiter=delimiter,
        spec=CsvTableSpec(table_name=safe_identifier(stem, "table"), columns=columns),
        rows=body[:5],
    )


def _escape_char(delimiter: str) -> str:
    return {"\t": "\\t"}.get(delimiter, delimiter)


def raw_table_ddl(
    database: str, raw_table: str, spec: CsvTableSpec, location: str, delimiter: str
) -> str:
    """An external table over the UTF-8 file with every column as text."""
    columns = ", ".join(f"{ident(c.name)} string" for c in spec.columns).replace('"', "`")
    return (
        f"CREATE EXTERNAL TABLE `{database}`.`{raw_table}` ({columns}) "
        "ROW FORMAT SERDE 'org.apache.hadoop.hive.serde2.OpenCSVSerde' "
        f"WITH SERDEPROPERTIES ('separatorChar' = '{_escape_char(delimiter)}', "
        "'quoteChar' = '\"', 'escapeChar' = '\\\\') "
        f"STORED AS TEXTFILE LOCATION {literal(location)} "
        "TBLPROPERTIES ('skip.header.line.count' = '1')"
    )


def _typed(column: CsvColumn) -> str:
    raw = f"NULLIF(trim({ident(column.name)}), '')"
    if column.type == "string":
        return f"{ident(column.name)} AS {ident(column.name)}"
    if column.type == "boolean":
        return f"TRY_CAST(lower({raw}) AS boolean) AS {ident(column.name)}"
    if column.type == "timestamp":
        return f"TRY_CAST(replace({raw}, 'T', ' ') AS timestamp) AS {ident(column.name)}"
    return f"TRY_CAST({raw} AS {column.type}) AS {ident(column.name)}"


def ctas_sql(database: str, raw_table: str, table: str, spec: CsvTableSpec, location: str) -> str:
    select = ", ".join(_typed(c) for c in spec.columns)
    return (
        f"CREATE TABLE {ident(database)}.{ident(table)} "
        f"WITH (format = 'PARQUET', write_compression = 'SNAPPY', "
        f"external_location = {literal(location)}) "
        f"AS SELECT {select} FROM {ident(database)}.{ident(raw_table)}"
    )


def leading_zero_rows_sql(database: str, raw_table: str, spec: CsvTableSpec) -> str | None:
    """Per number column, the present values written with a leading zero (07822). Such a
    value is a code, not a number, wherever it is in the file: infer_type keeps it as text
    when the first rows show it, and a column whose every lost row is one (lossy_rows_sql)
    is imported as text when it shows only further down."""
    checks = [
        f"count_if(regexp_replace(NULLIF(trim({ident(c.name)}), ''), '^[+-]?0[0-9].*', '') = '') "
        f"AS {ident(c.name)}"
        for c in spec.columns
        if c.type in ("bigint", "double")
    ]
    if not checks:
        return None
    return f"SELECT {', '.join(checks)} FROM {ident(database)}.{ident(raw_table)}"


def as_text(spec: CsvTableSpec, names: Iterable[str]) -> CsvTableSpec:
    """The spec with these columns as text."""
    text = set(names)
    return spec.model_copy(
        update={
            "columns": [
                c.model_copy(update={"type": "string"}) if c.name in text else c
                for c in spec.columns
            ]
        }
    )


def lossy_rows_sql(database: str, raw_table: str, spec: CsvTableSpec) -> str | None:
    """Rows where a value was present but did not convert to its column type, or did and
    changed: the schema is proposed from the first rows, and a code with a leading zero
    further down would lose it (007 as a number is 7)."""
    checks = []
    for column in spec.columns:
        if column.type == "string":
            continue
        typed = _typed(column).rsplit(" AS ", 1)[0]
        raw = f"NULLIF(trim({ident(column.name)}), '')"
        changed = "false"
        if column.type == "bigint":
            changed = f"CAST({typed} AS VARCHAR) <> regexp_replace({raw}, '^[+]', '')"
        elif column.type == "double":
            changed = f"regexp_replace({raw}, '^[+-]?0[0-9].*', '') = ''"
        checks.append(
            f"count_if({raw} IS NOT NULL AND ({typed} IS NULL OR {changed})) "
            f"AS {ident(column.name)}"
        )
    if not checks:
        return None
    return f"SELECT {', '.join(checks)} FROM {ident(database)}.{ident(raw_table)}"
