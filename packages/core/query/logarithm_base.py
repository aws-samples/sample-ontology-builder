"""Clarification of logarithm notation in the question or a definition in hand."""

import re

from core.knowledge.model import KnowledgeSnapshot
from core.prompts import text
from core.query.told_parts import in_hand

_LOGARITHM = re.compile(
    r"\b(?:log(?:arithm(?:ic)?|10|2)|ln)\b|\blog\s*(?:\(|of\b|base\b)"
    r"|로그\s*(?:값|밑|함수|\()|対数",
    re.I,
)


def logarithm_system(system: str, question: str, snapshot: KnowledgeSnapshot) -> str:
    if _LOGARITHM.search(question) or any(_LOGARITHM.search(t.words) for t in in_hand(snapshot)):
        return system.rstrip() + "\n" + text("query/semantics/logarithm-base")
    return system
