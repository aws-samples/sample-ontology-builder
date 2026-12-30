"""The numbers a text says, where each stands, and what is said together.

Read from how numbers are written, never from what the words around them mean: digits with
their separators, decimals, a numeral's scale (3만, 1.2 million), a percent sign. A date, a
month or an hour is no figure of a result, nor are digits within a word (TR81713). A number
said to two decimals stands for whatever rounds to it.
"""

import ast
import calendar
import math
import operator
import re
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext
from functools import cached_property
from typing import Any

# Whole numbers up to this are said of anything ("both stores", "in three steps").
SMALL = 10
# How large numbers are written: a numeral's scale, never a word about the data; of two, one of
# the other ("3백만", "5千万").
_SCALE = {
    "십": 1e1, "十": 1e1, "백": 1e2, "百": 1e2, "천": 1e3, "千": 1e3,
    "만": 1e4, "万": 1e4, "억": 1e8, "億": 1e8, "조": 1e12, "兆": 1e12,
    "thousand": 1e3, "million": 1e6, "billion": 1e9, "trillion": 1e12,
    "K": 1e3, "M": 1e6, "B": 1e9,
}  # fmt: skip
# A plus sign between a number and its scale says "or more", nothing of either ("100+ million").
_NUMBER = re.compile(
    r"(?<![A-Za-z0-9_.,])(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?"
    r"(?:\+?(?:([십十백百천千]?[만万억億조兆]|[백百천千])"
    r"|\s(thousand|million|billion|trillion)\b|([KMB])(?![A-Za-z0-9])))?"
    "(\\s?(?:%|\uff05|퍼센트|パーセント|percent\\b))?"
)
# What follows a number that says how far two percentages are apart: 23.3%p, 23.3 pp,
# 23.3 percentage points, a 23.3-point fall, 23.3%포인트, 23.3ポイント.
_POINTS = re.compile(
    r"[\s-]?(?:p(?:p|t|\.p\.)?(?![A-Za-z])|(?:percentage[\s-])?points?(?![A-Za-z])|포인트|ポイント)"
)
# A cell as it is shown: a number, an amount, a share, a gap of two shares (readings.py).
_CELL = re.compile(
    "([-+\u2212]?)\\s*\\$?\\s*(\\d{1,3}(?:,\\d{3})+|\\d+)?(\\.\\d+)?(?:[eE]([-+]?\\d+))?"
    "\\s*(?:%|pp)?"
)
# The marks an amount of money is written with, each with the currencies it may stand for.
MONEY = {
    **{c: frozenset({c}) for c in ("USD", "EUR", "KRW", "JPY", "CNY", "GBP", "CAD", "AUD")},
    "원": frozenset({"KRW"}), "円": frozenset({"JPY"}), "달러": frozenset({"USD"}),
    "US$": frozenset({"USD"}), "$": frozenset({"USD", "CAD", "AUD"}),
    "₩": frozenset({"KRW"}), "€": frozenset({"EUR"}), "£": frozenset({"GBP"}),
    "¥": frozenset({"JPY", "CNY"}),
}  # fmt: skip
# A dollar of another country ("A$") is said with its letters, and is none of these.
_MARKS = re.compile(r"[A-Za-z]*\$|[₩€£¥]|[^\W\d_]+")
_AHEAD = re.compile(r"([-+\u2212]?)\s*([A-Z]*\$|[₩€£¥]|[A-Z]{3})?\s*([-+\u2212]?)\s*")
_MONTH = "|".join(
    sorted({*calendar.month_name[1:], *calendar.month_abbr[1:]}, key=len, reverse=True)
)
# The same as single words, once folded: what English says of a month without a digit.
MONTHS = frozenset(name.casefold() for name in (*calendar.month_name[1:], *calendar.month_abbr[1:]))
_TO = "[~\u223c\u301c\u2013-]"
# A day, a month, a year or an hour, as the three languages write them.
_CALENDAR = re.compile(
    r"(?:19|20)\d{2}\s?[-/]\s?\d{1,2}(?:\s?[-/]\s?\d{1,2})?(?:[T ]\d{1,2}:\d{2}(?::\d{2})?)?"
    r"|(?:19|20)\d{2}\.\s?\d{1,2}\.\s?\d{1,2}\.?"
    r"|\d{1,2}:\d{2}(?::\d{2})?"
    rf"|\d{{1,4}}\s?(?:{_TO}\s?\d{{1,4}}\s?)?"
    r"(?:년|월|일|시(?!간)|분기|주(?!문)|年|月|日|時(?!間)|四半期|週)"
    rf"|\b(?:{_MONTH})\.?\s\d{{1,2}}\b(?:\s?{_TO}\s?\d{{1,2}}\b)?(?:,?\s(?:19|20)\d{{2}})?"
    rf"|\b\d{{1,2}}\s(?:{_MONTH})\b(?:\s(?:19|20)\d{{2}})?"
    rf"|\b(?:{_MONTH})\s(?:19|20)\d{{2}}\b"
)
_MARK = re.compile(r"\s*(?:[-*+•]|\d{1,3}[.)]|#{1,6})\s+")
_SENTENCE_END = re.compile("(?<=[.!?。\uff01\uff1f])\\s+")


@dataclass(frozen=True)
class Number:
    """A number as it is said: its value, and half its last digit (what it may round)."""

    start: int
    end: int
    value: float
    half: float
    plain: float  # its digits, a scale aside ("3만" may be 3 of something)
    percent: bool = False
    points: bool = False  # said as what two percentages are apart (_POINTS)
    whole: bool = True

    @property
    def small(self) -> bool:
        return self.whole and not self.percent and self.value <= SMALL

    @cached_property
    def readings(self) -> list[tuple[float, float]]:
        """What it may stand for, each with its rounding: a share, or a gap of two, is kept as
        a fraction or a percentage, whichever way it is said."""
        among = [(self.value, self.half)]
        if self.plain != self.value:
            among.append((self.plain, self.half * self.plain / self.value))
        if self.percent or self.points:
            among.append((self.value / 100, self.half / 100))
        elif self.value < 1 and not self.whole:
            among.append((self.value * 100, self.half * 100))
        # Allow representation noise, measured in floating-point steps. A relative
        # tolerance on the whole amount can silently forgive several wrong cents.
        return [(value, half * (1 + 1e-9) + 4 * math.ulp(value) + 1e-9) for value, half in among]

    def says(self, value: float) -> bool:
        return any(abs(abs(value) - said) <= half for said, half in self.readings)

    def among(self, ordered: Sequence[float]) -> bool:
        """Whether it says one of the sizes `ordered`, the smallest first."""
        return any(
            bisect_left(ordered, value - half) < bisect_right(ordered, value + half)
            for value, half in self.readings
        )


def calendar_spans(text: str) -> list[tuple[int, int]]:
    return [m.span() for m in _CALENDAR.finditer(text)]


def numbers(
    text: str, start: int = 0, end: int | None = None, aside: Iterable[tuple[int, int]] = ()
) -> list[Number]:
    """The numbers said between `start` and `end`, none within the spans `aside`."""
    apart = list(aside)
    found: list[Number] = []
    larger: tuple[int, float] | None = None  # where a scaled number ended, and its scale
    for m in _NUMBER.finditer(text, start, len(text) if end is None else end):
        if any(a < m.end() and m.start() < b for a, b in apart):
            continue
        whole, part, *marks, percent = m.groups()
        mark = next((k for k in marks if k), "")
        scale = _scale(mark)
        plain = float(whole.replace(",", "") + (part or ""))
        value, first = plain * scale, m.start()
        if larger and value < larger[1] and not text[larger[0] : m.start()].strip():
            # "1억 2,000만" is one number.
            before = found.pop()
            value = plain = before.value + value
            first = before.start
        found.append(
            Number(
                start=first,
                end=m.end(),
                value=value,
                half=0.5 * scale / 10 ** (len(part) - 1 if part else 0),
                plain=plain,
                percent=bool(percent),
                points=_POINTS.match(text, m.end()) is not None,
                whole=not part,
            )
        )
        larger = (m.end(), scale) if scale > 1 and not mark.isascii() else None
    return found


def _scale(mark: str) -> float:
    """What a numeral's scale makes of the digits before it: of 천만, a thousand of 만."""
    if not mark:
        return 1.0
    return _SCALE[mark] if mark in _SCALE else _SCALE[mark[0]] * _SCALE[mark[1]]


def is_scale(word: str) -> bool:
    """Whether a numeral's scale begins `word`, or is all of it in Latin letters: 50만원 is
    not 50 of 만원, nor is "50 million" 50."""
    if word.isascii():
        return word.casefold() in {mark.casefold() for mark in _SCALE}
    return word[0] in _SCALE


def sizes(text: str) -> list[float]:
    """Every number `text` says, dates aside, the smallest first (Number.among)."""
    said = numbers(text, aside=calendar_spans(text))
    return sorted({size for n in said for size in (n.value, n.plain)})


_STEPS: dict[type[ast.operator], Callable[[float, float], float]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}


# The signs a calculation is also written with, and the commas within its numbers.
_PLAIN = str.maketrans({",": None, "\u00d7": "*", "\u00f7": "/", "\u2212": "-"})


def worked(arithmetic: str) -> float | None:
    """What a calculation written in plain numbers gives ("375 / 703 * 100"); None for
    anything else."""

    def value(node: ast.expr) -> float:
        if isinstance(node, ast.Constant):
            return float(node.value)  # type: ignore[arg-type]
        if isinstance(node, ast.BinOp) and (step := _STEPS.get(type(node.op))):
            return step(value(node.left), value(node.right))
        raise ValueError("Not a sum, a difference, a product or a quotient")

    plain = arithmetic.translate(_PLAIN).strip()
    if not re.fullmatch(r"[\d.\s()+*/-]{1,400}", plain):
        return None
    try:
        return value(ast.parse(plain, mode="eval").body)
    except SyntaxError, ValueError, ZeroDivisionError:
        return None


def shown_number(value: Any) -> float | None:
    """The number a cell shows ("$1,220.85", "34.42%", "-23.3 pp"), or None: other text."""
    if value is None or isinstance(value, bool):
        return None
    found = _CELL.fullmatch(str(value).strip())
    if found is None or not (found.group(2) or found.group(3)):
        return None
    sign, whole, part, power = found.groups()
    size = float((whole or "0").replace(",", "") + (part or "")) * 10.0 ** int(power or 0)
    return size if sign in {"", "+"} else -size


def exactly(value: Any) -> Decimal | None:
    """The number a cell shows (shown_number), every digit of it."""
    if shown_number(value) is None or len(str(value)) > 80:
        return None
    return Decimal(re.sub(r"[$,%\s]|pp\s*$", "", str(value)).replace("\u2212", "-"))


@dataclass(frozen=True)
class Amount:
    """A cell that is one amount and its unit, as it is written: "-$1,234.50", "1.2만 원"."""

    value: Decimal  # its digits and its sign, a scale aside
    scale: Decimal
    percent: bool
    unit: str  # the mark of a currency, or the letters after it
    points: bool = False  # said as what two percentages are apart (_POINTS)

    def shows(self, held: Decimal) -> bool:
        """Whether `held` is written so, at the digits it is written to: half a digit rounds
        away from zero, and what is below zero says so."""
        with localcontext() as context:
            context.prec = 120
            try:
                places = Decimal(1).scaleb(int(self.value.as_tuple().exponent))
                said = (held / self.scale).quantize(places, ROUND_HALF_UP)
            except InvalidOperation:
                return False
        return said == self.value and said.is_signed() == self.value.is_signed()


def amount(cell: str) -> Amount | None:
    """The one amount a cell is, or None: other words stand beside it, or its digits are not
    written as a number's are ("01,235", "12,35")."""
    found = list(_NUMBER.finditer(cell))
    if len(found) != 1 or len(cell) > 110:
        return None
    [number] = found
    whole, part, *marks, percent = number.groups()
    ahead = _AHEAD.fullmatch(cell[: number.start()])
    after = cell[number.end() :].strip()
    points = _POINTS.fullmatch(cell[number.end() :].rstrip()) is not None
    if (
        ahead is None
        or (whole[0] == "0" and len(whole) > 1)
        or (after and not after.isalpha() and not points)
        or sum(map(bool, (ahead[2], after))) > 1
        or (ahead[1] and ahead[3])
    ):
        return None
    sign = "-" if {ahead[1], ahead[3]} & {"-", "\u2212"} else ""
    return Amount(
        value=Decimal(sign + whole.replace(",", "") + (part or "")),
        scale=Decimal(int(_scale(next((m for m in marks if m), "")))),
        percent=bool(percent),
        unit=ahead[2] or after,
        points=points,
    )


def currency(text: str) -> frozenset[str]:
    """The currency `text` says it is in ("금액(원)"), its mark standing alone; none when it
    says none, or two. A dollar sign is the US dollar's unless another is said."""
    marks = {m[0].upper() for m in _MARKS.finditer(text)}
    found = {MONEY.get(k, frozenset({k})) for k in marks if k in MONEY or k.endswith("$")}
    if len(found) > 1:
        return frozenset()
    return next((MONEY["USD"] if c == MONEY["$"] else c for c in found), frozenset())


def units(text: str) -> list[tuple[int, int]]:
    """One Markdown row or a sentence of a line, its list mark aside."""
    found = []
    at = 0
    for line in text.split("\n"):
        end = at + len(line)
        # A sentence break inside a cell cannot separate later values from
        # their identifiers, or leave half a row when a value is withheld.
        if line.lstrip().startswith("|") and line.count("|") > 1:
            found.append((at, end))
            at = end + 1
            continue
        mark = _MARK.match(line)
        start = at + (mark.end() if mark else 0)
        for cut in _SENTENCE_END.finditer(text, start, end):
            found.append((start, cut.start()))
            start = cut.end()
        found.append((start, end))
        at = end + 1
    return [(start, end) for start, end in found if text[start:end].strip()]


def _in_a_word(char: str) -> bool:
    return char.isascii() and (char.isalnum() or char == "_")


def _hangul(char: str) -> bool:
    return "가" <= char <= "힣"


def named(text: str, names: Iterable[str]) -> list[tuple[int, int, str]]:
    """Where `text` says each of `names`, a longer one before one within it, none that is a
    part of a longer word. A Korean name carries its particle ("강남점은"), so what follows
    it is no reason against."""
    found: list[tuple[int, int, str]] = []
    for name in sorted((n for n in names if n and n in text), key=len, reverse=True):
        for m in re.finditer(re.escape(name), text):
            start, end = m.span()
            before, after = text[start - 1 : start], text[end : end + 1]
            if (
                (before and _hangul(before) and _hangul(text[start]))
                or (before and _in_a_word(before) and _in_a_word(text[start]))
                or (after and _in_a_word(after) and _in_a_word(text[end - 1]))
                or any(a < end and start < b for a, b, _ in found)
            ):
                continue
            found.append((start, end, name))
    return sorted(found)
