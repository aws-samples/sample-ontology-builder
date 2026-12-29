"""Whether what an analysis wrote of a figure is what the document's own example computes.

A business document often works a figure out once in numbers ("a belt was 20 mm thick when new and
12 are left, so its wear is 40 percent"), and an analysis states from it how the figure is made.
The page has the numbers and what comes out. What stands between them the analysis tells in words
of its own, and those are at times of another calculation than the page made: 2 of 21 such
statements in 16 businesses were, and one more had nine answers of an evaluation wrong
(2026-12-29).

So the example is worked by those words. A model is asked which numbers the page starts from and
what comes out (`examples_in`). It is then asked what the words say to compute from them, in
letters (`formulas_of`): shown neither the page nor a number the page computed, it writes what
the words say, not what would come out right. It is asked so of the statement's own words, and of
what the document says elsewhere. The sum is code's, in whole fractions, to the last digit that
the page writes.

By what each comes to (`comes`):

    the statement   the document elsewhere
    the same        the same or unread    it stands; but where the two part on other numbers, the
                                          document's rule does, and the page's own sentence
                                          is put for the statement's words
    another         the same or another   the page's own sentence is put for them
    another         unread                they are written once more, told what they came to: they
                                          stand where they now come to what the page writes, and
                                          the page's own sentence is put for them where not
    the same        another               the document's words are written once more, from where
                                          they stand: where by those the example comes to that
                                          other number again, the document says two things of
                                          one figure, and else the statement stands
    unread          any                   it stands, as it did before this was asked

What came to another number is worked again from the start, up to READINGS times, before it is
believed (`agreed`): one slip of a reading takes nothing from anybody. Of 21 statements that say
what their page does, a first reading had four come to another number, and no two had one.
"""

import ast
import json
import math
import re
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime
from decimal import Decimal
from fractions import Fraction
from typing import Any, Literal, NamedTuple

from pydantic import BaseModel, Field, ValidationError

from core.documents.model import DocumentStatement, ExampleApart, Segment
from core.documents.passages import paragraph
from core.prompts import text
from core.query.context import converse_within
from core.query.text_figures import Number, numbers
from core.query.tooluse import decoded
from core.untrusted import BLOCK

PROMPT_VERSION = "documents-examples-1"
FOUND, APPLIED, WRITTEN = "record_worked_examples", "record_formulas", "record_texts"
# The statements that say what a word is.
DEFINING = ("definition", "metric")
FOUND_TOKENS, APPLIED_TOKENS, WRITTEN_TOKENS = 12_000, 8_000, 4_000
# How much of the page around a statement's paragraph is read with it, and how much of a document
# one call is shown.
PASSAGE_CHARS = 4_000
SHOWN_CHARS = 30_000
# The most of a statement's words that are shown, and of what else its document says.
SAID_CHARS = 600
# What a number may be said by beside the one it was computed in: the percentage of a share, the
# hours of minutes, the thousands of an amount.
_SCALES = [Fraction(n) for n in (1, 24, 60, 100, 1_000, 3_600, 10_000)]
_OTHER_SCALES = [s for n in _SCALES[1:] for s in (n, 1 / n)]
_LETTERS = "abcdefghijklmnopqrstuvwxyz"
# What is said of how a share is made ("counts as 0 percent", "times 100"), whatever a case comes
# to on its way.
_OF_A_SHARE = (0, 100)
_HEADING = re.compile(r"(?m)^#{1,6}\s")
_BLANK_LINE = re.compile(r"\r?\n[^\S\r\n]*\r?\n")
# What stands for a number that was taken out of the words.
HIDDEN = "\u25a1"
# The characters that a number is also written in, and what each of them counts.
_DIGITS = "〇一二三四五六七八九"
_COUNTS = {c: n for n, c in enumerate(_DIGITS)} | {
    "十": 10, "百": 100, "千": 1_000, "万": 10_000, "億": 10**8, "兆": 10**12
}  # fmt: skip
_IN_CHARACTERS = re.compile(f"([{''.join(_COUNTS)}]+)(?:[\u30fb.]([{_DIGITS}]+))?")


class Stated(NamedTuple):
    """A statement whose passage may work its word out: the text it stands in, and from where to
    where its paragraph runs there and what is read with that."""

    statement: DocumentStatement
    page: str
    own: tuple[int, int]
    around: tuple[int, int]

    @property
    def passage(self) -> str:
        return self.page[slice(*self.around)].strip()


class NumberSaid(BaseModel):
    value: float = Field(
        description="the number, its scale worked in; a percentage as its number of percent"
    )
    words: str = Field(description="the number as the passage writes it, copied exactly")


class Given(NumberSaid):
    what: str = Field(description="what it is in the case, for who does not see the passage")


class _Worked(BaseModel):
    n: int = Field(description="the number of the word")
    case: str = Field(default="", description="what the case is one of; of no kind: ''")
    told: list[str] = Field(description="the sentences that tell the case, copied exactly")
    given: list[Given] = Field(description="the numbers the case starts from")
    worked_out: list[NumberSaid] = Field(
        default=[], description="every number of the passage that comes from others"
    )
    result: NumberSaid = Field(description="the number that comes out for the word")
    rough: bool = Field(default=False, description="true where the result is said to be about that")


class WorkedExamples(BaseModel):
    worked: list[_Worked] = Field(description="the words worked out in numbers; none is: []")


class _Taken(BaseModel):
    named: str = Field(description="an amount the words take, as they name it")
    letters: str = Field(description="what that is in the case, in its letters; not told: ''")


class _Formula(BaseModel):
    n: int = Field(description="the entry's number")
    by: list[int] = Field(default=[], description="the numbers of the statements gone by")
    takes: list[_Taken] = Field(default=[], description="each amount the words take")
    formula: str = Field(description="what the words say to compute, in the letters; not said: ''")


class Formulas(BaseModel):
    formulas: list[_Formula]


class _Text(BaseModel):
    n: int = Field(description="the figure's number")
    says: str = Field(description="how its passages compute it; not shown: ''")


class Texts(BaseModel):
    texts: list[_Text]


class Example(NamedTuple):
    """A case worked out for a word: what it is one of, the page's sentences that tell it, its
    numbers by their letters and what each of them is, those the page computes from them
    (`hidden`, and in letters `hidden_words`), and what comes out, to the unit of its last digit."""

    case: str
    told: str
    numbers: Mapping[str, Fraction]
    what: Mapping[str, str]
    hidden: frozenset[Fraction]
    hidden_words: frozenset[str]
    result: Fraction
    unit: Fraction
    # The result as the page writes it.
    written: str


Comes = Literal["same", "another", "unread"]


class Worked(NamedTuple):
    """An example worked by some words: what it came to beside what the page writes, the formula
    they were read as, and the statements that say it."""

    comes: Comes
    formula: str = ""
    value: Fraction | None = None
    by: tuple[str, ...] = ()


UNREAD = Worked("unread")


class Read(NamedTuple):
    """A statement's example, worked by its own words and by what its document says elsewhere."""

    example: Example
    own: Worked
    rule: Worked


# What is made of a statement read from an example (module doc).
Kept = Literal["stands", "quoted", "written", "apart"]


class ExampleCheck(BaseModel):
    """What the example of one statement showed of it."""

    statement: str
    # Its words as they were read of the page, and what was put for them where they do not stand.
    was: str
    kept: Kept
    says: str = Field(default="", exclude_if=lambda v: not v)
    # What the page writes, and what the words came to as the page would write that, by which
    # formula: its own, and those of what the document says elsewhere (`rules`: the statements).
    written: str
    own: str = ""
    own_formula: str = ""
    rule: str = ""
    rule_formula: str = ""
    rules: list[str] = Field(default=[], exclude_if=lambda v: not v)


class DocumentExamples(BaseModel):
    """What the worked examples of a document showed of what an analysis read of it, kept beside
    the analysis, which has the words that stand alone."""

    project_id: str
    document_id: str
    analysis_version: int
    model: str
    prompt_version: str = PROMPT_VERSION
    created_at: datetime
    # The statements as they were read of the pages (application.documents.statement_examples).
    basis: str
    checks: list[ExampleCheck] = []


# ======================================================================================
# What is asked: the statements whose passage may work their word out
# ======================================================================================


def stated_in_numbers(
    statements: Iterable[DocumentStatement], page: Callable[[int], Segment | None]
) -> list[Stated]:
    """The statements that define a word and whose paragraph writes two numbers or more, each
    with what stands around it. None whose document writes its formula: that is what is read of
    it. `page`: a segment of the text the analysis was made on."""
    found = []
    for s in statements:
        if s.kind not in DEFINING or not s.term.strip() or s.formula:
            continue
        segment = page(s.evidence.segment)
        if segment is None or segment.kind == "sheet" or segment.cells or not s.evidence.quote:
            continue
        start = _start_of(segment.text, s)
        if start < 0:
            continue
        own = _paragraph_of(segment.text, start, start + len(s.evidence.quote))
        if _numbers_written(segment.text[slice(*own)]) > 1:
            found.append(Stated(s, segment.text, own, _around(segment.text, *own)))
    return found


def in_calls(stated: Sequence[Stated]) -> list[list[Stated]]:
    """Which of them one call is shown: as many as SHOWN_CHARS hold, a passage once however many
    stand in it."""
    calls: list[list[Stated]] = []
    shown: set[str] = set()
    for one in stated:
        if not calls or sum(map(len, shown | {one.passage})) > SHOWN_CHARS:
            calls.append([])
            shown = set()
        calls[-1].append(one)
        shown.add(one.passage)
    return calls


def _paragraph_of(page: str, start: int, end: int) -> tuple[int, int]:
    """The paragraph that `page[start:end]` stands in; of a text without blank lines, the lines
    around it that PASSAGE_CHARS hold."""
    first, last = paragraph(page, start, end) or (start, end)
    if last - first > PASSAGE_CHARS:
        room = max(0, PASSAGE_CHARS - (end - start)) // 2
        first = max(first, page.rfind("\n", 0, max(first, start - room)) + 1)
        line = page.find("\n", min(last, end + room))
        last = last if line < 0 else min(last, line)
    return first, last


def paragraph_of(s: DocumentStatement, segment: Segment) -> str:
    """The paragraph a statement stands in, or its quote where the text has not that."""
    start = _start_of(segment.text, s)
    if start < 0 or not s.evidence.quote:
        return s.evidence.quote
    return segment.text[slice(*_paragraph_of(segment.text, start, start + len(s.evidence.quote)))]


def _start_of(page: str, s: DocumentStatement) -> int:
    at, quote = s.evidence.start, s.evidence.quote
    return at if page[at : at + len(quote)] == quote else page.find(quote)


def _numbers_written(words: str) -> int:
    """How many numbers words write, in digits or in the characters that are numbers."""
    count, within = 0, False
    for c in words:
        now = c.isnumeric() or (within and c in ".,\u30fb")
        count += now and not within
        within = now
    return count


def _around(page: str, start: int, end: int) -> tuple[int, int]:
    """The paragraph `page[start:end]` with those of its section around it, the nearest first, as
    many as PASSAGE_CHARS hold: a case is often told in one and worked out in the next."""
    heads = [m.start() for m in _HEADING.finditer(page)]
    first = max((h for h in heads if h <= start), default=0)
    last = min((h for h in heads if h >= end), default=len(page))
    breaks = [m.span() for m in _BLANK_LINE.finditer(page, first, last)]
    before = [a for _, a in breaks if a <= start][::-1]
    after = [b for b, _ in breaks if b >= end]
    before = [*before[1:], first] if before else [first]
    after = [*after[1:], last] if after else [last]
    while before or after:
        for ends in (before, after):
            if not ends:
                continue
            at = ends.pop(0)
            wider = (min(start, at), max(end, at))
            if wider[1] - wider[0] > PASSAGE_CHARS:
                ends.clear()
            else:
                start, end = wider
    return start, end


# ======================================================================================
# The numbers of an example, as a model says them and as the page writes them
# ======================================================================================


def _flat(words: str) -> str:
    return "".join(unicodedata.normalize("NFKC", words).split()).casefold()


def _exact(value: float) -> Fraction:
    return Fraction(Decimal(repr(value)))


def numbers_in(text: str) -> list[Number]:
    """The numbers a text writes in digits, and those in the characters that stand for them
    (二万一千, 三〇〇・一七), in their order."""
    found = numbers(text)
    taken = {at for n in found for at in range(n.start, n.end)}
    found += [
        _in_characters(m)
        for m in _IN_CHARACTERS.finditer(text)
        if taken.isdisjoint(range(*m.span()))
    ]
    return sorted(found, key=lambda n: n.start)


def _in_characters(written: re.Match[str]) -> Number:
    """A number in characters: its digits one by one by their place, or each with what it counts,
    tens to thousands within each ten thousand."""
    whole, part = written[1], written[2] or ""
    total = within = digits = 0
    for each in map(_COUNTS.__getitem__, whole):
        if each < 10:
            digits = digits * 10 + each
        elif each < 10_000:
            within, digits = within + (digits or 1) * each, 0
        else:
            total, within, digits = total + (within + digits or 1) * each, 0, 0
    decimals = "".join(str(_COUNTS[c]) for c in part)
    value = float(f"{total + within + digits}.{decimals or 0}")
    scale = _COUNTS[whole[-1]] if _COUNTS[whole[-1]] >= 10_000 else 1
    return Number(
        start=written.start(),
        end=written.end(),
        value=value,
        half=0.5 * scale / 10 ** len(part),
        plain=value,
        whole=not part,
    )


def _as_written(said: NumberSaid, passage: str) -> tuple[Fraction, Fraction] | None:
    """A number a model says the passage writes: its value and the unit of its last digit. None
    where the passage does not write those words, or they write another number. One written in
    letters ("thirty-one") is what the model says it is."""
    words = _flat(said.words)
    if not words or words not in passage or not math.isfinite(said.value):
        return None
    written = numbers_in(unicodedata.normalize("NFKC", said.words))
    if not written:
        value = _exact(said.value)
        return value, Fraction(1, 10 ** max(0, -int(Decimal(repr(said.value)).as_tuple().exponent)))
    for n in written:
        if any(math.isclose(said.value, x, rel_tol=1e-9) for x in (n.value, n.plain)):
            return _exact(n.value), 2 * _exact(n.half)
    return None


def example_of(worked: _Worked, passage: str) -> Example | None:
    """An example as the passage writes it; None where one of its numbers is not written there, or
    where what comes out is only about that much."""
    page = _flat(passage)
    given = [(g, value) for g in worked.given if (value := _as_written(g, page))]
    result = _as_written(worked.result, page)
    if worked.rough or result is None or not 0 < len(worked.given) <= len(_LETTERS):
        return None
    if len(given) < len(worked.given):
        return None
    starts = dict(zip(_LETTERS[: len(given)], given, strict=True))
    computed = [(worked.result, result)] + [
        (h, value)
        for h in worked.worked_out
        if (value := _as_written(h, page)) and value[0] not in _OF_A_SHARE
    ]
    example = Example(
        case=worked.case.strip(),
        told="",
        numbers={x: value[0] for x, (_, value) in starts.items()},
        what={
            x: f"{_plainly(value[0])} ({g.words.strip()}): {g.what.strip()}"
            for x, (g, value) in starts.items()
        },
        hidden=frozenset(value[0] for _, value in computed),
        hidden_words=frozenset(w for h, _ in computed if len(w := _in_letters(h.words)) > 1),
        result=result[0],
        unit=result[1],
        written=worked.result.words.strip(),
    )
    # What the case is, never what is made of it: no sentence that writes a number so made.
    made = example._replace(
        hidden=example.hidden - {*example.numbers.values()},
        hidden_words=example.hidden_words - {_in_letters(g.words) for g in worked.given},
    )
    told = [" ".join(said.split()) for said in worked.told if _flat(said) in page]
    return example._replace(
        told=" ".join(said for said in told if HIDDEN not in without_the_answer(said, made))
    )


def _plainly(value: Fraction) -> str:
    return f"{float(value):.10f}".rstrip("0").rstrip(".")


def _in_letters(written: str) -> str:
    """The words of a number that is written in letters; "" of one that no number is written in."""
    return "" if any(c.isnumeric() for c in written) else _flat(written)


def _without(said: str, written: str) -> str:
    """A text without a number it says in letters, however that is spaced. What is a part of
    another word stays ("ten" of "often")."""

    def taken(m: re.Match[str]) -> str:
        beside = said[: m.start()][-1:] + said[m.end() :][:1]
        return m[0] if any(c.isascii() and c.isalpha() for c in beside) else HIDDEN

    return re.sub(r"\s*".join(map(re.escape, written)), taken, said, flags=re.IGNORECASE)


def without_the_answer(words: str, example: Example) -> str:
    """Words with none of the numbers that the page computes: they are gone by for what they say,
    never for what came out. One that the case starts from as well is taken out too."""
    said = unicodedata.normalize("NFKC", words)
    for written in sorted(example.hidden_words, key=len, reverse=True):
        said = _without(said, written)
    parts, at = [], 0
    for n in numbers_in(said):
        if any(n.says(float(h)) for h in example.hidden):
            percent = said[n.start : n.end].lstrip("0123456789.,") if n.percent else ""
            parts += [said[at : n.start], HIDDEN + percent]
            at = n.end
    return "".join([*parts, said[at:]])


def said_elsewhere(
    statements: Iterable[DocumentStatement], worked: Iterable[tuple[Stated, Example]]
) -> list[DocumentStatement]:
    """What a document says where none of the examples `worked` is told: in no paragraph that one
    of their statements stands in, nor in one that writes what comes out."""
    pages: dict[int, str] = {}
    told: dict[int, set[tuple[int, int]]] = defaultdict(set)
    for one, example in worked:
        at = one.statement.evidence.segment
        pages[at] = one.page
        told[at] |= {one.own, *_writing(example, one)}

    def is_told(s: DocumentStatement) -> bool:
        at = s.evidence.segment
        if at not in pages:
            return False
        start = _start_of(pages[at], s)
        return any(first <= start < last for first, last in told[at])

    return [s for s in statements if s.text.strip() and not is_told(s)]


def _writing(example: Example, one: Stated) -> list[tuple[int, int]]:
    """The paragraphs of its passage that write what comes out."""
    first, last = one.around
    breaks = [m.span() for m in _BLANK_LINE.finditer(one.page, first, last)]
    each = zip([first, *(b for _, b in breaks)], [*(a for a, _ in breaks), last], strict=True)
    in_letters = _in_letters(example.written)
    return [
        (a, b)
        for a, b in each
        if (in_letters and in_letters in _flat(one.page[a:b]))
        or any(_exact(n.value) == example.result for n in numbers_in(one.page[a:b]))
    ]


# ======================================================================================
# A formula in letters, and what it comes to
# ======================================================================================


def _rounded(x: Fraction, digits: Fraction = Fraction(0)) -> Fraction:
    unit = Fraction(1, 10) ** int(digits)
    return Fraction(math.floor(abs(x) / unit + Fraction(1, 2)) * unit) * (-1 if x < 0 else 1)


_SIGNS: dict[type[ast.operator], Callable[[Fraction, Fraction], Fraction]] = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
}
# The signs a calculation is also written with.
_PLAIN = str.maketrans({"\u00d7": "*", "\u00f7": "/", "\u2212": "-"})
_CALLS: dict[str, Callable[..., Fraction]] = {
    "avg": lambda *x: sum(x, Fraction(0)) / len(x),
    "sum": lambda *x: sum(x, Fraction(0)),
    "min": lambda *x: min(x),
    "max": lambda *x: max(x),
    "round": _rounded,
    "floor": lambda x: Fraction(math.floor(x)),
    "ceil": lambda x: Fraction(math.ceil(x)),
}


def value_of(formula: str, of: Mapping[str, Fraction]) -> Fraction | None:
    """What a formula comes to with the numbers `of` its letters; None of one that is no
    calculation with them."""

    def value(node: ast.expr) -> Fraction:
        match node:
            case ast.Constant(value=int() | float() as x) if not isinstance(x, bool):
                return _exact(float(x))
            case ast.Name(id=name):
                return of[name]
            case ast.UnaryOp(op=ast.USub(), operand=x):
                return -value(x)
            case ast.BinOp(left=a, op=op, right=b):
                return _SIGNS[type(op)](value(a), value(b))
            case ast.Call(func=ast.Name(id=name), args=[_, *_] as args, keywords=[]):
                return _CALLS[name](*map(value, args))
        raise ValueError("not a calculation with the letters")

    plain = formula.translate(_PLAIN).strip()
    if not plain or len(plain) > 600:
        return None
    try:
        return value(ast.parse(plain, mode="eval").body)
    except SyntaxError, ValueError, TypeError, KeyError, ZeroDivisionError, RecursionError:
        return None


def comes_to(value: Fraction | None, result: Fraction, unit: Fraction) -> Comes:
    """Whether a value is `result`, as it is written to `unit`, said in whatever scale. One that
    only its last digit parts from it, as where a page cuts off what it does not round, shows
    nothing."""
    if value is None:
        return "unread"
    value, said = abs(value), abs(result)
    if abs(value - said) <= unit / 2:
        return "same"
    near = min(unit / 2, said / 200)
    if any(abs(value * scale - said) <= near for scale in _OTHER_SCALES):
        return "same"
    return "unread" if abs(value - said) < unit else "another"


# How the numbers of a case are moved to see whether two formulas are one: by none of them twice
# the same, so that no two stay in step.
_MOVED = [Fraction(n, 100) for n in (113, 91, 127, 83, 107, 71, 119, 97, 131, 79, 103, 89, 109)]


def one_formula(a: str, b: str, example: Example) -> bool:
    """Whether two formulas that come to one number are one of the case's numbers, whatever they
    are. Said to be two only where both are of the same letters: of a month's days, those worked
    and those off, one formula may take the sum and another the month."""

    def letters(formula: str) -> set[str]:
        nodes = ast.walk(ast.parse(formula.translate(_PLAIN).strip(), mode="eval"))
        return {n.id for n in nodes if isinstance(n, ast.Name)} & example.numbers.keys()

    if letters(a) != letters(b):
        return True
    first, second = value_of(a, example.numbers), value_of(b, example.numbers)
    if not first or not second:
        return True
    for turn in range(3):
        moved = {
            x: v * _MOVED[(turn * 5 + i) % len(_MOVED)]
            for i, (x, v) in enumerate(example.numbers.items())
        }
        now, then = value_of(a, moved), value_of(b, moved)
        if now is None or then is None or abs(now / first - then / second) < Fraction(1, 500):
            return True
    return False


# ======================================================================================
# What is made of it
# ======================================================================================


# How often an example is worked at most.
READINGS = 3


def in_doubt(readings: Sequence[Read]) -> Literal["", "own", "rule"]:
    """Whether an example is to be worked once more before what it came to is believed: by its
    statement's words, or by what the document says elsewhere, which matters where they hold."""
    own = [r.own.comes for r in readings]
    if "same" not in own:
        return "own" if own.count("another") == 1 else ""
    rule = [r.rule.comes for r in readings]
    return "rule" if "same" not in rule and rule.count("another") == 1 else ""


def agreed(readings: Sequence[Read]) -> Read:
    """What the readings of one example say together: that its statement's words come to what
    the page writes where they do once, and to another number where they do twice. So with what
    the document says elsewhere, which has to come to one other number twice, but where the
    statement's words fail as well: what is made of those takes no more. What came to another
    number once and never again is not known."""
    example = readings[0].example
    own, rule = [r.own for r in readings], [r.rule for r in readings]
    others = [w for w in own if w.comes == "another"]
    mine = next((w for w in own if w.comes == "same"), others[0] if len(others) > 1 else UNREAD)
    parts = [
        w
        for n, w in enumerate(rule)
        if w.comes == "another"
        and (mine.comes == "another" or any(is_as(w, x, example) for x in rule[:n]))
    ]
    return Read(
        example, mine, next((w for w in rule if w.comes == "same"), parts[0] if parts else UNREAD)
    )


def is_as(now: Worked, before: Worked, example: Example) -> bool:
    """Whether what came to another number than the page writes comes to that one again."""
    if before.value is None or now.comes != "another":
        return False
    return comes_to(now.value, before.value, example.unit) == "same"


def comes(read: Read) -> Literal["stands", "quoted", "own", "rule"]:
    """What is made of a statement by what its example came to (module doc); `own`, `rule`: once
    those words are written once more."""
    own, rule = read.own, read.rule
    if own.comes == "unread":
        return "stands"
    if own.comes == "another":
        return "own" if rule.comes == "unread" else "quoted"
    if rule.comes == "another":
        return "rule"
    if rule.comes == "same" and not one_formula(own.formula, rule.formula, read.example):
        return "quoted"
    return "stands"


def made_of(read: Read, came: Worked = UNREAD) -> Kept:
    """What is made of a statement, `came` what its example comes to by the words that were
    written once more."""
    match comes(read):
        case "own":
            return "written" if came.comes == "same" else "quoted"
        case "rule":
            return "apart" if is_as(came, read.rule, read.example) else "stands"
        case made:
            return made


def check_of(stated: Stated, read: Read, says: str = "", came: Worked = UNREAD) -> ExampleCheck:
    """What the example of a statement showed of it, as it is kept. `says`: the words in doubt
    written once more, and `came` what the example comes to by those."""
    made, (example, own, rule), s = made_of(read, came), read, stated.statement
    return ExampleCheck(
        statement=s.id,
        was=s.text,
        kept=made,
        says=says if made == "written" else s.evidence.quote.strip() if made == "quoted" else "",
        written=example.written,
        own=as_written_there(own.value, example, own.value if own.comes == "same" else None),
        own_formula=own.formula,
        rule=as_written_there(rule.value, example, own.value if own.comes == "same" else None),
        rule_formula=rule.formula,
        rules=[*rule.by],
    )


def as_checked(
    statements: Iterable[DocumentStatement], checks: Iterable[ExampleCheck]
) -> list[DocumentStatement]:
    """The statements as their examples leave them: with what was put for the words that do not
    stand, and, of a word their document says two things of, what each comes to."""
    those = {c.statement: c for c in checks}

    def stands(s: DocumentStatement) -> DocumentStatement:
        if (found := those.get(s.id)) is None:
            return s
        if found.kept == "apart":
            apart = ExampleApart(by_rule=found.rule, written=found.written)
            return s.model_copy(update={"example_apart": apart})
        if found.says in ("", s.text):
            return s
        return s.model_copy(update={"text": found.says, "reworded": True})

    return [stands(s) for s in statements]


def in_figures(value: Fraction, unit: Fraction) -> str:
    """A value to the digits the page writes its result to."""
    digits = max(0, len(str(unit.denominator)) - 1)
    return f"{float(_rounded(value, Fraction(digits))):,.{digits}f}"


def as_written_there(value: Fraction | None, example: Example, own: Fraction | None = None) -> str:
    """A value as the page would write it where it writes the result: to its digits, in its scale
    (만, a percentage) and with what stands around it. `own`: what the statement's words came to,
    of which the page's number may be the percentage, or the hours of its minutes."""
    if value is None:
        return ""
    written = unicodedata.normalize("NFKC", example.written)
    n = next((n for n in numbers_in(written) if _exact(n.value) == example.result), None)
    if n is None:
        return in_figures(value, example.unit)
    said = min([Fraction(1), *_OTHER_SCALES], key=lambda x: abs((own or 0) * x - example.result))
    scales = [Fraction(1), said if own else Fraction(1), Fraction(100 if n.percent else 1)]
    value = min((value * x for x in scales), key=lambda v: _times(v, example.result))
    scale = _exact(n.value) / _exact(n.plain) if n.plain else Fraction(1)
    after = written[n.start : n.end].lstrip("0123456789.,") if n.percent or scale != 1 else ""
    figure = in_figures(value / scale, example.unit / scale)
    return written[: n.start].rstrip("-\u2212") + figure + after + written[n.end :]


def _times(a: Fraction, b: Fraction) -> float:
    """How many times the lesser of two numbers the greater is."""
    a, b = abs(a), abs(b)
    return float(max(a / b, b / a)) if a and b else math.inf


# ======================================================================================
# What a model is asked
# ======================================================================================


def _tool(name: str, description: str, form: type[BaseModel]) -> dict[str, Any]:
    schema = form.model_json_schema()
    schema.pop("title", None)
    return {"toolSpec": {"name": name, "description": description, "inputSchema": {"json": schema}}}


def _request(
    prompt: str, tool: dict[str, Any], tokens: int, asked: dict[str, Any], model: str
) -> dict[str, Any]:
    return {
        "modelId": model,
        "system": [{"text": text(prompt)}, BLOCK],
        "messages": [
            {"role": "user", "content": [{"text": json.dumps(asked, ensure_ascii=False)}]},
        ],
        "toolConfig": {
            "tools": [tool],
            "toolChoice": {"tool": {"name": tool["toolSpec"]["name"]}},
        },
        "inferenceConfig": {"maxTokens": tokens},
    }


class Unanswered(RuntimeError):
    """A model that did not say what it was asked."""


def _said[Form: BaseModel](client: Any, asked: dict[str, Any], form: type[Form]) -> Form:
    response = converse_within(client, "definitions", **asked)
    blocks = response["output"]["message"]["content"]
    call = next((b["toolUse"] for b in blocks if "toolUse" in b), None)
    try:
        return form.model_validate(decoded(call["input"]) if call else None)
    except ValidationError as error:
        raise Unanswered(form.__name__) from error


def find_request(document: str, stated: Sequence[Stated], model: str) -> dict[str, Any]:
    """The Converse request asking which of the words of `stated`, each by its number from one on,
    their passages work out in numbers."""
    passages: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for n, one in enumerate(stated, 1):
        s = one.statement
        passages[one.passage].append(
            {"n": n, "word": s.term.strip(), "sentence": s.evidence.quote.strip()[:SAID_CHARS]}
        )
    asked = {
        "document": document,
        "passages": [{"text": at, "words": words} for at, words in passages.items()],
    }
    tool = _tool(FOUND, "Record the words that a passage works out in numbers.", WorkedExamples)
    return _request("documents/examples/find", tool, FOUND_TOKENS, asked, model)


def examples_in(
    client: Any, document: str, stated: Sequence[Stated], model: str
) -> list[tuple[Stated, Example]]:
    """Those of `stated` whose passages work their words out, each with its example."""
    said = _said(client, find_request(document, stated, model), WorkedExamples)
    found: dict[int, Example] = {}
    for worked in said.worked:
        if 0 < worked.n <= len(stated) and worked.n not in found:
            example = example_of(worked, stated[worked.n - 1].passage)
            if example is not None:
                found[worked.n] = example
    return [(stated[n - 1], example) for n, example in sorted(found.items())]


class Asked(NamedTuple):
    """A word whose example is to be worked by some words; `says` None: by what the document says
    elsewhere."""

    word: str
    example: Example
    says: str | None = None


def _case_of(example: Example) -> dict[str, str]:
    said = {"case": example.case, "told": example.told}
    return {what: words for what, words in said.items() if words}


def apply_request(
    asked: Sequence[Asked], elsewhere: Sequence[DocumentStatement], model: str
) -> dict[str, Any]:
    """The Converse request asking what the words of each say to compute with its numbers."""
    entries = [
        {"n": n, "word": one.word}
        | _case_of(one.example)
        | {"numbers": dict(one.example.what)}
        | ({} if one.says is None else {"says": without_the_answer(one.says, one.example)})
        for n, one in enumerate(asked, 1)
    ]
    statements = [
        {"n": n}
        | ({"word": term} if (term := s.term.strip()) else {})
        | {"says": s.text.strip()[:SAID_CHARS]}
        for n, s in enumerate(elsewhere, 1)
    ]
    shown = ({"statements": statements} if statements else {}) | {"asked": entries}
    tool = _tool(APPLIED, "Record what the words of each say to compute, in its letters.", Formulas)
    return _request("documents/examples/apply", tool, APPLIED_TOKENS, shown, model)


def formulas_of(
    client: Any, asked: Sequence[Asked], elsewhere: Sequence[DocumentStatement], model: str
) -> list[Worked]:
    """What the example of each comes to by the words that it is asked to go by."""
    said = _said(client, apply_request(asked, elsewhere, model), Formulas)
    found = {f.n: f for f in said.formulas}
    each = []
    for n, one in enumerate(asked, 1):
        read = found.get(n)
        # An amount that the words take and nothing tells is made up, whatever came out.
        told = read is not None and all(t.letters.strip() for t in read.takes)
        value = value_of(read.formula, one.example.numbers) if read and told else None
        if read is None or value is None:
            each.append(UNREAD)
            continue
        by = tuple(elsewhere[i - 1].id for i in read.by if 0 < i <= len(elsewhere))
        came = comes_to(value, one.example.result, one.example.unit)
        each.append(Worked(came, read.formula.strip(), value, by))
    return each


class Unsure(NamedTuple):
    """Words by which an example comes to another number (`came`) than the page writes, and the
    passages they were read from."""

    word: str
    example: Example
    says: str
    passages: Sequence[str]
    came: Fraction


def again_request(unsure: Sequence[Unsure], model: str) -> dict[str, Any]:
    """The Converse request asking for the words of each once more, told what they came to."""
    asked = [
        {"n": n, "word": one.word}
        | _case_of(one.example)
        | {
            "passages": [*one.passages],
            "says": one.says,
            "comes_to": in_figures(one.came, one.example.unit),
            "result": one.example.written,
        }
        for n, one in enumerate(unsure, 1)
    ]
    tool = _tool(WRITTEN, "Record how the passages of each figure compute it.", Texts)
    return _request("documents/examples/again", tool, WRITTEN_TOKENS, {"figures": asked}, model)


def written_again(client: Any, unsure: Sequence[Unsure], model: str) -> list[str]:
    """The words of each written once more; "" where its passages do not show it."""
    said = _said(client, again_request(unsure, model), Texts)
    found = {t.n: " ".join(t.says.split()) for t in said.texts}
    return [found.get(n, "") for n in range(1, len(unsure) + 1)]
