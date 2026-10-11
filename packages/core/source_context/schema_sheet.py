"""Read a data dictionary by its headers, retaining original sheet/cell evidence."""

import io
import re
from dataclasses import dataclass
from zipfile import BadZipFile, ZipFile

from core.documents.model import Segment
from core.documents.prepare import Prepared, _table
from core.source_context.model import (
    Citation,
    Claim,
    Collection,
    ContextError,
    Material,
    MaterialRef,
    stable_id,
)

_HEADERS = {
    "group": {"그룹", "도메인", "group", "domain"},
    "service": {"서비스", "service"},
    "collection": {"컬렉션", "테이블", "collection", "table", "tablename", "collectionname"},
    "path": {"필드경로", "컬럼경로", "fieldpath", "columnpath", "path", "column", "필드"},
    "physical": {"물리필드명", "물리컬럼명", "physicalfield", "physicalname", "physicalcolumn"},
    "type": {"타입", "자료형", "데이터타입", "type", "datatype"},
    "description": {"설명", "정의", "description", "meaning", "definition"},
    "key": {"조인키", "키", "joinkey", "key", "relationship"},
    "term": {"용어", "term", "업무용어"},
    "synonyms": {"동의어", "별칭", "synonyms", "aliases"},
}


@dataclass(frozen=True)
class SheetLimits:
    sheets: int = 100
    rows: int = 30_000
    columns: int = 64
    unpacked_bytes: int = 128 * 1024**2
    text_chars: int = 12_000_000
    segment_rows: int = 60


SHEET_LIMITS = SheetLimits()


def normalized(text: str) -> str:
    return re.sub(r"[\s_\-()]+", "", text).casefold()


def parse_path(text: str) -> list[str]:
    """Dictionary dot notation, or an explicit JSON key array for literal dot keys."""
    import json

    value = text.strip().strip("`")
    if not value or value.startswith("("):
        return []
    if value.startswith("["):
        try:
            parts = json.loads(value)
        except ValueError:
            return []
        if not isinstance(parts, list) or any(not isinstance(p, str) for p in parts):
            return []
        return [f"k:{p}" for p in parts]
    value = value.removeprefix("$.")
    result = []
    for part in value.split("."):
        part = part.strip()
        if not part:
            return []
        arrays = 0
        while part.endswith("[]"):
            arrays += 1
            part = part[:-2]
        if not part:
            return []
        result.append("k:" + part)
        result.extend(["[]"] * arrays)
    return result if len(result) <= 64 else []


def _header(values: list[str]) -> dict[str, int]:
    found = {}
    for index, value in enumerate(values):
        for name, aliases in _HEADERS.items():
            if normalized(value) in aliases:
                found[name] = index
    if "collection" in found and ("path" in found or "term" in found):
        return found
    return {}


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ").strip()


def read_schema(
    data: bytes, ref: MaterialRef, limits: SheetLimits = SHEET_LIMITS
) -> tuple[Material, Prepared]:
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter

    try:
        with ZipFile(io.BytesIO(data)) as archive:
            if sum(item.file_size for item in archive.infolist()) > limits.unpacked_bytes:
                raise ContextError("스키마 문서의 압축 해제 크기가 상한을 넘었습니다.")
            # As an evaluation import's workbook is read (adapters/models/evaluation_sources):
            # no entity declarations, no external links.
            for entry in archive.infolist():
                if entry.filename.endswith(".xml") and b"<!doctype" in archive.read(entry).lower():
                    raise ContextError("외부 정의를 포함한 스키마 문서는 읽을 수 없습니다.")
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    except ContextError:
        raise
    except (BadZipFile, ValueError, OSError, KeyError) as error:
        raise ContextError("스키마 Excel을 열 수 없습니다.") from error

    collections: dict[str, Collection] = {}
    claims = []
    segments = []
    warnings = []
    row_count = text_chars = 0
    try:
        if len(book.worksheets) > limits.sheets:
            raise ContextError("스키마 문서의 시트 수가 상한을 넘었습니다.")
        for sheet in book.worksheets:
            header: dict[str, int] = {}
            names: list[str] = []
            batch: list[tuple[int, list[str]]] = []

            def flush(
                title: str,
                header: dict[str, int],
                names: list[str],
                batch: list[tuple[int, list[str]]],
            ) -> None:
                if not batch:
                    return
                text = _table([names, *(values for _, values in batch)])
                segment = Segment(index=len(segments), kind="sheet", title=title, text=text)
                segments.append(segment)
                lines = text.splitlines(keepends=True)
                offsets = [0]
                for line in lines:
                    offsets.append(offsets[-1] + len(line))
                for i, (number, values) in enumerate(batch):
                    fields = {key: values[header[key]] if key in header else "" for key in _HEADERS}
                    get = fields.__getitem__

                    collection_name = get("collection").strip()
                    if not collection_name:
                        continue
                    group, service = get("group").strip(), get("service").strip()
                    collection_id = stable_id(group.casefold(), service.casefold(), collection_name)
                    collection = collections.setdefault(
                        collection_id,
                        Collection(
                            id=collection_id, group=group, service=service, name=collection_name
                        ),
                    )
                    description = get("description").strip()
                    path = parse_path(get("path"))
                    term = get("term").strip()
                    if not path and not description and not term:
                        continue
                    row_start, row_end = offsets[i + 2], offsets[i + 3]
                    quote = _cell(description)[:200] or text[row_start:row_end].strip()[:200]
                    start = text.find(quote, row_start, row_end)
                    if start < 0:
                        raise ContextError("스키마 항목의 원문 위치를 확인하지 못했습니다.")
                    key = "description" if description else "path" if path else "collection"
                    coordinate = f"{get_column_letter(header.get(key, 0) + 1)}{number}"
                    kind = "term" if term else "field" if path else "table"
                    if kind == "table" and description and not collection.description:
                        collection.description = description
                    claims.append(
                        Claim(
                            id=stable_id(ref.document_id, title, str(number)),
                            collection=collection_id,
                            kind=kind,
                            path=path,
                            physical_name=get("physical").strip(),
                            declared_type=get("type").strip(),
                            description=description,
                            key_note=get("key").strip(),
                            term=term,
                            synonyms=[
                                word.strip()
                                for word in re.split(r"[,;]", get("synonyms"))
                                if word.strip()
                            ],
                            citation=Citation(
                                document_id=ref.document_id,
                                analysis_version=ref.analysis_version,
                                segment=segment.index,
                                sheet=title,
                                row=number,
                                cell=coordinate,
                                quote=quote,
                                start=start,
                                end=start + len(quote),
                            ),
                        )
                    )
                batch.clear()

            # Some producers report a single-cell used range: read the rows there are.
            sheet.reset_dimensions()
            for number, raw in enumerate(sheet.iter_rows(values_only=True), 1):
                row_count += 1
                if row_count > limits.rows:
                    raise ContextError("스키마 문서의 행 수가 상한을 넘었습니다.")
                if len(raw) > limits.columns:
                    raise ContextError("스키마 문서의 열 수가 상한을 넘었습니다.")
                values = ["" if value is None else str(value) for value in raw]
                text_chars += sum(len(v) for v in values)
                if text_chars > limits.text_chars:
                    raise ContextError("스키마 문서의 텍스트가 상한을 넘었습니다.")
                if not any(v.strip() for v in values):
                    continue
                found = _header(values)
                if found:
                    flush(sheet.title, header, names, batch)
                    header, names = found, values
                    continue
                if not header:
                    continue
                values += [""] * max(0, len(names) - len(values))
                batch.append((number, values))
                if len(batch) >= limits.segment_rows:
                    flush(sheet.title, header, names, batch)
            flush(sheet.title, header, names, batch)
            if not header:
                warnings.append(f"{sheet.title}: 컬렉션·필드 헤더가 없어 스키마로 읽지 않았습니다.")
    finally:
        book.close()
    if not claims:
        raise ContextError("컬렉션과 필드 경로가 있는 스키마 항목을 찾지 못했습니다.")
    return (
        Material(ref=ref, collections=list(collections.values()), claims=claims, warnings=warnings),
        Prepared(segments=segments),
    )
