"""A collection's CSV tables: their rows read as a stream, whether they form groups, and
exact calculations over the values as written, separate from document interpretation.

Nothing here knows a column by its name. Rows form groups when one column repeats as a
record identifier would (RowGroups); a calculation reads a table's rows once, holding
one accumulator a group (aggregate)."""

import codecs
import csv
import io
import re
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import IO

# A table's rows, at most (one past it is not read as a table), and its columns.
MAX_TABLE_ROWS = 1_000_000
MAX_COLUMNS = 256
# Groups one calculation may make.
MAX_GROUPS = 100_000
# Bytes read before a table's encoding is decided (UTF-8, else CP949).
SNIFF_BYTES = 1024**2


class _Prefixed(io.RawIOBase):
    """`head`, then the rest of `body`: what was read to sniff, read again."""

    def __init__(self, head: bytes, body: IO[bytes]) -> None:
        self.head, self.body = head, body

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:  # type: ignore[no-untyped-def,override]
        if self.head:
            n = min(len(buffer), len(self.head))
            buffer[:n] = self.head[:n]
            self.head = self.head[n:]
            return n
        chunk = self.body.read(len(buffer))
        buffer[: len(chunk)] = chunk
        return len(chunk)


def _encoding(head: bytes) -> str:
    for encoding in ("utf-8-sig", "cp949"):
        try:
            codecs.getincrementaldecoder(encoding)().decode(head, final=False)
            return encoding
        except UnicodeDecodeError:
            continue
    raise ValueError("CSV is neither UTF-8 nor CP949 text")


def table_rows(body: IO[bytes]) -> tuple[list[str], Iterator[list[str]]]:
    """A CSV's columns and its rows, read as a stream: a table of any size is never held
    whole. A row without a value for every column, a field past csv's limit, or a row
    past MAX_TABLE_ROWS is a ValueError where it is met."""
    head = body.read(SNIFF_BYTES)
    text = io.TextIOWrapper(
        io.BufferedReader(_Prefixed(head, body)), encoding=_encoding(head), newline=""
    )
    reader = csv.reader(text)
    try:
        columns = next(reader, [])
    except (csv.Error, UnicodeDecodeError) as error:
        raise ValueError(f"Cannot read CSV: {error}") from error
    if (
        not columns
        or len(columns) > MAX_COLUMNS
        or len(set(columns)) != len(columns)
        or not all(c.strip() for c in columns)
    ):
        raise ValueError("CSV requires unique named columns")

    def rows() -> Iterator[list[str]]:
        count = 0
        try:
            for row in reader:
                if not row:
                    continue
                count += 1
                if len(row) != len(columns) or count > MAX_TABLE_ROWS:
                    raise ValueError("CSV row shape or count exceeds its bound")
                yield row
        except (csv.Error, UnicodeDecodeError) as error:
            raise ValueError(f"Cannot read CSV: {error}") from error

    return columns, rows()


# Grouping: rows that are one record's.

# A value that reads as a record identifier: one token of letters, digits and joining
# marks with a digit in it; not a date or a time, nor a number with a fraction.
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:#/-]{0,63}")
_DATE_OR_TIME = re.compile(r"\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}:\d{2}")
_FRACTION = re.compile(r"-?\d+\.\d+")
# Distinct values counted for one column before it is no longer a candidate.
_TRACKED = 200_000


def _identifier(value: str) -> bool:
    return bool(
        _IDENTIFIER.fullmatch(value)
        and any(c.isdigit() for c in value)
        and not _DATE_OR_TIME.search(value)
        and not _FRACTION.fullmatch(value)
    )


@dataclass(frozen=True)
class Grouping:
    """What a table's rows form, and why: the column grouping them, or none."""

    rows: int
    column: str = ""
    groups: int = 0
    smallest: int = 0
    largest: int = 0

    @property
    def reason(self) -> str:
        if not self.column:
            return (
                "Each row stands alone: no column repeats as a record identifier "
                "(filled on every row, two rows or more a value on average, at least "
                "√rows values, none on half the rows)."
            )
        return (
            f"Rows are grouped by '{self.column}': its {self.groups} values repeat "
            f"({self.smallest} to {self.largest} rows each, {self.rows} rows in all) and read "
            "as record identifiers."
        )

    def metadata(self) -> dict[str, str]:
        said = {"rows": str(self.rows), "row_grouping": self.reason}
        if self.column:
            said |= {"grouped_by": self.column, "groups": str(self.groups)}
        return said


class RowGroups:
    """Watches a table's rows go by and says whether they obviously form groups.

    A column groups them when every row has an identifier-like value in it, its values
    repeat (two rows or more each on average), there are many of them (at least the
    square root of the rows: a category of a few values is no record), and no one value
    holds half the rows. Of the columns that do, the one of most values (the finest
    records), the leftmost of those tied: the same table is grouped the same way."""

    def __init__(self, columns: Sequence[str]) -> None:
        self.columns = list(columns)
        self.rows = 0
        self._counts: dict[int, Counter[str]] = {i: Counter() for i in range(len(columns))}

    def add(self, row: Sequence[str]) -> None:
        self.rows += 1
        for i in list(self._counts):
            value = row[i]
            if not _identifier(value):
                del self._counts[i]
                continue
            counts = self._counts[i]
            counts[value] += 1
            if len(counts) > _TRACKED:
                del self._counts[i]

    def grouping(self) -> Grouping:
        rows = self.rows
        best: tuple[int, Counter[str]] | None = None
        for i, counts in sorted(self._counts.items()):
            values = len(counts)
            if (
                rows >= 4
                and values >= 2
                and values * 2 <= rows
                and values * values >= rows
                and max(counts.values()) * 2 < rows
                and (best is None or values > len(best[1]))
            ):
                best = (i, counts)
        if best is None:
            return Grouping(rows=rows)
        i, counts = best
        return Grouping(
            rows=rows,
            column=self.columns[i],
            groups=len(counts),
            smallest=min(counts.values()),
            largest=max(counts.values()),
        )


def row_grouping(columns: Sequence[str], rows: Iterable[Sequence[str]]) -> Grouping:
    groups = RowGroups(columns)
    for row in rows:
        groups.add(row)
    return groups.grouping()


# Calculation.


@dataclass
class _Accumulated:
    rows: int = 0
    numeric: int = 0
    total: Decimal = Decimal(0)
    least: Decimal | None = None
    most: Decimal | None = None


def _number(text: str) -> Decimal:
    if len(text) > 100:
        raise ValueError("Numeric value exceeds supported precision")
    try:
        value = Decimal(text)
    except InvalidOperation as error:
        raise ValueError("The selected column contains non-numeric values") from error
    if not value.is_finite() or abs(value.adjusted()) > 308:
        raise ValueError("The selected column contains non-finite values")
    return value


def aggregate(
    columns: Sequence[str],
    rows: Iterable[Sequence[str]],
    group_by: str,
    operation: str,
    value_column: str,
) -> tuple[list[str], list[dict]]:
    """A count, average, sum, minimum or maximum of a table's rows (in groups of
    `group_by`'s values), read once. A blank value is no number: it is left out, never
    taken as zero, and how many were numbers is said beside the result."""
    if operation not in {"count", "average", "sum", "min", "max"}:
        raise ValueError("Unsupported aggregation")
    if group_by and group_by not in columns:
        raise ValueError("Unknown grouping column")
    if operation != "count" and value_column not in columns:
        raise ValueError("Choose a numeric source column")
    at = list(columns).index(group_by) if group_by else -1
    value_at = list(columns).index(value_column) if operation != "count" else -1
    groups: dict[str, _Accumulated] = {}
    for row in rows:
        key = row[at] if at >= 0 else ""
        found = groups.get(key)
        if found is None:
            if len(groups) >= MAX_GROUPS:
                raise ValueError("The grouping column has too many values")
            found = groups[key] = _Accumulated()
        found.rows += 1
        if value_at < 0:
            continue
        text = row[value_at].strip()
        if not text:
            continue
        value = _number(text)
        found.numeric += 1
        found.total += value
        found.least = value if found.least is None else min(found.least, value)
        found.most = value if found.most is None else max(found.most, value)
    if not groups and not group_by:
        groups[""] = _Accumulated()
    name = "count" if operation == "count" else f"{operation}({value_column})"
    output = []
    for key, found in sorted(groups.items()):
        result: dict = {group_by: key} if group_by else {}
        if operation == "count":
            result[name] = found.rows
        else:
            value = (
                None
                if not found.numeric
                else found.total / found.numeric
                if operation == "average"
                else found.total
                if operation == "sum"
                else found.least
                if operation == "min"
                else found.most
            )
            result[name] = str(value) if value is not None else None
            result["numeric_rows"] = found.numeric
        output.append(result)
    return ([group_by] if group_by else []) + [name] + (
        ["numeric_rows"] if operation != "count" else []
    ), output
