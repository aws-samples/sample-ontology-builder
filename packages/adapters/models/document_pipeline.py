"""A document's pages read by a model on Bedrock: the ReadFn of
application.documents.document_pipeline."""

import logging
from functools import cache
from typing import Any

from botocore.config import Config

from adapters.models.bedrock import model_client
from core.bedrock import LONG_CALL_READ_S
from core.documents.overview import Invoke, bedrock_overview
from core.documents.page_text import ReadFn, read_page_text

log = logging.getLogger(__name__)

# No AWS call is made here: each reads through the client it is given
# (packages/adapters/tests/test_aws_calls.py).
RUNS_AS: dict[str, tuple[str, ...]] = {}


def read_with_bedrock(model_id: str) -> ReadFn:
    """A page read on its own client, outside any document's metering: for checks run by
    hand (scripts/model_smoke.py). The pipeline reads through its counted client."""

    def read(png: bytes, reference: str) -> str:
        return read_page_text(png, reference, document_client().converse, model_id)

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
