"""The knowledge's words written in the project's other languages by a model on Bedrock: the
TranslateFn of application.knowledge.translation."""

from collections.abc import Sequence
from functools import cache
from typing import Any

from botocore.config import Config

from adapters.models.bedrock import model_client
from core.bedrock import LONG_CALL_READ_S
from core.knowledge.forms import Item
from core.knowledge.translate import Batch, bedrock_invoke, translate


def translate_with_bedrock(model_id: str) -> Any:
    """The batches asked of `model_id` (the analysis's model, a Claude model)."""

    def translated(items: Sequence[tuple[Item, Sequence[str]]], base: str) -> Batch:
        return translate(items, base, bedrock_invoke(_bedrock(), model_id))

    return translated


@cache
def _bedrock() -> Any:
    # A batch's answer is a few thousand tokens, at most LONG_OUTPUT_TOKENS
    # (translate.bedrock_invoke); a throttled call waits and tries again.
    return model_client(
        Config(retries={"mode": "adaptive", "max_attempts": 4}, read_timeout=LONG_CALL_READ_S)
    )
