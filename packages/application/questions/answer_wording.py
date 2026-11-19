"""Translate saved answer prose without rerunning SQL or changing the saved answer.

Only visible, authorized prose enters this service. Quotes, result rows, SQL, and
identifiers are not output fields. Protected tokens in prose must survive exactly.
"""

import hashlib
import json
import re
from collections import Counter, OrderedDict
from collections.abc import Callable
from threading import Lock, Semaphore
from typing import Any

from pydantic import BaseModel

from application.questions.question_store import Question
from core import prompts
from core.response_language import ResponseLanguage

RUNS_AS = {"_translate": ("api",)}


def system() -> str:
    return prompts.text("question/answer-wording/system")


def retried() -> str:
    """Said after an attempt that failed validation."""
    return prompts.text("question/answer-wording/retry")


TOKEN = re.compile(r"\b[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+\b|\b(?:true|false)\b|\d+(?:[.,]\d+)*")
PLACEHOLDER = re.compile(r"⟦p\d+⟧")


class InvalidWording(ValueError):
    """An incomplete or value-changing model output must not be displayed."""


class Text(BaseModel):
    key: str
    text: str


class Translation(BaseModel):
    items: list[Text]


class AnswerWording(BaseModel):
    language: ResponseLanguage
    original: dict[str, str]
    translated: dict[str, str]


def answer_texts(question: Question) -> dict[str, str]:
    """An allowlist of prose. Never expose a withheld answer to a translation model."""
    if question.withheld or question.answer is None:
        return {}
    answer = question.answer
    found = {"message": answer.message, "reason_shown": answer.reason_shown}
    for index, evidence in enumerate(answer.evidence):
        found[f"evidence.{index}.text"] = evidence.text
        found[f"evidence.{index}.about"] = evidence.about
    return {key: text for key, text in found.items() if text and text.strip()}


def _translate(
    client: Any,
    model: str,
    original: dict[str, str],
    language: ResponseLanguage,
    retry: bool = False,
):
    masks: dict[str, list[str]] = {}
    items = []
    for key, text in original.items():
        if PLACEHOLDER.search(text):
            raise ValueError("Reserved translation marker")
        values: list[str] = []

        def protect(match, values=values):
            values.append(match.group())
            return f"⟦p{len(values) - 1}⟧"

        items.append({"key": key, "text": TOKEN.sub(protect, text)})
        masks[key] = values
    result = client.converse(
        modelId=model,
        system=[{"text": system() + (retried() if retry else "")}],
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "text": json.dumps(
                            {
                                "language": {"en": "English", "ja": "Japanese", "ko": "Korean"}[
                                    language
                                ],
                                "items": items,
                            },
                            ensure_ascii=False,
                        )
                    }
                ],
            }
        ],
        inferenceConfig={"maxTokens": 8192},
        toolConfig={
            "tools": [
                {
                    "toolSpec": {
                        "name": "translate_answer",
                        "description": "Translate only the supplied prose",
                        "inputSchema": {"json": Translation.model_json_schema()},
                    }
                }
            ],
            "toolChoice": {"tool": {"name": "translate_answer"}},
        },
    )
    if result.get("stopReason") == "max_tokens":
        raise InvalidWording("Translation was incomplete")
    blocks = result.get("output", {}).get("message", {}).get("content", [])
    tool = next(
        (b["toolUse"] for b in blocks if b.get("toolUse", {}).get("name") == "translate_answer"),
        None,
    )
    if tool is None:
        raise InvalidWording("Translation response missing")
    output = Translation.model_validate(tool["input"])
    if Counter(item.key for item in output.items) != Counter(original.keys()):
        raise InvalidWording("Translation fields changed")
    translated = {}
    for item in output.items:
        values = masks[item.key]
        expected = Counter(f"⟦p{i}⟧" for i in range(len(values)))
        if (
            not item.text.strip()
            or Counter(PLACEHOLDER.findall(item.text)) != expected
            or TOKEN.search(PLACEHOLDER.sub("", item.text))
        ):
            raise InvalidWording(f"Translation changed protected values in {item.key}")
        translated[item.key] = PLACEHOLDER.sub(
            lambda m, values=values: values[int(m.group()[2:-1])], item.text
        )
    return AnswerWording(language=language, original=original, translated=translated)


class AnswerTranslator:
    """Bounded process cache; authorization must be checked before every lookup."""

    def __init__(self, client: Callable[[], Any], model: str):
        self.client, self.model = client, model
        self.cache: OrderedDict[str, AnswerWording] = OrderedDict()
        self.lock = Lock()
        self.slots = Semaphore(2)

    def __call__(self, question: Question, language: ResponseLanguage) -> AnswerWording:
        original = answer_texts(question)
        if not original:
            return AnswerWording(language=language, original={}, translated={})
        if sum(map(len, original.values())) > 24_000:
            raise ValueError("Answer prose exceeds translation limit")
        key = hashlib.sha256(
            json.dumps(
                [
                    question.project_id,
                    question.id,
                    language,
                    original,
                ],
                sort_keys=True,
                ensure_ascii=False,
            ).encode()
        ).hexdigest()
        with self.slots:
            with self.lock:
                if key in self.cache:
                    self.cache.move_to_end(key)
                    return self.cache[key].model_copy(deep=True)
            try:
                result = _translate(self.client(), self.model, original, language)
            except InvalidWording:
                # A single constrained retry; never accept an invalid first attempt.
                result = _translate(self.client(), self.model, original, language, retry=True)
            with self.lock:
                self.cache[key] = result
                if len(self.cache) > 128:
                    self.cache.popitem(last=False)
            return result.model_copy(deep=True)
