"""A source's tables interpreted by a model on Bedrock (the InterpretFn of
application.analysis.analysis), and what its columns refer to read by one."""

from collections.abc import Sequence
from functools import cache
from typing import Any

from botocore.config import Config

from adapters.models.bedrock import model_client, question_client
from application.settings import get_settings
from core.analysis.interpret import (
    InterpretationResult,
    interpret_table,
)
from core.analysis.keys_held import HeldKeys
from core.analysis.link_relationships import Relationship
from core.analysis.profile import TableProfile
from core.bedrock import LONG_CALL_READ_S
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.reference_readings import ReferenceReadings, read_references
from core.sources.catalog import Table


def interpret_with_bedrock(
    table: Table,
    profile: TableProfile,
    relationships: list[Relationship],
    neighbours: dict[str, Table],
    *,
    language: str = "ko",
    held: Sequence[HeldKeys] = (),
) -> InterpretationResult:
    """`language`: the project's base language, the one its words are written in. `held`: its
    columns that hold another table's keys though no name says so."""
    return interpret_table(
        table,
        profile,
        relationships,
        neighbours,
        _bedrock(),
        get_settings().llm_model_id,
        language=language,
        held=held,
    )


def read_references_with_bedrock(snapshot: KnowledgeSnapshot) -> ReferenceReadings:
    """A few short answers (READING_ANSWER_TOKENS), waited for as a question's are: the publish
    that asks has the invocation's time to share."""
    return read_references(snapshot, question_client(), get_settings().llm_model_id)


@cache
def _bedrock() -> Any:
    # Every table is interpreted at once; a throttled call waits and tries again. An answer
    # may be up to LONG_OUTPUT_TOKENS (interpret.bedrock_invoke): it waits as long as that takes.
    return model_client(
        Config(retries={"mode": "adaptive", "max_attempts": 10}, read_timeout=LONG_CALL_READ_S)
    )
