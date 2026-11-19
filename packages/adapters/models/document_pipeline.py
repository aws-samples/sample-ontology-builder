"""A document's pages read by a model on Bedrock: the ReadFn of
application.documents.document_pipeline."""

import json
import logging
from functools import cache
from typing import Any

from botocore.config import Config

from adapters.models.bedrock import model_client
from application.documents.document_pipeline import ReadFn, read_prompt
from core.bedrock import LONG_CALL_READ_S, TRANSCRIPTION_TOKENS
from core.documents.images import image_content
from core.documents.overview import Invoke, bedrock_overview
from core.untrusted import BLOCK

log = logging.getLogger(__name__)

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "read_with_bedrock": ("api", "worker"),
}


def read_with_bedrock(model_id: str) -> ReadFn:
    def read(png: bytes, reference: str) -> str:
        prompt = read_prompt() + (f"\n<ocr>\n{reference}\n</ocr>" if reference else "")
        response = document_client().converse(
            modelId=model_id,
            system=[BLOCK],
            messages=[
                {
                    "role": "user",
                    "content": [
                        image_content(png),
                        {"text": prompt},
                    ],
                }
            ],
            inferenceConfig={"maxTokens": TRANSCRIPTION_TOKENS},
        )
        blocks = response["output"]["message"]["content"]
        text = "\n".join(b["text"] for b in blocks if "text" in b).strip()
        if response.get("stopReason") == "max_tokens":
            # A page holds a few thousand words: a transcription this long is the model
            # repeating itself. What it wrote is kept, and said.
            log.warning("document.read_cut %s", json.dumps({"chars": len(text)}))
        return text

    return read


def overview_with_bedrock(model_id: str) -> Invoke:
    def invoke(body: dict[str, Any]) -> dict[str, Any]:
        return bedrock_overview(document_client(), model_id)(body)

    return invoke


@cache
def document_client() -> Any:
    # Many pages at once; a throttled call waits and tries again. A call may write up to
    # LONG_OUTPUT_TOKENS, answered whole at the end: it waits as long as that takes.
    return model_client(
        Config(retries={"mode": "adaptive", "max_attempts": 10}, read_timeout=LONG_CALL_READ_S)
    )
