"""A host-selected conversation language, independent of the knowledge's base language."""

from typing import Any, Literal

from core.prompts import text

type ResponseLanguage = Literal["ko", "en", "ja"]

RUNS_AS = {
    "ResponseLanguageClient": ("api", "worker", "answerer"),
    "StreamingResponseLanguageClient": ("answerer",),
}


def response_instruction(language: ResponseLanguage) -> str:
    name = {"ko": "Korean", "en": "English", "ja": "Japanese"}[language]
    return text("question/response-language/instruction").format(name=name)


class ResponseLanguageClient:
    """Wrap one request's model client without mutating a shared client or prompt."""

    def __init__(self, client: Any, language: ResponseLanguage):
        while isinstance(client, ResponseLanguageClient):
            client = client.client
        self.client, self.language = client, language

    def _request(self, request: dict[str, Any]) -> dict[str, Any]:
        return {
            **request,
            "system": [*request.get("system", []), {"text": response_instruction(self.language)}],
        }

    def table_pick_cache_key(self, request: dict[str, Any]) -> Any:
        from core.query.table_pick_cache import request_key

        return request_key(self.client, self._request(request))

    def converse(self, **request: Any) -> Any:
        return self.client.converse(**self._request(request))

    def __getattr__(self, name: str) -> Any:
        return getattr(self.client, name)


class StreamingResponseLanguageClient(ResponseLanguageClient):
    """Only the answerer's streaming model uses the streaming AWS operation."""

    def converse_stream(self, **request: Any) -> Any:
        return self.client.converse_stream(**self._request(request))
