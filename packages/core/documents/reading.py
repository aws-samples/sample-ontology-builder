"""A text segment read and extracted in one model call.

A segment with no page image (a section of a Markdown, text or HTML file, or of an
Office document read from its structure) was read twice: once as a page (its summary
and key information) and once by the extraction (its entities, relations and
statements). Following the IDP pipeline's text path (assess, extract, analyze in one
pass), one call now does both: it assesses the segment (blank or decorative ones are
described in a sentence, nothing more), records how it reads, and writes its ontology
assertions, each resting on an exact quote that `extract.validate` finds in the text. A
document of one segment is read whole in the same call: its overview (type, purpose,
topics, findings with quotes) is in the answer too, and no overview call is made.

A segment code can read without a model (one of front matter alone) is read by code
(`structural_page`). An answer cut at its ceiling is asked again for each half of the
segment's text, as the extraction splits (`extract.halve`).
"""

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from pydantic import Field, ValidationError

from core.bedrock import LONG_OUTPUT_TOKENS
from core.documents.extract import (
    Extraction,
    Overflow,
    Piece,
    Quote,
    halve,
    system_for,
)
from core.documents.model import PageAnalysis, Segment
from core.documents.overview import Finding, OverviewDraft
from core.documents.pages import Converse
from core.languages import LANGUAGE_NAMES
from core.untrusted import BLOCK

PROMPT_VERSION = "documents-read-5"
# The extraction's own tool: the same answer, framed the same way, with two fields more.
TOOL = "record_extraction"

log = logging.getLogger(__name__)

READING = """The segment has no page image: it is a section of a text file or of a
document read from its structure. Pictures listed in `images_not_included` were not
uploaded with it; their alt text is all that is known of them. A segment may carry
`document_context` (its path in its folder, its kind, its own metadata): use it to
understand the text; quote only the text. Beside the assertions, the answer says the
text's `document_type` (a specific kind: 운영 계획서, 환불 정책, 회의록, API 안내 …) and its
`purpose` (one Korean sentence).
"""

WHOLE = """This segment is the whole document: its `topics` (the document's main topics)
are in the answer too.
"""


class Reading(Extraction):
    """The extraction's answer (its summary and assertions, by its own rules), and what
    kind of text it is: the page reading of a text segment is made of these
    (`_page`: its key information is its statements), not written twice."""

    document_type: str = Field(default="", description="이 글의 구체적인 종류, 예: 환불 정책")
    purpose: str = Field(default="", description="이 글이 전하려는 것, 한 문장")


class WholeReading(Reading):
    """A document's only segment, read whole: its topics beside it. Its overview's
    findings are its statements (each resting on its quote), so the answer's grammar is
    the reading's and one list more: a findings list of its own made structured output's
    grammar too large for the service (2026-10-14)."""

    topics: list[str] = Field(default=[], max_length=30)


def _localized(text: str, language: str) -> str:
    return text if language == "ko" else text.replace("Korean", LANGUAGE_NAMES[language][0])


def tool_spec(whole: bool, language: str = "ko") -> dict[str, Any]:
    schema = (WholeReading if whole else Reading).model_json_schema()
    schema.pop("title", None)
    if language != "ko":
        said = json.dumps(schema, ensure_ascii=False).replace("한국어", LANGUAGE_NAMES[language][1])
        schema = json.loads(said)
    return {
        "toolSpec": {
            "name": TOOL,
            "description": "Record what the segments say, as ontology assertions with quotes.",
            "inputSchema": {"json": schema},
        }
    }


def request(
    segment: Segment, context: dict[str, Any], model: str, whole: bool, language: str = "ko"
) -> dict[str, Any]:
    """The Converse request reading one text segment (and, `whole`, its document)."""
    body = {
        "ontology": context,
        "segments": [
            {
                "index": segment.index,
                **({"title": segment.title} if segment.title else {}),
                **(
                    {"document_context": segment.document_context}
                    if segment.document_context
                    else {}
                ),
                "text": segment.text,
                **(
                    {
                        "images_not_included": [
                            {"alt": image.alt, "file": image.src}
                            for image in segment.referenced_images
                        ]
                    }
                    if segment.referenced_images
                    else {}
                ),
            }
        ],
    }
    # The fixed part of every reading's request, read from the prompt cache after the first
    # call (docs/web-sources/STRATEGY.md §10: about $25 of a large site's import was this
    # prompt sent again at the input price): the segment and the ontology come after it.
    system = [
        {"text": system_for(language)},
        {"text": _localized(READING, language)},
        *([{"text": WHOLE}] if whole else []),
        BLOCK,
        {"cachePoint": {"type": "default"}},
    ]
    return {
        "modelId": model,
        "system": system,
        "messages": [{"role": "user", "content": [{"text": json.dumps(body, ensure_ascii=False)}]}],
        "toolConfig": {
            "tools": [tool_spec(whole, language)],
            "toolChoice": {"tool": {"name": TOOL}},
        },
        "inferenceConfig": {"maxTokens": LONG_OUTPUT_TOKENS},
    }


@dataclass
class SegmentReading:
    """What one call (or, its answer cut, one call a half) read of a segment."""

    page: PageAnalysis
    pieces: list[Piece]
    # The document's overview, when the segment was read as the whole document.
    overview: OverviewDraft | None = None


class ReadingFailed(RuntimeError):
    pass


def _ask(segment: Segment, context, converse: Converse, model, whole, language) -> Reading:
    error = ""
    for _ in range(2):
        response = converse(**request(segment, context, model, whole, language))
        for block in response["output"]["message"]["content"]:
            if "toolUse" in block:
                try:
                    kind = WholeReading if whole else Reading
                    return kind.model_validate(block["toolUse"]["input"])
                except ValidationError as invalid:
                    error = str(invalid)[:500]
        if response.get("stopReason") == "max_tokens":
            raise Overflow(f"읽기 결과가 출력 한도({LONG_OUTPUT_TOKENS} 토큰)를 넘었습니다")
        error = error or "도구 호출 없이 답함"
    raise ReadingFailed(f"조각을 읽지 못했습니다: {error}")


def _page(readings: list[Reading], model: str) -> PageAnalysis:
    """A text segment's page reading, from its extraction: its summary, and its
    statements as the key information someone would search it for."""
    first = readings[0]
    empty = not any(r.entities or r.relations or r.statements for r in readings)
    return PageAnalysis(
        kind="decorative" if empty else "content",
        document_type=first.document_type,
        purpose=first.purpose,
        summary=" ".join(r.summary for r in readings if r.summary),
        key_information=list(dict.fromkeys(s.text for r in readings for s in r.statements)),
        model=model,
        status="complete",
    )


def _extraction(reading: Reading) -> Extraction:
    return Extraction.model_validate(
        reading.model_dump(exclude={"document_type", "purpose", "topics"})
    )


def read_segment(
    segment: Segment,
    context: dict[str, Any],
    converse: Converse,
    model: str,
    whole: bool = False,
    language: str = "ko",
) -> SegmentReading:
    """One call reading a text segment: its page analysis and its extraction (and, read
    as the whole document, its overview). An answer cut at the ceiling is asked again
    for each half of the text, each half the same way, the two at once; a piece that
    cannot be halved and is still cut fails the segment, saying so."""

    def read(piece: Segment, asked_whole: bool) -> list[tuple[Segment, Reading]]:
        try:
            return [(piece, _ask(piece, context, converse, model, asked_whole, language))]
        except Overflow:
            halves = halve([piece])
        if halves is None:
            raise ReadingFailed(
                f"조각 {piece.index}의 {len(piece.text)}자도 읽기 결과가 출력 한도"
                f"({LONG_OUTPUT_TOKENS} 토큰)를 넘어 더 나누지 못했습니다"
            )
        log.info(
            "document.read_split %s",
            json.dumps({"segment": piece.index, "halves": [len(h[0].text) for h in halves]}),
        )
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.map(lambda h: read(h[0], False), halves)
        return [*first, *second]

    read_pieces = read(segment, whole)
    readings = [r for _, r in read_pieces]
    overview = None
    if whole and len(readings) == 1 and isinstance(readings[0], WholeReading):
        found = readings[0]
        overview = OverviewDraft(
            document_type=found.document_type,
            purpose=found.purpose,
            topics=found.topics,
            findings=[
                Finding(
                    text=said.text,
                    kind=said.kind,
                    term=said.term,
                    quote=said.quote
                    if isinstance(said.quote, Quote)
                    else Quote(segment=segment.index, quote=said.quote),
                )
                for said in found.statements[:12]
            ],
        )
    return SegmentReading(
        page=_page(readings, model),
        pieces=[([piece], _extraction(r)) for piece, r in read_pieces],
        overview=overview,
    )


def structural_page(segment: Segment) -> PageAnalysis:
    """A segment read by code, without a model: one of front matter alone, its lines
    (`key: value`) all it says."""
    lines = [line.strip() for line in segment.text.splitlines() if line.strip()]
    return PageAnalysis(
        kind="content",
        summary=" · ".join(lines[:3])[:600],
        key_information=lines[:30],
        model="structural",
        status="complete",
    )
