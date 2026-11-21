from core.documents.layout import pdf_blocks


class Page:
    """A text layer as pdfium answers: its rectangles, and the text inside a region."""

    def __init__(self, glyphs: list[tuple[str, float, float, float, float]]) -> None:
        self.glyphs = glyphs  # (text, left, bottom, right, top)

    def count_rects(self) -> int:
        return len(self.glyphs)

    def get_rect(self, i: int) -> tuple[float, float, float, float]:
        return self.glyphs[i][1:]

    def get_text_bounded(self, left, bottom, right, top) -> str:
        inside = [
            g
            for g in self.glyphs
            if g[1] >= left - 0.01
            and g[3] <= right + 0.01
            and g[2] >= bottom - 0.01
            and g[4] <= top + 0.01
        ]
        words, previous = [], None
        for text, x0, _, r, _ in inside:
            if previous is not None and x0 - previous > 3:
                words.append(" ")
            words.append(text)
            previous = r
        return "".join(words)


def glyphs(text: str, left: float, top: float, size: float = 10) -> list:
    out, x = [], left
    for ch in text:
        if ch == " ":
            x += size * 0.6
            continue
        out.append((ch, x, top - size, x + size * 0.9, top))
        x += size
    return out


def test_a_layer_of_a_rectangle_a_character_reads_as_lines_with_their_spaces():
    page = Page(glyphs("총액 (Total Due)", 50, 700) + glyphs("소계 기준", 50, 680))
    blocks = pdf_blocks(page, 600, 800)
    assert [b.text for b in blocks] == ["총액 (Total Due)", "소계 기준"]
    assert blocks[0].box.top < blocks[1].box.top


def test_a_column_beside_stays_its_own_line():
    page = Page(glyphs("왼쪽 단", 50, 700) + glyphs("오른쪽 단", 320, 700))
    assert [b.text for b in pdf_blocks(page, 600, 800)] == ["왼쪽 단", "오른쪽 단"]


def test_a_table_row_quoted_as_a_line_is_found_between_its_cell_rules():
    from core.documents.extract import locate
    from core.documents.model import Segment

    text = "| 장애 등급 | 복구 목표 시간 |\n| 1등급(전체 중단) | 4시간 | 시간당 월 계약금의 2% |"
    segment = Segment(index=0, kind="page", text=text, source_text=text)
    found = locate(segment, "1등급 (전체 중단) 4시간 시간당 월 계약금의 2%")
    assert found is not None
    assert found.quote == "1등급(전체 중단) | 4시간 | 시간당 월 계약금의 2%"
    # The words themselves must still be the text's, in its order.
    assert locate(segment, "4시간 1등급") is None


def test_a_saying_read_from_the_text_and_its_rendered_page_is_one_only_when_alike():
    from core.documents.extract import Validated
    from core.documents.model import Box, DocumentStatement, Evidence
    from core.documents.resolve import merge_within

    def said(i, text, rendered=False):
        return DocumentStatement(
            id=f"s{i}",
            kind="rule",
            text=text,
            evidence=Evidence(
                segment=i,
                quote=text,
                start=0,
                end=len(text),
                box=Box(left=0, top=0, width=1, height=0.1) if rendered else None,
                origin="rendered" if rendered else "native",
            ),
        )

    def part(*statements):
        return Validated(
            summary="",
            entities=[],
            relations=[],
            statements=list(statements),
            class_proposals=[],
            relation_proposals=[],
            rejected=[],
        )

    merged = merge_within(
        [
            part(
                said(0, "환불 지급은 승인 후 3영업일 이내에 이뤄진다."),
                said(1, "2등급 장애는 시간당 월 계약금의 0.5%를 낸다."),
                said(2, "반품은 개봉한 상품을 포함한다."),
                said(3, "환불 지급은 승인 후 3영업일 이내에 이뤄진다."),
            ),
            part(
                said(10, "환불 지급은 승인 후 3영업일 이내에 이뤄진다", rendered=True),
                said(11, "2등급 장애는 시간당 월 계약금의 2%를 낸다.", rendered=True),
                said(12, "반품은 개봉한 상품을 제외한다.", rendered=True),
            ),
        ]
    )
    assert [(s.evidence.segment, s.text) for s in merged.statements] == [
        # The text's saying and its page's are one, kept as the page shows it.
        (10, "환불 지급은 승인 후 3영업일 이내에 이뤄진다"),
        (1, "2등급 장애는 시간당 월 계약금의 0.5%를 낸다."),
        (2, "반품은 개봉한 상품을 포함한다."),
        # The document saying it again elsewhere is a second saying.
        (3, "환불 지급은 승인 후 3영업일 이내에 이뤄진다."),
        # Other numbers, or one denying what the other says: two sayings.
        (11, "2등급 장애는 시간당 월 계약금의 2%를 낸다."),
        (12, "반품은 개봉한 상품을 제외한다."),
    ]
