"""Read each page as a person would: what it says, and what its pictures show.

The prompt follows the page analysis of the IDP pipeline this project learned from
(assess, read everything, analyze by document type), with its output recorded as
structure instead of prose.

The text of a page misses what its charts, tables drawn as images and diagrams say.
One model call per segment looks at the page image (when there is one) and its text
together, and writes a short summary and each figure's description and readable
facts. The extraction is given these beside the text; its quotes still come from
the text.
"""

import json
import logging
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from core.bedrock import PAGE_OUTPUT_TOKENS
from core.documents.images import image_content
from core.documents.model import (
    Figure,
    GeneratedSpan,
    PageAnalysis,
    PageCheck,
    PageKind,
    RegionTranscription,
    Segment,
)
from core.documents.page_tools import MAX_CHECKS, RegionRequest, read_region, region_tool
from core.languages import LANGUAGE_NAMES
from core.prompts import text
from core.untrusted import BLOCK

# What the code itself says of a page's reading, in the knowledge's base language: its
# reading is written in it, and its words in the other languages are prepared from it.
_SAID: dict[str, dict[str, str]] = {
    "unread": {
        "ko": "읽기 범위를 확인하지 못했습니다.",
        "en": "The region to read could not be confirmed.",
        "ja": "読み取る範囲を確認できませんでした。",
    },
    "invalid": {
        "ko": "유효한 이미지 영역과 질문을 지정하세요.",
        "en": "Name a valid image region and a question.",
        "ja": "有効な画像領域と質問を指定してください。",
    },
    "failed": {
        "ko": "추가 판독 실패",
        "en": "Further reading failed",
        "ja": "追加の読み取りに失敗",
    },
    "limit": {
        "ko": "추가 판독 상한에 도달했습니다. 불확실한 부분을 기록하세요.",
        "en": "The limit of further readings was reached. Record what remains uncertain.",
        "ja": "追加の読み取りの上限に達しました。不確かな部分を記録してください。",
    },
    "checks_unfinished": {
        "ko": "일부 추가 판독을 완료하지 못했습니다.",
        "en": "Some further readings could not be completed.",
        "ja": "一部の追加の読み取りを完了できませんでした。",
    },
    "letters_uncertain": {
        "ko": "이미지에서 읽은 일부 글자는 확인이 필요합니다.",
        "en": "Some characters read from the image need checking.",
        "ja": "画像から読み取った一部の文字は確認が必要です。",
    },
    "undescribed": {
        "ko": "페이지 설명을 완료하지 못했습니다.",
        "en": "The page could not be described.",
        "ja": "ページの説明を完了できませんでした。",
    },
}


def _said(what: str, language: str) -> str:
    said = _SAID[what]
    return said.get(language, said["ko"])


def prompt() -> str:
    return text("documents/pages/system")


# A page whose description was cut at PAGE_OUTPUT_TOKENS is described again in this short
# form, within COMPACT_TOKENS: what matters most of it, not all of it.
def compact() -> str:
    return text("documents/pages/compact")


COMPACT_TOKENS = 8_000


# Said of a segment with no page image (a section of a text file, a document read from its
# structure): told up front, its having none is not reported as a defect of each.
def text_only() -> str:
    return text("documents/pages/text-only")


# Said of a section whose text refers to pictures the upload does not include (a Markdown
# file is uploaded alone): told up front, they are not each reported as a defect.
def images_not_included() -> str:
    return text("documents/pages/images-not-included")


log = logging.getLogger(__name__)


class _Page(BaseModel):
    kind: PageKind = "content"
    document_type: str = ""
    purpose: str = ""
    summary: str
    figures: list[Figure] = Field(default=[])
    key_information: list[str] = Field(default=[])
    uncertainties: list[str] = Field(default=[])
    transcriptions: list[RegionTranscription] = Field(default=[])


def prompt_for(language: str) -> str:
    """The page rules for a project whose knowledge is written in `language`: Korean's
    are the prompt's own, as they are."""
    page = prompt()
    return page if language == "ko" else page.replace("Korean", LANGUAGE_NAMES[language][0])


def tool_spec() -> dict[str, Any]:
    schema = _Page.model_json_schema()
    schema.pop("title", None)
    return {
        "toolSpec": {
            "name": "record_page",
            "description": "Record what the page says and what its figures show.",
            "inputSchema": {"json": schema},
        }
    }


Converse = Callable[..., dict[str, Any]]


def analyze_page(
    segment: Segment, image: bytes | None, converse: Converse, model: str, language: str = "ko"
) -> PageAnalysis:
    """Read every part of a long native page; inspect its image at most once."""
    if len(segment.text) <= 18000:
        return _analyze_page(segment, image, converse, model, language)
    parts = []
    for index, start in enumerate(range(0, len(segment.text), 16000)):
        piece = segment.model_copy(
            update={
                "title": f"{segment.title} · part {index + 1}",
                "text": segment.text[start : start + 16000],
                "referenced_images": [
                    image
                    for image in segment.referenced_images
                    if start <= image.start < start + 16000
                ],
            }
        )
        parts.append(_analyze_page(piece, image if index == 0 else None, converse, model, language))
    useful = [part for part in parts if part.kind == "content"]
    first = useful[0] if useful else parts[0]
    uncertainties = list(dict.fromkeys(value for part in parts for value in part.uncertainties))
    return first.model_copy(
        update={
            "summary": "\n\n".join(dict.fromkeys(part.summary for part in parts if part.summary)),
            "key_information": list(
                dict.fromkeys(value for part in parts for value in part.key_information)
            ),
            "figures": [figure for part in parts for figure in part.figures],
            "transcriptions": [reading for part in parts for reading in part.transcriptions],
            "checks": [check for part in parts for check in part.checks],
            "uncertainties": uncertainties,
            "status": "partial"
            if uncertainties or any(part.status != "complete" for part in parts)
            else "complete",
        }
    )


def _analyze_page(
    segment: Segment, image: bytes | None, converse: Converse, model: str, language: str = "ko"
) -> PageAnalysis:
    """A page can inspect up to three image regions; malformed final answers retry once."""
    content: list[dict[str, Any]] = []
    if image is not None:
        content.append(image_content(image))
    body: dict[str, Any] = {"title": segment.title, "text": segment.text, "origin": segment.origin}
    if segment.referenced_images:
        body["images_not_included"] = [
            {"alt": image.alt, "file": image.src} for image in segment.referenced_images
        ]
    if segment.document_context:
        body["document_context"] = segment.document_context
    content.append({"text": json.dumps(body, ensure_ascii=False)})
    cut = False
    checks: list[PageCheck] = []
    messages = [{"role": "user", "content": content}]
    attempts = 0
    for _ in range(MAX_CHECKS + 2):
        system = [
            {"text": prompt_for(language)},
            *([{"text": compact()}] if cut else []),
            *([{"text": text_only()}] if image is None else []),
            *([{"text": images_not_included()}] if segment.referenced_images else []),
            BLOCK,
        ]
        tools = [tool_spec()]
        can_inspect = image is not None and len(checks) < MAX_CHECKS and not cut
        if can_inspect:
            tools.append(region_tool())
        response = converse(
            modelId=model,
            system=system,
            messages=messages,
            toolConfig={
                "tools": tools,
                "toolChoice": {"auto": {}} if can_inspect else {"tool": {"name": "record_page"}},
            },
            inferenceConfig={"maxTokens": COMPACT_TOKENS if cut else PAGE_OUTPUT_TOKENS},
        )
        blocks = response["output"]["message"]["content"]
        if response.get("stopReason") == "max_tokens":
            cut = True
            attempts += 1
            if attempts >= 2:
                break
            continue
        requested = [
            block["toolUse"]
            for block in blocks
            if "toolUse" in block and block["toolUse"].get("name") == "read_region"
        ]
        if requested:
            results = []
            for request in requested:
                check = PageCheck(question=_said("unread", language), status="refused")
                if image is not None and len(checks) < MAX_CHECKS:
                    try:
                        region = RegionRequest.model_validate(request["input"])
                        check = read_region(image, region, converse, model)
                    except ValidationError, ValueError, OSError:
                        check.answer = _said("invalid", language)
                    except Exception as error:
                        check.status = "failed"
                        check.answer = f"{_said('failed', language)}: {type(error).__name__}"
                else:
                    check.answer = _said("limit", language)
                checks.append(check)
                results.append(
                    {
                        "toolResult": {
                            "toolUseId": request["toolUseId"],
                            "content": [{"text": check.answer}],
                            "status": "success" if check.status == "read" else "error",
                        }
                    }
                )
            # Every requested tool gets a response. An early final record is not accepted
            # while that same answer also asks for verification.
            for block in blocks:
                tool = block.get("toolUse")
                if tool and tool.get("name") != "read_region":
                    results.append(
                        {
                            "toolResult": {
                                "toolUseId": tool["toolUseId"],
                                "status": "error",
                                "content": [
                                    {"text": "Complete the requested checks, then record_page."}
                                ],
                            }
                        }
                    )
            messages = [
                *messages,
                {"role": "assistant", "content": blocks},
                {"role": "user", "content": results},
            ]
            continue
        for block in blocks:
            if "toolUse" in block:
                try:
                    page = _Page.model_validate(block["toolUse"]["input"])
                except ValidationError:
                    continue
                uncertainties = list(page.uncertainties)
                if any(check.status != "read" for check in checks):
                    uncertainties.append(_said("checks_unfinished", language))
                if any(reading.uncertain for reading in page.transcriptions):
                    uncertainties.append(_said("letters_uncertain", language))
                return PageAnalysis(
                    **page.model_dump(exclude={"uncertainties", "figures", "transcriptions"}),
                    figures=page.figures if image is not None else [],
                    transcriptions=page.transcriptions if image is not None else [],
                    model=model,
                    checks=checks,
                    uncertainties=uncertainties,
                    status="partial" if uncertainties else "complete",
                )
        attempts += 1
        if attempts >= 2:
            break
        cut = response.get("stopReason") == "max_tokens"
    said = {"segment": segment.index, "cut": cut, "chars": len(segment.text)}
    log.warning("document.page_undescribed %s", json.dumps(said))
    return PageAnalysis(
        summary="",
        figures=[],
        model=model,
        status="failed",
        uncertainties=[_said("undescribed", language)],
        checks=checks,
    )


def with_analysis(segment: Segment, analysis: PageAnalysis) -> Segment:
    """The segment with its page analysis, and its figures written after its text, marked,
    so what only a chart says can be quoted too."""
    source = segment.source_text if segment.source_text is not None else segment.text
    text = source
    generated = []
    for transcription in analysis.transcriptions:
        written = f"[이미지의 글자 판독]\n{transcription.text}"
        start = len(text) + (2 if text else 0)
        text = f"{text}\n\n{written}" if text else written
        generated.append(
            GeneratedSpan(
                start=start,
                end=len(text),
                origin="vision",
                box=transcription.box,
            )
        )
    for figure in analysis.figures:
        written = "\n".join(
            [
                f"[이미지 판독: {figure.title or figure.kind}] {figure.description}",
                *(f"- {fact}" for fact in figure.facts),
            ]
        )
        start = len(text) + (2 if text else 0)
        text = f"{text}\n\n{written}" if text else written
        generated.append(
            GeneratedSpan(
                start=start,
                end=len(text),
                origin="vision",
                box=figure.box,
            )
        )
    return segment.model_copy(
        update={
            "analysis": analysis,
            "source_text": source,
            "text": text,
            "generated": generated,
        }
    )
