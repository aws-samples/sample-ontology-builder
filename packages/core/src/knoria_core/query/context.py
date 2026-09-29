"""A question-time prompt's size against the model's context, said before it is sent.

Every path puts the knowledge it reads over into its prompt, and that grows with the
knowledge (/tmp/knoria_review/question_context_scale.md: about 4.8K tokens a table of
thirty columns). A prompt past CONTEXT_BUDGET is not sent: the path is refused with its
code (context.too_large), which the cascade records as a fall-through and the next path
tries. One the model refuses as too long all the same (the estimate is an estimate) is
the same refusal, not a model error.
"""

import json
import logging
import re
from typing import Any

from botocore.exceptions import ClientError

log = logging.getLogger(__name__)

_HANGUL = re.compile(r"[가-힣ㄱ-ㆎ]")
# Fitted to three recorded intent prompts (their cacheReadInputTokens against the prefix
# the code of the time rendered on that version's snapshot, each within 2%): a Hangul
# character 2.68 tokens, 3.18 other characters a token. Text unlike a catalog (random
# strings) comes to more; the model's own refusal is caught for that.
_HANGUL_TOKENS = 2.68
_OTHER_CHARACTERS = 3.18
# The model took 736K tokens in a probe (2026-09-29); its window is 1M. The margin is
# the estimate's error on text unlike the fit, and the answer's own tokens.
CONTEXT_BUDGET = 800_000
# How Bedrock says a prompt is past the model's window.
_TOO_LONG = re.compile(r"too long|too many (input )?tokens|context (length|window)", re.I)


def estimated_tokens(text: str) -> int:
    hangul = len(_HANGUL.findall(text))
    return round(hangul * _HANGUL_TOKENS + (len(text) - hangul) / _OTHER_CHARACTERS)


class ContextTooLarge(Exception):
    """A prompt past the budget: the path is not asked."""

    code = "context.too_large"

    def __init__(self, path: str, tokens: int, budget: int) -> None:
        self.path, self.tokens, self.budget = path, tokens, budget
        super().__init__(
            f"[{self.code}] {path}: 질문에 싣는 지식이 약 {tokens:,} 토큰으로 "
            f"한도 {budget:,} 토큰을 넘어 이 경로로 묻지 않았습니다."
        )


def _prompt_text(request: dict[str, Any]) -> str:
    """What of a Converse request the model reads: tools, system and messages."""
    parts = [json.dumps(request.get("toolConfig", {}), ensure_ascii=False)]
    for block in request.get("system", []):
        parts.append(block.get("text", ""))
    for message in request.get("messages", []):
        parts.extend(c.get("text", "") for c in message.get("content", []))
    return "".join(parts)


def converse_within(client: Any, path: str, **request: Any) -> Any:
    """`client.converse(**request)`, unless the prompt is past CONTEXT_BUDGET."""
    tokens = estimated_tokens(_prompt_text(request))
    if tokens > CONTEXT_BUDGET:
        log.warning(
            "%s path=%s tokens=%d budget=%d", ContextTooLarge.code, path, tokens, CONTEXT_BUDGET
        )
        raise ContextTooLarge(path, tokens, CONTEXT_BUDGET)
    try:
        return client.converse(**request)
    except ClientError as error:
        failed = error.response.get("Error", {})
        if failed.get("Code") == "ValidationException" and _TOO_LONG.search(
            failed.get("Message", "")
        ):
            log.warning(
                "%s path=%s tokens=%d budget=%d refused=model",
                ContextTooLarge.code,
                path,
                tokens,
                CONTEXT_BUDGET,
            )
            raise ContextTooLarge(path, tokens, CONTEXT_BUDGET) from error
        raise
