"""Read spreadsheet declarations and calculations without erasing their source cells."""

import io
from datetime import date, datetime
from itertools import zip_longest
from typing import TYPE_CHECKING

# A document's own XML, parsed with entities and DTDs refused (a customer's file).
from defusedxml import ElementTree as ET

from core.documents.archive import office_archive
from core.documents.model import DocumentCell, Segment

if TYPE_CHECKING:
    from core.documents.prepare import Prepared

ROWS_PER_SEGMENT = 60
MAX_ROWS = 50_000
MAX_CELLS = 500_000
MAX_COLUMNS = 256
MAX_TEXT = 12_000_000
SEGMENT_TEXT = 12_000
MAX_CELL_TEXT = 100_000


def cell_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, date | datetime):
        return value.isoformat()
    return str(value)


def read_spreadsheet(data: bytes) -> Prepared:
    from openpyxl import load_workbook
    from openpyxl.utils import column_index_from_string, get_column_letter
    from openpyxl.utils.cell import coordinate_from_string, range_to_tuple

    from core.documents.prepare import Prepared, UnsupportedDocument, _png, _table

    # Bounds apply before the rich reader allocates its cell objects.
    with office_archive(data) as archive:
        count = rows = 0
        for entry in archive.infolist():
            if not entry.filename.startswith("xl/worksheets/") or not entry.filename.endswith(
                ".xml"
            ):
                continue
            with archive.open(entry) as stream:
                for _, element in ET.iterparse(stream, events=("end",)):
                    tag = element.tag.rsplit("}", 1)[-1]
                    count += tag == "c"
                    rows += tag == "row"
                    if count > MAX_CELLS or rows > MAX_ROWS:
                        raise UnsupportedDocument("Excel 문서의 셀 또는 행 수가 상한을 넘었습니다.")
                    element.clear()
    try:
        book = load_workbook(io.BytesIO(data), data_only=False, keep_links=False)
        cached = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    except Exception as error:
        raise UnsupportedDocument(f"Excel 문서를 열 수 없습니다: {error}") from error
    result = Prepared(segments=[])
    characters = 0
    try:
        if len(book.worksheets) > 100:
            raise UnsupportedDocument("Excel 문서의 시트 수가 상한을 넘었습니다.")
        if sum(sheet.max_row * sheet.max_column for sheet in book.worksheets) > MAX_CELLS:
            raise UnsupportedDocument("Excel 문서의 전체 셀 범위가 상한을 넘었습니다.")
        for sheet in book.worksheets:
            if sheet.max_column > MAX_COLUMNS or sheet.max_row > MAX_ROWS:
                raise UnsupportedDocument("Excel 시트의 행 또는 열 범위가 상한을 넘었습니다.")
            merged = [str(r) for r in sheet.merged_cells.ranges]
            cache_sheet = cached[sheet.title]
            cache_sheet.reset_dimensions()
            current: list[list[str]] = []
            cells: list[DocumentCell] = []
            first = 1

            def flush(
                title: str,
                first: int,
                current: list[list[str]],
                cells: list[DocumentCell],
                merged: list[str],
            ) -> None:
                if not cells:
                    current.clear()
                    return
                # Actual headers stay in the data. Column letters do not guess that a
                # merged title, disclaimer, or unit row is the table's field header.
                width = max(map(len, current))
                letters = [get_column_letter(i + 1) for i in range(width)]
                table = _table([letters, *current])
                notes = []
                for cell in cells:
                    if cell.formula:
                        cache = (
                            cell.cached_value
                            if cell.cached_value is not None
                            else "없음(재계산하지 않음)"
                        )
                        notes.append(
                            f"{cell.address} · 수식: {cell.formula} · 저장된 계산값: {cache}"
                        )
                    if cell.comment:
                        notes.append(f"{cell.address} · 주석: {cell.comment}")
                    if "\n" in cell.value:
                        notes.append(f"{cell.address} · 셀 원문:\n{cell.value}")
                    if cell.number_format and cell.number_format != "General":
                        notes.append(f"{cell.address} · 표시 형식: {cell.number_format}")
                text = f"## {title} · {first}-{first + len(current) - 1}행\n\n{table}"
                prefix = len(text) - len(table)
                lines = table.split("\n")
                offsets = []
                at = prefix
                for line in lines:
                    offsets.append(at)
                    at += len(line) + 1
                nonempty_rows = [
                    (first + index, row)
                    for index, row in enumerate(current)
                    if any(value.strip() for value in row)
                ]
                row_at = {number: index for index, (number, _) in enumerate(nonempty_rows)}

                def displayed(value: str) -> str:
                    return value.replace("|", "\\|").replace("\n", " ").strip()

                for cell in cells:
                    column, number = coordinate_from_string(cell.address)
                    row_index = row_at.get(number)
                    if row_index is None:
                        continue
                    values = nonempty_rows[row_index][1]
                    col = column_index_from_string(column) - 1
                    cell.start = (
                        offsets[row_index + 2]
                        + 2
                        + sum(len(displayed(value)) + 3 for value in values[:col])
                    )
                    cell.end = cell.start + len(displayed(cell.value))
                if merged:
                    text += "\n\n병합 범위: " + ", ".join(merged)
                if notes:
                    text += "\n\n셀의 수식·표시·주석:\n" + "\n".join(notes)
                result.segments.append(
                    Segment(
                        index=len(result.segments),
                        kind="sheet",
                        title=title,
                        text=text,
                        source_text=text,
                        cells=list(cells),
                        merged_ranges=merged,
                    )
                )
                current.clear()
                cells.clear()

            for number, (row, cache_row) in enumerate(
                zip_longest(sheet.iter_rows(), cache_sheet.iter_rows(), fillvalue=()), 1
            ):
                values = []
                row_cells = []
                for index, cell in enumerate(row):
                    value = cell_text(cell.value)
                    formula = value if cell.data_type == "f" else ""
                    cached_value = (
                        cell_text(cache_row[index].value)
                        if index < len(cache_row) and cache_row[index].value is not None
                        else None
                    )
                    comment = cell.comment.text if cell.comment else ""
                    if len(value) + len(comment) > MAX_CELL_TEXT:
                        raise UnsupportedDocument("Excel의 한 셀에 담긴 내용이 상한을 넘었습니다.")
                    characters += len(value) + len(comment) + len(cached_value or "")
                    if characters > MAX_TEXT:
                        raise UnsupportedDocument("Excel 문서의 텍스트 크기가 상한을 넘었습니다.")
                    values.append(value)
                    if value or comment:
                        row_cells.append(
                            DocumentCell(
                                address=cell.coordinate,
                                value=value,
                                formula=formula,
                                cached_value=cached_value if formula else None,
                                number_format=cell.number_format or "",
                                comment=comment,
                            )
                        )
                if not any(values) and not row_cells:
                    flush(sheet.title, first, current, cells, merged)
                    continue

                def size(cell: DocumentCell) -> int:
                    return len(cell.value) + len(cell.comment) + len(cell.number_format) + 100

                row_groups: list[list[DocumentCell]] = []
                group: list[DocumentCell] = []
                group_size = 0
                for cell in row_cells:
                    if group and group_size + size(cell) > SEGMENT_TEXT:
                        row_groups.append(group)
                        group, group_size = [], 0
                    group.append(cell)
                    group_size += size(cell)
                if group:
                    row_groups.append(group)
                if len(row_groups) > 1:
                    flush(sheet.title, first, current, cells, merged)
                    for group in row_groups:
                        partial = [""] * len(values)
                        for cell in group:
                            column, _ = coordinate_from_string(cell.address)
                            partial[column_index_from_string(column) - 1] = cell.value
                        current.append(partial)
                        cells.extend(group)
                        flush(sheet.title, number, current, cells, merged)
                    continue
                if current and sum(map(size, cells)) + sum(map(size, row_cells)) > SEGMENT_TEXT:
                    flush(sheet.title, first, current, cells, merged)
                if not current:
                    first = number
                current.append(values)
                cells.extend(row_cells)
                if len(current) >= ROWS_PER_SEGMENT:
                    flush(sheet.title, first, current, cells, merged)
            flush(sheet.title, first, current, cells, merged)
            for number, image in enumerate(sheet._images, 1):
                index = len(result.segments)
                try:
                    result.images[index] = _png(image._data())
                    result.segments.append(
                        Segment(
                            index=index,
                            kind="sheet",
                            title=f"{sheet.title} · 그림 {number}",
                            text="",
                            source_text="",
                        )
                    )
                    result.unread.append(index)
                except Exception as error:
                    if result.segments:
                        result.segments[-1].issues.append(
                            f"삽입 이미지 판독 준비 실패: {type(error).__name__}"
                        )
            for number, chart in enumerate(sheet._charts, 1):
                root = chart._write()
                entries = [
                    f"{element.tag.rsplit('}', 1)[-1]}: {element.text}"
                    for element in root.iter()
                    if element.text and element.text.strip()
                ]
                for element in root.iter():
                    if element.tag.rsplit("}", 1)[-1] != "f" or not element.text:
                        continue
                    try:
                        title, (left, top, right, bottom) = range_to_tuple(element.text)
                        if title not in book or (right - left + 1) * (bottom - top + 1) > 5000:
                            entries.append(f"참조 범위 확인 필요: {element.text}")
                            continue
                        source = book[title]
                        if (
                            top is None
                            or bottom is None
                            or right > source.max_column
                            or bottom > source.max_row
                        ):
                            entries.append(f"참조 범위 확인 필요: {element.text}")
                            continue
                        entries.append(f"원본 셀 참조 {element.text}:")
                        for row in source.iter_rows(
                            min_row=top, max_row=bottom, min_col=left, max_col=right
                        ):
                            for cell in row:
                                entries.append(f"{cell.coordinate}: {cell_text(cell.value)}")
                    except ValueError, TypeError:
                        entries.append(f"참조 범위 확인 필요: {element.text}")
                text = f"## {sheet.title} · 차트 {number}\n\n" + "\n".join(entries)
                result.segments.append(
                    Segment(
                        index=len(result.segments),
                        kind="sheet",
                        title=f"{sheet.title} · 차트 {number}",
                        text=text,
                        source_text=text,
                        issues=[
                            "차트의 데이터·참조를 읽었습니다. 시각적 배치는 렌더링이 필요합니다."
                        ],
                        render_resolves=[
                            "차트의 데이터·참조를 읽었습니다. 시각적 배치는 렌더링이 필요합니다."
                        ],
                    )
                )
    finally:
        book.close()
        cached.close()
    if not result.segments:
        raise UnsupportedDocument("시트에 읽을 내용이 없습니다.")
    return result
