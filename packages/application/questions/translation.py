"""Optional preparation of the exact mapping a translation will use.

Preparation changes service readiness, never a question, its model request or its SQL.
Plain translation callables remain valid for backends without a preparation operation.
"""

import re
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


# A preparation the translator says ran out of time, or found every engine serving
# (knoria_worker.ontop_translator's fixed codes), said so, with the status it is counted
# by (ontop_guard). Read as "not confirmed", they looked like a version whose mapping
# could not be read (2026-12-03), while the version was fine and Ontop overloaded.
_PREPARATION_FAILURES = {
    "ontop.prepare_timeout": "Ontop 504: mapping preparation timed out",
    "ontop.prepare_busy": "Ontop 503: every Ontop engine was busy",
}
_STATUS = re.compile(r"^Ontop (\d{3}):")


def preparation_failure(result: dict[str, Any]) -> str:
    """What an answer not `ready_for` its mapping says: the translator's reason where it
    gave a known one, else the status alone (502 without one), never an error body,
    which can carry mapping details. Said once, it says the same again."""
    error = str(result.get("error", ""))
    if error in _PREPARATION_FAILURES:
        return _PREPARATION_FAILURES[error]
    if error in _PREPARATION_FAILURES.values():
        return error
    status = _STATUS.match(error)
    return f"Ontop {status.group(1) if status else 502}: mapping preparation was not confirmed"


@dataclass(frozen=True)
class Translation:
    """A callable translator with an explicit, optional mapping preparation operation."""

    translate: Translate
    prepare: Prepare | None = None
    observe_failure: Callable[[str], None] | None = None

    def __call__(self, project_id: str, version: int, sparql: str) -> dict[str, Any]:
        return self.translate(project_id, version, sparql)
