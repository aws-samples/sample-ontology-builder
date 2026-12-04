"""A fake of the header-role model (core.documents.header_roles) for tests: it answers
the rows it is shown with the roles a reader would give the headers these tests write.
The words are the tests' own sheets', not the product's: the product reads headers by
the model only."""

import re
import unicodedata
from typing import Any

from core.documents.header_roles import HeaderRoles, read_header_roles, workbook_candidates

# The headers the tests' sheets write, by the role a reader gives them.
_WRITTEN = {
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
    "column": {"컬럼명", "칼럼명", "필드명", "columnname", "fieldname"},
    "path": {"필드경로", "컬럼경로", "fieldpath", "columnpath", "path", "column", "필드"},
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
    "code": {"코드", "코드값", "code", "codevalue", "값", "value"},
    "meaning": {"코드명", "코드설명", "의미", "codename", "label"},
    "category": {"분류", "범주", "카테고리", "구분값", "category", "classification"},
    "display": {
        "화면표시",
        "화면표시명",
        "표시명",
        "표시",
        "화면명",
        "display",
        "displayname",
        "displaylabel",
        "screenlabel",
        "uilabel",
    },
    "code_set": {"codeset", "codegroup", "groupcode", "코드그룹", "코드그룹명", "코드구분"},
    "version": {"version", "버전", "バージョン"},
    "product": {"product", "제품", "製品"},
    "period": {"period", "기간", "期間"},
    "issuer": {"issuer", "발급주체"},
    "row_number": {"no", "순번", "번호", "#"},
}
_UNMARKED = {"n", "no", "false", "0", "없음", "아니오"}
_DISPLAY_WORDS = re.compile(
    r"화면\s*표시(?:명)?|display(?:ed)?(?:\s*(?:as|label|name))?|screen(?:\s*label)?", re.I
)


def _key(text: str) -> str:
    return re.sub(r"[\s_\-().]+", "", unicodedata.normalize("NFKC", text)).casefold()


def _role(word: str, coded: bool) -> str | None:
    key = _key(word)
    if coded and key in _WRITTEN["description"] | _WRITTEN["meaning"]:
        return "meaning"
    if key in _WRITTEN["meaning"] and not coded:
        return None
    return next((role for role, names in _WRITTEN.items() if key in names), None)


def answer(body: dict[str, Any]) -> dict[str, Any]:
    """The model's answer to one batch of candidate rows."""
    rows = []
    for row in body["rows"]:
        cells = row["cells"]
        coded = any(_key(c) in _WRITTEN["code"] for c in cells)
        columns = []
        for index, cell in enumerate(cells):
            role = _role(cell, coded) if cell.strip() else None
            if role is None or any(c["role"] == role for c in columns):
                continue
            samples = row["samples"].get(str(index), row["samples"].get(index, []))
            column: dict[str, Any] = {"column": index, "role": role}
            if role in {"primary_key", "partition"}:
                column["unmarked"] = [v for v in samples if _key(v) in _UNMARKED]
            if role in {"meaning", "category"}:
                found = next((m for v in samples if (m := _DISPLAY_WORDS.search(v))), None)
                column["display_marker"] = found.group(0) if found else ""
            columns.append(column)
        rows.append(
            {
                "sheet": row["sheet"],
                "row": row["row"],
                "header": len(columns) >= 2,
                "columns": columns,
            }
        )
    return {"output": {"message": {"content": [{"toolUse": {"input": {"rows": rows}}}]}}}


def roles_of(data: bytes) -> HeaderRoles:
    """A workbook's header rows as the fake reads them."""
    return read_header_roles(workbook_candidates(data), answer)


class HeaderClient:
    """A model client answering only the header-role call (anything else fails)."""

    def converse(self, **request: Any) -> dict[str, Any]:
        import json

        if request.get("toolConfig", {}).get("toolChoice", {}).get("tool", {}).get("name") != (
            "record_header_roles"
        ):
            raise AssertionError("only the header-role call is answered here")
        return answer(json.loads(request["messages"][0]["content"][0]["text"]))


def segment_roles(segments: list[Any]) -> HeaderRoles:
    """The header rows of a sheet's stored segments (their cells), as the fake reads them."""
    from openpyxl.utils import column_index_from_string
    from openpyxl.utils.cell import coordinate_from_string

    from core.documents.header_roles import candidates

    sheets: dict[str, dict[int, dict[int, str]]] = {}
    for segment in segments:
        for cell in segment.cells:
            letter, number = coordinate_from_string(cell.address)
            row = sheets.setdefault(segment.title, {}).setdefault(number, {})
            row[column_index_from_string(letter) - 1] = cell.value
    rows = [
        (title, [(n, [r.get(i, "") for i in range(max(r) + 1)]) for n, r in sorted(found.items())])
        for title, found in sheets.items()
    ]
    return read_header_roles(candidates(rows), answer)


def read_schema(data: bytes, *args: Any, **kwargs: Any) -> Any:
    from core.source_context import schema_sheet

    return schema_sheet.read_schema(data, *args, headers=roles_of(data), **kwargs)


def read_workbook(data: bytes, *args: Any, **kwargs: Any) -> Any:
    from core.source_context import workbook

    return workbook.read_workbook(data, *args, headers=roles_of(data), **kwargs)


def with_code_tables(material: Any, data: bytes) -> Any:
    from core.source_context import workbook

    return workbook.with_code_tables(material, data, roles_of(data))
