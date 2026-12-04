"""CSV files as tables: detect the format, propose a schema, and build the SQL that turns
an uploaded file into a typed Parquet table through Athena.

Nothing here reads S3 or runs queries; callers pass bytes in and run the SQL out.
"""

import csv
import io
import re
import unicodedata
from collections.abc import Iterable, Mapping
from typing import Literal, get_args

from pydantic import BaseModel, Field, field_validator

from core.analysis.profile import ident, literal

ColumnType = Literal["string", "bigint", "decimal", "double", "boolean", "date", "timestamp"]
NUMBER_TYPES = ("bigint", "decimal", "double")

# Korean spreadsheets are commonly saved as CP949; try it after UTF-8.
ENCODINGS = ("utf-8-sig", "cp949")
DELIMITERS = (",", "\t", ";", "|")
IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]{0,127}$")

_INT = re.compile(r"^[+-]?\d{1,18}$")
_FLOAT = re.compile(r"^[+-]?(\d+\.\d*|\.\d+|\d+)([eE][+-]?\d+)?$")
# A number written out, without an exponent (12.50, -0.5, 7).
_PLAIN = re.compile(r"^[+-]?(\d+\.\d*|\.\d+|\d+)$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2}(\.\d{1,9})?)?$")
_BOOLEAN = {"true", "false"}
# A number written with a leading zero is a code: 04524 as a number is 4524.
_LEADING_ZERO = re.compile(r"^[+-]?0\d")
# Digits a double holds exactly; more are rounded (two ids of 19 digits become one).
_DOUBLE_DIGITS = 15
# Digits a DECIMAL holds (Athena's DECIMAL(38, s)).
DECIMAL_DIGITS = 38
# A number with its thousands grouped by commas, exactly (168,000 · -1,234,567.5), as
# spreadsheets and public data export amounts: read as the number. A comma anywhere else
# (1,2 · 12,34 · 012,345) is no such number, and stays what it was.
_GROUPED = re.compile(r"^[+-]?[1-9]\d{0,2}(,\d{3})+(\.\d+)?$")
_GROUPED_SQL = "^[+-]?[1-9][0-9]{0,2}(,[0-9]{3})+([.][0-9]+)?$"


def groups_thousands(delimiter: str) -> bool:
    """Whether a file's numbers may group thousands by commas: not where ; parts the
    fields (the decimal comma's files, where 1,234 may be one and a fraction)."""
    return delimiter != ";"


def _ungrouped(value: str, grouped: bool) -> str:
    return value.replace(",", "") if grouped and _GROUPED.match(value) else value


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


def _written_digits(value: str) -> int:
    """Digits a decimal needs for a number written out: its whole part's (no leading
    zeros) and every one after the point."""
    whole, _, fraction = value.lstrip("+-").partition(".")
    return len(whole.lstrip("0")) + len(fraction)


def infer_type(values: list[str], *, grouped: bool = True) -> ColumnType:
    """The column's type from its values. Numbers written with their decimals (12.50) are
    a decimal, held as written, so that sums, comparisons and roundings of them are the
    written numbers' (a double holds 0.285 as 0.28499999999999998); one with an exponent
    makes the column a double. A number that type would change is kept as text: a leading
    zero (a zip, a phone number, a store code) or more digits than the type holds (an id
    of 19 digits). With `grouped`, a number with its thousands grouped by commas is read
    as the number (_GROUPED). The decimal's digits are measured on the whole file when it
    is imported (decimal_shape_sql)."""
    present = [_ungrouped(v.strip(), grouped) for v in values if v.strip()]
    if not present:
        return "string"
    numeric = all(_FLOAT.match(v) for v in present)
    if numeric and any(_LEADING_ZERO.match(v) for v in present):
        return "string"
    for pattern, kind in ((_INT, "bigint"), (_DATE, "date"), (_TIMESTAMP, "timestamp")):
        if all(pattern.match(v) for v in present):
            return kind  # type: ignore[return-value]
    # Whole numbers only past bigint are ids (above): kept as written, never a decimal.
    if numeric and all(_PLAIN.match(v) for v in present) and any("." in v for v in present):
        return "string" if any(_written_digits(v) > DECIMAL_DIGITS for v in present) else "decimal"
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
        kind = infer_type(values, grouped=groups_thousands(delimiter))
        columns.append(CsvColumn(name=name, type=kind, source_name=title.strip()))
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


def _number(raw: str, grouped: bool) -> str:
    """A number column's value as cast: its thousands' commas out when it groups them
    exactly (_GROUPED), as it was otherwise (a stray comma does not cast, and is lost)."""
    if not grouped:
        return raw
    # The whole value is the pattern when removing it leaves nothing (as Athena and DuckDB
    # both read it: leading_zero_rows_sql's way).
    exact = f"regexp_replace({raw}, '{_GROUPED_SQL}', '') = ''"
    return f"CASE WHEN {exact} THEN replace({raw}, ',', '') ELSE {raw} END"


# Each decimal column's precision and scale, as its file writes them (decimal_shape_sql).
Decimals = Mapping[str, tuple[int, int]]


def _typed(column: CsvColumn, *, grouped: bool = False, decimals: Decimals | None = None) -> str:
    raw = f"NULLIF(trim({ident(column.name)}), '')"
    if column.type == "string":
        return f"{ident(column.name)} AS {ident(column.name)}"
    if column.type == "boolean":
        return f"TRY_CAST(lower({raw}) AS boolean) AS {ident(column.name)}"
    if column.type == "timestamp":
        return f"TRY_CAST(replace({raw}, 'T', ' ') AS timestamp) AS {ident(column.name)}"
    if column.type == "decimal":
        shape = (decimals or {}).get(column.name)
        if shape is None:
            raise ValueError(f"{column.name}: 소수 컬럼의 자릿수를 재지 않았습니다.")
        kind = f"decimal({shape[0]},{shape[1]})"
        return f"TRY_CAST({_number(raw, grouped)} AS {kind}) AS {ident(column.name)}"
    if column.type in ("bigint", "double"):
        return f"TRY_CAST({_number(raw, grouped)} AS {column.type}) AS {ident(column.name)}"
    return f"TRY_CAST({raw} AS {column.type}) AS {ident(column.name)}"


def decimal_shape_sql(
    database: str, raw_table: str, spec: CsvTableSpec, *, grouped: bool = False
) -> str | None:
    """Per decimal column (by its position i), over the whole file: the most digits a value
    writes before its point (w_i, leading zeros aside) and after it (f_i), and how many
    write an exponent (e_i). The first rows proposed the type; the file's every value is
    held by the DECIMAL made of these (decimal_types)."""
    parts = []
    for i, column in enumerate(spec.columns):
        if column.type != "decimal":
            continue
        raw = _number(f"NULLIF(trim({ident(column.name)}), '')", grouped)
        parts += [
            f"max(length(regexp_extract({raw}, '^[+-]?0*([0-9]*)', 1))) AS w{i}",
            f"max(length(regexp_extract({raw}, '[.]([0-9]*)$', 1))) AS f{i}",
            f"count_if(lower({raw}) LIKE '%e%') AS e{i}",
        ]
    if not parts:
        return None
    return f"SELECT {', '.join(parts)} FROM {ident(database)}.{ident(raw_table)}"


def decimal_types(
    spec: CsvTableSpec, measured: Mapping[str, object]
) -> tuple[CsvTableSpec, dict[str, tuple[int, int]]]:
    """The spec as the file's numbers fit it (decimal_shape_sql's row, by its names), and
    each decimal column's precision and scale. A column a value of which writes an
    exponent is a double; one of more digits than a DECIMAL holds is kept as text."""

    def whole(key: str) -> int:
        value = measured.get(key)
        return int(str(value)) if value not in (None, "") else 0

    decimals: dict[str, tuple[int, int]] = {}
    changed: dict[str, ColumnType] = {}
    for i, column in enumerate(spec.columns):
        if column.type != "decimal":
            continue
        digits, scale = whole(f"w{i}"), whole(f"f{i}")
        if whole(f"e{i}"):
            changed[column.name] = "double"
        elif digits + scale > DECIMAL_DIGITS:
            changed[column.name] = "string"
        else:
            decimals[column.name] = (max(digits + scale, 1), scale)
    return retyped(spec, changed), decimals


def ctas_sql(
    database: str,
    raw_table: str,
    table: str,
    spec: CsvTableSpec,
    location: str,
    *,
    grouped: bool = False,
    decimals: Decimals | None = None,
) -> str:
    select = ", ".join(_typed(c, grouped=grouped, decimals=decimals) for c in spec.columns)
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
        if c.type in NUMBER_TYPES
    ]
    if not checks:
        return None
    return f"SELECT {', '.join(checks)} FROM {ident(database)}.{ident(raw_table)}"


def as_text(spec: CsvTableSpec, names: Iterable[str]) -> CsvTableSpec:
    """The spec with these columns as text."""
    return retyped(spec, dict.fromkeys(names, "string"))


def retyped(spec: CsvTableSpec, types: Mapping[str, ColumnType]) -> CsvTableSpec:
    """The spec with these columns of these types."""
    return spec.model_copy(
        update={
            "columns": [
                c.model_copy(update={"type": types[c.name]}) if c.name in types else c
                for c in spec.columns
            ]
        }
    )


class HeaderChanged(ValueError):
    """A file read again whose columns are not those of the table it became; the message
    is shown to the user."""


def reimported_spec(kept: CsvTableSpec, fresh: CsvTableSpec) -> CsvTableSpec:
    """`kept` (a table imported before) as its file read again today proposes it (`fresh`,
    the file's preview): the same table and column names, in the same order (else
    HeaderChanged), and each column kept as a double a decimal where today's inference
    reads its numbers as written. Every other column keeps the type it has: a person may
    have chosen it, and a text, date or code column read anew as another kind would leave
    the knowledge built on it (its role, joins, codes) wrong. The import measures the
    decimals over the whole file, as it does any (decimal_types)."""
    names = [c.name for c in kept.columns]
    if [c.name for c in fresh.columns] != names:
        raise HeaderChanged(
            f"{kept.table_name}: 파일의 컬럼이 처음 가져온 때와 다릅니다 "
            f"(전에는 {', '.join(names)})."
        )
    proposed = {c.name: c.type for c in fresh.columns}
    return retyped(
        kept,
        {
            c.name: proposed[c.name]
            for c in kept.columns
            if c.type == "double" and proposed[c.name] == "decimal"
        },
    )


def held_type(glue_type: str) -> ColumnType | None:
    """The column type a table's column holds, from the type its catalog declares
    (decimal(12,2) is a decimal); None for one no CSV import writes."""
    kind = glue_type.strip().lower().split("(", 1)[0]
    if kind == "varchar":
        return "string"
    return kind if kind in get_args(ColumnType) else None  # type: ignore[return-value]


def lossy_rows_sql(
    database: str,
    raw_table: str,
    spec: CsvTableSpec,
    *,
    grouped: bool = False,
    decimals: Decimals | None = None,
) -> str | None:
    """Rows where a value was present but did not convert to its column type, or did and
    changed: the schema is proposed from the first rows, and a code with a leading zero
    further down would lose it (007 as a number is 7). With `grouped`, a number whose
    thousands are grouped exactly converts and is not lost; another comma still is."""
    checks = []
    for column in spec.columns:
        if column.type == "string":
            continue
        typed = _typed(column, grouped=grouped, decimals=decimals).rsplit(" AS ", 1)[0]
        raw = f"NULLIF(trim({ident(column.name)}), '')"
        changed = "false"
        if column.type == "bigint":
            written = _number(raw, grouped)
            changed = f"CAST({typed} AS VARCHAR) <> regexp_replace({written}, '^[+]', '')"
        elif column.type in ("decimal", "double"):
            changed = f"regexp_replace({raw}, '^[+-]?0[0-9].*', '') = ''"
        checks.append(
            f"count_if({raw} IS NOT NULL AND ({typed} IS NULL OR {changed})) "
            f"AS {ident(column.name)}"
        )
    if not checks:
        return None
    return f"SELECT {', '.join(checks)} FROM {ident(database)}.{ident(raw_table)}"
