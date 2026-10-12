"""Cut a document into segments: the units that are read, cited and shown.

A page of a PDF, a slide, a sheet, a section of a text. Each keeps its text as
markdown; a PDF page also keeps its image, for the viewer and for reading a page
that has no text layer (a scan). Images, scans, audio and video need a model or a
service to become text: `Prepared.unread` names those segments, and the pipeline
fills them in.
"""

import html
import io
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import ClassVar

from core.documents.layout import pdf_blocks
from core.documents.model import Segment

# A section longer than this is cut at paragraph boundaries.
MAX_SECTION_CHARS = 6000
# A PDF page with less text than this is read from its image.
MIN_PAGE_TEXT = 40
MAX_SHEET_ROWS = 200
PAGE_SCALE = 2.5  # 180 dpi, retaining small text for region reading.
MAX_PAGES = 300
MAX_IMAGE_PIXELS = 30_000_000
ImageSink = Callable[[int, bytes], str]


class UnsupportedDocument(ValueError):
    """The file cannot be cut into segments; the message says why, for the user."""


@dataclass
class Prepared:
    segments: list[Segment]
    # PNG bytes by segment index, to be stored beside the segments.
    images: dict[int, bytes] = field(default_factory=dict)
    # Segments whose text must be read from their image or media.
    unread: list[int] = field(default_factory=list)


def prepare(
    name: str, media_type: str, data: bytes, *, image_sink: ImageSink | None = None
) -> Prepared:
    if media_type == "application/pdf":
        return _pdf(data, image_sink)
    if media_type.startswith("image/"):
        from PIL import Image

        prepared = Prepared(segments=[])
        with Image.open(io.BytesIO(data)) as image:
            count = getattr(image, "n_frames", 1)
            if count > MAX_PAGES:
                raise UnsupportedDocument("이미지 문서의 페이지 수가 상한을 넘었습니다.")
            for index in range(count):
                image.seek(index)
                if image.width * image.height > MAX_IMAGE_PIXELS:
                    raise UnsupportedDocument("이미지의 픽셀 수가 상한을 넘었습니다.")
                frame = io.BytesIO()
                image.save(frame, format="PNG")
                encoded = _png(frame.getvalue())
                key = image_sink(index, encoded) if image_sink else None
                if not image_sink:
                    prepared.images[index] = encoded
                prepared.segments.append(
                    Segment(
                        index=index,
                        kind="page",
                        page=index + 1,
                        text="",
                        source_text="",
                        image_key=key,
                    )
                )
                prepared.unread.append(index)
        return prepared
    if media_type.endswith("wordprocessingml.document"):
        from core.documents.office import read_word

        return read_word(data)
    if media_type.endswith("presentationml.presentation"):
        from core.documents.archive import office_archive
        from core.documents.office import enrich_slides

        with office_archive(data):
            return enrich_slides(data, _pptx(data))
    if media_type.endswith("spreadsheetml.sheet"):
        from core.documents.spreadsheet import read_spreadsheet

        return read_spreadsheet(data)
    if media_type == "text/html":
        return _sections(_html(data.decode("utf-8", errors="replace")))
    if media_type in {"text/plain", "text/markdown"}:
        return _sections(data.decode("utf-8-sig", errors="replace"))
    raise UnsupportedDocument(f"{name}: 이 형식은 조각으로 나눌 수 없습니다 ({media_type}).")


def _png(data: bytes) -> bytes:
    from PIL import Image, ImageOps

    with Image.open(io.BytesIO(data)) as image:
        if image.width * image.height > MAX_IMAGE_PIXELS:
            raise UnsupportedDocument("이미지의 픽셀 수가 상한을 넘었습니다.")
        out = io.BytesIO()
        ImageOps.exif_transpose(image).convert("RGB").save(out, format="PNG")
        return out.getvalue()


def _pdf(data: bytes, image_sink: ImageSink | None = None) -> Prepared:
    import pypdfium2

    try:
        pdf = pypdfium2.PdfDocument(data)
    except pypdfium2.PdfiumError as error:
        raise UnsupportedDocument(f"PDF를 열 수 없습니다: {error}") from error
    prepared = Prepared(segments=[])
    try:
        if len(pdf) > MAX_PAGES:
            raise UnsupportedDocument("PDF의 페이지 수가 상한을 넘었습니다.")
        for index in range(len(pdf)):
            page = pdf[index]
            try:
                width, height = page.get_size()
                if not all(math.isfinite(v) and v > 0 for v in (width, height)):
                    raise UnsupportedDocument("PDF 페이지 크기가 유효하지 않습니다.")
                text_page = page.get_textpage()
                try:
                    blocks = pdf_blocks(text_page, width, height)
                finally:
                    text_page.close()
                text = "\n".join(b.text for b in blocks)
                scale = min(PAGE_SCALE, math.sqrt(MAX_IMAGE_PIXELS / (width * height)))
                bitmap = page.render(scale=scale)
                try:
                    image = bitmap.to_pil()
                    try:
                        out = io.BytesIO()
                        image.save(out, format="PNG")
                        encoded = out.getvalue()
                    finally:
                        image.close()
                finally:
                    bitmap.close()
                key = image_sink(index, encoded) if image_sink else None
                if not image_sink:
                    prepared.images[index] = encoded
                if len(text) < MIN_PAGE_TEXT:
                    prepared.unread.append(index)
                    text, blocks = "", []
                prepared.segments.append(
                    Segment(
                        index=index,
                        kind="page",
                        page=index + 1,
                        text=text,
                        source_text=text,
                        blocks=blocks,
                        image_key=key,
                    )
                )
            finally:
                page.close()
    finally:
        pdf.close()
    return prepared


def _tidy(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _sections(markdown: str) -> Prepared:
    """Headings start sections; a long section is cut at paragraph boundaries."""
    sections: list[tuple[str, str]] = []
    title, lines = "", []
    for line in _tidy(markdown).split("\n"):
        heading = re.match(r"^#{1,3}\s+(.*)", line)
        if heading and lines and any(item.strip() for item in lines):
            sections.append((title, "\n".join(lines).strip()))
            lines = []
        if heading:
            title = heading.group(1).strip()
        lines.append(line)
    if any(item.strip() for item in lines):
        sections.append((title, "\n".join(lines).strip()))
    segments: list[Segment] = []
    for title, text in sections:
        for piece in _cut(text):
            segments.append(Segment(index=len(segments), kind="section", title=title, text=piece))
    if not segments:
        raise UnsupportedDocument("문서에 읽을 글이 없습니다.")
    return Prepared(segments=segments)


def _cut(text: str) -> list[str]:
    if len(text) <= MAX_SECTION_CHARS:
        return [text]
    pieces, current = [], ""
    for paragraph in text.split("\n\n"):
        while len(paragraph) > MAX_SECTION_CHARS:
            if current:
                pieces.append(current)
                current = ""
            pieces.append(paragraph[:MAX_SECTION_CHARS])
            paragraph = paragraph[MAX_SECTION_CHARS:]
        if current and len(current) + 2 + len(paragraph) > MAX_SECTION_CHARS:
            pieces.append(current)
            current = paragraph
        else:
            current = f"{current}\n\n{paragraph}" if current else paragraph
    if current:
        pieces.append(current)
    return pieces


def _table(rows: list[list[str]]) -> str:
    rows = [
        [(cell or "").replace("|", "\\|").replace("\n", " ").strip() for cell in r] for r in rows
    ]
    rows = [r for r in rows if any(r)]
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    lines = ["| " + " | ".join(rows[0]) + " |", "|" + " --- |" * width]
    lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return "\n".join(lines)


def _docx(data: bytes) -> str:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    try:
        document = docx.Document(io.BytesIO(data))
    except Exception as error:  # python-docx raises several kinds for a broken file
        raise UnsupportedDocument(f"Word 문서를 열 수 없습니다: {error}") from error
    parts = []
    for block in document.iter_inner_content():
        if isinstance(block, Paragraph):
            text = block.text.strip()
            if not text:
                continue
            style = (block.style.name or "") if block.style else ""
            level = re.match(r"Heading (\d)", style)
            parts.append(f"{'#' * min(int(level.group(1)), 3)} {text}" if level else text)
        elif isinstance(block, Table):
            parts.append(_table([[cell.text for cell in row.cells] for row in block.rows]))
    return "\n\n".join(p for p in parts if p)


def _pptx(data: bytes) -> Prepared:
    from pptx import Presentation

    try:
        deck = Presentation(io.BytesIO(data))
    except Exception as error:
        raise UnsupportedDocument(f"PowerPoint 문서를 열 수 없습니다: {error}") from error
    segments = []
    for number, slide in enumerate(deck.slides, start=1):
        title = slide.shapes.title.text.strip() if slide.shapes.title is not None else ""
        parts = [f"# {title}"] if title else []
        for shape in slide.shapes:
            if shape == slide.shapes.title:
                continue
            if shape.has_text_frame and shape.text_frame.text.strip():
                parts.append(shape.text_frame.text.strip())
            if shape.has_table:
                rows = [[cell.text for cell in row.cells] for row in shape.table.rows]
                parts.append(_table(rows))
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame.text.strip():
            parts.append("발표자 노트:\n" + slide.notes_slide.notes_text_frame.text.strip())
        segments.append(
            Segment(
                index=number - 1,
                kind="slide",
                page=number,
                title=title,
                text="\n\n".join(p for p in parts if p),
            )
        )
    if not segments:
        raise UnsupportedDocument("슬라이드가 없습니다.")
    return Prepared(segments=segments)


def _xlsx(data: bytes) -> Prepared:
    from openpyxl import load_workbook

    try:
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as error:
        raise UnsupportedDocument(f"Excel 문서를 열 수 없습니다: {error}") from error
    segments = []
    for sheet in book.worksheets:
        rows = [
            ["" if v is None else str(v) for v in row] for row in sheet.iter_rows(values_only=True)
        ]
        rows = [r for r in rows if any(c.strip() for c in r)]
        for start in range(0, max(len(rows), 1), MAX_SHEET_ROWS):
            chunk = rows[start : start + MAX_SHEET_ROWS]
            # Every piece repeats the header row so it reads on its own.
            if start and rows:
                chunk = [rows[0], *chunk]
            text = _table(chunk)
            if text:
                segments.append(
                    Segment(index=len(segments), kind="sheet", title=sheet.title, text=text)
                )
    if not segments:
        raise UnsupportedDocument("시트에 값이 없습니다.")
    return Prepared(segments=segments)


class _Markdown(HTMLParser):
    """HTML as markdown enough to read and cite: headings, paragraphs, list items, cells."""

    _BLOCKS: ClassVar = {"p", "div", "section", "article", "br", "li", "tr", "table", "ul", "ol"}
    _SKIP: ClassVar = {"script", "style", "noscript", "head"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in self._SKIP:
            self._skip += 1
        elif re.fullmatch(r"h[1-6]", tag):
            self.parts.append("\n\n" + "#" * min(int(tag[1]), 3) + " ")
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag in {"td", "th"}:
            self.parts.append(" | ")
        elif tag in self._BLOCKS:
            self.parts.append("\n\n" if tag != "tr" else "\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP:
            self._skip = max(0, self._skip - 1)
        elif re.fullmatch(r"h[1-6]", tag):
            self.parts.append("\n\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(re.sub(r"\s+", " ", data))


def _html(text: str) -> str:
    parser = _Markdown()
    parser.feed(text)
    body = html.unescape("".join(parser.parts))
    return "\n".join(line.strip() for line in body.split("\n"))
