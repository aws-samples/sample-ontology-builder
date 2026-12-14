"""The calendar unit a person explicitly asks to see newest first."""

import re

from core.query.previous_answer import previous_answer
from core.query.requested_entity import current_display_words
from core.query.service_choice import person_words

_EN = re.compile(
    r"\b(?:most recent|newest|latest)\s+(?:calendar\s+)?(day|week|month|year)\s+first\b"
    r"|\b(days|weeks|months|years)\s+(?:from\s+)?(?:newest to oldest|latest to earliest)\b",
    re.I,
)
_LOCAL = re.compile(
    r"(일|주|월|연도)\s*(?:을|를|은|는|별로)?\s*최신순(?:으로)?"
    r"|(日|週|月|年)(?:を|は|別に)\s*新しい順"
)
_UNITS = {
    "일": "day",
    "주": "week",
    "월": "month",
    "연도": "year",
    "日": "day",
    "週": "week",
    "月": "month",
    "年": "year",
}
_CONFLICT = re.compile(
    r"\b(?:(?:oldest|earliest)\s+(?:(?:calendar\s+)?(?:day|week|month|year)\s+)?first"
    r"|oldest to newest|earliest to latest|ascending order)\b|오래된\s*순|古い順",
    re.I,
)
_INDIRECT = re.compile(
    r"\b(?:not|never|don't|instead of|for example|e\.g\.|if|suppose|quoted)\b"
    r"|하지\s*마|ではなく",
    re.I,
)
_QUOTED = re.compile(r"""["“][^"”\n]*["”]|(?<!\w)'[^'\n]+'(?!\w)|「[^」]*」""")


def newest_grain(question: str) -> str | None:
    """Expose the ordering operation only for a named calendar unit in the current request."""
    if person_words():
        return None
    words = current_display_words(question) or (question,)
    grains: set[str] = set()
    for text in words:
        if _CONFLICT.search(text):
            return None
        for clause in re.split(r"[.!?。\uff01\uff1f;\n]+", text.replace(chr(0x2019), "'")):
            literal = _QUOTED.sub(" ", clause)
            en, local = _EN.search(literal), _LOCAL.search(literal)
            if (en or local) and _INDIRECT.search(literal):
                return None
            for match in _EN.finditer(literal):
                grains.add((match[1] or match[2]).casefold().removesuffix("s"))
            for match in _LOCAL.finditer(literal):
                grains.add(_UNITS[match[1] or match[2]])
    if grains:
        return next(iter(grains)) if len(grains) == 1 else None
    # A follow-up may retain a visible earlier answer's order when narrowing its rows.
    previous = previous_answer()
    if (
        previous
        and previous.spec
        and previous.spec.newest_period_first
        and len(previous.spec.dimensions) == 1
        and re.match(
            r"^(?:keep only|now restrict|from (?:those|these) (?:rows|months|weeks|days|years))\b"
            r"|^(?:그중|そのうち)",
            question.strip(),
            re.I,
        )
    ):
        return previous.spec.dimensions[0].time_grain
    return None
