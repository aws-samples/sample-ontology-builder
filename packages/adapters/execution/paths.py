"""SPARQL translated by the Ontop translator Lambda: the Translate of
application.questions.paths."""

from typing import Any

from adapters.execution import lambdas
from application.questions.translation import PREPARE_TIMEOUT_S, Translation

# What a translation may take, by default (Settings.ontop_timeout_s): Ontop's own answer,
# a warm process's in seconds; a failing one took 13 to 53 s (eval N, 2026-10-22).
TIMEOUT_S = 25
# The translator's own start and reply beyond Ontop's time.
OVERHEAD_S = 10


def _reply(value: object) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    return {"error": "ontop.invalid_response"}


def lambda_translator(function_name: str, timeout_s: int = TIMEOUT_S) -> Translation:
    """The translator asked to give Ontop `timeout_s` at most, and waited for that long
    and its overhead."""

    def translate(project_id: str, version: int, sparql: str) -> dict[str, Any]:
        return _reply(
            lambdas.call(
                function_name,
                {
                    "project_id": project_id,
                    "version": version,
                    "sparql": sparql,
                    "timeout_s": timeout_s,
                },
                read_timeout=timeout_s + OVERHEAD_S,
            )
        )

    def prepare(project_id: str, version: int) -> dict[str, Any]:
        return _reply(
            lambdas.call(
                function_name,
                {
                    "action": "prepare",
                    "project_id": project_id,
                    "version": version,
                    "timeout_s": PREPARE_TIMEOUT_S,
                },
                read_timeout=PREPARE_TIMEOUT_S + OVERHEAD_S,
                connect_timeout=3,
            )
        )

    return Translation(translate=translate, prepare=prepare)
