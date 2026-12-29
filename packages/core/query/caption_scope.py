"""Which of several results the heading above a written table is of.

Two results of one breakdown under two conditions have the same columns and the same names:
only the heading says whose rows a table copies ("기준 1 - 위험 점수 50점 미만"). Its writer
says the condition as the question does, with a unit, or with a sign for its words ("< 50");
numbers it; adds what the table measures, or how many of the rows it shows. A heading is
taken for one result's only when that result bears out every part of it, by the words of its
question, by a comparison its SQL makes, by its columns, by its count of rows; when it leaves
out no number of the question but those the other questions say in the same words; and when it
fits no other result. What the words around a number mean is never guessed at.
"""

import re
import unicodedata
from collections.abc import Callable, Iterator, Sequence
from decimal import Decimal
from functools import lru_cache
from itertools import pairwise, takewhile
from typing import TYPE_CHECKING, NamedTuple

from sqlglot import exp, parse_one
from sqlglot.errors import SqlglotError

from core.query.text_figures import MONTHS, calendar_spans, exactly, is_scale
from core.sqltree import DIALECT

if TYPE_CHECKING:
    from core.query.said_figures import Table


def folded(word: str) -> str:
    return " ".join(word.casefold().replace("_", " ").split())


def scope_words(text: str) -> list[str]:
    # Compare the complete label, including comparison operators and signs.
    # A number elsewhere in the question is not by itself a scope.
    return re.findall(r"[<>]=?|[≤≥%+-]|\d+(?:\.\d+)?|[^\W\d_]+", folded(text))


def scope_in(heading: str, question: str) -> bool:
    """Match the whole caption, starting at a token boundary."""
    if not 1 < len(heading) <= 240 or not any(c.isalnum() for c in heading):
        return False
    return any(_spans(scope_words(heading), scope_words(question)))


def _spans(phrase: Sequence[str], words: Sequence[str]) -> Iterator[tuple[int, int]]:
    """Where `words` say all of `phrase`. An abbreviated label may omit spacing or a
    grammatical ending, never a sign or a digit."""
    for start in range(len(words) if phrase else 0):
        at = start
        for token in phrase:
            word = words[at] if at < len(words) else ""
            at += 1
            if word == token:
                continue
            if not "\u3040" <= token[-1] <= "\ud7a3":
                break
            while at < len(words) and len(word) < len(token) and token.startswith(word):
                word += words[at]
                at += 1
            if not word.startswith(token):
                break
        else:
            yield start, at


class Heading(NamedTuple):
    """The one result a heading is of, and whether it says how many of its rows it shows."""

    source: int
    counted: bool


# Between the parts of a heading; a comma within a number is gone by then (_plain).
_CUT = re.compile(r"\s[-\u2013\u2014]\s|[:;,()\[\]|·、「」]")
# A number and what is before it, no Latin letter right at it: "Q4" is no fourth of a list.
_ORDINAL = re.compile(
    r"((?:[^\W\d_]+\s)*[^\W\d_]*)(?<![a-z])(\d{1,2})"
    r"(?:(\s[-\u2013\u2014]|[:.)])\s|\s?(?=\())"
)
_LISTED = re.compile(r"^[\u2460-\u2473]\s*")
_WRITTEN_SIGN = str.maketrans({"≤": "<=", "≦": "<=", "≥": ">=", "≧": ">=", "\u2212": "-"})
# In Japanese a word ends where its kana ending does: 倉庫別の, then 出荷金額の, then 合計.
_KANA = "\u3041-\u309f"
# Quotes, brackets and stops say nothing; whatever else is written may change what a number
# says ("50↑", "~50", "$50"), so it is a word as well.
_WORD = re.compile(
    rf"[<>]=?|\d+(?:\.\d+)?|(?:(?![{_KANA}])[^\W\d_])+[{_KANA}]*|[{_KANA}]+"
    r"|[^\w\s.,:;'\"`*#\u2018-\u201f()\[\]{}\u3001\u3002\u3008-\u301b·\u30fb]"
)
_SIGNS = ("<", "<=", ">", ">=")
_YEAR = re.compile(r"(?:19|20)\d\d")


def heading_of(caption: str, tables: Sequence[Table], shown: int) -> Heading | None:
    """Which of `tables` the words above a table of `shown` rows are of (module doc)."""
    text = _unnumbered(caption, tables)
    found = []
    for i in range(len(tables)):
        counted = _borne_out(text, i, tables, shown)
        if counted is not None:
            found.append(Heading(i, counted))
    if len(found) != 1:
        return None
    # One reference shared by two results tells neither from the other.
    own = tables[found[0].source].reference
    return None if own and sum(t.reference == own for t in tables) > 1 else found[0]


def rows_said(
    caption: str,
    headings: Sequence[str],
    table: Table,
    tables: Sequence[Table],
    shown: int,
    asked_for: str,
) -> bool | None:
    """Of words above rows that can only be `table`'s, whether they say how many of its rows
    are shown and nothing else that it does not bear out. None when a number of theirs is
    neither the question's in the same words nor the count of its rows, or when they say one
    condition of the question and leave another out. A date may be left out, and so may how
    many rows were asked for. None as well when these words, or those of the columns'
    `headings`, may say that the rows are another month's or result's, or what else the
    person `asked_for` (_of_another)."""
    question = _plain(table.question)
    asked, dates = _words(question), calendar_spans(question)
    dated = {question[a:b].replace(" ", "") for a, b in dates}
    limits: set[int] = set()
    counted, plain = False, True
    text = _unnumbered(caption, tables)
    unread: list[str] = []  # words of the caption that nothing here has read
    for part in _parts(text):
        said = _words(part)
        if not any(w.text[0].isdigit() for w in said):
            plain = plain and _measured(part, said, asked, table)
            unread += [w.text for w in said]
        elif limited := _repeated(said, asked, part) or _compared(said, asked, table):
            limits |= limited
        elif (count := _counts(said, table, shown)) is not None:
            counted = counted or count
            unread += [w.text for w in takewhile(lambda w: not w.text[0].isdigit(), said)]
        else:
            here = calendar_spans(part)
            same = [(a, b) for a, b in here if part[a:b].replace(" ", "") in dated]
            rest = _outside(said, same, asked)
            among = _numbers_said(rest, asked)
            if among is None:
                return None
            limits |= among
            plain = False
            unread += [w.text for w in rest]
    compared = comparisons(table.sql)
    conditions = {
        at
        for at, w in enumerate(asked)
        if w.text[0].isdigit()
        # As many as there are rows were asked for, unless the SQL compares by that number.
        and (w.text != str(len(table.rows)) or Decimal(w.text) in compared)
        and not (_YEAR.fullmatch(w.text) or _within(w, dates))
    }
    if limits & conditions and conditions - limits:
        return None
    others = [t for t in tables if t is not table]
    numbered = text != _plain(caption)
    if _of_another(text, unread, headings, numbered, table, others, asked_for):
        return None
    return counted and plain


def _of_another(
    text: str,
    unread: Sequence[str],
    headings: Sequence[str],
    numbered: bool,
    table: Table,
    others: Sequence[Table],
    asked_for: str,
) -> bool:
    """Whether what is written may say that `table`'s rows are others: by a month's name, or
    a word of the caption the person asked with, that its question has not ("Lyon" over the
    rows of Paris); and beside other results, by any word of the caption that is not its
    own, or a word of a column's heading that is another's. There a heading in nobody's
    words ("Rank") and a number before the caption ("Q4: Shipped value") say nothing only
    where the caption tells this result from every other."""
    own, *theirs = (_vocabulary(t.question, *t.columns) for t in (table, *others))
    above = [w.text for w in _words(text)]
    foreign = [word for word in unread if not own(word)]
    strange = [w.text for heading in headings for w in _words(_plain(heading)) if not own(w.text)]
    if any(word in MONTHS for word in (*foreign, *strange)):
        return True
    if any(map(_vocabulary(asked_for), foreign)):
        return True
    return bool(others) and (
        bool(foreign)
        or any(other(word) for other in theirs for word in strange)
        or (
            bool(strange or numbered)
            and any(all(other(word) for word in above if own(word)) for other in theirs)
        )
    )


def of_others(heading: str, table: Table, tables: Sequence[Table], asked_for: str) -> bool:
    """Whether a heading farther above `table`'s rows says a month, or a word of another
    result's or of the person's, that its question has not. Its own words may be any: what
    stands right above the rows says whose they are."""
    own = _vocabulary(table.question, *table.columns)
    texts = [(asked_for,), *((t.question, *t.columns) for t in tables if t is not table)]
    theirs = [_vocabulary(*each) for each in texts]
    foreign = [w.text for w in _words(_unnumbered(heading, tables)) if not own(w.text)]
    return any(word in MONTHS or any(other(word) for other in theirs) for word in foreign)


def _vocabulary(*texts: object) -> Callable[[str], bool]:
    """Whether a word is one of the texts', in Latin letters whatever ending of another
    script is at it (B의). Where a script may leave out spaces, each letter has to stand
    beside another as it does there."""
    text = " ".join(_plain(str(each)) for each in texts)
    words = {m[0] for m in _WORD.finditer(text)} | {*re.findall("[a-z]+", text)}

    def says(word: str) -> bool:
        pairs = [word[k : k + 2] in text for k in range(len(word) - 1)]
        beside = zip([False, *pairs], [*pairs, False], strict=True)
        return word in words or (not word.isascii() and all(a or b for a, b in beside))

    return says


def _numbers_said(said: Sequence[_Word], asked: Sequence[_Word]) -> set[int] | None:
    """Which numbers of the question a part says, each among the same words; None when it
    says another. A year is said the same between any words of the question's."""
    texts, words = [w.text for w in said], [w.text for w in asked]
    found: set[int] = set()
    for at in (n for n, text in enumerate(texts) if text[0].isdigit()):
        same = {n for a, b in _whole(_around(texts, at), words) for n in range(a, b)}
        beside = {*texts[max(0, at - 1) : at + 2]}
        if not same and not (_YEAR.fullmatch(texts[at]) and beside <= {*words}):
            return None
        found |= same
    return found


def _around(texts: Sequence[str], at: int) -> Sequence[str]:
    """A number with the words that say what it limits, and how: four before it in Latin
    letters ("delay days at least"), two in others, and the one after it."""
    before = 4 if texts[at - 1].isascii() else 2
    return texts[max(0, at - before) : at + 2]


def _unnumbered(caption: str, tables: Sequence[Table]) -> str:
    """The heading without its own number among the others: "3." by its mark; "2 -" and
    "기준 2:" where there are as many results. Words before a number may say what it is a
    number of ("Zone 2", "November 1"): they are a label only among several results, when no
    question has a number of the same, and never with a month."""
    text = _plain(_LISTED.sub("", caption))
    numbered = _ORDINAL.match(text)
    if numbered is None:
        return text
    label, number, mark = numbered[1].split(), int(numbered[2]), numbered[3]
    among = 1 <= number <= len(tables)
    if label:
        among = (
            among
            and len(tables) > 1
            and MONTHS.isdisjoint(label)
            and not any(_has_a_number(label[-1], table) for table in tables)
        )
    return text[numbered.end() :] if among or (mark in {".", ")"} and not label) else text


def _has_a_number(word: str, table: Table) -> bool:
    """Whether the question says a number, no date, right behind the word ("구역 3")."""
    question = _plain(table.question)
    dates = calendar_spans(question)
    return any(
        a.text == word and b.text[0].isdigit() and not _within(b, dates)
        for a, b in pairwise(_words(question))
    )


def _parts(text: str) -> list[str]:
    """What a heading says, one thing each."""
    return [part for part in _CUT.split(text) if any(c.isalnum() for c in part)]


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKC", text.translate(_WRITTEN_SIGN))
    return re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", folded(text))


class _Word(NamedTuple):
    text: str
    start: int
    end: int


def _within(word: _Word, spans: Sequence[tuple[int, int]]) -> bool:
    return any(a < word.end and word.start < b for a, b in spans)


def _outside(
    words: Sequence[_Word], dates: Sequence[tuple[int, int]], asked: Sequence[_Word]
) -> list[_Word]:
    """The words outside the dates, and what goes on behind one in the same word (10月 and
    返品金額), unless the question has that word (10월의)."""
    own = {w.text for w in asked}
    found = []
    for word in words:
        end = max((b for a, b in dates if a < word.end and word.start < b), default=word.start)
        if end == word.start:
            found.append(word)
        elif end < word.end and word.text not in own:
            found.append(_Word(word.text[end - word.start :], end, word.end))
    return found


def _words(text: str) -> list[_Word]:
    """The words, numbers and signs of `text`, without the unit of what a number limits
    where the words before it name that unit: 점 of 점수, 件 of 返品件数, days of "delay
    days"."""
    words = [_Word(m[0], *m.span()) for m in _WORD.finditer(text)]
    found: list[_Word] = []
    names: list[str] = []  # what may name a unit: no word behind a number, which compares it
    for k, word in enumerate(words):
        if not found or not found[-1].text[0].isdigit():
            names += [word.text] if word.text.isalpha() else []
        elif word.text.isalpha() and words[k - 1].text[0].isdigit():
            size = _unit(word.text, names, attached=word.start == words[k - 1].end)
            # What is said of a number last compares it, unless a sign does: 초과 근무 40 초과.
            compares = k + 1 == len(words) and words[k - 2].text not in _SIGNS
            if size < len(word.text) or not compares or word.text.isascii():
                word = _Word(word.text[size:], word.start + size, word.end)
        if word.text:
            found.append(word)
    return found


def _unit(word: str, names: Sequence[str], attached: bool) -> int:
    """How much of the word behind a number is its unit: all of it, or how it begins right
    behind the digits (50점이상). The word before the number names it; in Latin letters any
    before it, for what compares the number stands between ("delay days under 10 days")."""
    if word.isascii():
        return len(word) if any(unit_of(word, name) for name in names) else 0
    sizes = range(len(word), 0, -1) if attached else (len(word),)
    return next((n for n in sizes if names and unit_of(word[:n], names[-1])), 0)


def unit_of(unit: str, name: str) -> bool:
    """Whether `unit` is what `name` counts in, by the name's own letters: the name itself,
    its beginning in Korean (점수, 점수가), its end in a Han word, a counter's last sign
    aside (返品件数), one ending aside in Latin letters. A numeral's scale is no unit."""
    if is_scale(unit):
        return False
    if unit.isascii():
        return unit == name or unit == name[:-1] or unit[:-1] == name
    if "가" <= unit[0] <= "힣":
        return name.startswith(unit)
    bare = re.sub(rf"[{_KANA}]+$", "", name)
    return bare.endswith(unit) or bare[:-1].endswith(unit)


def _borne_out(text: str, source: int, tables: Sequence[Table], shown: int) -> bool | None:
    """Whether result `source` bears out all of a heading, None when it does not; True when
    a part of it says how many of its rows are shown."""
    table = tables[source]
    asked = _words(_plain(table.question))
    limits = _repeated(_words(text), asked, text)
    counted = False
    for part in _parts(text) if not limits else ():
        said = _words(part)
        if not any(w.text[0].isdigit() for w in said):
            if not _measured(part, said, asked, table):
                return None
        elif limited := _repeated(said, asked, part) or _compared(said, asked, table):
            limits |= limited
        elif (count := _counts(said, table, shown)) is not None:
            counted = counted or count
        else:
            return None
    others = [_contexts(_words(_plain(t.question))) for i, t in enumerate(tables) if i != source]
    own = _contexts(asked)
    if not limits or any(
        not others or any(own[at] not in other.values() for other in others)
        for at in own.keys() - limits
    ):
        return None
    return counted


def _contexts(words: Sequence[_Word]) -> dict[int, tuple[str, ...]]:
    """Each number with the two words on either side of it. Another number among those is
    any: what it is is asked of it by itself ("2026년 10월", "2026년 11월")."""
    texts = [w.text for w in words]
    beside = ["#" if text[0].isdigit() else text for text in texts]
    return {
        at: (*beside[max(0, at - 2) : at], text, *beside[at + 1 : at + 3])
        for at, text in enumerate(texts)
        if text[0].isdigit()
    }


def _repeated(said: Sequence[_Word], asked: Sequence[_Word], part: str) -> set[int]:
    """The numbers of the question a part says in the question's own words. A number that
    stands alone says nothing, unless it is a date."""
    words = [w.text for w in asked]
    phrase = [w.text for w in said]
    if not any(w.isalpha() for w in phrase) and not calendar_spans(part):
        return set()
    return {
        at
        for start, end in _whole(phrase, words)
        for at in range(start, end)
        if words[at][0].isdigit()
    }


def _whole(phrase: Sequence[str], words: Sequence[str]) -> Iterator[tuple[int, int]]:
    """Where `words` say all of `phrase` and no more of a number at either end of it: no
    sign stands before it there, no percent, sign or scale behind it."""
    for start, end in _spans(phrase, words):
        before = words[start - 1] if start else ""
        after = words[end] if end < len(words) else ""
        if not (
            (phrase[0][0].isdigit() and before and not before[0].isalnum())
            or (phrase[-1][0].isdigit() and after and (not after.isalpha() or is_scale(after)))
        ):
            yield start, end


def _compared(said: Sequence[_Word], asked: Sequence[_Word], table: Table) -> set[int]:
    """The number of the question a part limits by a sign ("위험 점수 < 50"): the question
    says that number of the same thing, and every comparison the SQL makes with it keeps
    the rows on that side."""
    texts = [w.text for w in said]
    signs = [at for at, text in enumerate(texts) if text in _SIGNS]
    if len(signs) != 1:
        return set()
    [at] = signs
    percent = texts[at + 2 :] == ["%"]
    if (
        len(texts) != at + 2 + percent
        or not texts[at + 1][0].isdigit()
        or comparisons(table.sql).get(Decimal(texts[at + 1])) != {texts[at]}
    ):
        return set()
    question = _plain(table.question)
    words = [w.text for w in asked]
    found = set()
    for _, end in _spans(texts[:at], words):
        number = end
        # "risk score is under 50": what stands between is the comparison itself.
        while (
            number < min(len(words), end + 2)
            and words[number].isascii()
            and words[number].isalpha()
        ):
            number += 1
        if (
            number < len(words)
            and words[number][0].isdigit()
            and Decimal(words[number]) == Decimal(texts[at + 1])
            and (words[number + 1 : number + 2] == ["%"]) == percent
            and not re.search(r"[^\w\s]", question[asked[end - 1].end : asked[number].start])
        ):
            found.add(number)
    return found


def _counts(said: Sequence[_Word], table: Table, shown: int) -> bool | None:
    """Whether a part says how many rows are shown of how many ("15개 중 5개"), or only how
    many of the thing it lists there are ("15개 창고"); None when it says anything else. Which
    of them are shown it may say ("15개 중 하위 5개"), and nothing here knows whether so."""
    texts = [w.text for w in said]
    at = [n for n, text in enumerate(texts) if text[0].isdigit()]
    rows = str(len(table.rows))
    things = tuple(w.text for i in table.naming for w in _words(_plain(str(table.columns[i]))))
    listed = [n for n, text in enumerate(texts) if text.startswith(things)]
    rest = [n for n in range(len(texts)) if n not in at and n not in listed]
    before = [texts[n] for n in rest if n < at[0]]
    between = "".join(texts[n] for n in rest if at[0] < n < at[-1])
    if (
        not table.whole
        or not all(texts[n].isalpha() for n in rest)
        # A counter behind a number, "of" between two; and a word before how many in all.
        or any(len(texts[n]) > 1 for n in rest if n > at[-1])
        or len(between) > 2
        or len(before) > (texts[at[0]] == rows)
        or any(len(text) > 3 and not text.isascii() for text in before)
    ):
        return None
    if sorted(texts[n] for n in at) == sorted((str(shown), rows)):
        return shown < len(table.rows)
    thing = listed and (listed[-1] > at[0] or not before)
    return False if thing and [texts[n] for n in at] == [rows] else None


def _measured(part: str, said: Sequence[_Word], asked: Sequence[_Word], table: Table) -> bool:
    """Whether a part without a number is what the table holds: a column's name, or the
    question's words for one."""
    names = [_plain(str(column)) for column in table.columns]
    said_whole = " ".join(part.split())
    if any(said_whole in map(str.strip, _CUT.split(name)) for name in names):
        return True
    return any(apart(name, said_whole) is not None for name in names) and any(
        _spans([w.text for w in said], [w.text for w in asked])
    )


def phrase_in(phrase: str, question: str) -> bool:
    """Whether the question says all of `phrase` in one place."""
    said, asked = ([w.text for w in _words(_plain(text))] for text in (phrase, question))
    return any(_whole(said, asked))


def apart(name: str, words: str) -> str | None:
    """What `words` say besides `name`, which they say as words of its own; None when they
    do not."""
    at = re.search(rf"(?<![a-z0-9]){re.escape(name)}(?![a-z0-9])", words) if name else None
    return None if at is None else f"{words[: at.start()]} {words[at.end() :]}".strip()


# --- The comparisons of a SQL --------------------------------------------------------------

_COMPARED: dict[type, str] = {exp.LT: "<", exp.LTE: "<=", exp.GT: ">", exp.GTE: ">="}
_TURNED = {"<": ">", "<=": ">=", ">": "<", ">=": "<="}
_PREDICATES = {*_COMPARED, exp.EQ, exp.NEQ, exp.Between, exp.In, exp.NullSafeEQ}
_WRAPPED = (exp.Cast, exp.Paren)


@lru_cache(maxsize=64)
def comparisons(sql: str) -> dict[Decimal, set[str]]:
    """The signs `sql` compares a column with each number by, the column on the left; ""
    among them for a comparison that does not say by itself which rows are kept."""
    try:
        tree = parse_one(sql, dialect=DIALECT)
    except SqlglotError:
        tree = None
    found: dict[Decimal, set[str]] = {}
    for literal in tree.find_all(exp.Literal) if tree is not None else ():
        side: exp.Expr = literal
        while isinstance(side.parent, _WRAPPED):
            side = side.parent
        node, number = side.parent, exactly(literal.this)
        if node is None or number is None or type(node) not in _PREDICATES:
            continue
        sign = _COMPARED.get(type(node), "")
        if sign:
            first = node.this is side
            other = node.expression if first else node.this
            while isinstance(other, _WRAPPED):
                other = other.this
            sign = _TURNED[sign] if first else sign
            if not isinstance(other, exp.Column) or not _keeps(node):
                sign = ""
        found.setdefault(number, set()).add(sign)
    return found


def _keeps(node: exp.Expr) -> bool:
    """Whether what holds of the rows at `node` holds of all that is counted from there on:
    not under a NOT or an OR, on the side a join may leave out, or with rows counted
    otherwise beside it."""
    at = node.parent
    while at is not None:
        kept = isinstance(at, exp.And | exp.In | exp.Exists) or not (
            isinstance(at, exp.Connector | exp.Predicate | exp.Not | exp.Except)
            or (isinstance(at, exp.Join) and at.side)
            or any(join.side in {"RIGHT", "FULL"} for join in at.args.get("joins") or [])
            or (isinstance(at, exp.Case) and len(at.args["ifs"]) > 1)
            or not _nothing_else(at)
        )
        if not kept:
            return False
        at = at.parent
    return True


def _nothing_else(node: exp.Expr) -> bool:
    """Whether a CASE or an IF counts nothing of the rows its condition does not hold for."""
    other = node.args.get("default" if isinstance(node, exp.Case) else "false")
    return other is None or isinstance(other, exp.Null) or other.sql() == "0"
