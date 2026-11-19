"""A greeting or a thanks, answered by the API before any worker is asked (asked as a
question, "안녕" took 17 s, a cold worker, the newest data of 16 tables and a 105k-token
model call to say hello). Only a question that is, once normalized, exactly one of these words is
answered here, with a fixed reply in its language: "안녕, 어제 매출은?" is not one of them
and is asked as any question. The words are a language's own, no project's."""

import unicodedata
from typing import Literal

from core.response_language import ResponseLanguage

Kind = Literal["greeting", "thanks"]

WORDS: dict[str, dict[Kind, frozenset[str]]] = {
    "ko": {
        "greeting": frozenset(
            {
                "안녕",
                "안녕하세요",
                "안녕하십니까",
                "하이",
                "헬로",
                "반가워",
                "반가워요",
                "반갑습니다",
            }
        ),
        "thanks": frozenset(
            {"고마워", "고마워요", "고맙습니다", "감사", "감사해요", "감사합니다", "땡큐"}
        ),
    },
    "en": {
        "greeting": frozenset(
            {"hi", "hello", "hey", "goodmorning", "goodafternoon", "goodevening", "hithere"}
        ),
        "thanks": frozenset({"thanks", "thankyou", "thx", "ty", "thanksalot"}),
    },
    "ja": {
        "greeting": frozenset({"こんにちは", "こんばんは", "おはよう", "おはようございます"}),
        "thanks": frozenset({"ありがとう", "ありがとうございます", "どうも"}),
    },
}

REPLIES: dict[str, dict[Kind, str]] = {
    "ko": {
        "greeting": (
            "안녕하세요! 데이터에 대해 궁금한 것을 물어보세요. 아래 예시로 시작해도 좋습니다."
        ),
        "thanks": "천만에요. 더 궁금한 것이 있으면 언제든 물어보세요.",
    },
    "en": {
        "greeting": "Hello! Ask anything about your data, or start from an example below.",
        "thanks": "You're welcome. Ask again whenever you like.",
    },
    "ja": {
        "greeting": (
            "こんにちは。データについて知りたいことを聞いてください。"
            "下の例から始めることもできます。"
        ),
        "thanks": "どういたしまして。ほかにも気になることがあれば、いつでも聞いてください。",
    },
}


def normalized(text: str) -> str:
    """The words alone: width and case folded, spaces, punctuation and symbols out
    ("안녕!!", "Hi :)", "Thank you." are "안녕", "hi", "thankyou")."""
    folded = unicodedata.normalize("NFKC", text).casefold()
    return "".join(c for c in folded if unicodedata.category(c)[0] not in "PSZC")


def small_talk(text: str) -> tuple[str, Kind] | None:
    """The language and kind of a question that is only a greeting or a thanks."""
    said = normalized(text)
    for language, kinds in WORDS.items():
        for kind, words in kinds.items():
            if said in words:
                return language, kind
    return None


def reply(text: str, language: ResponseLanguage | None = None) -> str | None:
    """The fixed reply to a greeting or a thanks; None: a question to be asked."""
    found = small_talk(text)
    return REPLIES[language or found[0]][found[1]] if found else None
