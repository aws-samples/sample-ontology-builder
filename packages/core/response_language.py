"""A host-selected conversation language, independent of the knowledge's base language."""

from typing import Any, Literal

type ResponseLanguage = Literal["ko", "en", "ja"]

RUNS_AS = {
    "ResponseLanguageClient": ("api", "worker", "answerer"),
    "StreamingResponseLanguageClient": ("answerer",),
}


def response_instruction(language: ResponseLanguage) -> str:
    name = {"ko": "Korean", "en": "English", "ja": "Japanese"}[language]
    return (
        f"The user selected {name} as the interface language for this turn. "
        "Write all user-facing replies, explanations, clarification questions "
        f"and option labels in {name}, "
        "even when the user's message or earlier conversation uses another language. "
        "This explicit preference takes precedence over inferring the response "
        "language from the text. "
        "Translate natural-language business terms and human-readable field labels, "
        "including business terms inside quotation marks; do not mix source-language "
        "labels into the reply. Preserve actual verbatim source quotations, proper names, "
        "code, tool names, literal values and physical schema identifiers. "
        "Do not change the meaning of the question or the knowledge's base language."
    )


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
