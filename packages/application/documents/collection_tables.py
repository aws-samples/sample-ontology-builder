"""A collection's CSV tables as they are kept for calculation: each read once, as a
stream, into pages of rows (beside whether its rows form groups), so a page of rows asked
for reads one or two pages, and a calculation reads them in order holding one accumulator
a group (core.documents.bundle_tables): a table of any size is never held whole."""

import json
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from application.documents.document_store import CollectionFiles, DocumentFiles
from core.documents.bundle_tables import RowGroups, aggregate, table_rows

# Rows of a table kept in one page.
PAGE_ROWS = 5000
# Pages a calculation reads ahead.
READ_AHEAD = 8


def write_table(
    files: CollectionFiles, at: str, path: str, key: str, version: str | None, sha: str
) -> dict[str, Any]:
    """The CSV at `key` read once into pages under `at`: what the table is said to be."""
    pages = count = 0
    with files.open(key, version) as body:
        columns, rows = table_rows(body)
        groups = RowGroups(columns)
        page: list[list[str]] = []
        for row in rows:
            groups.add(row)
            page.append(row)
            count += 1
            if len(page) == PAGE_ROWS:
                files.put_json(f"{at}/{pages:05d}.json", json.dumps(page, ensure_ascii=False))
                pages, page = pages + 1, []
        if page:
            files.put_json(f"{at}/{pages:05d}.json", json.dumps(page, ensure_ascii=False))
            pages += 1
    return {
        "path": path,
        "columns": columns,
        "rows": count,
        "sha256": sha,
        "pages": pages,
        "page_rows": PAGE_ROWS,
        "prefix": at,
        "grouping": groups.grouping().metadata(),
    }


def _rows(files: DocumentFiles, table: dict[str, Any]) -> Iterator[list[str]]:
    keys = [f"{table['prefix']}/{n:05d}.json" for n in range(table["pages"])]
    with ThreadPoolExecutor(max_workers=READ_AHEAD) as pool:
        for at in range(0, len(keys), READ_AHEAD):
            for page in pool.map(
                lambda key: json.loads(files.get_json(key)), keys[at : at + READ_AHEAD]
            ):
                yield from page


def read_table(
    files: DocumentFiles,
    table: dict[str, Any],
    offset: int,
    limit: int,
    group_by: str,
    aggregate_as: str,
    value_column: str,
) -> dict[str, Any]:
    """A page of the table's rows as written, or of a calculation over all of them."""
    columns = table["columns"]
    if group_by or aggregate_as != "rows":
        fields, values = aggregate(
            columns,
            _rows(files, table),
            group_by,
            "count" if aggregate_as == "rows" else aggregate_as,
            value_column,
        )
        return {
            "columns": fields,
            "rows": values[offset : offset + limit],
            "total": len(values),
            "source_rows": table["rows"],
            "source_sha256": table["sha256"],
            "operation": aggregate_as,
            "value_column": value_column,
        }
    size = table["page_rows"]
    first, last = offset // size, (offset + limit - 1) // size
    rows: list[list[str]] = []
    for n in range(first, min(last, table["pages"] - 1) + 1):
        rows.extend(json.loads(files.get_json(f"{table['prefix']}/{n:05d}.json")))
    start = offset - first * size
    return {
        "columns": columns,
        "rows": [dict(zip(columns, r, strict=True)) for r in rows[start : start + limit]],
        "total": table["rows"],
        "source_sha256": table["sha256"],
        "grouping": table.get("grouping", {}),
    }
