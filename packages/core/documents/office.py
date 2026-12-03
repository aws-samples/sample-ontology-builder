"""Office native content, including parts a paragraph-only reader cannot see."""

from typing import TYPE_CHECKING

# A document's own XML, parsed with entities and DTDs refused (a customer's file).
from defusedxml import ElementTree as ET

from core.documents.archive import office_archive
from core.documents.model import Segment

if TYPE_CHECKING:
    from core.documents.prepare import Prepared


def _xml_text(data: bytes) -> str:
    root = ET.fromstring(data)
    return "\n".join(
        "".join(e.text or "" for e in paragraph.iter() if e.tag.endswith("}t"))
        for paragraph in root.iter()
        if paragraph.tag.endswith("}p")
    ).strip()


def read_word(data: bytes) -> Prepared:
    from core.documents.prepare import (
        Prepared,
        UnsupportedDocument,
        _docx,
        _png,
        _sections,
        room_for,
    )

    with office_archive(data) as archive:
        # The main body keeps paragraphs, tables, and heading order.
        body = _docx(data)
        extra = []
        for name in archive.namelist():
            if name.startswith(
                ("word/header", "word/footer", "word/footnotes", "word/endnotes")
            ) and name.endswith(".xml"):
                text = _xml_text(archive.read(name))
                if text:
                    extra.append(f"## {name.rsplit('/', 1)[-1]}\n\n{text}")
        root = ET.fromstring(archive.read("word/document.xml"))
        for number, box in enumerate(
            (element for element in root.iter() if element.tag.endswith("}txbxContent")), 1
        ):
            text = _xml_text(ET.tostring(box))
            if text:
                extra.append(f"## 텍스트 상자 {number}\n\n{text}")
        text = "\n\n".join([body, *extra]).strip()
        prepared = _sections(text) if text else Prepared(segments=[])
        for segment in prepared.segments:
            segment.source_text = segment.text
        for name in archive.namelist():
            if not name.startswith("word/media/"):
                continue
            room_for(prepared)
            index = len(prepared.segments)
            try:
                image = _png(archive.read(name))
            except Exception as error:
                if not prepared.segments:
                    prepared.segments.append(
                        Segment(
                            index=0,
                            kind="section",
                            title="삽입 그림",
                            text="",
                        )
                    )
                prepared.segments[-1].issues.append(
                    f"{name.rsplit('/', 1)[-1]}: 이미지 준비 실패({type(error).__name__})"
                )
                continue
            prepared.images[index] = image
            prepared.segments.append(
                Segment(
                    index=index,
                    kind="section",
                    title=f"삽입 그림 · {name.rsplit('/', 1)[-1]}",
                    text="",
                    source_text="",
                )
            )
            prepared.unread.append(index)
        for name in archive.namelist():
            if name.startswith("word/charts/") and name.endswith(".xml"):
                root = ET.fromstring(archive.read(name))
                text = "\n".join(
                    f"{element.tag.rsplit('}', 1)[-1]}: {element.text}"
                    for element in root.iter()
                    if element.text and element.text.strip()
                )
                prepared.segments.append(
                    Segment(
                        index=len(prepared.segments),
                        kind="section",
                        title=f"차트 · {name}",
                        text=text,
                        source_text=text,
                        issues=[
                            "차트 데이터·참조를 읽었습니다. 시각적 배치는 렌더링이 필요합니다."
                        ],
                        render_resolves=[
                            "차트 데이터·참조를 읽었습니다. 시각적 배치는 렌더링이 필요합니다."
                        ],
                    )
                )
    if not prepared.segments:
        raise UnsupportedDocument("Word 문서에 읽을 내용이 없습니다.")
    return prepared


def enrich_slides(data: bytes, prepared: Prepared) -> Prepared:
    """Preserve embedded pictures and diagram/chart text alongside native slide text."""
    from core.documents.prepare import _png, room_for

    with office_archive(data) as archive:
        for segment in prepared.segments:
            segment.source_text = segment.text
        for name in archive.namelist():
            if name.startswith("ppt/media/"):
                room_for(prepared)
                try:
                    image = _png(archive.read(name))
                except Exception as error:
                    prepared.segments[-1].issues.append(
                        f"{name.rsplit('/', 1)[-1]}: 이미지 준비 실패({type(error).__name__})"
                    )
                    continue
                index = len(prepared.segments)
                prepared.images[index] = image
                prepared.segments.append(
                    Segment(
                        index=index,
                        kind="slide",
                        title=f"삽입 그림 · {name.rsplit('/', 1)[-1]}",
                        text="",
                        source_text="",
                    )
                )
                prepared.unread.append(index)
            elif name.startswith(("ppt/charts/", "ppt/diagrams/")) and name.endswith(".xml"):
                root = ET.fromstring(archive.read(name))
                lines = [
                    f"{e.tag.rsplit('}', 1)[-1]}: {e.text}"
                    for e in root.iter()
                    if e.text and e.text.strip()
                ]
                if lines:
                    text = "\n".join(lines)
                    prepared.segments.append(
                        Segment(
                            index=len(prepared.segments),
                            kind="slide",
                            title=name,
                            text=text,
                            source_text=text,
                            issues=["도형·차트의 시각적 배치는 렌더링이 필요합니다."],
                            render_resolves=["도형·차트의 시각적 배치는 렌더링이 필요합니다."],
                        )
                    )
    return prepared
