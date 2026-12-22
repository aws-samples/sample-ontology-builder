"""A question-time prompt's size against the model's context, said before it is sent.

Every path puts the knowledge it reads over into its prompt, and that grows with the
knowledge (/tmp/knoria_review/question_context_scale.md: about 4.8K tokens a table of
thirty columns). A prompt past CONTEXT_BUDGET is not sent: the path is refused with its
code (context.too_large), which the cascade records as a fall-through and the next path
tries. One the model refuses as too long all the same (the estimate is an estimate) is
the same refusal, not a model error.

A model too busy to answer (throttled, unavailable, not ready, each after the client's own
retries: adapters.models.bedrock.question_client) is the path's refusal too, by its own code
(model.busy): the cascade records it, a later path may be asked, and the person is told to
ask again shortly, not shown the AWS error. One still writing its answer at the client's
read timeout is told apart (model.timeout, a ModelBusy): it was not turned away, its answer
was too long to be written in time.
"""

import json
import logging
import re
from typing import Any

from core.outside_errors import error_code, error_message, sdk_failed
from core.query.asked_words import READER

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "converse_within": ("answerer", "api", "steward", "worker"),
}


log = logging.getLogger(__name__)

_HANGUL = re.compile(r"[가-힣ㄱ-ㆎ]")
# Fitted to three recorded intent prompts (their cacheReadInputTokens against the prefix
# the code of the time rendered on that version's snapshot, each within 2%): a Hangul
# character 2.68 tokens, 3.18 other characters a token. Text unlike a catalog (random
# strings) comes to more; the model's own refusal is caught for that.
_HANGUL_TOKENS = 2.68
_OTHER_CHARACTERS = 3.18
# The model took 736K tokens in a probe; its window is 1M. The margin is the estimate's error on
# text unlike the fit, and the answer's own tokens.
CONTEXT_BUDGET = 800_000
# How Bedrock says a prompt is past the model's window.
_TOO_LONG = re.compile(r"too long|too many (input )?tokens|context (length|window)", re.I)


# How Bedrock says it cannot answer now, whatever was asked: asked again later, it may.
_BUSY = {
    "ThrottlingException",
    "ServiceUnavailableException",
    "ModelNotReadyException",
    "InternalServerException",
}


def estimated_tokens(text: str) -> int:
    hangul = len(_HANGUL.findall(text))
    return round(hangul * _HANGUL_TOKENS + (len(text) - hangul) / _OTHER_CHARACTERS)


# What each refusal here says after its "[code] ", in the reader's language (asked_words.READER:
# the one the asker selected, else the question's), so an API or MCP reader of a question in
# English reads it in English. Korean's words are the web's catalog keys
# (locales/*/server.ts), which the screen says in its own language.
SAID: dict[str, dict[str, str]] = {
    "context.too_large": {
        "ko": (
            "{path}: 질문에 싣는 지식이 약 {tokens:,} 토큰으로 한도 {budget:,} 토큰을 넘어 "
            "이 경로로 묻지 않았습니다."
        ),
        "en": (
            "{path}: the knowledge sent with the question, about {tokens:,} tokens, is past "
            "the limit of {budget:,} tokens, so this path was not asked."
        ),
        "ja": (
            "{path}: 質問に添えるナレッジが約{tokens:,}トークンで上限{budget:,}トークンを"
            "超えるため、この経路には問い合わせませんでした。"
        ),
    },
    "model.busy": {
        "ko": "{path}: 모델이 지금 요청이 많아 답하지 못했습니다. 잠시 뒤 다시 물어 주세요.",
        "en": "{path}: the model is too busy to answer right now. Please ask again in a moment.",
        "ja": (
            "{path}: モデルが混み合っていて回答できませんでした。"
            "しばらくしてからもう一度質問してください。"
        ),
    },
    "model.timeout": {
        "ko": (
            "{path}: 모델이 정해진 시간 안에 답을 다 쓰지 못했습니다. "
            "질문을 나누거나 잠시 뒤 다시 물어 주세요."
        ),
        "en": (
            "{path}: the model did not finish its answer in time. Please split the "
            "question, or ask again in a moment."
        ),
        "ja": (
            "{path}: モデルが時間内に回答を書き終えられませんでした。"
            "質問を分けるか、しばらくしてからもう一度質問してください。"
        ),
    },
    "model.empty_block": {
        "ko": "{path}: {position}번째 메시지({role})의 글이 비어 있어 묻지 않았습니다.",
        "en": "{path}: message {position} ({role}) was empty, so it was not asked.",
        "ja": "{path}: {position}番目のメッセージ({role})が空のため、問い合わせませんでした。",
    },
}


def said(code: str, **values: object) -> str:
    """`code`'s refusal as "[code] words", its words in the reader's language (Korean's
    where it has none)."""
    texts = SAID[code]
    return f"[{code}] " + texts.get(READER.get(), texts["ko"]).format(**values)


class ContextTooLarge(Exception):
    """A prompt past the budget: the path is not asked."""

    code = "context.too_large"

    def __init__(self, path: str, tokens: int, budget: int) -> None:
        self.path, self.tokens, self.budget = path, tokens, budget
        super().__init__(said(self.code, path=path, tokens=tokens, budget=budget))


class ModelBusy(Exception):
    """The model could not answer now: the path is refused, the question may be asked again."""

    code = "model.busy"

    def __init__(self, path: str) -> None:
        self.path = path
        super().__init__(said(self.code, path=path))


class ModelTimeout(ModelBusy):
    """The model was still writing at the client's read timeout: refused as a busy one is,
    told apart by its code (a longer wait or a shorter answer mends it, not a moment)."""

    code = "model.timeout"


# The codes of a path whose model gave it nothing to read: not asked, or not answered.
UNANSWERED = frozenset({ContextTooLarge.code, ModelBusy.code, ModelTimeout.code})


class EmptyBlock(Exception):
    """A request with an empty text block, which the model refuses whole
    (ValidationException): not sent, said with where it is. A mistake of what built it."""

    code = "model.empty_block"

    def __init__(self, path: str, role: str, position: int) -> None:
        self.path = path
        super().__init__(said(self.code, path=path, position=position + 1, role=role))


def _no_empty_block(path: str, request: dict[str, Any]) -> None:
    for position, message in enumerate(request.get("messages", [])):
        for block in message.get("content", []):
            if "text" in block and not str(block["text"]).strip():
                log.warning(
                    "%s path=%s role=%s position=%d",
                    EmptyBlock.code,
                    path,
                    message.get("role", ""),
                    position,
                )
                raise EmptyBlock(path, message.get("role", ""), position)


def prompt_text(request: dict[str, Any]) -> str:
    """What of a Converse request the model reads: tools, system and messages."""
    parts = [json.dumps(request.get("toolConfig", {}), ensure_ascii=False)]
    for block in request.get("system", []):
        parts.append(block.get("text", ""))
    for message in request.get("messages", []):
        parts.extend(_block_text(c) for c in message.get("content", []))
    return "".join(parts)


def _block_text(block: dict[str, Any]) -> str:
    """A message block as the model reads it: its text, a tool call's input, a tool
    result's texts (an answer sent back is told as a call and its result)."""
    if "toolUse" in block:
        return json.dumps(block["toolUse"].get("input"), ensure_ascii=False)
    if "toolResult" in block:
        return "".join(c.get("text", "") for c in block["toolResult"].get("content", []))
    return str(block.get("text", ""))


def converse_within(client: Any, path: str, **request: Any) -> Any:
    """`client.converse(**request)`, unless the prompt is past CONTEXT_BUDGET or holds an
    empty text block (EmptyBlock)."""
    _no_empty_block(path, request)
    tokens = estimated_tokens(prompt_text(request))
    budget = CONTEXT_BUDGET
    if path in {"intent", "direct", "sparql"}:
        from core.query.trim import TARGET_TOKENS

        budget = min(budget, TARGET_TOKENS)
    if tokens > budget:
        log.warning("%s path=%s tokens=%d budget=%d", ContextTooLarge.code, path, tokens, budget)
        raise ContextTooLarge(path, tokens, budget)
    try:
        return client.converse(**request)
    except Exception as error:
        if sdk_failed(error, "ReadTimeoutError"):
            log.warning("%s path=%s error=%s", ModelTimeout.code, path, type(error).__name__)
            raise ModelTimeout(path) from error
        if sdk_failed(error, "ConnectionError"):
            log.warning("%s path=%s error=%s", ModelBusy.code, path, type(error).__name__)
            raise ModelBusy(path) from error
        code = error_code(error)
        if code is None:  # no service's answer (botocore's ClientError): not the model's
            raise
        if code in _BUSY:
            log.warning("%s path=%s error=%s", ModelBusy.code, path, code)
            raise ModelBusy(path) from error
        if code == "ValidationException" and _TOO_LONG.search(error_message(error)):
            log.warning(
                "%s path=%s tokens=%d budget=%d refused=model",
                ContextTooLarge.code,
                path,
                tokens,
                CONTEXT_BUDGET,
            )
            raise ContextTooLarge(path, tokens, CONTEXT_BUDGET) from error
        raise
