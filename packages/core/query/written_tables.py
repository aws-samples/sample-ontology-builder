"""A table written in an answer, read back from one stored result.

Its writer puts the rows in another order, rounds, writes a currency, leaves a column out,
shortens a heading, numbers the rows, adds a line that sums them. Compared as text such a
table is not the result's any more, and right lines went with the wrong ones (2026-12-29: of
a sorted table with a total, the total alone stayed). So each line is read back by itself:
every cell is what its heading's column holds in one stored row, at the digits it is written
to, or that row's place among all of them, counted again.

A line that is not read back is not called wrong here. It is not proved, and whoever doubted
it goes on doubting it: a heading in words of the writer's own, a unit neither the cell nor
its column names, a figure the writer worked out, rows left out unsaid.
"""

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import TYPE_CHECKING, NamedTuple

from core.query.caption_scope import apart, folded, phrase_in, unit_of
from core.query.result_facts import empty
from core.query.text_figures import MONEY, amount, currency

if TYPE_CHECKING:
    from core.query.said_figures import Table

_WORD = re.compile(r"[a-z]*\$|[₩€£¥%]|\d+(?:\.\d+)?(?:\s?%)?|[^\W\d_]+")
# A line of dots, or of dots and dashes, says that rows are left out there.
_LEFT_OUT = re.compile(r"[\s:-]*(?:…|⋮|⋯|\.\.)[\s.…⋮⋯:-]*")
# A line under no name the result holds is tried on every row, of so many at most.
MOST_ROWS = 200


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
    of = _columns(table, headings, lines, caption)
    proved, meant = _rows(table, headings, lines, of)
    figures = [i for i in of.values() if i in table.values]
    if unknown := set(range(len(headings))) - of.keys():
        if unknown != {0} or _numbered(headings[0]):
            return NOTHING
        # The one column that may be nobody's: the rows' places, before them.
        proved &= _in_their_places(table, figures, {n: lines[n][0] for n in meant}, meant)
    shown = set(meant.values())
    left = set(range(len(table.rows))) - shown
    told = (
        not left
        or (counted and _first(table, figures, shown, left))
        or any(_LEFT_OUT.fullmatch("".join(cells)) for cells in lines)
    )
    return ReadBack(frozenset(proved), told)


def _columns(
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
            or all(a is not None and _is_unit(word, a.unit, a.percent) for a in amounts)
            for word in _WORD.findall(left)
        )
    if (added := apart(name, said)) is None:
        return False
    raw = [str(row[i]) for row in table.rows if not empty(row[i])]
    units = {
        word
        for word in _WORD.findall(added)
        if all(_is_unit(word, "USD" if "$" in value else "", "%" in value) for value in raw)
    }
    words = " ".join(word for word in _WORD.findall(added) if word not in units)
    phrase = " ".join(word for word in _WORD.findall(said) if word not in units)
    named = {piece for column in table.columns for piece in _pieces(folded(str(column)))}
    return not words or (phrase_in(phrase, table.question) and not named & _pieces(words))


def _numbered(heading: str) -> bool:
    """Whether a heading that is no column's name says a number: which rows these are, it
    may be ("11월 순위"), and nothing here reads it."""
    return any(c.isdigit() for c in heading)


def _is_unit(word: str, unit: str, percent: bool) -> bool:
    """Whether a word of a heading is the unit an amount is written in."""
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


def _in_their_places(
    table: Table, figures: Sequence[int], cells: Mapping[int, str], meant: Mapping[int, int]
) -> set[int]:
    """The lines whose number is their row's place among every row of the result, by a figure
    beside it: the highest first, or the lowest where the result itself is in that order. By
    which of two figures that differ, its order says. None are, unless more than half are:
    the others only happen to stand where they are numbered."""
    numbered = {n: re.fullmatch(r"(\D*)(\d{1,6})(\D*)", cell) for n, cell in cells.items()}
    if len({m and (m[1], m[3]) for m in numbered.values()}) != 1:
        return set()
    said = {n: int(m[2]) for n, m in numbered.items() if m}
    ordered: list[set[int]] = []
    by: dict[int, list[set[int]]] = {}
    for i in figures:
        held = table.exact[i]
        if len(held) < len(table.rows):
            continue
        order = [held[r] for r in sorted(held)]
        falls, rises = (order == sorted(order, reverse=down) for down in (True, False))
        ways = [_placed(said, meant, order, up) for up in (False, True) if rises or not up]
        by[i] = [placed for placed in ways if len(placed) * 2 > len(said)]
        ordered += by[i] if falls or rises else []
    if not ordered and not (by and all(by.get(i) for i in figures)):
        return set()
    return set.intersection(*(ordered or [placed for ways in by.values() for placed in ways]))


def _placed(
    said: Mapping[int, int], meant: Mapping[int, int], order: Sequence[Decimal], up: bool
) -> set[int]:
    """The lines whose number is their row's place in one way of counting for all of them:
    equal values share a place, with the next one after them all or right behind; or take
    one each."""
    ties = Counter(order)
    first, at = {}, 1
    for value in sorted(ties, reverse=not up):
        first[value] = at
        at += ties[value]
    dense = {value: k for k, value in enumerate(sorted(ties, reverse=not up), 1)}
    held = {n: order[meant[n]] for n in said}
    times = Counter(said.values())
    return max(
        {n for n, v in held.items() if said[n] == first[v]},
        {n for n, v in held.items() if said[n] == dense[v]},
        {n for n, v in held.items() if 0 <= said[n] - first[v] < ties[v] and times[said[n]] == 1},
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
