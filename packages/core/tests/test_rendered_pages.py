"""An Office file's own text placed on the pages its rendering drew (rendering.page_placer)."""

from core.documents.extract import Validated
from core.documents.model import (
    Attribute,
    Block,
    Box,
    DocumentEntity,
    DocumentStatement,
    Evidence,
    Segment,
)
from core.documents.rendering import on_rendered_pages, page_placer


def page(index: int, number: int, lines: list[str]) -> Segment:
    """A rendered page: its text layer's lines, one under the other."""
    return Segment(
        index=index,
        kind="page",
        page=number,
        origin="rendered",
        text="\n".join(lines),
        blocks=[
            Block(text=line, box=Box(left=0.1, top=0.1 * (n + 1), width=0.8, height=0.04))
            for n, line in enumerate(lines)
        ],
    )


def native(index: int, text: str, kind: str = "section", number: int | None = None) -> Segment:
    return Segment(index=index, kind=kind, page=number, text=text)  # type: ignore[arg-type]


def quoted(segment: Segment, quote: str) -> Evidence:
    start = segment.text.index(quote)
    return Evidence(segment=segment.index, quote=quote, start=start, end=start + len(quote))


def test_a_quote_of_the_files_own_text_is_lit_where_its_page_draws_it():
    pages = [
        page(0, 1, ["유지보수 서비스 계약서", "갑은 다음 달", "15 일까지 지급한다 ."]),
        page(1, 2, ["| 등급 | 시간 |", "1 등급 4 시간"]),
    ]
    section = native(2, "갑은 다음 달 15일까지 지급한다.\n\n| 1등급 | 4시간 |\n\n# 부칙")
    placed = page_placer([*pages, section])

    # Spaced apart by the text layer, across two lines: both lines.
    paid = placed(quoted(section, "갑은 다음 달 15일까지 지급한다"))
    assert paid.page is not None and paid.page.segment == 0
    assert (paid.page.box.top, round(paid.page.box.height, 2)) == (0.2, 0.14)
    # A table's row quoted with its markdown rules, drawn without them.
    row = placed(quoted(section, "| 1등급 | 4시간 |"))
    assert row.page is not None and row.page.segment == 1
    # Never drawn on any page: left as it is, with its own place in the text.
    unseen = placed(quoted(section, "# 부칙"))
    assert unseen.page is None and unseen == quoted(section, "# 부칙")


def test_a_slide_is_placed_on_its_own_page_and_a_quote_on_two_pages_on_neither():
    pages = [page(0, 1, ["회의 안건", "매출 점검"]), page(1, 2, ["매출 점검", "다음 계획"])]
    second = native(2, "매출 점검\n다음 계획", kind="slide", number=2)
    section = native(3, "매출 점검")
    placed = page_placer([*pages, second, section])

    # Both pages have it; the slide's number says which one draws it.
    on_slide = placed(quoted(second, "매출 점검"))
    assert on_slide.page is not None and on_slide.page.segment == 1
    # With no number to tell them apart, a guess could light the wrong page.
    assert placed(quoted(section, "매출 점검")).page is None


def test_a_quote_with_its_own_box_or_on_a_page_already_is_kept_and_all_kinds_are_placed():
    pages = [page(0, 1, ["NPU는 첫 결제일이 기준일인 유저다.", "담당: 운영팀"])]
    section = native(1, "NPU는 첫 결제일이 기준일인 유저다. 담당: 운영팀")
    on_page = Evidence(
        segment=0, quote="담당: 운영팀", start=24, end=31, box=pages[0].blocks[1].box
    )
    read = Validated(
        summary="",
        entities=[
            DocumentEntity(
                id="e1",
                concept="team",
                name="운영팀",
                mentions=[quoted(section, "운영팀"), on_page],
                attributes=[
                    Attribute(name="역할", value="담당", evidence=quoted(section, "담당: 운영팀"))
                ],
            )
        ],
        relations=[],
        statements=[
            DocumentStatement(
                id="s1",
                kind="definition",
                term="NPU",
                text="NPU는 첫 결제일이 기준일인 유저다.",
                evidence=quoted(section, "NPU는 첫 결제일이 기준일인 유저다."),
            )
        ],
        class_proposals=[],
        relation_proposals=[],
        rejected=[],
    )
    out = on_rendered_pages(read, [*pages, section])
    [entity] = out.entities
    assert entity.mentions[0].page is not None
    assert entity.mentions[1] == on_page  # on the page already: as it was
    assert entity.attributes[0].evidence.page is not None
    assert out.statements[0].evidence.page is not None
    # A document with no rendered pages reads as before; unplaced evidence is stored as before.
    assert on_rendered_pages(read, [section]) == read
    assert "page" not in quoted(section, "운영팀").model_dump()
