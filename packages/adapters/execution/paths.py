"""SPARQL translated by the Ontop translator Lambda: the Translate of
application.questions.paths."""

from typing import Any

from adapters.execution import lambdas
from application.questions.paths import Translate


def lambda_translator(function_name: str) -> Translate:
    def translate(project_id: str, version: int, sparql: str) -> dict[str, Any]:
        return lambdas.call(
            function_name, {"project_id": project_id, "version": version, "sparql": sparql}
        )

    return translate
