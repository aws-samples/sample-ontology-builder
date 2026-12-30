"""A result's values as the cells of a CSV file a person opens in a spreadsheet.

The screen writes the rows it holds into a CSV of its own (apps/web src/lib/answer-columns.ts,
csvCell). The whole of a cut answer is written here instead, and has to be the same file, longer.
The two are held to one list of cases (core/tests/csv_cells.json)."""

import math
import re
from collections.abc import Sequence

# Without it Excel reads the file in the machine's own encoding, and Korean as noise.
BOM = "\ufeff"

# An engine's types whose values are numbers: Trino's, and XML Schema's (Ontop's).
_NUMBERS = re.compile(
    r"^(?:tinyint|smallint|integer|int|bigint|real|double|float|decimal|numeric)\b"
    r"|[#:](?:integer|int|long|short|byte|decimal|double|float"
    r"|(?:non)?(?:negative|positive)integer|unsigned(?:int|long|short|byte))$",
    re.I | re.A,
)
_NUMBER = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?", re.I | re.A)
# What a spreadsheet runs as a formula when it opens the file.
_FORMULA = ("=", "+", "-", "@", "\t", "\r")
_QUOTED = re.compile(r'[",\n\r]')


def holds_numbers(kind: str) -> bool:
    """Whether the engine's type of a column says that its values are numbers."""
    return _NUMBERS.search(kind.strip()) is not None


def _is_number(text: str) -> bool:
    return _NUMBER.fullmatch(text.strip()) is not None and math.isfinite(float(text))


def cell(value: str | None, numbers: bool) -> str:
    """One value as a cell: every digit as the engine wrote it. A value that starts like a
    formula is kept as words behind an apostrophe, but for a number in a column of numbers."""
    text = value or ""
    if text.startswith(_FORMULA) and not (numbers and _is_number(text)):
        text = f"'{text}"
    if _QUOTED.search(text):
        return '"' + text.replace('"', '""') + '"'
    return text


def line(values: Sequence[str | None], numbers: Sequence[bool]) -> str:
    """A row's cells, without the end of its line."""
    return ",".join(cell(v, n) for v, n in zip(values, numbers, strict=True))
