"""Optional preparation of the exact mapping a translation will use.

Preparation changes service readiness, never a question, its model request or its SQL.
Plain translation callables remain valid for backends without a preparation operation.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

Translate = Callable[[str, int, str], dict[str, Any]]
Prepare = Callable[[str, int], dict[str, Any]]

PROTOCOL_VERSION = 1
PREPARE_TIMEOUT_S = 85
MAX_PREPARE_TIMEOUT_S = 90


def ready_for(result: dict[str, Any], project: str, version: int) -> bool:
    """A readiness acknowledgement is for one exact mapping and protocol."""
    return (
        result.get("ready") is True
        and result.get("project_id") == project
        and type(result.get("version")) is int
        and result.get("version") == version
        and type(result.get("protocol")) is int
        and result.get("protocol") == PROTOCOL_VERSION
    )


@dataclass(frozen=True)
class Translation:
    """A callable translator with an explicit, optional mapping preparation operation."""

    translate: Translate
    prepare: Prepare | None = None
    observe_failure: Callable[[str], None] | None = None

    def __call__(self, project_id: str, version: int, sparql: str) -> dict[str, Any]:
        return self.translate(project_id, version, sparql)
