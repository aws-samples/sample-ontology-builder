"""A table written in an answer, read back from one stored result.

Its writer puts the rows in another order, rounds, writes a currency, leaves a column out,
shortens a heading, numbers the rows, adds a line that sums them. Compared as text such a
table is not the result's any more, and right lines went with the wrong ones (2026-12-29: of
a sorted table with a total, the total alone stayed). So each line is read back by itself:
every cell is what its heading's column holds in one stored row, at the digits it is written
to, or that row's place among all of them, counted again. Numbers that run 1, 2, 3 are places
only when they are written as places are, under a heading that says so or says nothing: a
discount nobody gave of 1%, 2%, 3% runs like them.

A line that is not read back is not called wrong here. It is not proved, and whoever doubted
it goes on doubting it: a heading in words of the writer's own, a unit neither the cell nor
its column names, a figure the writer worked out, rows left out unsaid.
"""

import re
import unicodedata
from collections import Counter
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import TYPE_CHECKING, NamedTuple

from core.query.caption_scope import apart, folded, phrase_in, unit_of
from core.query.result_facts import empty
from core.query.text_figures import MONEY, MONTHS, amount, calendar_spans, currency

if TYPE_CHECKING:
    from core.query.said_figures import Table

_WORD = re.compile(r"[a-z]*\$|[₩€£¥%]|\d+(?:\.\d+)?(?:\s?%)?|[^\W\d_]+")
# A line of dots, or of dots and dashes, says that rows are left out there.
_LEFT_OUT = re.compile(r"[\s:-]*(?:…|⋮|⋯|\.\.)[\s.…⋮⋯:-]*")
# A line under no name the result holds is tried on every row, of so many at most.
MOST_ROWS = 200
# A place: a number by itself or with the mark that counts places ("1.", "#1", "TOP 1", "1위",
# "第1位", "1st"), whatever word says it is shared. A sign, a percent sign, a currency or any
# other unit makes a figure of it.
_PLACE = re.compile(r"(#|no\.?|top|第|제)? ?(\d{1,6}) ?(\.|st|nd|rd|th|위|등|번째?|位|番目?)?")
_ENDINGS = frozenset({"st", "nd", "rd"})
_SHARED = re.compile(r"공동|동률|동점|同率|タイ|\btied?\b")
_MEDAL = re.compile(
    "\U0001f947(?=\\s*1(?!\\d))|\U0001f948(?=\\s*2(?!\\d))|\U0001f949(?=\\s*3(?!\\d))"
)
# What a column of places is called: a rank, or the count of its lines. A short list, which can
# only be too short: under a heading that is not here a number is no place, and is asked about
# again as any that nothing holds.
_RANKS = ("순위", "랭킹", "등수", "석차", "rank", "ranking", "順位", "ランキング", "ランク")
_PLACES = (*_RANKS, "번호", "순번", "연번", "순서", "no", "place", "position", "index", "番号",
           "連番", "順番", "項番")  # fmt: skip
_BY = ("by", "기준")
# A sign in a heading that may say what nothing here reads ("순위 ▲").
_UNREAD = re.compile(r"[^\w\s$₩€£¥%.,:()-]")
# What a heading or a cell says of a gap of two percentages (readings.py shows it as "-23.3 pp"):
# the words that say so, and each of them by itself.
_GAP = re.compile(
    r"(?:%|\uff05|퍼센트|パーセント)\s?(?:p(?![a-z])|포인트|ポイント)|(?<![a-z])pp(?![a-z])"
    r"|percentage[\s-]points?(?![a-z])",
    re.IGNORECASE,
)
_A_POINT = re.compile(
    r"%|pp?|pt|percentage|points?|퍼센트|포인트|퍼센트포인트|パーセント|ポイント|パーセントポイント"
)


class ReadBack(NamedTuple):
    """The lines (their places) read back whole, and whether every row of the result is
    written, or said to be left out."""

    lines: frozenset[int]
    told: bool


NOTHING = ReadBack(frozenset(), False)


def read_back(
    table: Table,
    headings: Sequence[str],
    lines: Sequence[Sequence[str]],
    caption: str,
    counted: bool,
) -> ReadBack:
    """What of `lines` under `headings` is `table`'s (module doc). `caption` stands above
    them; `counted`: it says how many rows are shown."""
    if (
        not table.whole
        or any(len(cells) != len(headings) for cells in lines)
        or any(len(row) != len(table.columns) for row in table.rows)
    ):
        return NOTHING
    of = columns_of(table, headings, lines, caption)
    proved, meant = _rows(table, headings, lines, of)
    figures = [i for i in of.values() if i in table.values]
    if unknown := set(range(len(headings))) - of.keys():
        # The one column that may be nobody's: the rows' places.
        at, *others = unknown
        by = _ranked_by(headings[at], table)
        if others or by is None:
            return NOTHING
        cells = {n: lines[n][at] for n in meant}
        proved &= _in_their_places(table, by or figures, cells, meant)
    shown = set(meant.values())
    left = set(range(len(table.rows))) - shown
    told = (
        not left
        or (counted and _first(table, figures, shown, left))
        or any(_LEFT_OUT.fullmatch("".join(cells)) for cells in lines)
    )
    return ReadBack(frozenset(proved), told)


def columns_of(
    table: Table, headings: Sequence[str], lines: Sequence[Sequence[str]], caption: str
) -> dict[int, int]:
    """Which of the result's columns each heading is, those of none aside: by its name, or
    by a shorter or a longer one that fits one column alone (_reworded). A column of names
    is known by them, whatever it is called ("Depot" over 창고)."""
    names = [folded(str(column)) for column in table.columns]
    found: dict[int, int] = {}
    for at, heading in enumerate(headings):
        said, cells = folded(heading), [_text(line[at]) for line in lines]
        alike = [i for i, name in enumerate(names) if name == said] or [
            i for i in range(len(names)) if _reworded(table, i, said, cells, caption)
        ]
        if not alike and not _numbered(heading):
            alike = [
                i
                for i, held in table.names.items()
                if sum(cell in held for cell in cells) * 2 > len(cells)
            ]
        if len(alike) == 1:
            found[at] = alike[0]
    times = Counter(found.values())
    return {at: i for at, i in found.items() if times[i] == 1}


def _reworded(table: Table, i: int, said: str, cells: Sequence[str], caption: str) -> bool:
    """Whether a heading is column `i`'s name but for words the reader has beside it, or with
    words the question has for it. Shorter: what is left out of a figure's name stands in the
    caption, or is the unit every cell is written with. Longer: the question says all of the
    heading, and no other column's name has the words added; or they are the unit the cells
    are kept in."""
    name = folded(str(table.columns[i]))
    if (left := apart(said, name)) is not None:
        amounts = [amount(cell) for cell in cells if _said(cell)]
        above = _WORD.findall(folded(caption))
        return all(
            word in above
            # An ending may follow it ("평균은"), of a word that is not one letter ("분기").
            or (len(word) > 1 and not word.isascii() and any(w.startswith(word) for w in above))
            or all(a is not None and _is_unit(word, a.unit, a.percent, a.points) for a in amounts)
            for word in _WORD.findall(left)
        )
    if (added := apart(name, said)) is None:
        return False
    raw = [str(row[i]) for row in table.rows if not empty(row[i])]
    units = {
        word
        for word in _WORD.findall(added)
        if all(
            _is_unit(word, "USD" if "$" in value else "", "%" in value, says_points(value))
            for value in raw
        )
    }
    words = " ".join(word for word in _WORD.findall(added) if word not in units)
    phrase = " ".join(word for word in _WORD.findall(said) if word not in units)
    named = {piece for column in table.columns for piece in _pieces(folded(str(column)))}
    return not words or (phrase_in(phrase, table.question) and not named & _pieces(words))


def _numbered(heading: str) -> bool:
    """Whether a heading that is no column's name says a number: which rows these are, it
    may be ("11월 순위"), and nothing here reads it."""
    return any(c.isdigit() for c in heading)


def _is_unit(word: str, unit: str, percent: bool, points: bool) -> bool:
    """Whether a word of a heading is the unit an amount is written in."""
    if points and _A_POINT.fullmatch(word):
        return True
    money = currency(word)
    if word == "%":
        return percent
    return word == folded(unit) or (bool(money) and money <= MONEY.get(unit, frozenset()))


def _pieces(text: str) -> set[str]:
    """The words of `text`, those of a script without spaces two letters at a time."""
    return {
        word if word.isascii() else word[k : k + 2]
        for word in _WORD.findall(text)
        for k in range(max(1, len(word) - 1))
    }


def _rows(
    table: Table, headings: Sequence[str], lines: Sequence[Sequence[str]], of: Mapping[int, int]
) -> tuple[set[int], dict[int, int]]:
    """The lines whose every cell is one stored row's, and the row each line is meant for: by
    its name or, under a name the result does not hold, by its figures. A row written twice
    proves neither line; nor does a name several rows have, unless every column that may
    tell them apart is written."""
    texts = [(at, i) for at, i in of.items() if i not in table.values]
    figures = [(at, i) for at, i in of.items() if i in table.values]
    by_name: dict[tuple[str, ...], list[int]] = {}
    for r, row in enumerate(table.rows):
        by_name.setdefault(tuple(_text(row[i]) for _, i in texts), []).append(r)
    every: Sequence[int] = range(len(table.rows)) if len(table.rows) <= MOST_ROWS else ()
    whole: set[int] = set()
    meant: dict[int, int] = {}
    for n, cells in enumerate(lines):
        named = by_name.get(tuple(_text(cells[at]) for at, _ in texts), ()) if texts else every
        held = [
            r
            for r in named or every
            if all(_shown(table, i, r, headings[at], cells[at]) for at, i in figures)
        ]
        if len(held) == 1 or len(named) == 1:
            meant[n] = (held or named)[0]
            if held and named and (len(named) == 1 or len(of) == len(table.columns)):
                whole.add(n)
    times = Counter(meant.values())
    return {n for n in whole if times[meant[n]] == 1}, meant


def says_points(text: str) -> bool:
    """Whether `text` says it is what two percentages are apart, and not points of any kind."""
    return _GAP.search(text) is not None


def says_places(heading: str) -> bool:
    """Whether a heading says that places stand under it, whatever else it says ("10월 순위"),
    or says nothing at all."""
    said = _plain(heading)
    return _only_places(said) or any(apart(rank, said) is not None for rank in _RANKS)


def _plain(text: str) -> str:
    return folded(unicodedata.normalize("NFKC", text))


def _only_places(said: str) -> bool:
    return re.sub(r"[\s#.:()]+", " ", said).strip() in {"", *_PLACES}


def _ranked_by(heading: str, table: Table) -> tuple[int, ...] | None:
    """The figure the places under a heading go by, as it says ("매출 순위"); none when it says
    no more than that they are places, or of which date its question has. None when it says
    what is not read here."""
    said = _plain(heading)
    if _only_places(said):
        return ()
    names = {i: " ".join(_WORD.findall(folded(str(table.columns[i])))) for i in table.values}
    for rank in _RANKS:
        rest = apart(rank, said)
        if not rest or _UNREAD.search(rest):
            continue
        beside = " ".join(word for word in _WORD.findall(rest) if word not in _BY)
        fits = [i for i, name in names.items() if name == beside] or [
            i for i, name in names.items() if apart(beside, name) is not None
        ]
        if len(fits) == 1:
            return (fits[0],)
        undated = rest
        for a, b in reversed(calendar_spans(rest)):
            undated = undated[:a] + undated[b:]
        dated = beside in MONTHS or not _WORD.search(undated)
        if not fits and dated and phrase_in(rest, table.question):
            return ()
    return None


class Place(NamedTuple):
    number: int
    written: str  # how it is written: 1, 1., #1, 1위
    shared: bool  # whether it says that other rows have it too


def place(cell: str) -> Place | None:
    """The place a cell says; None when it says anything else."""
    text = _MEDAL.sub("", _plain(cell))
    alone = _SHARED.sub("", text)
    said = _PLACE.fullmatch(alone.strip(" ():;,/·・、"))
    if said is None:
        return None
    before, number, after = said.groups(default="")
    ending = "th" if after in _ENDINGS else after
    return Place(int(number), f"{before}1{ending}", alone != text)


def _in_their_places(
    table: Table, figures: Sequence[int], cells: Mapping[int, str], meant: Mapping[int, int]
) -> set[int]:
    """The lines whose number is their row's place among every row of the result, by a figure
    beside it: the highest first, or the lowest where the result itself is in that order. By
    which of two figures that differ, its order says; where one falls in it and another rises,
    that is by the highest of the one and the lowest of the other. None are, unless more than
    half are: the others only happen to stand where they are numbered."""
    written = {n: place(cell) for n, cell in cells.items()}
    if len({each and each.written for each in written.values()}) != 1:
        return set()
    said = {n: each for n, each in written.items() if each}
    orders = {
        i: [table.exact[i][r] for r in range(len(table.rows))]
        for i in figures
        if len(table.exact[i]) == len(table.rows)
    }
    falls, rises = (
        {i for i, order in orders.items() if order == sorted(order, reverse=down)}
        for down in (True, False)
    )
    by: dict[int, list[set[int]]] = {}
    for i, order in orders.items():
        ways = [_placed(said, meant, order, True)] if i in rises else []
        if i not in rises or falls <= rises:
            ways.append(_placed(said, meant, order, False))
        by[i] = [placed for placed in ways if len(placed) * 2 > len(said)]
    ordered = [placed for i in falls | rises for placed in by[i]]
    if not ordered and not (by and all(by.get(i) for i in figures)):
        return set()
    return set.intersection(*(ordered or [placed for ways in by.values() for placed in ways]))


def _placed(
    said: Mapping[int, Place], meant: Mapping[int, int], order: Sequence[Decimal], up: bool
) -> set[int]:
    """The lines whose number is their row's place in one way of counting for all of them:
    equal values share a place, with the next one after them all or right behind; or take
    one each. One said to be shared is one that equal values share."""
    ties = Counter(order)
    first, at = {}, 1
    for value in sorted(ties, reverse=not up):
        first[value] = at
        at += ties[value]
    dense = {value: k for k, value in enumerate(sorted(ties, reverse=not up), 1)}
    held = {n: v for n, each in said.items() if ties[v := order[meant[n]]] > each.shared}
    times = Counter(each.number for each in said.values())
    return max(
        {n for n, v in held.items() if said[n].number == first[v]},
        {n for n, v in held.items() if said[n].number == dense[v]},
        {
            n
            for n, v in held.items()
            if 0 <= said[n].number - first[v] < ties[v] and times[said[n].number] == 1
        },
        key=len,
    )


def _first(table: Table, figures: Sequence[int], shown: set[int], left: set[int]) -> bool:
    """Whether the rows shown are the result's first, or those highest in a figure."""
    return shown == set(range(len(shown))) or any(
        len(held := table.exact[i]) == len(table.rows)
        and min(held[r] for r in shown) >= max(held[r] for r in left)
        for i in figures
    )


def _shown(table: Table, i: int, row: int, heading: str, cell: str) -> bool:
    """Whether a cell is what column `i` holds in `row`: as it is, or as an amount of it at
    the digits it is written to. A percent sign or a unit stands only where the stored value
    or the column's name says it, and a percentage never without; an empty value is a cell
    that says nothing."""
    value, name = table.rows[row][i], str(table.columns[i])
    if _text(cell) == _text(value):
        return True
    held, written = table.exact[i].get(row), amount(cell)
    if held is None or written is None:
        return False
    if says_points(str(value)) or says_points(name):
        # A gap of two percentages is so many points, never so many percent of anything.
        alone = not written.percent and not written.unit
        in_points = written.points or (alone and says_points(heading + name))
        return in_points and written.shows(held)
    percent = "%" in f"{value}{name}"
    if (written.percent and not percent) or (
        percent and not written.percent and "%" not in heading + name
    ):
        return False
    if written.unit in MONEY:
        said = currency(name) or (MONEY["USD"] if "$" in str(value) else frozenset())
        if not said or not said <= MONEY[written.unit]:
            return False
    elif written.unit and not any(
        # What a name says last is what it counts in: 체류 시간(분) is in minutes.
        unit_of(folded(written.unit), word)
        for word in _WORD.findall(folded(name))[-1:]
    ):
        return False
    return written.shows(held)


def _said(cell: str) -> bool:
    return any(c.isalnum() for c in cell)


def _text(value: object) -> str:
    text = "" if value is None else " ".join(str(value).split())
    return text if _said(text) else ""
