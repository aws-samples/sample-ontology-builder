"""What each column of a sheet's header row holds, as a model reads it.

A workbook a person writes (a data dictionary, a code table, a list of codes by product
or period) names its columns in its own words and language: "컬럼명", "Field Name",
"物理名". Which column holds a table's name, a field's path, a code or what the code means
is read by a model from the header row and a few values under it (`read_header_roles`),
never by matching the header's words against lists of names. Code holds the reading to
the sheet: the row is one it was shown, each column is in that row and not empty, one
column per role, and a value a column's reading names (a mark meaning "no", the words
introducing a screen label) is among that column's values (`checked`).

Readers of the sheet take the reading (`HeaderRoles`) as given: core.source_context.
schema_sheet (a dictionary's declarations, a code table's entries), core.project_graph.
structure (a code table's values in the graph). The document pipeline reads it once per
analysis version and keeps it beside the analysis (application.documents.document_store
header_roles_key), so every later reader reads the same header as the analysis did.
"""

import io
import json
import logging
import unicodedata
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Literal, get_args
from zipfile import BadZipFile, ZipFile

from pydantic import BaseModel, Field, ValidationError

from core.bedrock import READING_ANSWER_TOKENS
from core.prompts import text
from core.untrusted import BLOCK

RUNS_AS = {"bedrock_header_roles": ("api", "worker")}

PROMPT_VERSION = "documents-headers-1"

HeaderRole = Literal[
    # What a table or a collection is: its group, service, database, physical name, and
    # the name a person calls it by.
    "group",
    "service",
    "database",
    "collection",
    "collection_label",
    # A field of it: a path into a document's nested fields, or a column's literal name;
    # a physical name beside a logical one, the name a person calls it by, its type, what
    # it means, a key or relationship note, primary-key and partition marks, an example.
    "path",
    "column",
    "physical",
    "label",
    "type",
    "description",
    "key",
    "primary_key",
    "partition",
    "example",
    # A business term and its other names.
    "term",
    "synonyms",
    # A code table: the code, what it means, its category, the label a screen shows for
    # it, the group of codes it belongs to.
    "code",
    "meaning",
    "category",
    "display",
    "code_set",
    # What a code's scope is beside its field: a version, a product, a period, an issuer.
    "version",
    "product",
    "period",
    "issuer",
    # A row's own number.
    "row_number",
]
ROLES: tuple[str, ...] = get_args(HeaderRole)
# Roles whose column holds marks (Y / N): what marks "no" is read with it.
MARK_ROLES = frozenset({"primary_key", "partition"})
# Roles whose cells may hold a screen label inside a meaning: "성공 (화면 표시 완료)".
DISPLAY_IN_ROLES = frozenset({"meaning", "category"})

# Candidate rows a sheet gives at most, and a workbook; one call reads a batch of them.
MOST_PER_SHEET = 40
MOST_CANDIDATES = 400
BATCH = 40
CALLS_AT_ONCE = 4
# Of each column under a candidate: the distinct values shown to the model, and kept to
# check a reading against.
SAMPLES = 8
SAMPLE_CHARS = 60
KEPT_VALUES = 2_000
# Bounds of the workbook read for candidates (as the spreadsheet reader's).
MAX_ROWS = 50_000
MAX_COLUMNS = 256
UNPACKED_BYTES = 128 * 1024**2

log = logging.getLogger(__name__)


def prompt() -> str:
    return text("documents/headers/system")


def _plain(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).split()).casefold()


class HeaderColumn(BaseModel):
    column: int = Field(ge=0, description="The column's index in the row, from 0")
    role: HeaderRole
    unmarked: list[str] = Field(
        default=[],
        max_length=8,
        description=(
            "Only for primary_key and partition: the values of this column, copied from "
            "its samples, that mark a row as NOT a key or partition (N, No, 없음, 0)"
        ),
    )
    display_marker: str = Field(
        default="",
        max_length=40,
        description=(
            "Only for meaning and category: the words, copied from a sample, that introduce "
            "a screen label written inside the cell (in '성공 (화면 표시 완료)': 화면 표시); "
            "empty when no sample holds one"
        ),
    )


class AnsweredRow(BaseModel):
    sheet: str
    row: int = Field(ge=1, description="The row's number in its sheet, from 1")
    header: bool = Field(description="Whether the row names the columns of the rows under it")
    columns: list[HeaderColumn] = Field(default=[], max_length=MAX_COLUMNS)


class HeaderAnswer(BaseModel):
    rows: list[AnsweredRow] = Field(default=[], max_length=BATCH * 2)


class HeaderRow(BaseModel):
    """A header row as kept: its columns' roles, and its cells as read (to find the same
    header written again lower down)."""

    sheet: str
    row: int
    columns: list[HeaderColumn] = []
    cells: list[str] = []


class HeaderRoles(BaseModel):
    """A workbook's header rows, each with the role of its columns."""

    reader: str = ""
    rows: list[HeaderRow] = []

    def of(self, sheet: str, row: int, values: list[str] | None = None) -> HeaderRow | None:
        """The header at `row` of `sheet`; or, given the row's values, the header of that
        sheet written with exactly those words (a table's header repeated lower down)."""
        for found in self.rows:
            if found.sheet == sheet and found.row == row:
                return found
        if values is None:
            return None
        written = [_plain(v) for v in values]
        while written and not written[-1]:
            written.pop()
        for found in self.rows:
            cells = [_plain(v) for v in found.cells]
            while cells and not cells[-1]:
                cells.pop()
            if found.sheet == sheet and cells and cells == written:
                return found
        return None

    def roles(self, sheet: str, row: int, values: list[str] | None = None) -> dict[str, int]:
        found = self.of(sheet, row, values)
        return {c.role: c.column for c in found.columns} if found else {}


class Candidate(BaseModel):
    """A row that may be a header: what the model is shown of it, and the values of each
    column under it a reading is checked against."""

    sheet: str
    row: int
    cells: list[str]
    samples: dict[int, list[str]] = {}
    values: dict[int, list[str]] = Field(default={}, exclude=True)


def candidates(sheets: Iterable[tuple[str, Iterable[tuple[int, list[str]]]]]) -> list[Candidate]:
    """The rows of each sheet that may be headers, by the sheet's layout only: of each
    block of rows (the sheet's first, and each after an empty row or after a row of one
    cell, a table's title), its first two rows of two or more cells, each with the values
    of its columns under it up to the next."""
    found: list[Candidate] = []
    for title, rows in sheets:
        here: list[Candidate] = []
        # The candidates of the block the rows are in: each row's values are theirs.
        current: list[Candidate] = []
        previous_number, previous_filled = 0, 0
        for number, values in rows:
            filled = sum(1 for v in values if v.strip())
            if not filled:
                continue
            if number - previous_number > 1 or previous_filled == 1 or not previous_number:
                current = []
            for earlier in current:
                for column, value in enumerate(values):
                    value = value.strip()
                    kept = earlier.values.setdefault(column, [])
                    if value and value not in kept and len(kept) < KEPT_VALUES:
                        kept.append(value)
            if filled >= 2 and len(current) < 2 and len(here) < MOST_PER_SHEET:
                current.append(Candidate(sheet=title, row=number, cells=list(values)))
                here.append(current[-1])
            previous_number, previous_filled = number, filled
        found.extend(here)
    for item in found[:MOST_CANDIDATES]:
        for column, kept in item.values.items():
            if column < len(item.cells) and kept:
                # Values holding a bracket first: a screen label written inside a meaning.
                shown = sorted(kept, key=lambda v: not any(c in v for c in "([\uff08\uff3b"))
                item.samples[column] = [v[:SAMPLE_CHARS] for v in shown[:SAMPLES]]
    return found[:MOST_CANDIDATES]


def workbook_candidates(data: bytes) -> list[Candidate]:
    """The candidate header rows of an Excel workbook's sheets (candidates), read by
    value; none of a file that is no workbook or passes the bounds."""
    from openpyxl import load_workbook

    try:
        with ZipFile(io.BytesIO(data)) as archive:
            if sum(item.file_size for item in archive.infolist()) > UNPACKED_BYTES:
                return []
            for entry in archive.infolist():
                if entry.filename.endswith(".xml") and b"<!doctype" in archive.read(entry).lower():
                    return []
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    except BadZipFile, ValueError, OSError, KeyError:
        return []
    try:
        sheets = []
        for sheet in book.worksheets:
            sheet.reset_dimensions()
            rows = []
            for number, raw in enumerate(sheet.iter_rows(values_only=True), 1):
                if number > MAX_ROWS:
                    break
                rows.append(
                    (number, ["" if value is None else str(value) for value in raw[:MAX_COLUMNS]])
                )
            sheets.append((sheet.title, rows))
        return candidates(sheets)
    finally:
        book.close()


def checked(shown: list[Candidate], answer: HeaderAnswer) -> list[HeaderRow]:
    """The answer's header rows held to the rows shown: a row shown, each column in it and
    not empty, one column per role and one role per column; marks and display words
    among the column's values. What does not hold is dropped (a column, or a row with
    no column left)."""
    by_place = {(c.sheet, c.row): c for c in shown}
    kept: list[HeaderRow] = []
    seen: set[tuple[str, int]] = set()
    for row in answer.rows:
        candidate = by_place.get((row.sheet, row.row))
        if candidate is None or not row.header or (row.sheet, row.row) in seen:
            continue
        roles: set[str] = set()
        columns: set[int] = set()
        good = []
        for column in row.columns:
            if (
                column.column >= len(candidate.cells)
                or not candidate.cells[column.column].strip()
                or column.role in roles
                or column.column in columns
            ):
                continue
            values = {_plain(v) for v in candidate.values.get(column.column, [])}
            unmarked = (
                [u for u in column.unmarked if _plain(u) in values]
                if column.role in MARK_ROLES
                else []
            )
            marker = column.display_marker.strip()
            if marker and (
                column.role not in DISPLAY_IN_ROLES or not any(_plain(marker) in v for v in values)
            ):
                marker = ""
            roles.add(column.role)
            columns.add(column.column)
            good.append(column.model_copy(update={"unmarked": unmarked, "display_marker": marker}))
        if good:
            seen.add((row.sheet, row.row))
            kept.append(
                HeaderRow(sheet=row.sheet, row=row.row, columns=good, cells=candidate.cells)
            )
    return kept


Invoke = Callable[[dict[str, Any]], dict[str, Any]]


def bedrock_header_roles(client: Any, model: str) -> Invoke:
    def invoke(body: dict[str, Any]) -> dict[str, Any]:
        return client.converse(
            modelId=model,
            system=[{"text": prompt()}, BLOCK],
            messages=[
                {"role": "user", "content": [{"text": json.dumps(body, ensure_ascii=False)}]}
            ],
            toolConfig={
                "tools": [
                    {
                        "toolSpec": {
                            "name": "record_header_roles",
                            "description": (
                                "Record which rows are headers and their columns' roles."
                            ),
                            "inputSchema": {"json": HeaderAnswer.model_json_schema()},
                        }
                    }
                ],
                "toolChoice": {"tool": {"name": "record_header_roles"}},
            },
            inferenceConfig={"maxTokens": READING_ANSWER_TOKENS},
        )

    return invoke


def _answer(response: dict[str, Any]) -> HeaderAnswer | None:
    for block in response.get("output", {}).get("message", {}).get("content", []):
        if "toolUse" not in block:
            continue
        try:
            return HeaderAnswer.model_validate(block["toolUse"]["input"])
        except ValidationError, KeyError, TypeError:
            continue
    return None


def read_header_roles(shown: list[Candidate], invoke: Invoke, reader: str = "") -> HeaderRoles:
    """The header rows among `shown`, read by the model in batches (checked). A batch the
    model answers unusably twice reads no header: its sheets' tables are not read as
    declarations, and say so where they are read."""
    if not shown:
        return HeaderRoles(reader=reader)
    batches = [shown[i : i + BATCH] for i in range(0, len(shown), BATCH)]

    def one(batch: list[Candidate]) -> list[HeaderRow]:
        body = {"rows": [c.model_dump(mode="json") for c in batch]}
        for _ in range(2):
            answer = _answer(invoke(body))
            if answer is not None:
                return checked(batch, answer)
        log.warning("header roles unread for %d candidate rows", len(batch))
        return []

    with ThreadPoolExecutor(min(CALLS_AT_ONCE, len(batches))) as pool:
        rows = [row for found in pool.map(one, batches) for row in found]
    return HeaderRoles(reader=reader or PROMPT_VERSION, rows=rows)
