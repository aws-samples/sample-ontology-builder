"""An Office rendering supplements its native content; it is never the uploaded original."""

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    from core.documents.extract import Validated
    from core.documents.model import Evidence, Segment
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
                # The issues its reader marked a page rendering resolves (Segment.render_resolves).
                "issues": [i for i in segment.issues if i not in segment.render_resolves],
                "render_resolves": [],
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


def _bare(ch: str) -> bool:
    return not ch.isspace() and ch != "|"


def _squeezed(text: str) -> tuple[list[int], str]:
    """The text's characters, spacing and a table's cell rules aside, with where each is."""
    kept = [i for i, ch in enumerate(text) if _bare(ch)]
    return kept, "".join(text[i] for i in kept)


def _drawn(page: tuple[list[int], str], quote: str) -> tuple[int, int] | None:
    """Where the page's text has the quote's characters, spacing and a table's cell rules
    aside: a rendered text layer spaces runs apart ("15 일까지" for "15일까지"), and a
    table's row is quoted with its markdown rules."""
    kept, squeezed = page
    # A heading's markdown mark ("# 11월 계획") is the native text's, not the page's.
    wanted = "".join(ch for ch in re.sub(r"(?m)^\s*#+\s", "", quote) if _bare(ch))
    at = squeezed.find(wanted) if wanted else -1
    if at < 0:
        return None
    return kept[at], kept[at + len(wanted) - 1] + 1


def page_placer(segments: list[Segment]) -> Callable[[Evidence], Evidence]:
    """A quote of an Office file's own text placed on the rendered page that draws it: its
    slide's page when the slide is numbered, otherwise the one page its words are on. A
    quote found on several pages, or none, stays unplaced: a guess would light the wrong
    lines."""
    from core.documents.layout import box_of
    from core.documents.model import PageSpot

    pages = [s for s in segments if s.origin == "rendered" and s.blocks]
    on_page = {p.index: _squeezed(p.text) for p in pages}
    by_index = {s.index: s for s in segments}

    def placed(evidence: Evidence) -> Evidence:
        own = by_index.get(evidence.segment)
        if own is None or own.index in on_page or evidence.box or evidence.page:
            return evidence
        numbered = [p for p in pages if own.page is not None and p.page == own.page]
        found = [
            PageSpot(segment=page.index, box=box)
            for page in numbered or pages
            if (span := _drawn(on_page[page.index], evidence.quote)) is not None
            and (box := box_of(page, *span)) is not None
        ]
        return evidence.model_copy(update={"page": found[0]}) if len(found) == 1 else evidence

    return placed


def on_rendered_pages(
    read: Validated,
    segments: list[Segment],
    placed: Callable[[Evidence], Evidence] | None = None,
) -> Validated:
    """Every quote of what was read, placed by `placed` (page_placer of the segments)."""
    placed = placed or page_placer(segments)
    return read.model_copy(
        update={
            "entities": [
                e.model_copy(
                    update={
                        "mentions": [placed(m) for m in e.mentions],
                        "attributes": [
                            a.model_copy(update={"evidence": placed(a.evidence)})
                            for a in e.attributes
                        ],
                    }
                )
                for e in read.entities
            ],
            "relations": [
                r.model_copy(update={"evidence": placed(r.evidence)}) for r in read.relations
            ],
            "statements": [
                s.model_copy(update={"evidence": placed(s.evidence)}) for s in read.statements
            ],
            "class_proposals": [
                c.model_copy(update={"evidence": [placed(e) for e in c.evidence]})
                for c in read.class_proposals
            ],
            "relation_proposals": [
                r.model_copy(update={"evidence": [placed(e) for e in r.evidence]})
                for r in read.relation_proposals
            ],
        }
    )
