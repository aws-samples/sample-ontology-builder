"""A source's tables interpreted by a model on Bedrock: the InterpretFn of
application.analysis.analysis."""

from functools import cache
from typing import Any

from botocore.config import Config

from adapters.models.bedrock import model_client
from application.settings import get_settings
from core.analysis.interpret import (
    InterpretationResult,
    bedrock_invoke,
    interpret,
)
from core.analysis.link_relationships import Relationship
from core.analysis.profile import TableProfile
from core.bedrock import LONG_CALL_READ_S
from core.sources.catalog import Table


def interpret_with_bedrock(
    table: Table,
    profile: TableProfile,
    relationships: list[Relationship],
    neighbours: dict[str, Table],
    *,
    language: str = "ko",
) -> InterpretationResult:
    """`language`: the project's base language, the one its words are written in."""
    model_id = get_settings().llm_model_id
    return interpret(
        table,
        profile,
        relationships,
        neighbours,
        bedrock_invoke(_bedrock(), model_id, language),
        model_id,
    )


@cache
def _bedrock() -> Any:
    # Every table is interpreted at once; a throttled call waits and tries again. An answer
    # may be up to LONG_OUTPUT_TOKENS (interpret.bedrock_invoke): it waits as long as that takes.
    return model_client(
        Config(retries={"mode": "adaptive", "max_attempts": 10}, read_timeout=LONG_CALL_READ_S)
    )
