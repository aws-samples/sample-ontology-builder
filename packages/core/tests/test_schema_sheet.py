"""Ordinary database specifications and JSON dictionaries share the same evidence contract."""

import io
import unicodedata
from collections import Counter
from dataclasses import replace

import pytest
from openpyxl import Workbook

from core.source_context.bind import accept, bind
from core.source_context.model import ContextError, Dataset, MaterialRef
from core.source_context.schema_sheet import SheetLimits
from core.sources.catalog import Column, Table
from core.sources.json_lineage import physical_catalog
from core.tests.header_fake import read_schema

REF = MaterialRef(document_id="schema", purpose="schema", analysis_version=1)
HEAD = [
    "구분",
    "DB명",
    "테이블명",
    "테이블한글명",
    "No.",
    "컬럼명",
    "데이터타입",
    "컬럼한글명",
    "파티션",
    "PK",
    "데이터 예시",
    "설명",
]


def workbook(sheets):
    book = Workbook()
    book.remove(book.active)
    for name, rows in sheets:
        sheet = book.create_sheet(name)
        for row in rows:
            sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    book.close()
    return out.getvalue()


def test_table_list_and_column_spec_keep_names_keys_examples_and_exact_cell_evidence():
    data = workbook(
        [
            (
                "tables",
                [
                    [],
                    ["NO", "구분", "DB명", "테이블명", "테이블한글명"],
                    [1, "회원", "DW", "MEMBERS", "회원 정보"],
                ],
            ),
            (
                "columns",
                [
                    HEAD,
                    [
                        "회원",
                        "DW",
                        "MEMBERS",
                        "회원 정보",
                        1,
                        "USER_ID",
                        "STRING",
                        "회원 ID",
                        None,
                        "V",
                        "sample-user",
                        "회원의 식별자",
                    ],
                    [],
                    [
                        "회원",
                        "DW",
                        "MEMBERS",
                        "회원 정보",
                        2,
                        "BASE_DT",
                        "STRING",
                        "기준일자",
                        "V",
                        "V",
                        "2026-01-01",
                        "집계 기준일자",
                    ],
                ],
            ),
        ]
    )
    material, prepared = read_schema(data, REF, replace(SheetLimits(), segment_rows=1))
    [collection] = material.collections
    assert (collection.name, collection.label, collection.group) == ("MEMBERS", "회원 정보", "회원")
    assert "DW" in collection.description
    assert Counter(c.kind for c in material.claims) == {"table": 1, "field": 2}
    assert not material.warnings
    fields = [c for c in material.claims if c.kind == "field"]
    assert [c.path for c in fields] == [["k:USER_ID"], ["k:BASE_DT"]]
    assert [c.physical_name for c in fields] == ["user_id", "base_dt"]
    assert fields[0].synonyms == ["회원 ID"]
    assert fields[0].declared_type == "STRING"
    assert fields[0].key_note == "PK: V"
    assert "문서 예시(실제 데이터 표본 아님): sample-user" in fields[0].description
    assert "문서의 파티션 표시: V" in fields[1].description
    assert fields[1].citation.cell == "L4"
    assert fields[1].citation.quote == "집계 기준일자"
    for claim in material.claims:
        c = claim.citation
        assert prepared.segments[c.segment].text[c.start : c.end] == c.quote


def test_uppercase_sql_columns_bind_to_captured_lowercase_identifiers_without_changing_types():
    material, _ = read_schema(
        workbook(
            [
                (
                    "columns",
                    [
                        HEAD,
                        [
                            "회원",
                            "DW",
                            "MEMBERS",
                            "회원 정보",
                            1,
                            "USER_ID",
                            "STRING",
                            "회원 ID",
                            None,
                            "V",
                            None,
                            "회원의 식별자",
                        ],
                    ],
                )
            ]
        ),
        REF,
    )
    table = Table(
        database="warehouse", name="members", columns=[Column(name="user_id", type="string")]
    )
    dataset = Dataset(
        id="data",
        source_id="source",
        root_table="warehouse.members",
        tables=["warehouse.members"],
        file_name="members",
    )
    context = bind("source", "catalog", [material], [dataset], [physical_catalog(table)])
    [binding] = context.bindings
    assert binding.status == "exact"
    assert binding.targets[0].column == "user_id" and binding.targets[0].type == "string"
    assert accept(context, [binding.id]).bindings[0].accepted


def test_a_declared_partition_column_binds_when_catalog_keeps_partition_keys_separately():
    material, _ = read_schema(
        workbook(
            [
                (
                    "spec",
                    [
                        HEAD,
                        [
                            "집계",
                            "DW",
                            "DAILY",
                            "일별 자료",
                            1,
                            "BASE_DT",
                            "STRING",
                            "기준일",
                            "V",
                            "V",
                            None,
                            "집계한 날짜",
                        ],
                    ],
                )
            ]
        ),
        REF,
    )
    table = Table(
        database="warehouse",
        name="daily",
        columns=[Column(name="id", type="string")],
        partition_keys=[Column(name="base_dt", type="string")],
    )
    dataset = Dataset(
        id="data",
        source_id="source",
        root_table=table.qualified_name,
        tables=[table.qualified_name],
        file_name=table.name,
    )
    context = bind("source", "catalog", [material], [dataset], [physical_catalog(table)])
    [binding] = context.bindings
    assert binding.status == "exact"
    assert binding.targets[0].column == "base_dt"


@pytest.mark.parametrize(
    "header",
    [
        ["table_name", "column_name", "data_type", "description"],
        ["Table Name", "Physical Column", "Data Type", "Description"],
        [
            unicodedata.normalize("NFD", text)
            for text in ["테이블명", "컬럼명", "데이터타입", "설명"]
        ],
    ],
)
def test_common_header_spellings_and_decomposed_korean_are_supported(header):
    material, _ = read_schema(
        workbook([("spec", [header, ["MEMBERS", "ID", "BIGINT", "회원 번호"]])]), REF
    )
    [claim] = material.claims
    assert claim.path == ["k:ID"] and claim.physical_name == "id"
    assert claim.declared_type == "BIGINT" and claim.description == "회원 번호"


def test_a_column_name_is_one_literal_key_but_a_json_field_path_retains_its_case_and_ancestry():
    material, _ = read_schema(
        workbook(
            [
                (
                    "sql",
                    [
                        ["테이블명", "컬럼명", "데이터타입", "설명"],
                        ["records", "a.b", "STRING", "문자열"],
                    ],
                ),
                (
                    "json",
                    [
                        ["컬렉션", "필드 경로", "물리 필드명", "타입", "설명"],
                        ["records", "Items[].UserID", "UserID", "String", "원본 JSON 식별자"],
                    ],
                ),
            ]
        ),
        REF,
    )
    assert material.claims[0].path == ["k:a.b"]
    assert material.claims[1].path == ["k:Items", "[]", "k:UserID"]
    assert material.claims[1].physical_name == "UserID"


def test_same_named_tables_from_two_databases_are_kept_apart():
    material, _ = read_schema(
        workbook(
            [
                (
                    "spec",
                    [
                        ["DB명", "테이블명", "컬럼명", "데이터타입", "설명"],
                        ["DW", "MEMBERS", "ID", "STRING", "회원"],
                        ["ARCHIVE", "MEMBERS", "ID", "STRING", "이전 회원"],
                    ],
                )
            ]
        ),
        REF,
    )
    assert len(material.collections) == 2
    assert material.claims[0].collection != material.claims[1].collection


def test_negative_key_and_partition_markers_do_not_declare_a_key_or_partition():
    material, _ = read_schema(
        workbook(
            [
                (
                    "spec",
                    [
                        HEAD,
                        [
                            "회원",
                            "DW",
                            "MEMBERS",
                            "회원 정보",
                            1,
                            "ID",
                            "STRING",
                            "번호",
                            "N",
                            "false",
                            None,
                            "설명",
                        ],
                    ],
                )
            ]
        ),
        REF,
    )
    [claim] = material.claims
    assert claim.key_note == ""
    assert "파티션" not in claim.description


def test_identical_words_in_several_cells_still_cite_the_description_cell():
    material, prepared = read_schema(
        workbook(
            [
                (
                    "spec",
                    [
                        ["테이블명", "컬럼명", "컬럼한글명", "설명"],
                        ["ID", "ID", "ID", "ID"],
                    ],
                )
            ]
        ),
        REF,
    )
    evidence = material.claims[0].citation
    line = prepared.segments[evidence.segment].text.splitlines(keepends=True)[2]
    row_start = prepared.segments[evidence.segment].text.index(line)
    assert evidence.cell == "D2" and evidence.start == row_start + len("| ID | ID | ID | ")
    assert prepared.segments[evidence.segment].text[evidence.start : evidence.end] == "ID"


def test_a_workbook_without_table_or_collection_headers_is_still_refused():
    with pytest.raises(ContextError, match="테이블명과 컬럼명"):
        read_schema(
            workbook([("queries", [["질문", "SQL"], ["회원 수", "SELECT count(*) FROM members"]])]),
            REF,
        )


def test_automatic_reading_keeps_prose_between_declarations_and_other_sheets():
    head = ["테이블명", "컬럼명", "데이터타입", "설명"]
    material, prepared = read_schema(
        workbook(
            [
                (
                    "spec",
                    [
                        ["집계일은 서울 시간 기준이다."],
                        head,
                        ["members", "id", "string", "회원 ID"],
                        ["탈퇴 회원은 활성 회원 집계에서 제외한다."],
                        head,
                        ["members", "state", "string", "회원 상태"],
                    ],
                ),
                ("terms", [["용어", "정의"], ["활성 회원", "탈퇴하지 않은 회원"]]),
            ]
        ),
        REF.model_copy(update={"purpose": "guide"}),
        include_references=True,
    )
    assert [claim.path for claim in material.claims] == [["k:id"], ["k:state"]]
    assert [claim.citation.row for claim in material.claims] == [3, 6]
    assert len(material.collections) == 1 and not material.warnings
    for claim in material.claims:
        c = claim.citation
        assert prepared.segments[c.segment].text[c.start : c.end] == c.quote
        assert c.segment in prepared.schema_segments
    reference_text = "\n".join(
        s.text for s in prepared.segments if s.index not in prepared.schema_segments
    )
    assert "집계일은 서울 시간 기준이다." in reference_text
    assert "탈퇴 회원은 활성 회원 집계에서 제외한다." in reference_text
    assert "탈퇴하지 않은 회원" in reference_text
    assert [s.index for s in prepared.segments] == list(range(len(prepared.segments)))


def test_automatic_reading_accepts_reference_workbooks_and_reads_beyond_200_rows():
    rows = [["질문", "SQL"]]
    rows.extend([f"질문 {i}", f"SELECT {i} AS sample"] for i in range(251))
    material, prepared = read_schema(workbook([("queries", rows)]), REF, include_references=True)
    assert not material.claims and not material.warnings
    assert not prepared.schema_segments
    text = "\n".join(s.text for s in prepared.segments)
    for i in range(251):
        assert f"SELECT {i} AS sample" in text


def test_schema_rows_with_additional_sql_or_notes_are_also_read_for_definitions():
    material, prepared = read_schema(
        workbook(
            [
                (
                    "mixed",
                    [
                        ["No.", "테이블명", "컬럼명", "설명", "샘플 SQL"],
                        [1, "members", "state", "회원 상태", "SELECT * FROM members"],
                    ],
                )
            ]
        ),
        REF,
        include_references=True,
    )
    assert len(material.claims) == 1
    assert not prepared.schema_segments
    assert len(prepared.segments) == 1
    assert "SELECT * FROM members" in prepared.segments[0].text


def test_automatic_reading_does_not_treat_workbook_limits_as_reference_fallbacks():
    with pytest.raises(ContextError, match="행 수"):
        read_schema(
            workbook([("queries", [["질문"], ["회원 수"], ["매출"]])]),
            REF,
            replace(SheetLimits(), rows=2),
            include_references=True,
        )
