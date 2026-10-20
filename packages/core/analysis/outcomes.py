"""Which values of a column mark an outcome: a success, or a failure.

Read from what a value says of itself (its code, as the data holds it) or what a source's
code table says it means (its meaning, screen label, category), by the words for success
and for failure in the languages knowledge is written in. A value saying both, or
neither, marks no outcome. A column marks outcomes when values of both kinds are found:
its rate is then the successes over the finished ones (success + failure), the values
that are neither (waiting, cancelled) left out of the denominator; the rate over every
row is another definition of the same figure (interpret, knowledge/definitions).
"""

import re
import unicodedata
from collections.abc import Iterable
from typing import Literal

Outcome = Literal["success", "failure"]

# Whole words of Latin text; Hangul and kana/kanji as written (no word boundaries).
_LATIN = {
    "success": {"success", "succeeded", "successful", "succeed", "ok", "pass", "passed"},
    "failure": {"fail", "failed", "failure", "failing", "error", "errored", "ng"},
}
_WRITTEN = {
    "success": ("성공", "成功"),
    "failure": ("실패", "오류", "에러", "失敗", "エラー"),
}
_WORDS = re.compile(r"[a-z]+")


def outcome_of(*texts: str) -> Outcome | None:
    """The outcome the texts (a value, its meaning, its label) say, if exactly one."""
    found: set[str] = set()
    for text in texts:
        lowered = unicodedata.normalize("NFKC", text).casefold()
        words = set(_WORDS.findall(lowered))
        for kind in ("success", "failure"):
            if words & _LATIN[kind] or any(w in lowered for w in _WRITTEN[kind]):
                found.add(kind)
    if len(found) != 1:
        return None
    return "success" if "success" in found else "failure"


def outcome_values(
    values: Iterable[str], labels: dict[str, object] | None = None
) -> dict[Outcome, list[str]]:
    """The column's values marking success and failure, when it has both; else {}.
    `labels`: the column's value labels (meaning, display, category), by value."""
    labels = labels or {}
    found: dict[Outcome, list[str]] = {"success": [], "failure": []}
    for value in dict.fromkeys([*labels, *values]):
        label = labels.get(value)
        words = [str(getattr(label, name, "") or "") for name in ("meaning", "display", "category")]
        # A labelled value is what its label says; an unlabelled one, what it says itself.
        kind = outcome_of(*words) if any(words) else outcome_of(value)
        if kind is not None:
            found[kind].append(value)
    return found if found["success"] and found["failure"] else {}
