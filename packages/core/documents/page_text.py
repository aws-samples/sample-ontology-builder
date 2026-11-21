"""A page with no text layer (a scan, a photo) read into text by the vision model, its
OCR lines given beside it for reference (the words are the model's; OCR gives where the
lines are)."""

import json
import logging
from collections.abc import Callable
from typing import Any

from core.bedrock import TRANSCRIPTION_TOKENS
from core.documents.images import image_content
from core.prompts import text as prompt_text
from core.untrusted import BLOCK

log = logging.getLogger(__name__)

# (page image, OCR's reading of it for reference) -> the page's text
ReadFn = Callable[[bytes, str], str]


def read_prompt() -> str:
    return prompt_text("documents/ocr/read")


def read_page_text(png: bytes, reference: str, converse: Callable[..., Any], model_id: str) -> str:
    """The page's words, in one call to `converse` (a Bedrock Converse caller)."""
    prompt = read_prompt() + (f"\n<ocr>\n{reference}\n</ocr>" if reference else "")
    response = converse(
        modelId=model_id,
        system=[BLOCK],
        messages=[{"role": "user", "content": [image_content(png), {"text": prompt}]}],
        inferenceConfig={"maxTokens": TRANSCRIPTION_TOKENS},
    )
    blocks = response["output"]["message"]["content"]
    text = "\n".join(b["text"] for b in blocks if "text" in b).strip()
    if response.get("stopReason") == "max_tokens":
        # A page holds a few thousand words: a transcription this long is the model
        # repeating itself. What it wrote is kept, and said.
        log.warning("document.read_cut %s", json.dumps({"chars": len(text)}))
    return text
