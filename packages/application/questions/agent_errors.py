"""Safe model-port failures, independent of any provider SDK or private request text."""

from dataclasses import dataclass
from typing import Literal

from core.response_language import ResponseLanguage

FailureReason = Literal["timeout", "connection", "unavailable"]

_MESSAGES: dict[str, dict[FailureReason, str]] = {
    "ko": {
        "timeout": "AI 응답을 기다리는 중 연결 시간이 초과됐습니다. 잠시 후 다시 시도해 주세요.",
        "connection": "AI 서비스와의 연결에 문제가 발생했습니다. 잠시 후 다시 시도해 주세요.",
        "unavailable": "AI 서비스가 일시적으로 응답하지 못했습니다. 잠시 후 다시 시도해 주세요.",
    },
    "en": {
        "timeout": "The AI response timed out. Please try again shortly.",
        "connection": "The connection to the AI service failed. Please try again shortly.",
        "unavailable": "The AI service is temporarily unavailable. Please try again shortly.",
    },
    "ja": {
        "timeout": "AIの応答がタイムアウトしました。しばらくしてからもう一度お試しください。",
        "connection": (
            "AIサービスとの接続に問題が発生しました。しばらくしてからもう一度お試しください。"
        ),
        "unavailable": (
            "AIサービスが一時的に応答できません。しばらくしてからもう一度お試しください。"
        ),
    },
}


@dataclass(frozen=True)
class ModelUsage:
    """Usage actually received before a provider failure, never an estimate."""

    input_tokens: int
    output_tokens: int
    usd: float | None


class ModelUnavailable(RuntimeError):
    """A recognized transient provider failure, with usage only when received."""

    def __init__(self, reason: FailureReason, *, before_response: bool = False) -> None:
        self.reason = reason
        # Only the provider adapter can confirm that no content or usage arrived.
        # The host owns retry limits, cancellation checks and lease renewal.
        self.before_response = before_response
        self.usage: ModelUsage | None = None
        super().__init__(f"agent.model_{reason}")

    def message(self, language: ResponseLanguage | None) -> str:
        return _MESSAGES.get(language or "ko", _MESSAGES["ko"])[self.reason]
