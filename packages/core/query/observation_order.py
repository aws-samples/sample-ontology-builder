"""Writer guidance for observation order and date differences in confirmed definitions."""

import re

from core.knowledge.model import KnowledgeSnapshot
from core.prompts import text
from core.query.logarithm_base import logarithm_system
from core.query.told_parts import in_hand

_OBSERVATION = re.compile(
    r"\b(?:latest|most recent)\s+(?:\w+[ -]){0,2}"
    r"(?:readings?|observations?|measurements?|records?|assessments?)\b"
    r"|(?:가장\s*최근|최신)\s*(?:센서\s*)?(?:측정|관측|기록)",
    re.IGNORECASE,
)


_PER_SUBJECT = re.compile(
    r"\b(?:each|per|every)\b|\b[\w-]+[\u2019']s\s+(?:most recent|latest)"
    r"|(?:각|별로|마다)",
    re.IGNORECASE,
)


def _per_subject_observation(words: str) -> bool:
    return any(
        _OBSERVATION.search(clause) and _PER_SUBJECT.search(clause)
        for clause in re.split(r"[.!?;。\uff01\uff1f\n]", words)
    )


_COMPLEMENT = re.compile(r"\b(?:1\s*[-\u2212]|one minus\b)", re.IGNORECASE)
_UNIT_ENDPOINT = re.compile(
    r"\b(?:undefined|zero)\s+(?:if|when)\b[^.!?;\n]{1,100}\b(?:is|equals?|reaches)\s+1(?:\.0+)?(?!\d|\.\d|\s*(?:%|percent\b|percentage\b))",
    re.IGNORECASE,
)
_QUARTILE = re.compile(r"\bquartiles?\b|사분위|四分位", re.IGNORECASE)
_FIXED_DAY = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_DAY_DIFFERENCE = re.compile(
    r"\bdays? (?:overdue|elapsed|between)\b|\b(?:number of )?days? (?:since|until)\b",
    re.IGNORECASE,
)


def _before_after_means(words: str) -> bool:
    return all(
        re.search(pattern, words, re.IGNORECASE)
        for pattern in (
            r"\b(?:average|mean)\b",
            r"\b(?:before|previous|baseline)\b",
            r"\b(?:after|current|follow-up)\b",
            r"\b(?:change|difference|delta)\b",
        )
    )


def writer_system(system: str, question: str, snapshot: KnowledgeSnapshot) -> str:
    system = logarithm_system(system, question, snapshot)
    definitions = in_hand(snapshot)
    if _per_subject_observation(question) or any(
        _per_subject_observation(t.words) for t in definitions
    ):
        system = system.rstrip() + "\n" + text("query/semantics/observation-order")
    if any(_FIXED_DAY.search(t.words) and _DAY_DIFFERENCE.search(t.words) for t in definitions):
        system = system.rstrip() + "\n" + text("query/semantics/fixed-day-difference")
    if _QUARTILE.search(question) or any(
        _QUARTILE.search(t.words) for t in in_hand(snapshot, documents=False)
    ):
        system = system.rstrip() + "\n" + text("query/semantics/quartile-order")
    if any(_COMPLEMENT.search(t.words) and _UNIT_ENDPOINT.search(t.words) for t in definitions):
        system = system.rstrip() + "\n" + text("query/semantics/fraction-scale")
    if _before_after_means(question) or any(
        _before_after_means(t.words) for t in in_hand(snapshot, documents=False)
    ):
        system = system.rstrip() + "\n" + text("query/semantics/before-after-means")
    if re.search(r"\bgroup(?:ed|ing)? by (?:[\w-]+ ){0,3}names?\b", question, re.I):
        system = system.rstrip() + "\n" + text("query/semantics/named-groups")
    if any(
        re.search(r"\b(?:grand total|total row)\b", words, re.I)
        and re.search(r"\b(?:highest|lowest|ascending|descending)\b", words, re.I)
        for words in (question, *(t.words for t in in_hand(snapshot, documents=False)))
    ):
        system = system.rstrip() + "\n" + text("query/semantics/total-row-order")
    if any(
        re.search(r"\babsolute (?:value|amount)\b", words, re.I)
        and re.search(r"\b(?:sum|total)\b[^.!?\n]{0,40}\bnegative\b", words, re.I)
        for words in (question, *(t.words for t in in_hand(snapshot, documents=False)))
    ):
        system = system.rstrip() + "\n" + text("query/semantics/signed-component")
    return system
