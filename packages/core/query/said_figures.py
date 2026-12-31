"""The figures a description says of its results are the results'.

A correct table of 81 traders was described with the second highest called the highest
(2026-12-03). The name and the value were both right; the standing given to them was not.
What such words claim is not read from them here: that would guess at each language's words
for "highest". It is read from the result. A row singled out of many has a reason the result
shows, or none:

- the person named it;
- the rows above it (or below it) in a column are named as well: the second highest is said
  only beside the highest;
- the rows before it (or after it), in the order given, are named as well;
- so are those before it that are marked as it is, beside the first of every other mark of
  that column: an example of each is the first with it, and of one mark alone it is none
  (in a table by region, the second highest is often its region's first);
- every row sharing one of its values is named (all those marked late), or every row is;
- of rows that are periods, it is one where a figure rose or fell the most.

A row named for none of these is a doubt, as is one standing first with others that hold the
same value and are not named. So is a number said of a row that is another row's, a count said
of a value that is another value's, and a number nothing holds: no cell, no count of rows,
nothing the person, the definitions or the SQL say, and nothing one step of arithmetic gives
from those said (a sum, a share, a change). That step may be over two cells of the row the
number is said of, or of one row with both said a few lines away; and of several rows named
before several numbers, each has the one in its turn. A table is held to the one result it is
of, and a line of it read back whole from there (written_tables) is right, however its writer
put it. A small number is said of anything ("both stores"), but not of the rows in a column
that no result has: there it is their place, where the heading says so, or what arithmetic
gives of every line alike, or a doubt as any other.

A doubt is not a verdict: the words are looked at again with the result's facts beside them
(application.questions.agent_figures), and a description with no doubt costs nothing. What
cannot be read is no doubt: a name the words translate, a date, a number within a word but in
such a column.
"""

import math
import re
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal, localcontext
from functools import cached_property, lru_cache
from itertools import combinations, groupby, pairwise, permutations, takewhile
from typing import Any, Literal, NamedTuple

from core.query.caption_scope import (
    Heading,
    apart,
    folded,
    heading_of,
    of_others,
    rows_said,
    scope_in,
    scope_words,
)
from core.query.result_facts import empty, naming_columns, row_name
from core.query.text_figures import (
    MONEY,
    Number,
    calendar_spans,
    exactly,
    named,
    numbers,
    shown_number,
    sizes,
    units,
    worked,
)
from core.query.written_tables import columns_of, place, read_back, says_places

Kind = Literal["chosen", "tied", "paired", "counted", "unfounded"]
# The kinds of doubt about a figure itself, not about why its row is named.
FIGURES = frozenset({"paired", "unfounded"})
# More rows than this named without a reason are a listing, not one called the highest.
SINGLED_OUT = 5
# A name and a number with no more letters than this beside them say it of that name ("7건").
A_UNIT = 4
_PERIOD = re.compile(r"\d{4}(?:(?:[-/.]\d{1,2}){1,2}(?:[ T].*)?|[-/ ]?Q[1-4]|[-/ ]?W\d{1,2})?")


@dataclass(frozen=True)
class Table:
    """A result as its description may speak of it, its cells as they are shown."""

    columns: Sequence[str]
    rows: Sequence[Sequence[Any]]
    # result_facts.column_extremes and value_counts, computed over every row.
    extremes: Sequence[Mapping[str, Any]] = ()
    counts: Sequence[Mapping[str, Any]] = ()
    # Whether every row is here: of a result cut short, the highest here is not its own.
    whole: bool = True
    # Only references already read by the writer can scope a table in its answer.
    reference: str = ""
    question: str = ""
    # What computed it, whole: what its conditions compare (caption_scope).
    sql: str = ""

    @cached_property
    def values(self) -> dict[int, dict[int, float]]:
        """The columns of numbers (an amount or a share shown as one among them): each
        row's number, the rows left empty aside."""
        found = {}
        for i in range(len(self.columns)):
            cells = [row[i] if i < len(row) else None for row in self.rows]
            shown = {k: n for k, c in enumerate(cells) if (n := shown_number(c)) is not None}
            if shown and all(k in shown or empty(c) for k, c in enumerate(cells)):
                found[i] = shown
        return found

    @cached_property
    def exact(self) -> dict[int, dict[int, Decimal]]:
        """`values` to their last digit."""
        return {
            i: {k: n for k in column if (n := exactly(self.rows[k][i])) is not None}
            for i, column in self.values.items()
        }

    @cached_property
    def names(self) -> dict[int, set[str]]:
        """What each column that holds no numbers does hold."""
        return {
            i: {" ".join(str(row[i]).split()) for row in self.rows}
            for i in range(len(self.columns))
            if i not in self.values
        }

    @cached_property
    def held(self) -> list[tuple[float, int]]:
        """The size of every number with its row, the smallest first."""
        return sorted((abs(v), k) for column in self.values.values() for k, v in column.items())

    @cached_property
    def words(self) -> dict[str, dict[int, set[int]]]:
        """Each text the rows hold: the columns holding it, each with its rows."""
        found: dict[str, dict[int, set[int]]] = {}
        for k, row in enumerate(self.rows):
            for i, value in enumerate(row[: len(self.columns)]):
                if i not in self.values and not empty(value) and 2 <= len(str(value)) <= 200:
                    found.setdefault(str(value).strip(), {}).setdefault(i, set()).add(k)
        return found

    @cached_property
    def rows_of(self) -> dict[str, set[int]]:
        return {word: set().union(*held.values()) for word, held in self.words.items()}

    @cached_property
    def naming(self) -> list[int]:
        return naming_columns(len(self.columns), self.rows, self.values)

    @cached_property
    def marked(self) -> list[list[list[int]]]:
        """Of each column of few values (value_counts), the rows of each value in their order."""
        found = []
        for i, column in enumerate(self.columns):
            if not any(str(column)[:200] == facts["column"] for facts in self.counts):
                continue
            held: dict[str, list[int]] = {}
            for k, row in enumerate(self.rows):
                if i < len(row) and not empty(row[i]):
                    held.setdefault(str(row[i]), []).append(k)
            found.append(list(held.values()))
        return found

    @cached_property
    def first_and_last(self) -> set[str]:
        """The rows its facts name, wherever their own rows are."""
        found = set()
        for facts in self.extremes:
            for side in ("highest", "lowest"):
                tied = (facts.get(f"{side}_tied") or {}).get("named", [])
                found |= {str(name) for name in [facts.get(f"{side}_row"), *tied]}
        return found

    @cached_property
    def totals(self) -> list[float]:
        """The counts the result bears: its rows, a value's rows, a tie's, the empty."""
        found = {float(len(self.rows))} if self.whole else set()
        for facts in self.extremes:
            tied = [facts[key]["rows"] for key in ("highest_tied", "lowest_tied") if key in facts]
            found |= {float(n) for n in [facts["rows"], facts.get("empty", 0), *tied]}
        for facts in self.counts:
            found |= {float(n) for n in facts["counts"].values()} | {float(len(facts["counts"]))}
        return sorted(found)

    @cached_property
    def summed(self) -> list[float]:
        """Each column's sum and average, over every row and over each counted value's."""
        groups = [set(range(len(self.rows)))] if self.whole else []
        if self.whole:
            groups += [self.rows_of.get(v, set()) for facts in self.counts for v in facts["counts"]]
        found = []
        for column in self.values.values():
            for rows in groups:
                among = [column[k] for k in rows if k in column]
                if among:
                    found += [abs(sum(among)), abs(sum(among) / len(among))]
        return sorted(found)

    @cached_property
    def asked_for(self) -> list[float]:
        """The numbers its question says."""
        return sizes(self.question)

    def name(self, row: int) -> str:
        return row_name(self.rows[row], self.naming) or ""

    def places(self, row: int) -> set[int]:
        """Where a row stands: in the order given, and from each end of each column."""
        found = {row + 1}
        for column in self.values.values() if self.whole else ():
            if (mine := column.get(row)) is not None:
                found.add(1 + sum(1 for v in column.values() if v > mine))
                found.add(1 + sum(1 for v in column.values() if v < mine))
        return found

    def holding(self, number: Number) -> set[int]:
        """The rows with a cell this number says, to the digits it is said in."""
        found: set[int] = set()
        for value, half in number.readings:
            low = bisect_left(self.held, (value - half,))
            high = bisect_right(self.held, (value + half, len(self.rows)))
            found |= {k for _, k in self.held[low:high]}
        return found


@dataclass(frozen=True)
class Doubt:
    """Words (`start` to `end`) saying something the results do not bear out."""

    start: int
    end: int
    kind: Kind
    said: str
    facts: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class _Unit:
    """One thing said: its numbers, and of each table what it names (where, the words)
    and the rows those point to."""

    start: int
    end: int
    said: str
    numbers: list[Number]
    names: list[list[tuple[int, int, str]]]
    rows: list[list[int]]
    headings: tuple[str, ...] = ()
    verbatim: bool = False
    # Of a line of a result's table: the columns no result has, if any, and where it starts.
    nobodys: frozenset[int] = frozenset()
    top: int = 0


def _pointed(names: Sequence[tuple[int, int, str]], table: Table) -> list[int]:
    """The rows the names point to: each by a name that is its own, or the one row they
    share (a store and a month)."""
    own = [
        row for *_, name in names for row in table.rows_of[name] if len(table.rows_of[name]) == 1
    ]
    if own:
        return list(dict.fromkeys(own))
    by_column: dict[int, set[int]] = {}
    for *_, name in names:
        for column, rows in table.words[name].items():
            by_column.setdefault(column, set()).update(rows)
    shared = set.intersection(*by_column.values()) if len(by_column) > 1 else set()
    return list(shared) if len(shared) == 1 else []


_PIPE = re.compile(r"(?<!\\)\|")
_NEGATIVE = re.compile(r"[-\u2212][\s$`*¥₩€£]*$")


def table_rule(line: str) -> bool:
    """The alignment line under a Markdown table's headings."""
    return "|" in line and all(re.fullmatch(":?-+:?", cell) for cell in _cells(line))


def _cells(line: str) -> tuple[str, ...]:
    cells = _PIPE.split(line.strip().removeprefix("|").removesuffix("|"))
    return tuple(c.strip().strip("*`") for c in cells)


def _verbatim_row(
    line: str, headings: tuple[str, ...], tables: Sequence[Table], rows: list[list[int]]
) -> bool:
    """Verify a complete copy before interpreting digits inside a cell as separate figures.
    A list of readings or a decimal with an exponent can contain several such fragments.
    Keep the usual checks for ambiguous sources, any edit, and all partial projections."""
    if not headings or sum(map(len, rows)) != 1:
        return False
    t = next(i for i, matches in enumerate(rows) if matches)
    table = tables[t]
    if headings != tuple(table.columns):
        return False
    row = table.rows[rows[t][0]]
    if len(row) != len(headings) or any(value is None for value in row):
        return False
    cells = _PIPE.split(line.strip().removeprefix("|").removesuffix("|"))
    # A Markdown cell drops its outer spacing, including fixed-width column padding.
    return [cell.strip(" \t") for cell in cells] == [str(value).strip(" \t") for value in row]


# A month or a day written whole, and the last of the run it begins, which is not ("2031-10~12").
_BEGUN = re.compile(r"(?:19|20)\d{2}[-/](\d{1,2})(?:[-/](\d{1,2}))?")
_RUN_TO = re.compile("[~\u223c\u301c\u2013](\\d{1,2})(?!\\d|[.,]\\d|\\s?[%\uff05])")


def _date_spans(text: str) -> list[tuple[int, int]]:
    """calendar_spans, a run of months or days to its last one."""
    found = []
    for start, end in calendar_spans(text):
        begun, last = _BEGUN.fullmatch(text, start, end), _RUN_TO.match(text, end)
        if begun and last:
            month, day = begun.groups()
            first, most = (int(day), 31) if day else (int(month), 12)
            end = last.end() if first < int(last[1]) <= most else end
        found.append((start, end))
    return found


def _rounded(number: Number) -> Number:
    """The noughts a number written with its scale ends in are none of its digits: "5,180만" is
    said to three, "1억 2,000만" to two as "1.2억" is. The first two are digits whatever they
    are, and those of a number written out ("100") all are."""
    step = number.half * 2
    if step <= 1 or not number.whole:
        return number
    digits = str(round(number.value / step))
    noughts = min(len(digits) - len(digits.rstrip("0")), len(digits) - 2)
    return replace(number, half=number.half * 10**noughts) if noughts > 0 else number


def _read(text: str, tables: Sequence[Table]) -> list[_Unit]:
    names = [named(text, table.words) for table in tables]
    aside = [(a, b) for each in names for a, b, _ in each] + _date_spans(text)
    found: list[_Unit] = []
    headings: tuple[str, ...] = ()
    for start, end in units(text):
        within = [[n for n in each if start <= n[0] and n[1] <= end] for each in names]
        rows = [_pointed(each, table) for each, table in zip(within, tables, strict=True)]
        said = numbers(text, start, end, aside)
        line = text[start:end]
        if "|" not in line:
            # The figures of a table are all written to the same digit.
            said = [_rounded(n) for n in said]
        if "|" not in line or not found or start > found[-1].end + 1:
            headings = ()
        elif "|" in found[-1].said and (
            table_rule(line) or (not headings and not found[-1].numbers)
        ):
            # A missing alignment rule must not turn a labelled row into prose.
            headings = _cells(found[-1].said)
        verbatim = _verbatim_row(line, headings, tables, rows)
        found.append(_Unit(start, end, line, said, within, rows, headings, verbatim))
    return found


# A number behind the letters of its cell ("USD1", "Q1"), which `numbers` takes for a word's.
_LETTERED = re.compile(r"(\D*[A-Za-z_])(\d[\d,]*(?:\.\d+)?)(\D*)")
# A quarter, a half or a week, said without its year; and what a column of dates is called by
# what they are counted in: a number under it is a date.
_PART_OF_YEAR = re.compile(r"Q[1-4]|H[12]|W[1-5]?\d", re.IGNORECASE)
_DATES = re.compile(
    "(?:년|월|일|주)차?|연도|년도|분기|시|年度?|月|日|時|四半期|週目?|year|quarter|month|week|day|hour"
)


def _marked(read: list[_Unit], tables: Sequence[Table], known: str) -> list[_Unit]:
    """`read`, the lines of each table told which of its columns are nobody's (_nobodys). There
    a number behind the same letters in every line is said of the rows as any other is, unless
    the results or `known`, all else the writer read, have the cell as it stands."""
    found: list[_Unit] = []
    for headings, block in groupby(read, key=lambda u: u.headings):
        units_in_block = list(block)
        lines = [
            (u, cells)
            for u in units_in_block
            if headings and not table_rule(u.said) and len(cells := _cells(u.said)) == len(headings)
        ]
        nobodys = _nobodys(headings, lines, tables, known) if lines else frozenset()
        if not nobodys:
            found += units_in_block
            continue
        behind = {u.start: list(u.numbers) for u in units_in_block}
        for at in nobodys:
            lettered = list(_lettered([(u, cells[at]) for u, cells in lines], at))
            texts = [known, *(folded(text) for t in tables for text in t.words)] if lettered else ()
            for unit, number in lettered:
                word = folded(_words(unit, number))
                if not any(_says(text, word) for text in texts):
                    behind[unit.start].append(number)
        found += [
            replace(
                u,
                numbers=sorted(behind[u.start], key=lambda n: n.start),
                nobodys=nobodys,
                top=units_in_block[0].start,
            )
            for u in units_in_block
        ]
    return found


def _says(text: str, word: str) -> bool:
    return word in text and bool(named(text, [word]))


@lru_cache(maxsize=64)
def _said_beside(name: str, known: str) -> frozenset[str]:
    """The numbers a text says beside a name ("목표 5건", "5 is the goal")."""
    found = []
    for m in re.finditer(re.escape(name), known) if name else ():
        found += re.findall(r"(\d[\d.,]*)\D{0,9}$", known[max(0, m.start() - 24) : m.start()])
        found += re.findall(r"^\D{0,9}(\d[\d.,]*)", known[m.end() : m.end() + 24])
    return frozenset(each.rstrip(".,") for each in found)


def _nobodys(
    headings: tuple[str, ...],
    lines: Sequence[tuple[_Unit, tuple[str, ...]]],
    tables: Sequence[Table],
    known: str,
) -> frozenset[int]:
    """The columns of a result's table that no result has: not by name, nor by what most of
    their cells are; nor `known`, which has the cell in so many words ("5회 이상"), or its
    number beside the heading ("목표 5건"); and that are no places and no dates. None of a
    table with no column of a result's, nor a column whose cells say more than a figure
    each."""
    names = {folded(str(name)) for table in tables for name in table.columns}
    theirs = {
        at
        for at, heading in enumerate(headings)
        if any(apart(folded(heading), name) is not None for name in names)
        or any(heading in table.words for table in tables)
    }
    if len(theirs) == len(headings):
        return frozenset()
    for table in tables:
        if all(len(row) == len(table.columns) for row in table.rows):
            theirs |= columns_of(table, headings, [cells for _, cells in lines], "").keys()
    found = set()
    for at in set(range(len(headings))) - theirs if theirs else ():
        places = [place(cells[at]) for _, cells in lines if any(map(str.isdigit, cells[at]))]
        if _DATES.fullmatch(folded(headings[at])) or (
            says_places(headings[at]) and sum(map(bool, places)) * 2 > len(places)
        ):
            continue
        given = _said_beside(folded(headings[at]), known)
        held = [
            not _by_itself(unit, n, cells[at])
            or _words(unit, n).rstrip(" %") in given
            or (any(map(str.isalpha, cells[at])) and _says(known, folded(cells[at])))
            or _is_there(unit, n, theirs, tables)
            for unit, cells in lines
            for n in unit.numbers
            if _cell_at(unit, n) == at
        ]
        if sum(held) * 2 <= len(held):
            found.add(at)
    return frozenset(found)


def _by_itself(unit: _Unit, number: Number, cell: str) -> bool:
    """Whether a cell is a figure: a number and no more than a unit."""
    return _around(unit, number)[1] and len("".join(re.findall(r"[^\W\d_]+", cell))) <= A_UNIT


def _is_there(
    unit: _Unit, number: Number, theirs: Collection[int], tables: Sequence[Table]
) -> bool:
    """Whether a number is of its line's row, or of what its result was asked: of the rows
    that have what the words name; or the one that has the most of the line's other figures
    (`theirs`: the columns a result has); or any where the line says neither. A result of one
    row goes by whatever is written before its figures ("50 미만", "기준 1")."""
    beside = [n for n in unit.numbers if _cell_at(unit, n) in theirs]
    for table, names in zip(tables, unit.names, strict=True):
        rows = set(range(len(table.rows)))
        if any(unit.names):
            rows = (
                rows.intersection(*(table.rows_of[name] for *_, name in names)) if names else set()
            )
        elif beside:
            times = Counter(row for n in beside for row in table.holding(n))
            rows = {row for row, many in times.items() if many == max(times.values())}
        if table.holding(number).intersection(rows) or (rows and number.among(table.asked_for)):
            return True
        if len(rows) == len(table.rows) == 1 and _cell_at(unit, number) < min(theirs):
            return True
        # A month apart from its year is in the row's text.
        whole = re.compile(rf"(?<!\d)0*{number.value:.0f}(?!\d)")
        if len(rows) == 1:
            texts = (str(c) for i, c in enumerate(table.rows[min(rows)]) if i not in table.values)
            if any(map(whole.search, texts)):
                return True
    return False


def _comes_to(unit: _Unit, number: Number, tables: Sequence[Table]) -> bool:
    """Whether a number is what the rows come to that have what the words name, or all of them
    where a line names none and is no row's (one has all its figures, or that number first);
    of these, those that have what the heading names ("지연 건수"): how many they are, what
    part of them all or of the line's, or the sum or the average of a column."""
    beside = [n for n in unit.numbers if _cell_at(unit, n) not in unit.nobodys]
    heading = unit.headings[_cell_at(unit, number)]
    a_row = any(
        len(beside) > 1 or beside[0].says(table.values.get(0, {}).get(row, math.inf))
        for table in (tables if beside else ())
        for row in set.intersection(*(table.holding(n) for n in beside))
    )
    for table, names in zip(tables, unit.names, strict=True):
        if not table.whole or not (names or not (a_row or any(unit.names))):
            continue
        every = set(range(len(table.rows)))
        all_of_it = every.intersection(*(table.rows_of[name] for *_, name in names))
        kinds = named(heading, table.words)
        rows = all_of_it.intersection(*(table.rows_of[name] for *_, name in kinds))
        found = [float(len(rows))]
        if number.percent:
            wholes = [every, all_of_it] if kinds and all_of_it else [every]
            found = [len(rows) / len(whole) * 100 for whole in wholes]
        for column in table.values.values():
            if held := [column[row] for row in rows if row in column]:
                found += [sum(held), sum(held) / len(held)]
        if any(map(number.says, found)):
            return True
    return False


def _lettered(lines: Sequence[tuple[_Unit, str]], at: int) -> Iterator[tuple[_Unit, Number]]:
    """The numbers of a column that stand behind letters, the same in every line. `lines`:
    each with its cell `at`."""
    said = [(unit, m) for unit, cell in lines if (m := _LETTERED.fullmatch(cell))]
    if (
        len(said) * 2 <= len(lines)
        or len({(m[1], m[3]) for _, m in said}) > 1
        or len({m[2] for _, m in said}) == 1
        or all(_PART_OF_YEAR.fullmatch(m[0]) for _, m in said)
    ):
        return
    for unit, m in said:
        cells = [0, *(k.end() for k in _PIPE.finditer(unit.said))]
        start = unit.said.index(m[0], cells[at + unit.said.lstrip().startswith("|")]) + unit.start
        for number in numbers(m[2]):
            yield unit, replace(number, start=start, end=start + len(m[0]))


@dataclass(frozen=True)
class Difference:
    base: Decimal
    alternative: Decimal

    @cached_property
    def amount(self) -> Decimal:
        with localcontext() as context:
            context.prec = 80
            return self.alternative - self.base


@dataclass(frozen=True)
class Results:
    """What the words' writer was given: the results they describe, what the person said
    (`asked`), and whatever else it read (`told`: definitions, SQL, notes, documents). A
    number of either is as good as a cell."""

    tables: Sequence[Table] = ()
    asked: str = ""
    told: str = ""
    comparisons: Sequence[Difference] = ()
    section_sources: tuple[frozenset[str], ...] = ()

    @cached_property
    def given(self) -> list[float]:
        return sizes(f"{self.asked}\n{self.told}")

    @cached_property
    def known(self) -> str:
        return folded(f"{self.asked}\n{self.told}")

    def doubts(self, text: str) -> list[Doubt]:
        """What `text` says of the results that they do not bear out (module doc), in the
        order it says them."""
        tables = [table for table in self.tables if table.rows]
        if not tables or not text.strip():
            return []
        read = _marked(_read(text, tables), tables, self.known)
        cited = _citations(read, tables, text, self.section_sources)
        written = _written(read, tables, cited, text)
        found = [
            *_singled_out(read, tables, self.asked),
            *_in_tables(written, tables),
            *_of_another_row(read, tables, self.given, cited),
            *_of_another_value(read, tables, self.given),
        ]
        placed = {(each.start, each.said) for each in found}
        found += [
            each
            for each in _held_by_nothing(read, tables, self.given, self.comparisons, text)
            if (each.start, each.said) not in placed
        ]
        # Whether a figure is this row's is settled where the whole line is read back.
        doubted = {each.start for each in found}
        proved = {
            start for table in written for start in _proved(table, tables, doubted, self.asked)
        }
        return sorted(
            (d for d in found if d.kind not in FIGURES or d.start not in proved),
            key=lambda each: each.start,
        )

    def left_hanging(self, text: str, gone: Collection[tuple[int, int]]) -> list[tuple[int, int]]:
        """Where `text`, once its sentences `gone` are out of it, has others that tell the
        figures of the rows those named and name nothing themselves ("지난해에는 21위와
        34위였습니다"): said of nobody, they would be read as another's. They follow on the same
        line, up to the first that is none."""
        tables = [table for table in self.tables if table.rows]
        found: list[tuple[int, int]] = []
        rows: list[set[int]] = [set() for _ in tables]
        end = 0
        for unit in _read(text, tables):
            if "\n" in text[end : unit.start]:
                rows = [set() for _ in tables]
            where, end = (unit.start, unit.end), unit.end
            if where in gone:
                rows = [had | set(own) for had, own in zip(rows, unit.rows, strict=True)]
            elif self._tells_only(unit, tables, rows):
                found.append(where)
            else:
                rows = [set() for _ in tables]
        return found

    def _tells_only(self, unit: _Unit, tables: Sequence[Table], rows: Sequence[set[int]]) -> bool:
        """Whether a sentence that names nothing says figures and places of these `rows` and no
        other number, one of them at least neither small nor a count or a number told: those
        are said of anything."""
        if any(unit.names) or "|" in unit.said:
            return False
        among = list(zip(tables, rows, strict=True))
        return any(not n.small and not _known(n, tables, self.given) for n in unit.numbers) and all(
            any(
                table.holding(n) & own
                or (n.small and any(n.value in table.places(row) for row in own))
                for table, own in among
            )
            for n in unit.numbers
        )

    def worked_out(self, said: str, arithmetic: str) -> bool:
        """Whether `arithmetic`, in plain numbers the results or the rest hold, gives the
        number `said`."""
        number = next(iter(numbers(said)), None)
        value = worked(arithmetic)
        return (
            number is not None
            and value is not None
            and number.says(value)
            and all(
                n.value in {1, 100} or _borne(n, self.tables, self.given)
                for n in numbers(arithmetic)
            )
        )


# --- A row singled out -------------------------------------------------------------------


def _singled_out(read: list[_Unit], tables: Sequence[Table], asked: str) -> Iterator[Doubt]:
    """Rows named without a reason, by any table naming them."""
    found: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for t, table in enumerate(tables):
        rows = {row for unit in read for row in unit.rows[t]}
        missing = {row: _reason_missing(table, row, rows) for row in rows}
        listing = sum(1 for each in missing.values() if each == "chosen") > SINGLED_OUT
        for row, why in missing.items():
            own = [word for word, held in table.rows_of.items() if held == {row}]
            if listing or any(word in asked for word in own):
                why = ""
            found.setdefault(table.name(row), []).append((why, _standing(table, row)))
    for unit in read:
        for name in dict.fromkeys(
            table.name(row) for table, rows in zip(tables, unit.rows, strict=True) for row in rows
        ):
            why, facts = found[name][0]
            if all(each for each, _ in found[name]):
                kind: Kind = "tied" if why == "tied" else "chosen"
                yield Doubt(unit.start, unit.end, kind, name, facts)


def _reason_missing(table: Table, row: int, rows: set[int]) -> str:
    """ "" when the result shows a reason to name `row` with the `rows` named (module doc);
    "tied" when it stands first only with others left unnamed; else "chosen"."""
    count = len(table.rows)
    if len(rows) == count or rows.issuperset(range(row)) or rows.issuperset(range(row, count)):
        return ""
    if any(row in held and len(held) > 1 and held <= rows for held in table.rows_of.values()):
        return ""
    if any(
        len(marks) > 1
        and rows.issuperset(held[0] for held in marks)
        and any(row in held and rows.issuperset(held[: held.index(row)]) for held in marks)
        for marks in table.marked
    ):
        return ""
    if not table.whole:
        return "" if table.name(row) in table.first_and_last else "chosen"
    tied = False
    for column in table.values.values():
        mine = column.get(row)
        if mine is None:
            if rows.issuperset(set(range(count)) - set(column)):
                return ""
        elif len(set(column.values())) > 1 and (
            rows.issuperset(k for k, v in column.items() if v > mine)
            or rows.issuperset(k for k, v in column.items() if v < mine)
        ):
            if rows.issuperset(k for k, v in column.items() if v == mine):
                return ""
            tied = True
    if row in _turns(table):
        return ""
    return "tied" if tied else "chosen"


def _turns(table: Table) -> set[int]:
    """Of rows that are periods, those between which a figure rose or fell the most."""
    names = [table.name(k) for k in range(len(table.rows))]
    if len(names) < 3 or not all(_PERIOD.fullmatch(name) for name in names):
        return set()
    order = sorted(range(len(names)), key=names.__getitem__)
    found: set[int] = set()
    for column in table.values.values():
        steps = [
            (column[b] - column[a], a, b) for a, b in pairwise(order) if a in column and b in column
        ]
        if steps:
            found |= {*max(steps)[1:], *min(steps)[1:]}
    return found


def _standing(table: Table, row: int) -> dict[str, Any]:
    """Where a row stands in the columns of numbers, beside who stands first and last."""
    facts = {str(each["column"]): each for each in table.extremes}
    places = []
    for i, column in table.values.items():
        known = facts.get(str(table.columns[i])[:200])
        if row in column and known:
            above = sum(1 for v in column.values() if v > column[row])
            place = {"place": above + 1} if table.whole else {}
            places.append({**known, "value_here": table.rows[row][i], **place})
    missing = {} if table.whole else {"rows_missing": True}
    return {"row": table.name(row), "of": len(table.rows), **missing, "columns": places[:3]}


# --- A number said of a row or of a value ------------------------------------------------


def _citations(
    read: list[_Unit],
    tables: Sequence[Table],
    text: str,
    section_sources: tuple[frozenset[str], ...],
) -> dict[int, set[int]]:
    """The results each unit's section cites, none of them known to be empty."""
    cuts = [m.start() for m in re.finditer("\n\x1e\n", text)]
    if len(section_sources) != len(cuts) + 1 or not any(t.reference for t in tables):
        return {}
    sources = [{i for i, t in enumerate(tables) if t.reference in refs} for refs in section_sources]
    sections = {u.start: bisect_left(cuts, u.start) for u in read}
    return {start: sources[k] for start, k in sections.items() if section_sources[k]}


def _of_another_row(
    read: list[_Unit], tables: Sequence[Table], given: list[float], cited: dict[int, set[int]]
) -> Iterator[Doubt]:
    """A number said of a row that it does not hold: another's, or, beside its name alone,
    any."""
    for unit in read:
        if unit.headings or unit.said.lstrip().startswith("|"):
            continue
        if unit.verbatim or not unit.numbers or not any(unit.rows):
            continue
        present = [i for i, matched in enumerate(unit.rows) if matched]
        allowed = cited.get(unit.start)
        eligible = [i for i in present if allowed is None or i in allowed]
        if not eligible:
            # A mention alone may be a comparison. A named amount supported
            # exclusively by an uncited result needs review.
            for n in unit.numbers:
                if _alone(unit, present[0], n) and any(tables[i].holding(n) for i in present):
                    yield Doubt(unit.start, unit.end, "paired", _words(unit, n), {"candidates": []})
            continue
        # The result that names the most of what the words do, the first of those: read by one
        # that holds a single thing of the five named, every figure was said of that one.
        eligible.sort(key=lambda i: -len(unit.rows[i]))
        t = eligible[0]
        in_turn = {n for i in eligible for n in _in_turn(unit, i, tables[i])}
        each = _said_of_each(unit, eligible, tables)
        together = _summed_up(unit, [said for _, said, _ in each])
        for row, said, same in each:
            own = [n for n in said if any(r in table.holding(n) for table, r in same)]
            own += [n for n in said if n.small and any(n.value in k.places(r) for k, r in same)]
            wrong = [
                n
                for n in said
                if n not in own
                and not (own and n.small)
                and (any(table.holding(n) for table in tables) or _alone(unit, t, n))
                and (n.small or not _known(n, tables, given))
                and not _computed(n, [other for other in said if other is not n])
                and not _a_share(n, same)
                and n not in in_turn
                and n is not together
                and not _of_its_own(unit, n, same)
            ]
            yield from _paired(unit, tables, tables[t], row, wrong)


def _paired(
    unit: _Unit, tables: Sequence[Table], table: Table, row: int, wrong: list[Number]
) -> Iterator[Doubt]:
    for number in wrong:
        yield Doubt(
            unit.start,
            unit.end,
            "paired",
            _words(unit, number),
            {
                "of": dict(zip(table.columns, table.rows[row], strict=False)),
                "is_of": sorted(k.name(r) for k in tables for r in k.holding(number))[:3],
            },
        )


def _words(unit: _Unit, number: Number) -> str:
    return unit.said[number.start - unit.start : number.end - unit.start].strip()


def _said_of_each(
    unit: _Unit, among: Sequence[int], tables: Sequence[Table]
) -> list[tuple[int, list[Number], list[tuple[Table, int]]]]:
    """Each row named of the first of the tables `among`, the numbers said of it, and the rows
    of that thing in all of them: those of its name, and those the same words name. One result
    calls a case by whom it is of, another by its own number, and the words by that."""
    table = tables[among[0]]
    return [
        (
            row,
            said,
            [
                (tables[i], r)
                for i in among
                for r in unit.rows[i]
                if tables[i].name(r) == table.name(row) or words & _called(unit, i, tables[i], r)
            ],
        )
        for row, said in _said_of(unit, among[0], table)
        for words in [_called(unit, among[0], table, row)]
    ]


def _called(unit: _Unit, t: int, table: Table, row: int) -> set[tuple[int, int, str]]:
    """The words that name a row by a name no other row of its result has."""
    return {name for name in unit.names[t] if table.rows_of[name[2]] == {row}}


def _summed_up(unit: _Unit, said: Sequence[Sequence[Number]]) -> Number | None:
    """The last number of a line that says one of each of several rows, when it is what those
    come to ("A 34건, B 28건, 합계 62건"): it is of none of them alone."""
    if len(said) < 2 or not all(said) or len(said[-1]) < 2:
        return None
    last = said[-1][-1]
    first = [numbers[0].value for numbers in said]
    return last if last is unit.numbers[-1] and last.says(sum(first)) else None


def _said_of(unit: _Unit, t: int, table: Table) -> list[tuple[int, list[Number]]]:
    """Each row the words name with the numbers said of it: all of them of the only row
    named; of several, those after each name and before the next, when each has some, but for
    one written before every name in the same words (_before_each), which is of that name."""
    if len(unit.rows[t]) == 1:
        return [(unit.rows[t][0], unit.numbers)]
    first = _first_named(unit, t, table)
    ends = [*list(first.values())[1:], unit.end]
    said = [
        [n for n in unit.numbers if start < n.start < end]
        for start, end in zip(first.values(), ends, strict=True)
    ]
    if not all(said):
        return []
    if before := _before_each(unit, list(first.values())):
        said = [
            [own, *(n for n in each if n not in before)]
            for own, each in zip(before, said, strict=True)
        ]
    return list(zip(first, said, strict=True))


def _first_named(unit: _Unit, t: int, table: Table) -> dict[int, int]:
    """The rows named by a name of their own, in the order they are, and where each first is."""
    first: dict[int, int] = {}
    for start, _, name in unit.names[t]:
        if len(table.rows_of[name]) == 1:
            first.setdefault(next(iter(table.rows_of[name])), start)
    return first


# What an English place ends in is another one from place to place.
_ORDINAL = re.compile(r"^(?:st|nd|rd|th)\b")


def _before_each(unit: _Unit, names: Sequence[int]) -> list[Number]:
    """The number before each of the `names` (where they start), when every one has one and
    the words between the two are the same ("5위인 A와 8위인 B"); else none."""
    found, links = [], set()
    for since, start in pairwise([unit.start, *names]):
        ahead = [n for n in unit.numbers if since <= n.start < start]
        if not ahead:
            return []
        found.append(ahead[-1])
        links.add(_ORDINAL.sub("", unit.said[ahead[-1].end - unit.start : start - unit.start]))
    return found if len(links) == 1 and any(map(str.isalpha, links.pop())) else []


def _in_turn(unit: _Unit, t: int, table: Table) -> set[Number]:
    """The numbers said of several rows at once, one of each in the order the rows are named
    ("A와 B는 각각 21위와 34위"): after the last name, all of one column that nothing before it
    says of them. In another order they are another row's."""
    first = _first_named(unit, t, table)
    after = [n for n in unit.numbers if first and n.start > max(first.values())]
    before = [n for n in unit.numbers if n not in after]
    many = len(first)
    found: set[Number] = set()
    for column in table.values.values() if 1 < many <= len(after) else ():
        cells = [column[row] for row in first if row in column]
        if len(cells) < many or any(n.says(cell) for n in before for cell in cells):
            continue
        # Of two columns at once: "10과 3, 20과 4".
        for step in {1, len(after) // many} if len(after) % many == 0 else {1}:
            for at in range(len(after) - step * (many - 1)):
                each = after[at::step][:many]
                if all(n.says(cell) for n, cell in zip(each, cells, strict=True)):
                    found.update(each)
    return found


def _a_place(unit: _Unit, number: Number) -> bool:
    """Whether a number is written as a place is ("3위", "3rd", "#3")."""
    start, end = number.start - unit.start, number.end - unit.start
    around = [(0, 1), (0, 2), (0, 3), (1, 0), (3, 0), (4, 0)]
    found = [place(unit.said[max(0, start - a) : end + b]) for a, b in around]
    return any(each is not None and each.written.strip("1.") for each in found)


def _of_its_own(unit: _Unit, number: Number, rows: Sequence[tuple[Table, int]]) -> bool:
    """Whether one step of arithmetic over two cells of the row itself gives the number, said
    of it without them: how many times the one is the other, what part of it or what change
    from it, how far the two are apart. Two cells give a number of few digits by chance: a
    ratio is met to a twentieth, and a whole share and a rough gap are taken only beside one
    of the two. A gap that is nearly one of them is that one, miswritten."""
    if _a_place(unit, number):
        return False
    scaled = number.half * 2 > 1
    others = [n for n in unit.numbers if n is not number]
    a_ratio = not (
        number.percent
        or number.points
        or scaled
        or (number.whole and number.value <= 1)
        or _currency(unit, number)
        or _COUNTED.match(unit.said, number.end - unit.start)
    )
    for table, row in rows:
        cells = [
            (column[row], "%" in str(table.rows[row][i]))
            for i, column in table.values.items()
            if row in column
        ]
        for (a, a_share), (b, b_share) in combinations(cells, 2):
            if a_share != b_share:
                continue
            ways = [(x, y) for x, y in ((a, b), (b, a)) if y]
            if a_ratio and any(
                abs(x / y - number.value) <= min(number.half, 0.05) + 1e-9 for x, y in ways
            ):
                return True
            less, more = sorted((abs(a), abs(b)))
            if number.percent and not number.points and not a_share:
                given = [x / y * 100 - whole for x, y in ways for whole in (0, 100)]
                rough = number.whole
            elif a_share != (number.percent or number.points) or less * 10 < more:
                continue
            else:
                in_whole = a.is_integer() and b.is_integer()
                given = [a - b] if a_share or scaled or not number.whole or in_whole else []
                rough = (number.whole and not scaled) or number.half * 200 > more
            if any(map(number.says, given)) and (
                not rough or any(n.says(a) or n.says(b) for n in others)
            ):
                return True
    return False


def _alone(unit: _Unit, t: int, number: Number) -> bool:
    """Whether the words are a name and this number, with a unit at most."""
    spans = [(a, b) for a, b, _ in unit.names[t]] + [(n.start, n.end) for n in unit.numbers]
    rest = "".join(
        char
        for at, char in enumerate(unit.said, unit.start)
        if char.isalpha() and not any(a <= at < b for a, b in spans)
    )
    return len(unit.numbers) == 1 and number in unit.numbers and len(rest) <= A_UNIT


def _roles(unit: _Unit, tables: Sequence[Table]) -> dict[Number, set[tuple[int, int]]]:
    """Explicit numeric headings, including short forms and pairs like 'Cost (position)'.
    An unrecognised heading leaves the usual check against the row's unused cells."""
    if not unit.headings:
        return {}
    if len(unit.headings) != len(_cells(unit.said)):
        # No reliable column alignment. Require review instead of pooling the cells.
        return {n: set() for n in unit.numbers}
    labels = {
        (t, i): folded(name)
        for t, table in enumerate(tables)
        for i, name in enumerate(table.columns)
    }
    by_cell: dict[int, list[Number]] = {}
    for n in unit.numbers:
        by_cell.setdefault(_cell_at(unit, n), []).append(n)
    roles = {}
    for cell, figures in by_cell.items():
        heading = folded(unit.headings[cell])
        pair = re.fullmatch(r"(.+?)\s*\(([^()]+)\)", heading)
        if len(figures) == 2 and pair:
            heading, second = pair.groups()
            related = {
                key
                for key, label in labels.items()
                if label.startswith(f"{heading} ") and label.endswith(f" {second}")
            }
            if related:
                roles[figures[1]] = related
        direct = {
            key
            for key, label in labels.items()
            if label == heading or label.endswith(f"({heading})")
        }
        if direct:
            for number in figures[:1] if pair else figures:
                roles[number] = direct
    return roles


def _cell_at(unit: _Unit, number: Number) -> int:
    """Which cell of its line a number stands in."""
    first = int(unit.said.lstrip().startswith("|"))
    return len(_PIPE.findall(unit.said, 0, number.start - unit.start)) - first


def _around(unit: _Unit, number: Number) -> tuple[str, bool]:
    """What a number is written with in its cell, and whether it is the cell's only thing: a
    name of the results' may stand beside it, or another number."""
    pipes = [unit.start + m.start() for m in _PIPE.finditer(unit.said)]
    start = max((at + 1 for at in pipes if at < number.start), default=unit.start)
    end = min((at for at in pipes if at >= number.end), default=unit.end)
    beside = [(a, b) for each in unit.names for a, b, _ in each if start <= a and b <= end]
    beside += [(n.start, n.end) for n in unit.numbers if n is not number and start <= n.start < end]
    left = max((b for _, b in beside if b <= number.start), default=start)
    right = min((a for a, _ in beside if a >= number.end), default=end)
    return unit.said[left - unit.start : right - unit.start].strip(" \t*`()[]"), not beside


def _in_its_place(unit: _Unit, number: Number, row: int) -> bool:
    """Whether a number is the row's place in the order given: written as one is, where the
    heading says that places are. A figure nobody gave may run 1, 2, 3 as well ("1%", or 1
    under 할인율). Beside a name or a figure, what the heading has in brackets says what it is."""
    written, alone = _around(unit, number)
    heading = unit.headings[_cell_at(unit, number)] if unit.headings else ""
    if not alone:
        heading = next(iter(re.findall(r"[(\uff08]([^()\uff08\uff09]+)[)\uff09]$", heading)), "")
    said, dated = place(written), _DATES.fullmatch(folded(heading))
    return said is not None and said.number == row + 1 and bool(dated or says_places(heading))


class _RowCheck(NamedTuple):
    source: int
    row: int
    missing: int
    wrong: list[Number]

    @property
    def matches(self) -> bool:
        return not self.missing and not self.wrong


# In a cell an arrow or a dash can carry the sign. Only parentheses
# enclosing the amount itself, not the rank beside it, are accounting notation.
_DOWN = re.compile(r"[\u2012\u2013\u25bc\u25bd\u2193\uff0d][\s$`*¥₩€£]*$")


def _cell_direction(unit: _Unit, n: Number) -> int:
    start, end = n.start - unit.start, n.end - unit.start
    if _NEGATIVE.search(unit.said, 0, start) or _DOWN.search(unit.said, 0, start):
        return -1
    prefix = unit.said[:start].rsplit("|", 1)[-1].strip(" *`")
    tail = unit.said[end:].split("|", 1)[0].strip(" *`")
    if prefix.rstrip(" $¥₩€£") == "(" and tail == ")":
        return -1
    # A suffix alone does not establish the sign of an unsigned percentage.
    # If its row is negative, the writer has to justify the wording in review.
    return 1


def _row_checks(unit: _Unit, tables: Sequence[Table]) -> list[_RowCheck]:
    """Each candidate must account for all names and values in this row."""
    cells = _cells(unit.said)
    names = {name for each in unit.names for *_, name in each if name in cells}
    roles = _roles(unit, tables)
    directions = {n: _cell_direction(unit, n) for n in unit.numbers}

    def matches_value(n: Number, value: float) -> bool:
        return n.says(value) and (not n.value or (directions[n] < 0) == (value < 0))

    def check(t: int, row: int) -> tuple[int, list[Number]]:
        table = tables[t]
        missing = sum(row not in table.rows_of.get(name, ()) for name in names)
        missing += sum(not any(source == t for source, _ in keys) for keys in roles.values())
        for heading, name in zip(unit.headings, cells, strict=False):
            if name in names:
                indices = [
                    i for i, column in enumerate(table.columns) if folded(column) == folded(heading)
                ]
                if indices and not any(
                    row in table.words.get(name, {}).get(i, ()) for i in indices
                ):
                    missing += 1
        available = {i: col[row] for i, col in table.values.items() if row in col}
        first = True  # no place read in this line yet
        wrong = []
        # Reserve the cells a heading names before matching figures without a heading, and
        # those before a place: it may be the same number.
        placed = {n for n in unit.numbers if n not in roles and _in_its_place(unit, n, row)}
        for n in sorted(unit.numbers, key=lambda n: (n not in roles, n in placed, n.half)):
            matches = (
                i
                for i, value in available.items()
                if (n not in roles or (t, i) in roles[n]) and matches_value(n, value)
            )
            if (column := next(matches, None)) is not None:
                del available[column]
            elif first and n in placed:
                first = False
            else:
                wrong.append(n)
        return missing, wrong

    return [_RowCheck(t, row, *check(t, row)) for t, rows in enumerate(unit.rows) for row in rows]


def _caption_phrases(caption: str) -> list[str]:
    return [
        caption,
        *re.findall(r"[(\uff08]([^()\uff08\uff09]+)[)\uff09]", caption),
        re.split(r"[:\uff1a]", caption)[-1].strip(),
    ]


def _caption_sources(caption: str, tables: Sequence[Table]) -> set[int]:
    """A heading can narrow a section which cites several results. Resolve
    numbered headings without treating their list number as a data condition."""
    for phrase in dict.fromkeys(_caption_phrases(caption)):
        found = {i for i, t in enumerate(tables) if t.question and scope_in(phrase, t.question)}
        if found and len(found) < len(tables):
            return found
    return set()


def _beside(unit: _Unit, tables: Sequence[Table], cited: set[int]) -> bool:
    """A common text key and exactly two measures, each with an independent source.
    Both key columns and both cell roles have to be unambiguous. An ambiguous
    heading or duplicate key leaves the entire row to the usual review."""
    if len(unit.headings) != 3 or len(unit.numbers) != 2:
        return False
    left, right = unit.numbers
    if [_cell_at(unit, n) for n in (left, right)] != [1, 2]:
        return False
    cells = _cells(unit.said)
    if len(cells) != 3:
        return False
    key = cells[0]
    eligible = [
        t
        for i, t in enumerate(tables)
        if (not cited or i in cited)
        and len(t.columns) == 2
        and 1 in t.values
        and folded(t.columns[0]) == folded(unit.headings[0])
    ]
    if len(eligible) != 2 or any(len(t.words.get(key, {}).get(0, ())) != 1 for t in eligible):
        return False
    labels = [folded(t.columns[1]) for t in eligible]
    headings = [folded(h) for h in unit.headings[1:]]
    scopes = [h.removesuffix(" " + labels[0]) for h in headings]
    # An elliptical follow-up may repeat only the bound. The part left out must
    # be common to both labels and stated by the other source.
    anchors = [scope_words(scope) for scope in scopes]
    shared = 0
    for x, y in zip(*anchors, strict=False):
        if x != y or not x.isalpha():
            break
        shared += 1
    used = set()
    for side, n in enumerate((left, right)):
        title = headings[side]
        if labels[0] != labels[1]:
            options = [i for i, label in enumerate(labels) if title == label]
        else:
            options = [i for i, t in enumerate(eligible) if scope_in(scopes[side], t.question)]
            rest = anchors[side][shared:]
            if not options and shared and rest and rest[0].isdigit():
                options = [
                    i
                    for i, t in enumerate(eligible)
                    if scope_in(scopes[1 - side], eligible[1 - i].question)
                    and scope_in(" ".join(rest), t.question)
                ]
        if len(options) != 1 or options[0] in used:
            return False
        used.add(options[0])
        source = eligible[options[0]]
        idx = next(iter(source.words[key][0]))
        value = source.values[1].get(idx)
        # Unlike prose, a mapped cell cannot use the unscaled digits of a
        # quantity or introduce a percentage unit absent from the source.
        amount, tolerance = n.readings[0]
        percent = "%" in str(source.rows[idx][1]) or "%" in source.columns[1]
        if (
            value is None
            or (n.percent and not n.points) != percent
            or abs(abs(value) - amount) > tolerance
            or (n.value and _cell_direction(unit, n) != (-1 if value < 0 else 1))
        ):
            return False
    return True


def _candidates(checks: Sequence[_RowCheck], tables: Sequence[Table]) -> dict[str, Any]:
    candidates = []
    for check in checks[:4]:
        table = tables[check.source]
        candidates.append(
            {
                "question": table.question[:300],
                "row": dict(zip(table.columns, table.rows[check.row], strict=False)),
            }
        )
    return {"candidates": candidates}


def _complete_copy(table: Table, headings: tuple[str, ...], block: Sequence[_Unit]) -> bool:
    """A single citation settles the rows only for a complete, unchanged table.
    Allow thousands separators only in numeric columns."""
    if (
        not table.whole
        or not table.question
        or headings != tuple(table.columns)
        or len(block) != len(table.rows) + 1
        or not table_rule(block[0].said)
    ):
        return False
    for line, row in zip(block[1:], table.rows, strict=True):
        cells = _cells(line.said)
        if len(cells) != len(headings) or len(row) != len(cells):
            return False
        for i, (cell, value) in enumerate(zip(cells, row, strict=True)):
            if value is not None and cell == str(value).strip():
                continue
            if (
                i not in table.values
                or not re.fullmatch(r"[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?", cell)
                or cell.replace(",", "") != str(value)
            ):
                return False
    return True


def _without_ordinal(caption: str, tables: Sequence[Table]) -> str:
    for separator in (") ", " - ", " \u2013 ", " \u2014 "):
        prefix, sep, rest = caption.partition(separator)
        parts = prefix.split()
        if (
            sep
            and parts
            and parts[-1].isdecimal()
            and 1 <= int(parts[-1]) <= len(tables)
            and all(p.isalpha() for p in parts[:-1])
        ):
            return rest
    return caption


def _opposed_caption(caption: str, source: int, tables: Sequence[Table]) -> bool:
    """Test only explicit conditions. A list number never selects a source."""
    rest = _without_ordinal(caption, tables)
    if rest != caption:
        caption = rest
        named = _caption_sources(caption, tables)
        if named:
            return source not in named
    # Change just one explicit inequality, keeping the field and signed
    # bound fixed. Neither translate comparison words nor guess among filters.
    question = tables[source].question.replace("≤", "<=").replace("≥", ">=")
    operators = {"<", ">", "<=", ">="}
    expected = [w for w in scope_words(question) if w in operators]
    if len(expected) != 1:
        return False
    for phrase in _caption_phrases(caption):
        label = scope_words(phrase.replace("≤", "<=").replace("≥", ">="))
        comparisons = [i for i, word in enumerate(label) if word in operators]
        if len(comparisons) != 1:
            continue
        at = comparisons[0]
        if not at or not label[at - 1].isalpha() or label[at] == expected[0]:
            continue
        bound = at + 1
        if bound < len(label) and label[bound] in {"+", "-"}:
            bound += 1
        if bound < len(label) and label[bound][0].isdecimal():
            label[at] = expected[0]
            if scope_in(" ".join(label), question):
                return True
    return False


@dataclass(frozen=True)
class _WrittenTable:
    """A Markdown table of the words, checked as a unit: never by a new source for each
    cell."""

    title: _Unit | None
    caption: str
    over: tuple[str, ...]  # the headings farther above (_over)
    headings: tuple[str, ...]
    units: list[_Unit]
    lines: list[_Unit]  # those saying a number of a row
    cited: set[int]
    known: bool  # whether its section cites anything
    named: set[int]  # the results its caption says word for word
    copied: bool
    uncertain: bool

    @property
    def allowed(self) -> set[int]:
        return self.named & self.cited if self.named and self.cited else self.named or self.cited

    @property
    def uncited(self) -> bool:
        """Its section cites something else than these results."""
        return self.known and not self.cited


def _written(
    read: list[_Unit], tables: Sequence[Table], citations: dict[int, set[int]], text: str
) -> list[_WrittenTable]:
    title: _Unit | None = None
    top = 0  # where the header of the next table stands
    found = []
    for headings, block in groupby(read, key=lambda u: u.headings):
        units_in_block = list(block)
        if not headings:
            top = units_in_block[-1].start
            # The non-table line immediately before a Markdown header may
            # identify the scope by a literal condition in the original ask.
            title = None
            if len(units_in_block) > 1 and "|" in units_in_block[-1].said:
                line, header = units_in_block[-2:]
                if (
                    "|" not in line.said
                    and len(line.said) <= 240
                    and "\x1e" not in text[line.end : header.start]
                ):
                    title = line
        lines = [
            u
            for u in units_in_block
            if (headings or u.said.lstrip().startswith("|")) and u.numbers and any(u.rows)
        ]
        if not lines:
            continue
        above = title if headings else None
        caption = folded(above.said.strip("*# ")) if above else ""
        named = _caption_sources(caption, tables)
        cited = citations.get(lines[0].start, set())
        copied = bool(
            caption
            and len(cited) == 1
            and _complete_copy(tables[next(iter(cited))], headings, units_in_block)
        )
        literal = set(re.findall(r"\d+(?:\.\d+)?", caption))
        # A number also occurs in captions about the length of a result,
        # or in a sentence explaining two totals. Only a competing table
        # with the same columns can supply the wrong version of these rows.
        sources = {i for u in lines for i, matches in enumerate(u.rows) if matches}
        uncertain = bool(
            not named
            and not copied
            and literal
            and any(
                tables[i].columns == other.columns
                and i != j
                and literal.intersection(
                    scope_words(tables[i].question) + scope_words(other.question)
                )
                for i in sources
                for j, other in enumerate(tables)
            )
        )
        found.append(
            _WrittenTable(
                above,
                caption,
                _over(text[text.rfind("\x1e", 0, top) + 1 : top]) if headings else (),
                headings,
                units_in_block,
                lines,
                cited,
                lines[0].start in citations,
                named,
                copied,
                uncertain,
            )
        )
    return found


def _over(before: str) -> tuple[str, ...]:
    """The headings a table stands under, but for the line right above it: each ranks higher
    than the ones below it. `before`: its section, up to its header."""
    lines = [line for line in before.split("\n") if line.strip()]
    found: list[str] = []
    for line in reversed(lines):
        if _rank(line) < _rank(found[-1] if found else lines[-1]):
            found.append(line)
    return tuple(found)


def _rank(line: str) -> int:
    """How high a line stands as a heading: by its marks, next a line in bold, last any."""
    if marks := re.match(r"\s*(#{1,6})\s", line):
        return len(marks[1])
    return 7 if re.fullmatch(r"\s*\*\*[^*]+\*\*:?\s*", line) else 8


def _source(
    written: _WrittenTable, tables: Sequence[Table], shown: int, asked: str
) -> Heading | None:
    """The one result a table is of: the one its section or its caption leaves, and where
    the caption could be another's too, the one it says itself."""
    if written.uncertain or (written.named and re.search(r"\d", written.caption)):
        said = heading_of(written.caption, tables, shown)
        return said if said and said.source in (written.cited or {said.source}) else None
    only = written.allowed or set(range(len(tables)))
    if len(only) != 1:
        return None
    [source] = only
    counted = rows_said(written.caption, written.headings, tables[source], tables, shown, asked)
    return None if counted is None else Heading(source, counted)


def _proved(
    written: _WrittenTable, tables: Sequence[Table], doubted: set[int], asked: str
) -> set[int]:
    """Where the lines stand that are read back whole from the result the table is of. Rows
    it does not show have to be told of, or it would be taken for all of them."""
    lines = written.units[1:]
    if (
        written.uncited
        or not table_rule(written.units[0].said)
        or not doubted.intersection(u.start for u in lines)
        or not (of := _source(written, tables, sum(any(u.rows) for u in lines), asked))
        or any(of_others(each, tables[of.source], tables, asked) for each in written.over)
        or _of_other_rows(written, of.source, tables[of.source])
    ):
        return set()
    cells = [_cells(u.said) for u in lines]
    back = read_back(tables[of.source], written.headings, cells, written.caption, of.counted)
    return {lines[n].start for n in back.lines} if back.told else set()


def _of_other_rows(written: _WrittenTable, source: int, table: Table) -> bool:
    """Whether a heading above the lines says what the result holds and none of their rows
    has, another region's name over a region's; or, where rows are left out, what several rows
    have and not all of these."""
    shown = {row for unit in written.lines for row in unit.rows[source]}
    for heading in (*([written.title.said] if written.title else []), *written.over):
        held = [table.rows_of[name] for *_, name in named(heading, table.words)]
        others = shown.difference(*held)
        a_part = len(shown) < len(table.rows) and any(len(rows) > 1 for rows in held)
        if held and others and (a_part or others == shown):
            return True
    return False


def _in_tables(found: list[_WrittenTable], tables: Sequence[Table]) -> Iterator[Doubt]:
    """A number a table's line gives a row that it does not hold in the result the table is
    of; every number of a line, when no result is said to be the one."""
    for written in found:
        title, headings, lines = written.title, written.headings, written.lines
        cited, named, allowed = written.cited, written.named, written.allowed
        # A contradictory heading on an exact copy needs correction itself.
        # Reviewing each of the correct rows cannot repair that heading.
        if title and written.copied:
            source = next(iter(cited))
            table = tables[source]
            if (named and not allowed) or (
                not named and _opposed_caption(written.caption, source, tables)
            ):
                facts = {"candidates": [{"question": table.question[:300]}]}
                yield Doubt(title.start, title.end, "paired", title.said, facts)
                allowed = cited
        conflict = written.uncertain or written.uncited or bool(named and cited and not allowed)
        rows = [
            (u, _row_checks(u, tables))
            for u in lines
            if not u.verbatim or cited or named or conflict
        ]
        if not rows:
            continue
        if not conflict and len(tables) > 1 and len(allowed) != 1 and len(lines) > 1 and headings:
            # With no unique citation, require a single source that explains
            # every row. A lone ambiguous row still needs review.
            shared = set.intersection(
                *({c.source for c in checks if c.matches} for _, checks in rows)
            )
            if allowed:
                shared &= allowed
            if len(shared) == 1:
                origin = next(iter(shared))
                seen = {
                    c.row for _, checks in rows for c in checks if c.source == origin and c.matches
                }
                if len(seen) > 1:
                    allowed = shared
        for unit, choices in rows:
            if not conflict and len(tables) > 1 and _beside(unit, tables, allowed):
                continue
            # If the row was copied from another visible result, a missing
            # citation can look exactly like a wrong amount. Never present a
            # single competing amount as the correction in that case.
            if (
                len(tables) > 1
                and (allowed or conflict)
                and not written.uncited
                and any(c.matches for c in choices)
                and (conflict or not any(c.source in allowed and c.matches for c in choices))
            ):
                applicable = named | cited | allowed
                alternatives = [
                    c for c in choices if not c.missing and (c.matches or c.source in applicable)
                ]
                for n in unit.numbers:
                    yield Doubt(
                        unit.start,
                        unit.end,
                        "paired",
                        _words(unit, n),
                        _candidates(alternatives, tables),
                    )
                continue
            if conflict:
                choices = []
            elif allowed:
                choices = [c for c in choices if c.source in allowed]
            if unit.verbatim and choices:
                continue
            if not choices:
                # A row found only in an uncited table cannot support this section.
                for number in unit.numbers:
                    yield Doubt(
                        unit.start, unit.end, "paired", _words(unit, number), {"candidates": []}
                    )
                continue
            best = min(
                choices,
                key=lambda c: (
                    c.missing,
                    len(c.wrong),
                    tuple(tables[c.source].columns),
                    str(tables[c.source].rows[c.row]),
                ),
            )
            comparable = [c for c in choices if not c.missing]
            if (
                len(comparable) > 1
                and any(c.wrong for c in comparable)
                and (best.wrong or len(_roles(unit, tables)) == len(unit.numbers))
            ):
                # There is no single established correction. Show the competing
                # rows in scope together, never call one of them authoritative.
                for n in unit.numbers:
                    if any(n in c.wrong for c in comparable):
                        yield Doubt(
                            unit.start,
                            unit.end,
                            "paired",
                            _words(unit, n),
                            _candidates(comparable, tables),
                        )
                continue
            wrong = best.wrong or (unit.numbers if best.missing else [])
            yield from _paired(unit, tables, tables[best.source], best.row, wrong)


def _a_share(number: Number, rows: Sequence[tuple[Table, int]]) -> bool:
    """Whether it is what part of a whole column these rows hold."""
    return number.percent and any(
        total and number.says(column[row] / total * 100)
        for table, row in rows
        if table.whole
        for column in table.values.values()
        if row in column and (total := sum(column.values()))
    )


def _of_another_value(
    read: list[_Unit], tables: Sequence[Table], given: list[float]
) -> Iterator[Doubt]:
    """A count said of a value ("41 above the average") that is another value's."""
    for unit in read:
        if any(unit.rows):
            continue
        for t, table in enumerate(tables):
            for facts in table.counts:
                counts = facts["counts"]
                wanted = [
                    counts[name]
                    for name in dict.fromkeys(name for *_, name in unit.names[t])
                    if name in counts
                ]
                said = [
                    n
                    for n in unit.numbers
                    if n.whole
                    and not n.percent
                    and n.value in counts.values()
                    and not n.among(given)
                ]
                stated = [n.value for n in said]
                if (
                    wanted
                    and len(stated) == len(wanted)
                    and stated != wanted
                    and (len(wanted) == 1 or sorted(wanted) == sorted(stated))
                ):
                    yield Doubt(
                        unit.start,
                        unit.end,
                        "counted",
                        _words(unit, said[0]),
                        {"column": facts["column"], "rows_by_value": counts},
                    )


# --- A number nothing holds ---------------------------------------------------------------


def _plain_amount(unit: _Unit, number: Number) -> Decimal | None:
    value = _words(unit, number).replace(",", "")
    if number.percent or not re.fullmatch(r"\d{1,39}(?:\.\d{1,38})?", value):
        return None
    prefix = unit.said[: number.start - unit.start]
    if _NEGATIVE.search(prefix):
        value = "-" + value
    return Decimal(value)


# What is counted or measured, right after a number: that is no ratio, and no difference of two
# amounts of money.
_COUNTED = re.compile(
    r"\s*(?:[건件]|(?:kg|km|lb|m|g|tons?|records?|units?|cases?)(?![A-Za-z]))", re.IGNORECASE
)
_IN_A_UNIT = re.compile(rf"[A-Za-z]|\s*[%\uff05]|{_COUNTED.pattern}", re.IGNORECASE)


def _in_reach(read: list[_Unit], at: int, text: str) -> list[list[_Unit]]:
    """The lines just before one and just after it, three at most of each: one that explains
    may separate two figures from what is worked out of them. Never past a composed answer's
    section, a Markdown table or a line that names a row, whose figures are its own."""

    def apart(line: _Unit) -> bool:
        between = text[min(line.start, read[at].start) : max(line.end, read[at].end)]
        return "|" in line.said or any(line.rows) or "\x1e" in between

    before = list(takewhile(lambda line: not apart(line), reversed(read[max(0, at - 3) : at])))
    return [before[::-1], list(takewhile(lambda line: not apart(line), read[at + 1 : at + 4]))]


def _numbers_of(lines: Sequence[_Unit]) -> list[tuple[_Unit, Number]]:
    return [(line, n) for line in lines for n in line.numbers]


def _amounts_to(unit: _Unit, number: Number, amount: Decimal) -> bool:
    """Whether a number is this amount: every digit of one written out, and of one written
    with its scale ("3,120만") those it has. The sign is said."""
    if number.percent or number.half * 2 <= 1:
        return _plain_amount(unit, number) == amount
    below = _NEGATIVE.search(unit.said[: number.start - unit.start]) is not None
    return below == (amount < 0) and abs(abs(float(amount)) - number.value) <= number.half


def _difference_in_context(
    read: list[_Unit], at: int, number: Number, pairs: Sequence[Difference], text: str
) -> bool:
    """Only subtraction over the exact two displayed operands can span lines.
    Do not extend ordinary arithmetic to numbers in other sentences or tables."""
    unit = read[at]
    if not pairs or "|" in unit.said or any(unit.rows):
        return False
    if not _currency(unit, number) and _IN_A_UNIT.match(unit.said, number.end - unit.start):
        return False
    for pair in pairs:
        orders = {
            (pair.base, pair.alternative): pair.amount,
            (pair.alternative, pair.base): pair.amount.copy_negate(),
        }
        if not any(_amounts_to(unit, number, each) for each in orders.values()):
            continue
        for near in _in_reach(read, at, text):
            shown: list[Decimal] = []
            currencies = {_currency(unit, number)}
            for line, n in _numbers_of(near):
                said = [v for v in (pair.base, pair.alternative) if _amounts_to(line, n, v)]
                if len(said) == 1:
                    shown += said
                    currencies.add(_currency(line, n))
            given = orders.get((shown[0], shown[1])) if len(shown) == 2 else None
            if (
                given is not None
                and len(currencies - {None}) <= 1
                and _amounts_to(unit, number, given)
            ):
                return True
    return False


def _change_in_context(
    read: list[_Unit], at: int, number: Number, tables: Sequence[Table], text: str
) -> bool:
    """Whether a share or a ratio is of two cells of one row, both said within reach of it:
    what the one said second is of the first, or by how much it changed from it. The other way
    round is another figure: a rise of 25% from the one is a fall of 20% from the other."""
    unit = read[at]
    a_ratio = not number.whole and number.half * 2 < 1 and not number.points
    if "|" in unit.said or any(unit.rows) or not (number.percent or a_ratio):
        return False
    if not number.percent and (
        _currency(unit, number) or _COUNTED.match(unit.said, number.end - unit.start)
    ):
        return False
    before, after = _in_reach(read, at, text)
    for near in (
        [each for each in _numbers_of([*before, unit]) if each[1].start < number.start],
        [each for each in _numbers_of([unit, *after]) if each[1].start > number.start],
    ):
        for (one, a), (other, b) in combinations(near, 2):
            if a.percent or b.percent or len({_currency(one, a), _currency(other, b)} - {None}) > 1:
                continue
            for table in tables:
                if len(table.rows) > 1 and (a.small or b.small):
                    continue
                for row in table.holding(a) & table.holding(b):
                    cells = {i: column[row] for i, column in table.values.items() if row in column}
                    for i, k in permutations(cells, 2):
                        if not (cells[i] and a.says(cells[i]) and b.says(cells[k])):
                            continue
                        times = cells[k] / cells[i]
                        given = [times * 100, times * 100 - 100] if number.percent else [times]
                        if any(map(number.says, given)):
                            return True
    return False


# Only explicit, attached monetary units. Never assume an exchange rate between them.
_CURRENCY = re.compile(rf"\s*({'|'.join(mark for mark in MONEY if mark.isalpha())})(?![a-zA-Z])")


def _currency(unit: _Unit, number: Number) -> str | None:
    suffix = _CURRENCY.match(unit.said, number.end - unit.start)
    return next(iter(MONEY[suffix[1]])) if suffix else None


def _compatible(number: Number, near: list[Number], currencies: dict[int, str]) -> list[Number]:
    """A second currency in a sentence need not concern this particular calculation."""
    if not currencies:
        return near
    if code := currencies.get(number.start):
        return [n for n in near if currencies.get(n.start, code) == code]
    return near if len(set(currencies.values())) <= 1 else []


def _wrong_subtraction(unit: _Unit, number: Number) -> bool:
    """An explicit plain-decimal equality has an order and a sign."""
    if number.percent or len(unit.numbers) != 3 or "=" not in unit.said:
        return False
    i = unit.numbers.index(number)
    if i < 2:
        return False
    a, b = unit.numbers[i - 2 : i]
    if unit.said[a.end - unit.start : b.start - unit.start].strip() not in (
        "-",
        "\u2212",
    ) or unit.said[b.end - unit.start : number.start - unit.start].strip() not in (
        "=",
        "=-",
        "= -",
        "=\u2212",
        "= \u2212",
    ):
        return False
    x, y, z = (_plain_amount(unit, n) for n in (a, b, number))
    if x is None or y is None or z is None:
        return False
    # The minus before b is the binary operator.
    with localcontext() as context:
        context.prec = 80
        return abs(x - y.copy_abs() - z) > Decimal("0.5") * Decimal(1).scaleb(
            int(z.as_tuple().exponent)
        )


def _held_by_nothing(
    read: list[_Unit],
    tables: Sequence[Table],
    given: list[float],
    pairs: Sequence[Difference],
    text: str,
) -> Iterator[Doubt]:
    """A number no result, no count and nothing told bears, nor one step of arithmetic over
    those said with it: in the same words or those just before and after them."""
    named_rows = [
        float(len({row for unit in read for row in unit.rows[t]})) for t in range(len(tables))
    ]
    counts = [
        Number(start=0, end=0, value=n, half=0.5, plain=n) for table in tables for n in table.totals
    ]
    borne = [[n for n in unit.numbers if _borne(n, tables, given)] for unit in read]
    worked = _worked_out(read, borne, tables)
    for at, unit in enumerate(read):
        if unit.verbatim:
            continue
        currencies = {
            n.start: code
            for line in read[max(0, at - 1) : at + 2]
            for n in line.numbers
            if (code := _currency(line, n))
        }
        near = [n for each in borne[max(0, at - 1) : at + 2] for n in each]
        rows = [(table, r) for table, each in zip(tables, unit.rows, strict=True) for r in each]
        # Of a line that names its row _in_tables has asked already.
        nobodys = frozenset() if rows else unit.nobodys
        present = [i for i, each in enumerate(unit.rows) if each]
        said_of = _said_of_each(unit, present, tables) if present else []
        for number in unit.numbers:
            known = not _wrong_subtraction(unit, number) and (
                number.small
                or number in borne[at]
                or _a_year(unit, number)
                or any(number.says(n) for n in named_rows)
                or _computed(number, _compatible(number, near, currencies))
                or _difference_in_context(read, at, number, pairs, text)
                or _change_in_context(read, at, number, tables, text)
                or any(number in n and _of_its_own(unit, number, same) for _, n, same in said_of)
                or (number.percent and (_computed(number, counts) or _a_share(number, rows)))
            )
            if known and nobodys and _cell_at(unit, number) in nobodys:
                known = (
                    number.start in worked
                    or _a_year(unit, number)
                    or _comes_to(unit, number, tables)
                )
            if not known:
                words = _words(unit, number)
                yield Doubt(unit.start, unit.end, "unfounded", words, {"number": words})


def _worked_out(read: list[_Unit], borne: list[list[Number]], tables: Sequence[Table]) -> set[int]:
    """Where the numbers stand, of columns nobody has, that arithmetic gives in one way for
    their whole column, or for five in six of it: from the same two cells of the line and
    those beside it, as a share of a column's sum, a sum of the line's own, or one that grows
    downwards. A few small numbers give another by chance, and most of a short column too."""
    totals = [sum(column.values()) for t in tables if t.whole for column in t.values.values()]
    columns: dict[tuple[int, int], list[tuple[int, Number]]] = {}
    for at, unit in enumerate(read):
        for n in unit.numbers if unit.nobodys else ():
            if (cell := _cell_at(unit, n)) in unit.nobodys:
                columns.setdefault((unit.top, cell), []).append((at, n))
    found: set[int] = set()
    for (_, cell), numbers_of in columns.items():
        if all(any(read[at].rows) for at, _ in numbers_of):
            continue
        ways: dict[Any, set[int]] = {}
        for at, n in numbers_of:
            near = {
                (k - at, _cell_at(read[k], m)): m
                for k in range(at - 1, min(at + 2, len(read)))
                for m in borne[k]
                if _cell_at(read[k], m) not in read[k].nobodys
            }
            own = [(where, m) for where, m in near.items() if not where[0]]
            above = sum(m.value for m in read[at - 1].numbers if _cell_at(read[at - 1], m) == cell)
            said = [pair for pair in combinations(near, 2) if _computed(n, [near[k] for k in pair])]
            said += [("down", where) for where, m in own if n.says(above + m.value)]
            said += [
                ("share", where, k)
                for where, m in own
                for k, total in enumerate(totals)
                if total and n.says(m.value / total * 100)
            ]
            said += [
                ("across", i, k)
                for i, k in combinations(range(len(own)), 2)
                if n.says(sum(m.value for _, m in own[i : k + 1]))
            ]
            for way in said:
                ways.setdefault(way, set()).add(n.start)
        found |= {n for each in ways.values() if len(each) * 6 >= len(numbers_of) * 5 for n in each}
    return found


def _known(number: Number, tables: Sequence[Table], given: list[float]) -> bool:
    """Whether it is a count the results bear or a number its writer was told."""
    return any(number.value in table.totals for table in tables) or number.among(given)


def _borne(number: Number, tables: Sequence[Table], given: list[float]) -> bool:
    """Whether it is known, a cell of a result, or a column's sum or average."""
    return _known(number, tables, given) or any(
        table.holding(number) or number.among(table.summed) for table in tables
    )


def _a_year(unit: _Unit, number: Number) -> bool:
    return 1900 <= number.value < 2100 and _words(unit, number).isdigit()


def _computed(number: Number, said: Sequence[Number]) -> bool:
    """Whether one step of arithmetic over the figures `said` gives this one: one's share
    of another or change from it, a ratio; two of a kind added or subtracted, or a run of
    them summed (whole numbers give whole ones)."""
    for a in said:
        for b in said:
            if a is b or not b.value:
                continue
            if number.percent and not (a.percent or b.percent):
                share = a.value / b.value * 100
                if number.says(share) or number.says(share - 100):
                    return True
            elif not number.whole and number.says(a.value / b.value):
                return True
    # Two percentages are so many points apart, said with the sign or without it, and often to
    # the whole point: 73.3% and 50% are 23.3%p, 23.3 points or 23 points apart.
    alike = [
        n
        for n in said
        if (n.percent == number.percent and (n.whole or not number.whole))
        or (n.percent and number.points)
    ]
    for start, first in enumerate(alike):
        if any(number.says(first.value - n.value) for n in alike if n is not first):
            return True
        total = first.value
        for n in alike[start + 1 : start + 20]:
            total += n.value
            if number.says(total):
                return True
    return False
