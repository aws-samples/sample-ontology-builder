"""Which values of a column mark an outcome (a success, or a failure), and of which operation.

Read from what a value says of itself (its code, as the data holds it) or what a source's
code table says it means (its meaning, screen label, category), by the words for success
and for failure in the languages knowledge is written in. A value saying both, or
neither, marks no outcome.

One column may hold the outcomes of several operations (a device's state: configured,
configuration failed, locked, push failed): a rate is the successes over the finished ones
of one operation, never one operation's success over another's failure. The operation of
an outcome value is the category its code table puts it in, when the column's outcome
values fall in more than one category; else the words left, once the outcome words are
taken out, of its screen label, of its meaning when that is a phrase, or of its code
("잠금 성공" -> 잠금, "PushFailed" -> push): never of a sentence about it, whose other
words (who reports it, what else it covers) would join it to other operations. Values
sharing a word are of one operation, and an operation is one holding a success: failures
alone of a word of their own are the reasons one fails ("잔액 부족 실패", TIMEOUT_ERROR),
not another operation. With more than one operation, a value of none of them (a reason,
a bare "실패") is of one not known, and in none.

A column marks outcomes when an operation has values of both kinds: its rate is then the
successes over the finished ones (success + failure) of that operation, the values that
are neither (waiting, cancelled) left out of the denominator; the rate over every row is
another definition of the same figure (interpret, knowledge/definitions).
"""

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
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
# Words of a label naming no operation: the outcome's own, and those saying the value is a
# state or a result. A Hangul ending ("전송됨") is taken off a word before it is read.
_NO_OPERATION = {
    *_LATIN["success"],
    *_LATIN["failure"],
    *("a", "an", "the", "is", "was", "be", "been", "has", "of", "to", "in", "on", "at", "by"),
    *("with", "status", "state", "result", "code", "value"),
    *("발생", "상태", "결과", "코드", "状態", "結果", "発生"),
}
_HANGUL_ENDINGS = (
    "하였음",
    "했음",
    "되었음",
    "됐음",
    "함",
    "됨",
    "한",
    "된",
    "의",
    "을",
    "를",
    "에",
    "시",
)
_LATIN_ENDINGS = ("ation", "ing", "ed", "es", "s", "e")
_LETTERS = re.compile(r"[^\W\d_]+")


def _spaced(text: str) -> str:
    """`text` normalized, its CamelCase words apart ("PushFailed" -> "Push Failed")."""
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", unicodedata.normalize("NFKC", text))


def outcome_of(*texts: str) -> Outcome | None:
    """The outcome the texts (a value, its meaning, its label) say, if exactly one."""
    found: set[str] = set()
    for text in texts:
        lowered = _spaced(text).casefold()
        words = set(_WORDS.findall(lowered))
        for kind in ("success", "failure"):
            if words & _LATIN[kind] or any(w in lowered for w in _WRITTEN[kind]):
                found.add(kind)
    if len(found) != 1:
        return None
    return "success" if "success" in found else "failure"


def _base(word: str) -> str:
    """A word without its ending: a Latin suffix, a Hangul one."""
    endings = _LATIN_ENDINGS if word.isascii() else _HANGUL_ENDINGS
    for ending in endings:
        if word.endswith(ending) and len(word) - len(ending) >= (3 if word.isascii() else 2):
            return word[: -len(ending)]
    return word


def action_words(text: str) -> set[str]:
    """The words of `text` naming what was done: its words less the outcome's and those
    naming no operation ("푸시 전송 실패" -> {푸시, 전송}; "CustomizationFailed" -> {customiz})."""
    words: set[str] = set()
    for word in _LETTERS.findall(_spaced(text).casefold()):
        if not word.isascii():
            # Written without spaces: the outcome's words cut out of the word ("전송실패").
            for said in (*_WRITTEN["success"], *_WRITTEN["failure"]):
                word = word.replace(said, " ")
        for part in word.split():
            if (
                part not in _NO_OPERATION
                and len(part) > 1
                and (base := _base(part)) not in _NO_OPERATION
            ):
                words.add(base)
    return words


@dataclass
class Operation:
    """One operation's outcome values on a column: its name (a category, or what its first
    value's label says was done; "" when the column has one operation saying none)."""

    name: str
    success: list[str] = field(default_factory=list)
    failure: list[str] = field(default_factory=list)


def _texts(label: object) -> tuple[str, str, str]:
    meaning, display, category = (
        str(getattr(label, name, "") or "").strip() for name in ("meaning", "display", "category")
    )
    return meaning, display, category


def operations(
    values: Iterable[str], labels: dict[str, object] | None = None
) -> tuple[list[Operation], list[str]]:
    """The column's operations having an outcome value, in the order of their values, and
    the outcome values whose operation is not known (module docstring). `labels`: the
    column's value labels (meaning, display, category), by value."""
    labels = labels or {}
    outcomes: dict[str, Outcome] = {}
    for value in dict.fromkeys([*labels, *values]):
        words = _texts(labels.get(value))
        # A labelled value is what its label says; an unlabelled one, what it says itself.
        kind = outcome_of(*words) if any(words) else outcome_of(value)
        if kind is not None:
            outcomes[value] = kind
    categories = {
        value: category
        for value in outcomes
        if (category := _texts(labels.get(value))[2]) and outcome_of(category) is None
    }
    said: dict[str, set[str]] = {}
    if len(set(categories.values())) > 1:
        said = {value: {category.casefold()} for value, category in categories.items()}
    else:
        for value in outcomes:
            meaning, display, _ = _texts(labels.get(value))
            if words := action_words(_action_text(value, meaning, display)):
                said[value] = words
    # Values sharing a word are of one operation.
    groups: list[tuple[set[str], list[str]]] = []
    for value in outcomes:
        if value not in said:
            continue
        joined = [g for g in groups if g[0] & said[value]]
        merged = (
            set(said[value]).union(*(g[0] for g in joined)),
            [v for g in joined for v in g[1]],
        )
        groups = [g for g in groups if g not in joined]
        groups.append((merged[0], [*merged[1], value]))
    order = list(outcomes)
    groups.sort(key=lambda g: min(order.index(v) for v in g[1]))
    # An operation is a group holding a success: groups of failures alone are the reasons
    # an operation fails (a timeout, too little balance), not operations of their own.
    succeeding = [g for g in groups if any(outcomes[v] == "success" for v in g[1])]
    if len(succeeding) <= 1:
        # One operation, or none said: every outcome value is of it.
        named = succeeding[0] if succeeding else groups[0] if len(groups) == 1 else None
        name = _name(named[1][0], labels, categories) if named else ""
        members = [order] if outcomes else []
        unknown: list[str] = []
    else:
        members = [g[1] for g in succeeding]
        unknown = [v for v in order if not any(v in g for g in members)]
    found = []
    for group in members:
        operation = Operation(
            name=name if len(succeeding) <= 1 else _name(group[0], labels, categories)
        )
        for value in sorted(group, key=order.index):
            getattr(operation, outcomes[value]).append(value)
        found.append(operation)
    return found, unknown


# A meaning naming more actions than this is a sentence about the value (what reports it,
# what else it covers), not the name of what it is the outcome of.
_PHRASE_WORDS = 3


def _action_text(value: str, meaning: str, display: str) -> str:
    """The text a value's operation is read from: its screen label, else its meaning when
    a phrase ("잔액 부족 실패"), else its code. Never a sentence: one meaning "an agent
    reported configuring or unlocking succeeded" and another "a lock succeeded, kept while
    an unlock is pushed" share words (agent, lock) and would be one operation (2026-10-22
    I review, fix 9: a configuration's success rate counting a lock's)."""
    for text in (display, meaning):
        words = action_words(text)
        if words and (text is display or len(words) <= _PHRASE_WORDS):
            return text
    return value


def _name(value: str, labels: dict[str, object], categories: dict[str, str]) -> str:
    """An operation's name, as its first value says it: its category, or the text its
    operation is read from (_action_text) less the outcome's words."""
    if value in categories:
        return categories[value]
    meaning, display, _ = _texts(labels.get(value))
    text = _action_text(value, meaning, display)
    if text == value:
        text = _spaced(value)
    for word in (*_WRITTEN["success"], *_WRITTEN["failure"]):
        text = text.replace(word, " ")
    return " ".join(
        w
        for w in re.split(r"[\W_]+", text)
        if w and outcome_of(w) is None and w.casefold() not in _NO_OPERATION
    )


def outcome_values(
    values: Iterable[str], labels: dict[str, object] | None = None
) -> list[dict[str, object]]:
    """The column's operations whose values mark both success and failure, each its name
    and its values by outcome; [] when none does (no outcome column)."""
    found, _ = operations(values, labels)
    return [
        {"operation": o.name, "success": o.success, "failure": o.failure}
        for o in found
        if o.success and o.failure
    ]
