"""A document's pages read by a model on Bedrock: the ReadFn of
application.documents.document_pipeline."""

from functools import cache
from typing import Any

from botocore.config import Config

from adapters.models.bedrock import model_client
from application.documents.document_pipeline import READ_PROMPT, ReadFn
from core.untrusted import BLOCK

# Who runs each AWS call made here (packages/apps/api/tests/test_aws_calls.py).
RUNS_AS = {
    "read_with_bedrock": ("api", "worker"),
}


def read_with_bedrock(model_id: str) -> ReadFn:
    def read(png: bytes, reference: str) -> str:
        prompt = READ_PROMPT + (f"\n<ocr>\n{reference}\n</ocr>" if reference else "")
        response = document_client().converse(
            modelId=model_id,
            system=[BLOCK],
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"image": {"format": "png", "source": {"bytes": png}}},
                        {"text": prompt},
                    ],
                }
            ],
            inferenceConfig={"maxTokens": 8000},
        )
        blocks = response["output"]["message"]["content"]
        return "\n".join(b["text"] for b in blocks if "text" in b).strip()

    return read


@cache
def document_client() -> Any:
    # Many pages at once; a throttled call waits and tries again.
    return model_client(Config(retries={"mode": "adaptive", "max_attempts": 10}, read_timeout=300))
