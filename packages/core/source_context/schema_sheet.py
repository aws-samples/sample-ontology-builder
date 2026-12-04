"""Read a data dictionary by its headers, retaining original sheet/cell evidence."""

import io
import re
import unicodedata
from dataclasses import dataclass, field
from zipfile import BadZipFile, ZipFile

from core.documents.header_roles import HeaderRoles, HeaderRow
from core.documents.model import Segment
from core.documents.prepare import Prepared, _table
from core.source_context.code_table import CodeEntry, merged, render
from core.source_context.code_table import entry as code_entry
from core.source_context.match import in_scope, parse_path
from core.source_context.model import (
    Citation,
    Claim,
    Collection,
    ContextError,
    Material,
    MaterialRef,
    stable_id,
)

# The roles a data dictionary's header gives its columns (core.documents.header_roles,
# read by a model): what a row of it declares.
_ROLES = (
    "group",
    "service",
    "database",
    "collection",
    "collection_label",
    "path",
    "physical",
    "label",
    "type",
    "description",
    "key",
    "primary_key",
    "partition",
    "example",
    "term",
    "synonyms",
)
# And a code table's (code_table), beside its collection and field roles.
_CODE_ROLES = ("code", "meaning", "category", "display")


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


@dataclass(frozen=True)
class Header:
    """A header row as the readers use it: its columns by role (a literal column name is
    the `path` role, `literal` set), the values marking "no" in a mark column, and the
    words introducing a screen label inside a code's meaning."""

    index: dict[str, int]
    literal: bool = False
    unmarked: dict[str, frozenset[str]] = field(default_factory=dict)
    display_marker: str = ""


def header_of(row: HeaderRow | None) -> Header | None:
    """The row's reading as a header, its literal column name kept as the path (_field)."""
    if row is None:
        return None
    index = {c.role: c.column for c in row.columns}
    literal = "column" in index and "path" not in index
    if literal:
        index["path"] = index.pop("column")
    index.pop("column", None)
    return Header(
        index=index,
        literal=literal,
        unmarked={
            c.role: frozenset(normalized(v) for v in c.unmarked) for c in row.columns if c.unmarked
        },
        display_marker=next(
            (
                c.display_marker
                for role in ("meaning", "category")
                for c in row.columns
                if c.role == role and c.display_marker
            ),
            "",
        ),
    )


def _header(found: Header | None) -> Header | None:
    """A data dictionary's header: a collection, and a field, a term, or what it means."""
    if (
        found
        and "collection" in found.index
        and any(
            key in found.index
            for key in ("path", "physical", "term", "collection_label", "description")
        )
    ):
        return found
    return None


def _code_header(found: Header | None) -> Header | None:
    """A code table's header: a collection, a field, a code and its meaning (code_table)."""
    # Without a collection column, a field path names its collection first (_code_fields).
    if (
        found
        and {"code", "meaning"} <= set(found.index)
        and ("path" in found.index or "physical" in found.index)
    ):
        return found
    return None


def _fields(values: list[str], header: dict[str, int]) -> dict[str, str]:
    return {
        key: values[header[key]] if key in header and header[key] < len(values) else ""
        for key in (*_ROLES, *_CODE_ROLES)
    }


def _code_fields(fields: dict[str, str], heading: Header) -> list[tuple[str, list[str], str]]:
    """The fields a code-table row gives its codes: (collection, path, physical name). A
    cell may list several (`a.status / b.status`). Without a collection column, a path's
    first key is its collection (`orders.detail.state`: `orders`, `detail.state`), which
    binds where the sheet's service or group has a collection of that name (bind); a field
    of one key names none, and is not read."""
    header = heading.index
    if "collection" in header:
        collection = fields["collection"].strip()
        if not collection:
            return []
        written = [fields["path"]] if "path" in header else [""]
    else:
        collection = ""
        written = [fields["path"] or fields["physical"]]
    found = []
    for text in re.split(r"\s+/\s+", written[0].strip()):
        one = {**fields, "path": text} if "path" in header else fields
        if collection:
            path, physical = _field(one, heading.literal)
            if path:
                found.append((collection, path, physical))
            continue
        parts = parse_path(text)
        if len(parts) >= 2 and parts[1].startswith("k:"):
            found.append((parts[0][2:], parts[1:], ""))
    return found


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ").strip()


def _marked(text: str, unmarked: frozenset[str] = frozenset()) -> bool:
    """A mark cell that marks: not empty, and none of the values its header's reading
    says mark "no" (header_roles: N, 없음, as the sheet writes them)."""
    return bool(normalized(text)) and normalized(text) not in unmarked


def _field(fields: dict[str, str], literal: bool) -> tuple[list[str], str]:
    """Column-name headers name literal SQL columns; path headers retain JSON semantics."""
    value = fields["path"].strip()
    physical = fields["physical"].strip()
    column_name = not value or literal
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
    headers: HeaderRoles,
) -> tuple[Material, PreparedWorkbook]:
    """Read declared fields; optionally keep other content for document extraction.

    A connection attachment can be a dictionary, a guide, or both. Reference segments
    stay separate from typed declarations so extraction skips only what was fully read.
    A table is read by its header row as `headers` reads it (core.documents.header_roles:
    which column holds a table's name, a field, a code, read by a model): a sheet with no
    header so read is no table.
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
            heading = Header(index={})
            names: list[str] = []
            batch: list[tuple[int, list[str]]] = []
            references: list[list[str]] = []
            # A lone cell above a table's header titles it (a section: `Billing codes`).
            section = pending = ""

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
                heading: Header,
                names: list[str],
                batch: list[tuple[int, list[str]]],
                section: str,
            ) -> None:
                if not batch:
                    return
                header = heading.index
                text = _table([names, *(values for _, values in batch)])
                segment = Segment(index=len(segments), kind="sheet", title=title, text=text)
                segments.append(segment)
                if not include_references or not any(
                    value.strip()
                    # A row's own number (its header's row_number role) is no content.
                    and column not in header.values()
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

                    if "code" in header:
                        written = _code_fields(fields, heading)
                        found = code_entry(
                            get("code"),
                            get("meaning"),
                            get("category"),
                            get("display"),
                            marker=heading.display_marker,
                        )
                        if not written or found is None:
                            continue
                        column = header["meaning"] if get("meaning").strip() else header["code"]
                        quote = _cell(values[column])[:200]
                        row_start = offsets[i + 2]
                        start = row_start + 2 + sum(len(_cell(v)) + 3 for v in values[:column])
                        if text[start : start + len(quote)] != quote:
                            raise ContextError("스키마 항목의 원문 위치를 확인하지 못했습니다.")
                        group, service = get("group").strip(), get("service").strip()
                        if "group" not in header and "service" not in header:
                            # A workbook may keep each service's codes on a sheet of its
                            # own, or under a section title: two services' collections of
                            # one name stay apart, and bind within their service (bind).
                            group, service = title, section
                        citation = Citation(
                            document_id=ref.document_id,
                            analysis_version=ref.analysis_version,
                            segment=segment.index,
                            sheet=title,
                            row=number,
                            cell=f"{get_column_letter(column + 1)}{number}",
                            quote=quote,
                            start=start,
                            end=start + len(quote),
                        )
                        for collection_name, path, physical in written:
                            identity = (group, service, collection_name, get("database").strip())
                            code_rows.append((identity, path, physical, found, citation))
                        if segment.index in schema_segments:
                            coded_rows.setdefault(title, set()).add(number)
                        continue
                    collection_name = get("collection").strip()
                    if not collection_name:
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
                    path, physical = _field(fields, heading.literal)
                    term = get("term").strip()
                    label = get("label").strip() if path else get("collection_label").strip()
                    description = "\n".join(
                        dict.fromkeys(text for text in (label, original_description) if text)
                    )
                    if get("example").strip() and path:
                        description += (
                            f"\n문서 예시(실제 데이터 표본 아님): {get('example').strip()}"
                        )
                    if (
                        _marked(get("partition"), heading.unmarked.get("partition", frozenset()))
                        and path
                    ):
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
                    if _marked(
                        get("primary_key"), heading.unmarked.get("primary_key", frozenset())
                    ):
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
                read = header_of(headers.of(sheet.title, number, values))
                found = _code_header(read) or _header(read)
                if found:
                    flush(sheet.title, heading, names, batch, section)
                    flush_references(sheet.title, references)
                    heading, names = found, values
                    section, pending = pending, ""
                    continue
                values += [""] * max(0, len(names) - len(values))
                fields = _fields(values, heading.index)
                path, _ = _field(fields, heading.literal)
                is_declaration = (
                    (fields["code"].strip() and _code_fields(fields, heading))
                    if "code" in heading.index
                    else fields["collection"].strip()
                    and (
                        path
                        or fields["term"].strip()
                        or fields["description"].strip()
                        or fields["collection_label"].strip()
                    )
                )
                if not is_declaration:
                    filled = [v.strip() for v in values if v.strip()]
                    pending = filled[0] if len(filled) == 1 else ""
                    if include_references:
                        flush(sheet.title, heading, names, batch, section)
                        references.append(values)
                        if len(references) >= limits.segment_rows:
                            flush_references(sheet.title, references)
                    continue
                flush_references(sheet.title, references)
                batch.append((number, values))
                if len(batch) >= limits.segment_rows:
                    flush(sheet.title, heading, names, batch, section)
            flush(sheet.title, heading, names, batch, section)
            flush_references(sheet.title, references)
            if not heading.index and not include_references:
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
    that name (within the group and service the row, its sheet or its section names:
    match.in_scope) when there is exactly one, wherever its sheet is; otherwise one of the
    row's own naming, its scope part of it, which binds to the datasets a collection of
    that name and scope was chosen for (bind). A field the
    dictionary declares keeps its declaration, the entries added to its description, so
    no second description competes with it."""
    import json

    warnings = []
    grouped: dict[tuple[str, tuple[str, ...], str], list[tuple[CodeEntry, Citation]]] = {}
    known = list(collections.values())
    for (group, service, name, database), path, physical, found, citation in rows:
        candidates, _ = in_scope(
            Collection(id="", group=group, service=service, name=name),
            [c for c in known if normalized(c.name) == normalized(name)],
            known,
        )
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
