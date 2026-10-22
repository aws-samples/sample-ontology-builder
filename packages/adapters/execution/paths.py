"""SPARQL translated by the Ontop translator Lambda: the Translate of
application.questions.paths."""

from typing import Any

from adapters.execution import lambdas
from application.questions.paths import Translate

# What a translation may take, by default (Settings.ontop_timeout_s): Ontop's own answer,
# a warm process's in seconds; a failing one took 13 to 53 s (eval N, 2026-10-22).
TIMEOUT_S = 25
# The translator's own start and reply beyond Ontop's time.
OVERHEAD_S = 10


def lambda_translator(function_name: str, timeout_s: int = TIMEOUT_S) -> Translate:
    """The translator asked to give Ontop `timeout_s` at most, and waited for that long
    and its overhead."""

    def translate(project_id: str, version: int, sparql: str) -> dict[str, Any]:
        return lambdas.call(
            function_name,
            {
                "project_id": project_id,
                "version": version,
                "sparql": sparql,
                "timeout_s": timeout_s,
            },
            read_timeout=timeout_s + OVERHEAD_S,
        )

    return translate
