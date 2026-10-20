"""Read a data dictionary by its headers, retaining original sheet/cell evidence."""

import io
import re
import unicodedata
from dataclasses import dataclass, field
from zipfile import BadZipFile, ZipFile

from core.documents.model import Segment
from core.documents.prepare import Prepared, _table
from core.source_context.code_table import CODE_HEADERS, CodeEntry, merged, render
from core.source_context.code_table import entry as code_entry
from core.source_context.model import (
    Citation,
    Claim,
    Collection,
    ContextError,
    Material,
    MaterialRef,
    stable_id,
)

_COLUMN_NAMES = {"컬럼명", "칼럼명", "필드명", "columnname", "fieldname"}

_HEADERS = {
    "group": {"그룹", "도메인", "구분", "group", "domain"},
    "service": {"서비스", "service"},
    "database": {"db", "db명", "dbname", "database", "databasename", "데이터베이스명", "스키마명"},
    "collection": {
        "컬렉션",
        "컬렉션명",
        "테이블",
        "테이블명",
        "물리테이블명",
        "collection",
        "table",
        "tablename",
        "collectionname",
        "physicaltablename",
    },
    "collection_label": {
        "테이블한글명",
        "테이블논리명",
        "논리테이블명",
        "테이블명한글",
        "tablelabel",
        "logicaltablename",
    },
    "path": {
        "필드경로",
        "컬럼경로",
        "fieldpath",
        "columnpath",
        "path",
        "column",
        "필드",
        *_COLUMN_NAMES,
    },
    "physical": {"물리필드명", "물리컬럼명", "physicalfield", "physicalname", "physicalcolumn"},
    "label": {
        "컬럼한글명",
        "칼럼한글명",
        "필드한글명",
        "컬럼논리명",
        "논리컬럼명",
        "컬럼명한글",
        "columnlabel",
        "fieldlabel",
        "logicalcolumnname",
    },
    "type": {"타입", "자료형", "데이터타입", "type", "datatype"},
    "description": {"설명", "정의", "description", "meaning", "definition"},
    "key": {"조인키", "키", "joinkey", "key", "relationship"},
    "primary_key": {"pk", "primarykey", "기본키", "주키"},
    "partition": {"파티션", "파티션키", "partition", "partitionkey"},
    "example": {"데이터예시", "데이터예제", "예시", "예제", "example", "sampledata"},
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


@dataclass
class PreparedWorkbook(Prepared):
    # Segments fully covered by typed declarations. A schema row with extra columns
    # (SQL, notes, etc.) still needs document extraction, without duplicating its text.
    schema_segments: list[int] = field(default_factory=list)
    # The rows of fully typed code-table segments read as entries (code_table), by
    # sheet: declared, though one row of each field is its declaration's citation.
    code_rows: dict[str, set[int]] = field(default_factory=dict)


def normalized(text: str) -> str:
    return re.sub(r"[\s_\-().]+", "", unicodedata.normalize("NFKC", text)).casefold()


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
    if "collection" in found and any(
        key in found for key in ("path", "physical", "term", "collection_label", "description")
    ):
        return found
    return {}


def _code_header(values: list[str]) -> dict[str, int]:
    """A code table's header: a collection, a field, a code and its meaning (code_table)."""
    found = {}
    for index, value in enumerate(values):
        key = normalized(value)
        for name in ("group", "service", "database", "collection", "path", "physical"):
            if key in _HEADERS[name]:
                found[name] = index
        for name, aliases in CODE_HEADERS.items():
            if key in aliases:
                found[name] = index
    if {"collection", "code", "meaning"} <= set(found) and ("path" in found or "physical" in found):
        return found
    return {}


def _fields(values: list[str], header: dict[str, int]) -> dict[str, str]:
    return {
        key: values[header[key]] if key in header and header[key] < len(values) else ""
        for key in (*_HEADERS, *CODE_HEADERS)
    }


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ").strip()


def _marked(text: str) -> bool:
    return normalized(text) not in {"", "n", "no", "false", "0", "없음", "아니오"}


def _field(
    fields: dict[str, str], header: dict[str, int], names: list[str]
) -> tuple[list[str], str]:
    """Column-name headers name literal SQL columns; path headers retain JSON semantics."""
    value = fields["path"].strip()
    physical = fields["physical"].strip()
    column_name = not value or normalized(names[header["path"]]) in _COLUMN_NAMES
    if not column_name:
        return parse_path(value), physical
    value = value or physical
    if not value:
        return [], ""
    # Athena normalizes ordinary SQL identifiers to lower case. Keep the declaration
    # itself, with the normalized spelling as its physical alias. JSON paths are never
    # case-folded, and quoted/special column names are never guessed.
    alias = physical or value
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", alias):
        alias = alias.casefold()
    return ["k:" + value], alias


def read_schema(
    data: bytes,
    ref: MaterialRef,
    limits: SheetLimits = SHEET_LIMITS,
    *,
    include_references: bool = False,
) -> tuple[Material, PreparedWorkbook]:
    """Read declared fields; optionally keep other content for document extraction.

    A connection attachment can be a dictionary, a guide, or both. Reference segments
    stay separate from typed declarations so extraction skips only what was fully read.
    """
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
    # (group, service, collection, database), path, physical name, the entry, its citation.
    code_rows: list[tuple[tuple[str, str, str, str], list[str], str, CodeEntry, Citation]] = []
    coded_rows: dict[str, set[int]] = {}
    segments = []
    schema_segments = []
    warnings = []
    row_count = text_chars = 0
    try:
        if len(book.worksheets) > limits.sheets:
            raise ContextError("스키마 문서의 시트 수가 상한을 넘었습니다.")
        for sheet in book.worksheets:
            header: dict[str, int] = {}
            names: list[str] = []
            batch: list[tuple[int, list[str]]] = []
            references: list[list[str]] = []

            def flush_references(title: str, references: list[list[str]]) -> None:
                if not references:
                    return
                # Column letters keep the first content row as data, including a title
                # or a definition before the dictionary's own header.
                columns = [get_column_letter(i + 1) for i in range(max(map(len, references)))]
                segments.append(
                    Segment(
                        index=len(segments),
                        kind="sheet",
                        title=title,
                        text=_table([columns, *references]),
                    )
                )
                references.clear()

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
                if not include_references or not any(
                    value.strip()
                    and column not in header.values()
                    and normalized(names[column] if column < len(names) else "")
                    not in {"no", "순번", "번호", "#"}
                    for _, values in batch
                    for column, value in enumerate(values)
                ):
                    schema_segments.append(segment.index)
                lines = text.splitlines(keepends=True)
                offsets = [0]
                for line in lines:
                    offsets.append(offsets[-1] + len(line))
                for i, (number, values) in enumerate(batch):
                    fields = _fields(values, header)
                    get = fields.__getitem__

                    collection_name = get("collection").strip()
                    if not collection_name:
                        continue
                    if "code" in header:
                        path, physical = _field(fields, header, names)
                        found = code_entry(
                            get("code"), get("meaning"), get("category"), get("display")
                        )
                        if not path or found is None:
                            continue
                        column = header["meaning"] if get("meaning").strip() else header["code"]
                        quote = _cell(values[column])[:200]
                        row_start = offsets[i + 2]
                        start = row_start + 2 + sum(len(_cell(v)) + 3 for v in values[:column])
                        if text[start : start + len(quote)] != quote:
                            raise ContextError("스키마 항목의 원문 위치를 확인하지 못했습니다.")
                        identity = (
                            get("group").strip(),
                            get("service").strip(),
                            collection_name,
                            get("database").strip(),
                        )
                        code_rows.append(
                            (
                                identity,
                                path,
                                physical,
                                found,
                                Citation(
                                    document_id=ref.document_id,
                                    analysis_version=ref.analysis_version,
                                    segment=segment.index,
                                    sheet=title,
                                    row=number,
                                    cell=f"{get_column_letter(column + 1)}{number}",
                                    quote=quote,
                                    start=start,
                                    end=start + len(quote),
                                ),
                            )
                        )
                        if segment.index in schema_segments:
                            coded_rows.setdefault(title, set()).add(number)
                        continue
                    group, service = get("group").strip(), get("service").strip()
                    database = get("database").strip()
                    identity = (group.casefold(), service.casefold(), collection_name)
                    collection_id = (
                        stable_id(*identity, database.casefold())
                        if database
                        else stable_id(*identity)
                    )
                    collection = collections.setdefault(
                        collection_id,
                        Collection(
                            id=collection_id,
                            group=group,
                            service=service,
                            name=collection_name,
                            label=get("collection_label").strip(),
                            description=f"DB: {database}" if database else "",
                        ),
                    )
                    if not collection.label:
                        collection.label = get("collection_label").strip()
                    original_description = get("description").strip()
                    path, physical = _field(fields, header, names)
                    term = get("term").strip()
                    label = get("label").strip() if path else get("collection_label").strip()
                    description = "\n".join(
                        dict.fromkeys(text for text in (label, original_description) if text)
                    )
                    if get("example").strip() and path:
                        description += (
                            f"\n문서 예시(실제 데이터 표본 아님): {get('example').strip()}"
                        )
                    if _marked(get("partition")) and path:
                        description += f"\n문서의 파티션 표시: {get('partition').strip()}"
                    description = description.strip()
                    if not path and not description and not term:
                        continue
                    row_start, row_end = offsets[i + 2], offsets[i + 3]
                    key = next(
                        key
                        for key in (
                            "description",
                            "label",
                            "collection_label",
                            "path",
                            "physical",
                            "term",
                            "collection",
                        )
                        if key in header and get(key).strip()
                    )
                    column = header[key]
                    quote = _cell(values[column])[:200]
                    start = row_start + 2 + sum(len(_cell(v)) + 3 for v in values[:column])
                    if text[start : start + len(quote)] != quote or start >= row_end:
                        raise ContextError("스키마 항목의 원문 위치를 확인하지 못했습니다.")
                    coordinate = f"{get_column_letter(column + 1)}{number}"
                    kind = "term" if term else "field" if path else "table"
                    if kind == "table" and description:
                        collection.description = "\n".join(
                            dict.fromkeys(
                                part for part in (collection.description, description) if part
                            )
                        )
                    key_notes = [get("key").strip()]
                    if _marked(get("primary_key")):
                        key_notes.append(f"PK: {get('primary_key').strip()}")
                    claims.append(
                        Claim(
                            id=stable_id(ref.document_id, title, str(number)),
                            collection=collection_id,
                            kind=kind,
                            path=path,
                            physical_name=physical,
                            declared_type=get("type").strip(),
                            description=description,
                            key_note=" · ".join(part for part in key_notes if part),
                            term=term,
                            synonyms=list(
                                dict.fromkeys(
                                    word.strip()
                                    for word in [label, *re.split(r"[,;]", get("synonyms"))]
                                    if word.strip()
                                )
                            ),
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
                found = _code_header(values) or _header(values)
                if found:
                    flush(sheet.title, header, names, batch)
                    flush_references(sheet.title, references)
                    header, names = found, values
                    continue
                values += [""] * max(0, len(names) - len(values))
                fields = _fields(values, header)
                path, _ = _field(fields, header, names)
                is_declaration = fields["collection"].strip() and (
                    (path and fields["code"].strip())
                    if "code" in header
                    else (
                        path
                        or fields["term"].strip()
                        or fields["description"].strip()
                        or fields["collection_label"].strip()
                    )
                )
                if not is_declaration:
                    if include_references:
                        flush(sheet.title, header, names, batch)
                        references.append(values)
                        if len(references) >= limits.segment_rows:
                            flush_references(sheet.title, references)
                    continue
                flush_references(sheet.title, references)
                batch.append((number, values))
                if len(batch) >= limits.segment_rows:
                    flush(sheet.title, header, names, batch)
            flush(sheet.title, header, names, batch)
            flush_references(sheet.title, references)
            if not header and not include_references:
                warnings.append(
                    f"{sheet.title}: 테이블·컬럼(또는 필드 경로) 헤더가 없어 "
                    "스키마로 읽지 않았습니다."
                )
    finally:
        book.close()
    claims, code_warnings = _with_codes(ref, collections, claims, code_rows)
    warnings.extend(code_warnings)
    if not claims and not include_references:
        raise ContextError(
            "테이블명과 컬럼명(또는 컬렉션과 필드 경로)이 있는 스키마 항목을 찾지 못했습니다."
        )
    return (
        Material(ref=ref, collections=list(collections.values()), claims=claims, warnings=warnings),
        PreparedWorkbook(segments=segments, schema_segments=schema_segments, code_rows=coded_rows),
    )


def _with_codes(
    ref: MaterialRef,
    collections: dict[str, Collection],
    claims: list[Claim],
    rows: list[tuple[tuple[str, str, str, str], list[str], str, CodeEntry, Citation]],
) -> tuple[list[Claim], list[str]]:
    """The code tables' entries on the declarations of their fields.

    A row names its collection as the dictionary does: the workbook's own collection of
    that name (and of its group and service, where the row gives them) when there is
    exactly one, wherever its sheet is; otherwise one of the row's own naming, which binds
    to the datasets a collection of that name was chosen for (bind). A field the
    dictionary declares keeps its declaration, the entries added to its description, so
    no second description competes with it."""
    import json

    warnings = []
    grouped: dict[tuple[str, tuple[str, ...], str], list[tuple[CodeEntry, Citation]]] = {}
    for (group, service, name, database), path, physical, found, citation in rows:
        candidates = [
            c
            for c in collections.values()
            if normalized(c.name) == normalized(name)
            and (not group or normalized(c.group) == normalized(group))
            and (not service or normalized(c.service) == normalized(service))
        ]
        if len(candidates) == 1:
            collection_id = candidates[0].id
        else:
            identity = (group.casefold(), service.casefold(), name)
            collection_id = (
                stable_id(*identity, database.casefold()) if database else stable_id(*identity)
            )
            collections.setdefault(
                collection_id,
                Collection(
                    id=collection_id,
                    group=group,
                    service=service,
                    name=name,
                    description=f"DB: {database}" if database else "",
                ),
            )
        grouped.setdefault((collection_id, tuple(path), physical), []).append((found, citation))
    declared = {(c.collection, tuple(c.path)): c for c in claims if c.kind == "field"}
    added = []
    for (collection_id, path, physical), found in grouped.items():
        entries, conflicts = merged([[item for item, _ in found]])
        field = "/".join(p.removeprefix("k:") for p in path)
        if conflicts:
            warnings.append(
                f"{collections[collection_id].name}.{field}: 코드 {len(conflicts)}개의 뜻이 "
                "행마다 달라 첫 행의 뜻으로 읽었습니다."
            )
        block = render(entries)
        claim = declared.get((collection_id, path))
        if claim is not None:
            claim.description = "\n".join(part for part in (claim.description, block) if part)
            continue
        added.append(
            Claim(
                id=stable_id(ref.document_id, "codes", collection_id, json.dumps(list(path))),
                collection=collection_id,
                kind="field",
                path=list(path),
                physical_name=physical,
                description=block,
                citation=found[0][1],
            )
        )
    return [*claims, *added], warnings
