"""An Office rendering supplements its native content; it is never the uploaded original."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.documents.prepare import Prepared

OFFICE_TYPES = {
    "application/msword": ".doc",
    "application/vnd.ms-powerpoint": ".ppt",
    "application/vnd.ms-excel": ".xls",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
}
MODERN_TYPES = {
    ".doc": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", ".docx"),
    ".ppt": ("application/vnd.openxmlformats-officedocument.presentationml.presentation", ".pptx"),
    ".xls": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".xlsx"),
}


@dataclass(frozen=True)
class OfficeRender:
    pdf: bytes
    reader: str
    native: bytes | None = None
    native_media_type: str = ""


def combine_rendering(
    native: Prepared, rendered: Prepared, *, native_first: bool, converted: bool = False
) -> tuple[Prepared, dict[int, int]]:
    from core.documents.prepare import Prepared

    # Page rendering determines which pictures are actually present in the document.
    # Native cells/text are still retained, including content outside Excel print areas.
    kept = [segment for segment in native.segments if segment.text.strip()]
    offset = 0 if native_first else len(rendered.segments)
    mapping = {segment.index: offset + i for i, segment in enumerate(kept)}
    native_segments = [
        segment.model_copy(
            update={
                "index": mapping[segment.index],
                "origin": "rendered" if converted else segment.origin,
                "issues": [issue for issue in segment.issues if "렌더링이 필요" not in issue],
            }
        )
        for segment in kept
    ]
    page_offset = len(native_segments) if native_first else 0
    pages = [
        segment.model_copy(update={"index": page_offset + segment.index, "origin": "rendered"})
        for segment in rendered.segments
    ]
    return Prepared(
        segments=(native_segments + pages) if native_first else (pages + native_segments),
        images={page_offset + index: data for index, data in rendered.images.items()},
        unread=[page_offset + index for index in rendered.unread],
    ), mapping
