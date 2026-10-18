"""A model client whose every Converse answer is told to a counter, its request and its
answer passed through as they are: the document pipeline's calls, each one's cost said
(ModelUsd) and added to its import's spend (application.documents.import_spend); an
evaluation answer's calls, summed and said once (knowledge.evaluation_runner). It asks
nothing of its own; scripts/model_smoke.py replays the paths it carries, not it."""

from collections.abc import Callable
from typing import Any

# Who runs it: the document pipeline's runs (core.documents.extract's RUNS_AS says how).
RUNS_AS = {"Counted": ("api", "worker")}


class Counted:
    def __init__(self, client: Any, on: Callable[[dict[str, Any], str], None]) -> None:
        self._client, self._on = client, on

    def converse(self, **request: Any) -> Any:
        response = self._client.converse(**request)
        self._on(response, str(request.get("modelId", "")))
        return response

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)
