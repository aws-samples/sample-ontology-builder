"""Schema declarations and full document analysis cite one canonical workbook reading."""

from dataclasses import replace

from core.documents.header_roles import HeaderRoles
from core.documents.spreadsheet import read_spreadsheet
from core.source_context.code_table import split
from core.source_context.model import ContextError, Material, MaterialRef
from core.source_context.schema_sheet import (
    SHEET_LIMITS,
    PreparedWorkbook,
    _code_header,
    _header,
    header_of,
    read_schema,
)


def read_workbook(
    data: bytes, ref: MaterialRef, *, include_references: bool = False, headers: HeaderRoles
) -> tuple[Material, PreparedWorkbook]:
    from openpyxl.utils import column_index_from_string
    from openpyxl.utils.cell import coordinate_from_string

    material, declared_reading = read_schema(
        data,
        ref,
        replace(SHEET_LIMITS, columns=256, rows=50_000),
        include_references=True,
        headers=headers,
    )
    if not include_references and not material.claims:
        raise ContextError("테이블명과 컬럼명이 있는 스키마 항목을 찾지 못했습니다.")
    fully_typed = set(declared_reading.schema_segments)
    rich = read_spreadsheet(data)
    cells = {
        (segment.title, cell.address): (segment, cell)
        for segment in rich.segments
        for cell in segment.cells
    }
    declared: dict[str, set[int]] = {}
    for claim in material.claims:
        citation = claim.citation
        found = cells.get((citation.sheet, citation.cell))
        if found is None:
            raise ContextError("스키마 선언의 원문 셀을 문서에서 확인하지 못했습니다.")
        segment, cell = found
        quote = segment.text[cell.start : cell.end][:200]
        if not quote:
            raise ContextError("스키마 선언의 인용 셀이 비어 있습니다.")
        claim.citation = citation.model_copy(
            update={
                "segment": segment.index,
                "quote": quote,
                "start": cell.start,
                "end": cell.start + len(quote),
            }
        )
        if citation.row is not None and citation.segment in fully_typed:
            declared.setdefault(segment.title, set()).add(citation.row)
    # Every row of a code table is read, though one row of a field is cited (code_table).
    for title, rows in declared_reading.code_rows.items():
        declared.setdefault(title, set()).update(rows)
    schema_segments = []
    for segment in rich.segments:
        if (
            not segment.cells
            or not declared.get(segment.title)
            or segment.issues
            or any(c.formula or c.comment for c in segment.cells)
        ):
            continue
        rows: dict[int, dict[int, str]] = {}
        for cell in segment.cells:
            col, row = coordinate_from_string(cell.address)
            rows.setdefault(row, {})[column_index_from_string(col) - 1] = cell.value
        complete = True
        for number, values in rows.items():
            row_values = [values.get(i, "") for i in range(max(values) + 1)]
            if number not in declared.get(segment.title, set()) and not (
                _code_header(read := header_of(headers.of(segment.title, number, row_values)))
                or _header(read)
            ):
                complete = False
                break
        if complete:
            schema_segments.append(segment.index)
    return material, PreparedWorkbook(
        segments=rich.segments,
        images=rich.images,
        unread=rich.unread,
        schema_segments=schema_segments,
    )


def with_code_tables(
    material: Material, data: bytes, headers: HeaderRoles
) -> tuple[Material, list[str]]:
    """A glossary's or guide's Material with the code tables its workbook holds: the
    declarations a code table gives its fields (code_table), as a schema reading has
    them, beside the statements its analysis read. Its other rows stay the analysis'.
    A workbook that cannot be read as one keeps its statements, and says why. Its
    tables are read by their headers as `headers` reads them (header_roles)."""
    try:
        read, _ = read_workbook(data, material.ref, include_references=True, headers=headers)
    except ContextError as error:
        return material, [f"코드표를 읽지 못했습니다: {error}"]
    coded = [claim for claim in read.claims if split(claim.description)[1]]
    if not coded:
        return material, []
    used = {claim.collection for claim in coded}
    known = {claim.id for claim in material.claims}
    return (
        material.model_copy(
            update={
                "collections": [
                    *material.collections,
                    *(c for c in read.collections if c.id in used),
                ],
                "claims": [*material.claims, *(c for c in coded if c.id not in known)],
                "warnings": list(dict.fromkeys([*material.warnings, *read.warnings])),
            }
        ),
        [],
    )
