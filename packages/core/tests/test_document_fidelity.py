"""Content that used to disappear stays available before any model is invoked."""

import io
from zipfile import ZipFile

import pytest
from docx import Document
from openpyxl import Workbook
from openpyxl.comments import Comment
from PIL import Image

from core.documents.extract import Validated
from core.documents.model import DocumentCell, Segment
from core.documents.overview import PART_CHARS, summarize_document
from core.documents.prepare import UnsupportedDocument, prepare
from core.source_context.model import MaterialRef
from core.source_context.schema_sheet import read_schema


def empty(summary=""):
    return Validated(
        summary=summary,
        entities=[],
        relations=[],
        statements=[],
        class_proposals=[],
        relation_proposals=[],
        rejected=[],
    )


def answer(findings, purpose="구독 정책의 적용 기준"):
    return {
        "output": {
            "message": {
                "content": [
                    {
                        "toolUse": {
                            "input": {
                                "document_type": "업무 정책",
                                "purpose": purpose,
                                "topics": ["구독"],
                                "findings": findings,
                            }
                        }
                    }
                ]
            }
        }
    }


def test_word_preserves_headers_footers_and_embedded_images():
    doc = Document()
    doc.sections[0].header.paragraphs[0].text = "문서의 적용 범위"
    doc.sections[0].footer.paragraphs[0].text = "개정일 2026-01-01"
    doc.add_paragraph("구독은 30일 동안 유효하다.")
    image = io.BytesIO()
    Image.new("RGB", (60, 40), "blue").save(image, "PNG")
    image.seek(0)
    doc.add_picture(image)
    data = io.BytesIO()
    doc.save(data)
    result = prepare(
        "policy.docx",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        data.getvalue(),
    )
    text = "\n".join(s.text for s in result.segments)
    assert "문서의 적용 범위" in text and "개정일 2026-01-01" in text
    assert "구독은 30일 동안 유효하다." in text
    assert len(result.images) == 1
    assert result.unread == list(result.images)
    assert all(s.source_text is not None for s in result.segments)


def test_spreadsheet_preserves_formulas_comments_cell_addresses_and_multiple_regions():
    book = Workbook()
    sheet = book.active
    sheet.title = "Budget"
    sheet.merge_cells("A1:C1")
    sheet["A1"] = "Amounts in thousands"
    sheet.append(["Period", "Amount", "Explanation"])
    sheet.append(["January", 10, "first line\nsecond line"])
    sheet["B3"].comment = Comment("Excludes cancellations", "fixture")
    sheet.append(["Total", "=SUM(B3:B3)"])
    sheet.append([])
    sheet.append(["Other table", "Value"])
    sheet.append(["Active", 5])
    data = io.BytesIO()
    book.save(data)
    book.close()
    result = prepare(
        "budget.xlsx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        data.getvalue(),
    )
    text = "\n".join(s.text for s in result.segments)
    assert "first line\nsecond line" in text
    assert "Excludes cancellations" in text and "=SUM(B3:B3)" in text
    assert len(result.segments) == 2
    cells = {cell.address: cell for s in result.segments for cell in s.cells}
    assert cells["B4"].formula == "=SUM(B3:B3)"
    assert cells["B4"].cached_value is None  # no invented or silently calculated result
    assert cells["B3"].value == "10"
    assert cells["B3"].comment == "Excludes cancellations"
    assert "A1:C1" in result.segments[0].merged_ranges


def test_office_external_entities_are_refused_before_native_reading():
    book = Workbook()
    original = io.BytesIO()
    book.save(original)
    changed = io.BytesIO()
    with ZipFile(io.BytesIO(original.getvalue())) as before, ZipFile(changed, "w") as after:
        for item in before.infolist():
            content = before.read(item)
            if item.filename == "xl/workbook.xml":
                content = b'<!DOCTYPE workbook [<!ENTITY x SYSTEM "file:///not-read">]>' + content
            after.writestr(item, content)
    with pytest.raises(UnsupportedDocument, match="외부 XML"):
        prepare(
            "a.xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            changed.getvalue(),
        )


def test_schema_overview_is_one_document_summary_not_a_label_for_every_batch():
    book = Workbook()
    book.active.append(["테이블명", "컬럼명", "설명"])
    book.active.append(["members", "id", "회원 번호"])
    data = io.BytesIO()
    book.save(data)
    material, prepared = read_schema(
        data.getvalue(),
        MaterialRef(
            document_id="doc",
            purpose="schema",
            analysis_version=1,
        ),
    )
    result = summarize_document(
        prepared.segments,
        empty("\n\n".join(["스키마 설명 자료"] * 8)),
        material,
    )
    assert "테이블·컬렉션 1개와 필드 1개" in result.summary
    assert "스키마 설명 자료" not in result.summary
    assert result.overview.schema_names == ["members"]


def test_document_findings_require_real_quotes_and_do_not_invent_numbers():
    segment = Segment(index=0, kind="section", text="구독은 30일 동안 유효하다.")
    findings = [
        {
            "text": "구독은 30일 동안 유효하다.",
            "kind": "rule",
            "quote": {"segment": 0, "quote": "구독은 30일 동안 유효하다."},
        },
        {
            "text": "구독은 90일 동안 유효하다.",
            "kind": "rule",
            "quote": {"segment": 0, "quote": "구독은 30일 동안 유효하다."},
        },
        {"text": "다른 문서의 규칙", "quote": {"segment": 99, "quote": "없는 원문"}},
    ]
    result = summarize_document([segment], empty(), invoke=lambda _: answer(findings))
    assert len(result.overview.findings) == 1
    assert "90일" not in result.summary
    assert result.overview.issues
    [statement] = result.statements
    assert statement.kind == "rule" and statement.evidence.quote == segment.text


def test_large_document_summary_input_keeps_the_tail_instead_of_slicing_it_off():
    seen = []
    segment = Segment(index=4, kind="section", text="x" * (PART_CHARS + 500) + "LAST_REQUIREMENT")

    def invoke(body):
        seen.extend(body.get("sections", []))
        return answer([])

    summarize_document([segment], empty(), invoke=invoke)
    assert "".join(section["text"] for section in seen) == segment.text
    assert seen[-1]["segment"] == 4


def test_cell_addresses_are_not_mistaken_for_factual_numbers_in_a_summary():
    segment = Segment(
        index=0,
        kind="sheet",
        title="Sheet",
        text="수식: =SUM(B3:B4)\n기한: 30일",
        cells=[
            DocumentCell(address="B3", value="10"),
            DocumentCell(address="B4", value="20"),
            DocumentCell(address="B5", value="=SUM(B3:B4)", formula="=SUM(B3:B4)"),
        ],
    )
    findings = [
        {
            "text": "B5 셀의 수식은 =SUM(B3:B4)이다.",
            "quote": {"segment": 0, "quote": "=SUM(B3:B4)"},
        },
        {"text": "기한은 3일이다.", "quote": {"segment": 0, "quote": "기한: 30일"}},
    ]
    result = summarize_document([segment], empty(), invoke=lambda _: answer(findings, "표 설명"))
    assert [finding.text for finding in result.overview.findings] == [
        "B5 셀의 수식은 =SUM(B3:B4)이다."
    ]


def test_a_finding_can_keep_distinct_quotes_for_multiple_rows_or_sections():
    segments = [
        Segment(index=0, kind="section", text="Plan A lasts 30 days."),
        Segment(index=1, kind="section", text="Plan B lasts 60 days."),
    ]
    result = summarize_document(
        segments,
        empty(),
        invoke=lambda _: answer(
            [
                {
                    "text": "Plan A는 30일, Plan B는 60일이다.",
                    "evidence": [
                        {"segment": 0, "quote": "Plan A lasts 30 days."},
                        {"segment": 1, "quote": "Plan B lasts 60 days."},
                    ],
                }
            ],
            "기간 비교",
        ),
    )
    assert len(result.overview.findings) == 1
    assert len(result.overview.findings[0].evidence) == 2
    assert not result.statements  # Do not turn two sources into a one-quote statement.


def test_a_long_document_s_overview_reads_its_segments_readings_not_its_text_again():
    """IDP's summary: built from what each segment's reading said (its summary and its
    statements with their quotes), a few large parts and their merge, never a call for
    each part of the raw text; its findings still cite the segments' own words."""
    import json

    from core.documents.model import DocumentStatement, Evidence, PageAnalysis

    segments, statements = [], []
    for i in range(1000):
        text = f"절 {i}: 기준 {i}은(는) 매주 검토한다. " + "세부 설명이 이어진다. " * 300
        segments.append(
            Segment(
                index=i,
                kind="section",
                title=f"절 {i}",
                text=text,
                analysis=PageAnalysis(summary=f"절 {i}의 검토 기준"),
            )
        )
        quote = f"기준 {i}은(는) 매주 검토한다."
        at = text.index(quote)
        statements.append(
            DocumentStatement(
                id=f"s{i}",
                kind="rule",
                text=f"기준 {i}은 매주 검토",
                evidence=Evidence(segment=i, start=at, end=at + len(quote), quote=quote),
            )
        )
    extracted = empty().model_copy(update={"statements": statements})
    asked = []

    def invoke(body):
        asked.append(len(json.dumps(body, ensure_ascii=False)))
        if "sections" in body:
            first = body["sections"][0]
            [said] = first["statements"]
            found = [
                {
                    "text": said["text"],
                    "quote": {"segment": first["segment"], "quote": said["quote"]},
                }
            ]
        else:
            found = body["section_findings"][:12]
        return answer(found)

    result = summarize_document(segments, extracted, invoke=invoke)
    raw = sum(len(s.text) for s in segments)
    # Some 4M characters of text; the overview reads a few hundred thousand, in a few calls.
    assert raw > 3_500_000
    assert len(asked) <= 40 and sum(asked) < raw / 10
    assert max(asked) < 100_000
    assert result.overview.findings and result.overview.method == "grounded"
    for finding in result.overview.findings:
        [evidence] = finding.evidence
        assert segments[evidence.segment].text[evidence.start : evidence.end] == evidence.quote


def test_an_office_file_past_the_page_limit_is_refused_before_its_pictures_are_read(
    monkeypatch,
):
    """Every embedded picture is a page to read: past the limit the file is refused by
    its code as the pictures are added, none of them encoded past it."""
    import core.documents.prepare as preparing
    from core.documents.prepare import UnsupportedDocument, prepare

    doc = Document()
    doc.add_paragraph("본문")
    for shade in range(4):  # four pictures, each its own (the same one is stored once)
        picture = io.BytesIO()
        Image.new("RGB", (4, 4), (shade * 60, 0, 0)).save(picture, format="PNG")
        doc.add_picture(io.BytesIO(picture.getvalue()))
    out = io.BytesIO()
    doc.save(out)
    encoded = []
    real = preparing._png
    monkeypatch.setattr(preparing, "_png", lambda data: encoded.append(1) or real(data))
    monkeypatch.setattr(preparing, "MAX_PAGES", 3)
    with pytest.raises(UnsupportedDocument, match=r"document\.too_many_pages"):
        prepare(
            "a.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            out.getvalue(),
        )
    assert len(encoded) <= 2
