"""What a spec says of the rows beside a document's calculation it refers to by id
(query/held.py, kind measures), read against what the calculation says of them itself,
before the code writes the calculation in the reference's place (plan/held.placed).

A calculation may count its figures on rows of their own ("the rework rate": the repairs
reworked, over the repairs). What is said beside it is then one of two things, told apart by
the rows it keeps, never by how it is written:

- the calculation's own condition said again ("rework" of "the rework rate"). Held to every
  figure it would leave the reworked on both sides, 1 whatever the data hold. It is left out
  once, and said (`held.restated`);
- the rows the question is about ("the rework rate of line L1"): every figure is held to it,
  the numerator's and the denominator's alike (plan/held._counted_on).

The rows a figure counts are those its own conditions keep and those its number chooses: the
average of 1 where reworked, else 0, is the count of the reworked over the count of all
(`_Reader.made`, row_numbers.py). It is read so:

1. A term (`used_terms`, `excluded_terms`) that is a word of the definition's name ("재작업" in
   "재작업률은?"), or that the question says nowhere but in the names of its definitions, may be
   what the document defined or the rows the question is about, and its words do not tell which.
   It is read by what the calculation counts of its rows (`_Reader.part`). Where every figure
   counts rows of the term alone, it takes nothing away, and stays. What a share is of is its
   own: held to the reworked, the rework rate is 1 whatever the data hold. Else it is sent back,
   whether a figure counts by it or none. That one does, and that the question says the name,
   was once taken to say that the definition is asked as it is: "of what was sent back alone,
   the refund per customer?" says those rows by other words than the term's ("returns"), or by a
   form of them it is not found by, and the document's number was given for them, unasked. Where
   none does, the document and the person may mean two things by one word ("신규 고객 비율", by
   the day they joined and by a flag), and both conditions together would give the number of
   neither. What a figure is called, or whose instances its rows are, was once taken to say
   that the person's rows are to be counted: of each such sign a name was found that says the
   other (docs/engineering/query-compiler.md), and asking the writer costs one call. A
   condition written beside it that holds the figures to its rows says it: then it narrows, as
   any condition does, and is read with it as one (2), the term of the whole question too where
   it says it of no rows.
   Said outside of the name too, it is read as any condition is, but where a figure beside is
   called by it, or held to it ("the hours per rework, and the reworks"): the words may be that
   figure's alone, and do not tell of which rows the definition is asked.
2. A condition that reads a column the figures are told apart by is compared by the kinds of
   rows the knowledge says there may be (`_Reader.always`): each value of each column the
   conditions tell apart. Where the definition is a share (the ratio of one count, or sum, on
   two sets of rows) and the condition leaves of the one set exactly the other, it is said
   again: it alone, what is said with it narrowing ("5 hours or more" and "100 or less",
   beside the share of 5 hours or more). Where it is the condition of one of the figures
   otherwise (a sum of the reworked over a count of all, one of two conditions, a
   difference), the same words ask for either number: it is sent back.
3. Any other narrows. Not to nothing: where no row of a figure could be left, or both
   figures of a share would count the same rows, or one number of several is left to average,
   the number is one whatever the data hold (always 0, always 1), and it is sent back. So it is
   of the average of a column no value is listed of, held to one number. Held to 1 it may be a
   flag, and that the condition of the figure that adds it up ("= 1", beside the sum of the
   returned over the sum of the shipped): it is read so too, and sent back where it is.

What the values do not tell is not guessed: "!= N" keeps the rows of no value and of a value
not listed, which "= Y" does not, and "like Y%" those of a text beginning so, and the knowledge
says neither that there are such rows nor that there is none; so of a condition that reads such
a column it is sent back, and of any other column nothing is lost by narrowing.

What is sent back is written once more, the writer told what each writing of it answers: left
out, the definition as it is defined; written so again, every figure of it on those rows alone.
So it is read then (`rows_read`, `told`), and in no third way. One whose number would then be
one whatever the data hold is told as that at first, and refused where it is written again, the
person told what to settle.

What the whole question says holds every figure of it to its rows, the definition's too: it is
read as what is said beside is, but

- one that is the definition's own goes to the other figures of the question alone ("the
  repairs and the rework rate, of the reworked": 2, and 2 of 8), or is sent back where one of
  these would be another figure so (`_as_its_own`). A term said in the name alone goes to those
  its words are said of, by their label or by the name of a definition that does not count by
  it; where of one figure nothing says whether it is of the term, it is sent back, never lost
  of it unsaid;
- a number of its own it gives ("the hours per repair, of the reworked") is as it is written,
  and so is one on a column nothing is known of. Not one that may be the definition's own but
  for its relationship, which it names none of while two are named beside it ("of the machines
  once of site A, the share of L1", and L1 again): they reach one row, so nobody is asked which
  it is by, and it is sent back as beside the definition (2026-12-25: L1 of L1, 1).
"""

import itertools
import operator
import re
from collections.abc import Callable, Collection, Hashable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from functools import cached_property
from typing import Any, Literal, get_args

from pydantic import BaseModel

from core.analysis.interpret import Aggregation
from core.knowledge.document_definitions import called, concept_names, said_at
from core.knowledge.labels import labelled, note_names
from core.knowledge.model import (
    DefinitionCondition,
    KnowledgeSnapshot,
    TableKnowledge,
    TermKnowledge,
)
from core.knowledge.semantics import _norm
from core.knowledge.sql import date_form, is_time
from core.query.defined_concepts import (
    _SIGNS,
    _condition,
    _listed,
    _words,
    by_word,
    whole_of,
)
from core.query.definition_choice import definition_said_at, word_forms
from core.query.document_held import document_id
from core.query.held import HeldDefinition, held_in, tag_of
from core.query.join_choice import references
from core.query.notes import Note, note
from core.query.over_columns import INNER_NAME
from core.query.plan.held import canonical, decimal_of, expanded, other_number
from core.query.plan.resolve_tables import candidate_paths, relationships
from core.query.row_numbers import ONE, ZERO, numbers
from core.query.spec import (
    ColumnRef,
    Condition,
    ConditionTree,
    Derived,
    Expression,
    FigureFormula,
    InnerQuery,
    Measure,
    Moment,
    QuerySpec,
    RowsIn,
    comes_to,
    condition_columns,
)
from core.query.value_probe import listed_whole
from core.query.words import contained_term, is_word_of

# The most kinds of rows looked at for one spec (each column's kinds of values, one with
# another), and the most conditions of one figure, or said on what the figures are told apart
# by, tried in every part: past them, not known.
_MOST_KINDS = 100_000
_MOST_CONDITIONS = 4
# The words patterns look for in one text column: up to so many of them tried in one text,
# where they are no more than so many.
_MOST_WORDS, _FEW_WORDS = 4, 8

# What a spec says of its rows, by the field it is written in.
_Field = Literal["filters", "used_terms", "excluded_terms", "rows_in"]
_FIELDS: tuple[_Field, ...] = ("filters", "used_terms", "excluded_terms", "rows_in")

# What is told, and what a person is told where the writer was not, or writes it so again.
UNSETTLED, CONSTANT = "held.rows_unsettled", "held.rows_constant"
BESIDE = "held.beside_unsettled"


@dataclass(frozen=True)
class Unsettled:
    """What is said beside a reference (`at`) to a definition that is not read: the
    conditions (`said`), and why (`code`): they ask for either of two numbers, or leave the
    definition one whatever the data hold, or are its own and may be of the figures `beside`
    it too, by their labels."""

    definition: HeldDefinition
    at: str
    said: str
    code: str
    beside: str = ""

    def told(self) -> str:
        if self.code == BESIDE:
            of = f"정의 '{self.definition.term}'({self.at})"
            return f"- '{self.said}': {of}, 옆 수치 {self.beside}"
        return (
            f'- {self.at}: {{"definition": "{self.definition.id}"}} '
            f"('{self.definition.term}')와 {self.said}"
        )


@dataclass(frozen=True)
class RowsTold:
    """What the writer is told of rows: the definitions (their ids) it is told both readings
    of, and the spec it wrote `without` what it said of their rows, as it may write it."""

    definitions: frozenset[str]
    without: QuerySpec


@dataclass(frozen=True)
class RowsRead:
    """A spec with what its references say of their rows read (module doc): the conditions of
    a definition's own left out, the notes saying each, what is sent back and what the writer
    is told of it, the terms left out, by the names the spec wrote (`restated`: said of the
    question's words, as used), and the whole question's conditions left out of it
    (`conditions`: held to its other figures, and still what the question says)."""

    spec: QuerySpec
    notes: tuple[Note, ...] = ()
    unsettled: tuple[Unsettled, ...] = ()
    told: RowsTold | None = None
    restated: tuple[str, ...] = ()
    conditions: tuple[Condition | ConditionTree, ...] = ()

    def repair(self) -> str:
        """What the writer is told of each condition not read."""
        return "\n".join(
            _TOLD[code].format(said="\n".join(u.told() for u in self.unsettled if u.code == code))
            for code in dict.fromkeys(u.code for u in self.unsettled)
        )

    def refused(self) -> tuple[str, dict[str, Any]]:
        """What the person is told of the first, written so again."""
        first = self.unsettled[0]
        if first.code == BESIDE:
            said = {"said": first.said, "measures": first.beside}
        else:
            said = {"conditions": first.said}
        return first.code, {"term": first.definition.term, **said}


_TOLD = {
    UNSETTLED: (
        f"[{UNSETTLED}] 자료가 정한 계산을 id로 가리키면서 함께 쓴 조건이나 용어가, 정의가 이미 "
        "정한 것을 다시 말한 것인지 그 행만 골라 세라는 것인지 정할 수 없습니다:\n{said}\n"
        "그것을 빼고 다시 쓰면 정의 그대로의 수를, 그대로 두고 다시 쓰면 정의의 모든 수(분자와 "
        "분모 모두)를 그 행에서만 센 수를 답합니다. 그것을 질문의 어느 말에서 읽었는지 보고 "
        "정하세요. 정의의 이름이나 그 계산을 풀어 쓴 말에서 읽었으면 빼는 것이 맞고, 그 말과 "
        "따로 어떤 행만 보라고 한 말에서 읽었으면, 그 행을 다른 말로 불렀어도 두는 것이 "
        "맞습니다. 옆에 쓴 다른 수치만의 조건이면 질문 전체에서 빼고 그 수치에 쓰세요. 질문이 "
        "어느 쪽인지 말하지 않으면 clarify로 물어보세요."
    ),
    CONSTANT: (
        f"[{CONSTANT}] 자료가 정한 계산을 id로 가리키면서 함께 쓴 조건의 행만 세면, 그 계산은 "
        "데이터와 상관없이 늘 같은 값이 됩니다(정의의 두 수가 같은 행을 세거나 한쪽에 셀 행이 "
        "없습니다):\n{said}\n정의 그대로의 수를 묻는 질문이면 그 조건을 빼세요. 다른 수를 묻는 "
        "질문이면 id로 가리키지 말고 그 수를 measures에 쓰세요. 질문이 어느 쪽인지 말하지 않으면 "
        "clarify로 물어보세요."
    ),
    BESIDE: (
        f"[{BESIDE}] 질문 전체에 쓴 용어 가운데, 자료가 정한 계산이 이미 셈에 넣은 말이 있습니다. "
        "그 계산은 정의대로 세므로, 옆 수치도 그 용어의 행만 세는지 정할 수 없습니다:\n{said}\n"
        "질문 전체에서는 그 용어를 빼세요. 옆 수치도 그 용어의 행만 세는 것이면 그 수치의 "
        "used_terms에 쓰고, 모든 행을 세는 것이면 쓰지 마세요. 질문이 어느 쪽인지 말하지 않으면 "
        "clarify로 물어보세요."
    ),
}


# What is said of rows, as tests of one row.

# A column as a row reaches it: its table, its name and the relationships to it; none where
# they are not known to be one (two ways to the table and none named, or no way).
type Column = tuple[str, str, tuple[str, ...] | None]
# A column of a table and the one number of it that what is said keeps.
type _Flag = tuple[str, str, Decimal]


@dataclass(frozen=True)
class Test:
    """A test of a row's value of one column, the values as the column holds them, or of what
    no value tells (`op` empty: rows required of another table, two columns compared, a
    condition the column cannot be read by), `values` then all it says: true of some rows and
    not of others, the same of two written alike."""

    reads: frozenset[Column]
    op: Literal["in", "like", "<", "<=", ">", ">=", "is null", ""]
    values: tuple[Any, ...]


@dataclass(frozen=True)
class Group:
    """The rows every one of its tests keeps, at least one, or none."""

    kind: Literal["all", "any", "none"]
    items: tuple[Group | Test, ...]


type Rows = Group | Test
# One kind of row: each test, whether it keeps it.
type Kind = Mapping[Test, bool]
_EVERY = Group("all", ())


def _keeps(rows: Rows, kind: Kind) -> bool:
    if isinstance(rows, Test):
        return kind[rows]
    if rows.kind == "all":
        return _keep_all(rows.items, kind)
    return any(_keeps(x, kind) for x in rows.items) == (rows.kind == "any")


def _keep_all(rows: Iterable[Rows], kind: Kind) -> bool:
    return all(_keeps(x, kind) for x in rows)


def _tests(rows: Iterable[Rows]) -> Iterator[Test]:
    for x in rows:
        if isinstance(x, Test):
            yield x
        else:
            yield from _tests(x.items)


def _each(rows: Rows) -> Iterator[Rows]:
    """The conditions every row kept meets, one by one."""
    if isinstance(rows, Group) and rows.kind == "all":
        for x in rows.items:
            yield from _each(x)
    else:
        yield rows


def _either(rows: Rows) -> Iterator[Rows]:
    """The conditions a row kept meets one of, one by one."""
    if isinstance(rows, Group) and (
        rows.kind == "any" or (rows.kind, len(rows.items)) == ("all", 1)
    ):
        for x in rows.items:
            yield from _either(x)
    else:
        yield rows


def _any_of(rows: Sequence[Rows]) -> tuple[Rows, ...]:
    """The rows any of these keeps, as the conditions each of them meets."""
    return tuple(_each(rows[0])) if len(rows) == 1 else (Group("any", tuple(rows)),)


def _any_way(rows: Rows) -> Rows:
    """`rows` with no relationship: one condition as two tables reach it."""
    if isinstance(rows, Group):
        return Group(rows.kind, tuple(_any_way(x) for x in rows.items))
    return Test(frozenset((t, c, None) for t, c, _ in rows.reads), rows.op, rows.values)


def _columns(rows: Iterable[Rows]) -> set[Column]:
    return {column for test in _tests(rows) for column in test.reads}


def _meet(some: Iterable[Column], others: Iterable[Column]) -> bool:
    """Whether two read one column: the same by the same relationships, or by some not known."""
    return any(
        a[:2] == b[:2] and (a[2] is None or b[2] is None or a[2] == b[2])
        for a, b in itertools.product(some, others)
    )


def _bearing(on: Sequence[Rows], others: Iterable[Rows]) -> list[Rows]:
    """Those of `others` that bear on what `on` keeps: they read a column of it, or of
    another that does. A condition on any other column holds or not whatever those hold."""
    found: list[Rows] = []
    left = list(others)
    while near := [x for x in left if _meet(_columns([x]), _columns([*on, *found]))]:
        found += near
        left = [x for x in left if x not in near]
    return found


@dataclass(frozen=True, eq=False)
class _Said:
    """One thing a spec says of its rows, and the field it is written in."""

    field: _Field
    item: Any


def each_met(
    conditions: Iterable[Condition | ConditionTree],
) -> Iterator[Condition | ConditionTree]:
    """The conditions every row kept meets, those of an all_of one by one."""
    for c in conditions:
        if isinstance(c, ConditionTree) and c.all_of:
            yield from each_met(c.all_of)
        else:
            yield c


def _said_by(holder: QuerySpec | InnerQuery | Measure) -> list[_Said]:
    """What `holder` says of its rows, each condition they all meet on its own."""
    return [
        _Said(name, item)
        for name in _FIELDS
        for item in (each_met(holder.filters) if name == "filters" else getattr(holder, name, []))
    ]


# The values a column may hold, as the knowledge says.

_WHOLE_NUMBERS = frozenset({"tinyint", "smallint", "int", "integer", "bigint"})
_NUMBERS = frozenset({"decimal", "numeric", "double", "float", "real"})
_TEXTS = frozenset({"string", "varchar", "char"})
_SCALE = re.compile(r"\(\s*\d+\s*,\s*(\d+)\s*\)")
_DAY, _COMPACT = re.compile(r"\d{4}-\d{2}-\d{2}"), re.compile(r"(\d{4})(\d{2})(\d{2})")
_TRUTHS = {"true": Decimal(1), "false": Decimal(0)}
_COMPARES = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge}
# A text no condition calls, after every one of them; what follows a text at once; and, that no
# condition calls either, a sign where a pattern takes any one and a letter of a longer word (of
# a script that parts its words: beside any other a word stands by itself, query/words.py).
_OTHER, _NEXT, _ANY, _BESIDE = "\U0010ffff", "\x00", "\ue000", "\u31a0"


@dataclass(frozen=True)
class _Values:
    """A column's values: how they are read (`kind`; none: by nothing here), the least a
    number of it moves by (`step`; none: by any), those listed, whether these are every one
    the table holds (`whole`), and whether the column is one of more than are listed
    (`many`: a value a condition calls, or none does, is there to be met). `compact`: a day
    is written with no sign between too (20260731)."""

    kind: Literal["text", "number", "day", "truth"] | None
    step: Decimal | None = None
    listed: frozenset[Any] = frozenset()
    whole: bool = False
    many: bool = False
    compact: bool = False

    def read(self, text: str) -> Any | None:
        """A value written as the column's own: a text (a blank after it is none), a number
        by its value, a day by its place; None for one it cannot hold."""
        if self.kind == "text":
            return text.rstrip()
        if self.kind == "number":
            return decimal_of(text)
        if self.kind == "truth":
            return _TRUTHS.get(text.strip().casefold())
        if self.kind == "day" and self.compact:
            text = _COMPACT.sub(r"\1-\2-\3", text)
        if self.kind == "day" and _DAY.fullmatch(text):
            try:
                return Decimal(date.fromisoformat(text).toordinal())
            except ValueError:
                return None
        return None

    def met(self, tests: Sequence[Test], doubted: frozenset[Any]) -> Iterator[tuple[Any, bool]]:
        """The values `tests` may tell apart, each with whether it is known to be there. No
        value at all (None) never is: the knowledge does not say. One of `doubted` is not
        either: a bound two conditions are written by."""
        yield None, False
        for value in self.listed:
            yield value, True
        called = {v for t in tests if t.op != "like" for v in t.values}
        patterns = list(dict.fromkeys(t.values[0] for t in tests if t.op == "like"))
        written = self._written(patterns, called)
        near = (
            self._texts(tests, patterns, called, written)
            if self.kind == "text"
            else self._numbers(called)
        )
        for value, there in near:
            # Of a list of every value the table holds, one more only where a condition calls it.
            if value in self.listed or (self.whole and value not in called | written):
                continue
            yield value, self.many and there and value not in doubted

    def untried(self, tests: Sequence[Test]) -> bool:
        """Whether a text of a kind none of those looked at is may be there: a pattern's texts
        are not looked at in every order another condition compares them by, nor its one
        letter as each that another pattern writes there."""
        patterns = [p for t in tests if t.op == "like" and _written(p := t.values[0]) != p]
        ordered = any(t.op in _COMPARES for t in tests)
        return not self.whole and any(ordered or "_" in p for p in patterns)

    def _written(self, patterns: Sequence[str], called: set[Any]) -> set[str]:
        """The texts patterns call: what each writes, but for one that a text listed, or called
        by another condition, is of already: it may be written for that text alone."""
        plain = {pattern: _written(pattern) for pattern in patterns}
        return {
            text
            for pattern, text in plain.items()
            if not any(_like(pattern, x) for x in (*self.listed, *called))
            and not any(x != text and _like(pattern, x) for x in plain.values())
        }

    def _texts(
        self, tests: Sequence[Test], patterns: Sequence[str], called: set[Any], written: set[str]
    ) -> Iterator[tuple[str, bool]]:
        yield from ((text, True) for text in called | written)
        # One text of several patterns: as one begins, or as none does, another ends, and the
        # words others look for between. Words alone are looked for in a text wherever they
        # are, each there with any other; how a text begins or ends as well is not known.
        begun, ended = (
            {text for p in patterns if "%" in p and (text := _written(p.split("%")[side]))}
            for side in (0, -1)
        )
        begins, ends = ({"", _BESIDE, *some} if some else {""} for some in (begun, ended))
        # Each as a word of its own, or as where another begins or ends.
        begins |= {text + _BESIDE for text in begun}
        ends |= {_BESIDE + text for text in ended}
        words = [w for w in map(contained_term, patterns) if w is not None]
        for begin, some, end in itertools.product(begins, ((), *_together(words)), ends):
            there = bool(some) and not begun and not ended and written.issuperset(some)
            yield " ".join(x for x in (begin, *some, end) if x), there
        letters = {text.lower() for text in (*self.listed, *called, *written)}
        for pattern in patterns:
            plain = _written(pattern)
            if plain not in letters:
                yield plain, False
            if plain != pattern:
                # With other text about it, or in it: one pattern may keep a text another does not.
                x = _BESIDE
                about = (x + plain, plain + x, f"{x} {plain}", f"{plain} {x}", f"{x} {plain} {x}")
                yield from ((text, False) for text in (*about, _written(pattern, _ANY)))
        if any(t.op in _COMPARES for t in tests):
            yield from ((text + _NEXT, False) for text in called)
        yield _OTHER, True

    def _numbers(self, called: set[Any]) -> Iterator[tuple[Decimal, bool]]:
        if self.kind == "truth":
            yield from ((v, True) for v in _TRUTHS.values())
            return
        if not called:
            yield Decimal(0), True
            return
        # The numbers beside each called, to the last place any of them is written: known to
        # be there. Between two of those only where the column's numbers are finer: not known.
        place = Decimal(1).scaleb(min(int(v.as_tuple().exponent) for v in called))
        if self.step is not None and self.step >= place:
            for v in called:
                low, high = (
                    (v / self.step).to_integral_value(side) * self.step
                    for side in (ROUND_FLOOR, ROUND_CEILING)
                )
                yield from ((n, True) for n in (low - self.step, low, high, high + self.step))
            return
        finer = place / 2 if self.step is None else self.step
        for v in called:
            yield from ((n, True) for n in (v - place, v, v + place))
            yield from ((n, False) for n in (v - finer, v + finer))


def _together(words: Sequence[str]) -> Iterator[tuple[str, ...]]:
    """Some of these words, as one text may hold them: any few of them; of many, any two, and
    all of them but one, or but none."""
    few = len(words) <= _FEW_WORDS
    for n in range(1, min(len(words), _MOST_WORDS if few else 2) + 1):
        yield from itertools.combinations(words, n)
    if len(words) > 2:
        yield from itertools.combinations(words, len(words) - 1)
        yield tuple(words)


def _written(pattern: str, between: str = "") -> str:
    """The text a pattern writes, with `between` wherever it takes any text (none), and
    where it takes one letter, one that no condition calls."""
    return pattern.replace("_", _ANY).replace("%", between)


def _values_of(table: TableKnowledge, name: str) -> _Values:
    """What the knowledge says of a column's values: none of a column it does not have, or
    of one read by nothing here (a month written as text, an array)."""
    column = next((c for c in table.columns if c.name == name), None)
    if column is None:
        return _Values(None)
    type_ = column.type.lower()
    base = type_.partition("(")[0].strip()
    step, form = None, date_form(table, column)
    kind: Literal["text", "number", "day", "truth"] | None = None
    if base in _WHOLE_NUMBERS:
        kind, step = "number", Decimal(1)
    elif base in _NUMBERS:
        kind = "number"
        if scale := _SCALE.search(type_):
            step = Decimal(1).scaleb(-int(scale[1]))
    elif base == "boolean":
        kind = "truth"
    elif base.startswith(("date", "timestamp")) or (base in _TEXTS and form is not None):
        kind, step = "day", Decimal(1)  # a day written as text is compared as its day too
    elif base in _TEXTS and not is_time(column):
        kind = "text"
    compact = form in ("compact_date", "iso_or_compact")
    plain = _Values(kind, step, compact=compact)
    listed = frozenset(v for text in column.values if (v := plain.read(text)) is not None)
    # Values are listed where the profile read each of them: of a table it read, a column
    # with none listed holds more than a list.
    many = kind == "truth" or (
        not listed and (table.rows is not None or column.role == "measure" or kind == "day")
    )
    return _Values(kind, step, listed, bool(listed) and listed_whole(table, name), many, compact)


def _met(test: Test, value: Any) -> bool:
    """Whether a row of `value` meets the test, as the compiler reads it (plan/lower_values)."""
    if test.op == "is null":
        return value is None
    if value is None:
        return False
    if test.op == "in":
        return value in test.values
    if test.op == "like":
        return _like(test.values[0], value)
    return _COMPARES[test.op](value, test.values[0])


def _like(pattern: str, text: str) -> bool:
    if (word := contained_term(pattern)) is not None:
        return is_word_of(word, text)
    written = "".join({"%": ".*", "_": "."}.get(c, re.escape(c)) for c in pattern)
    return re.fullmatch(written, text.lower(), re.DOTALL) is not None


# A condition's other way: a row of no value is of it, as of any it is not said to meet.
_OPPOSITE = {"!=": "=", "not in": "in", "not like": "like", "is not null": "is null"}


# What a figure counts where it is the rows themselves.
_ROWS = "rows"
# What says which rows a figure counts, and what of them: read apart; anything else it says is
# compared as it is.
_COUNTED_BY = frozenset(
    {"label", "decimals", "held", "narrowed", "stated", "table", *_FIELDS}
    | {"aggregation", "column", "expression", "denominator_scope"}
)
# The aggregations of a number each row has.
_OF_NUMBERS = frozenset(get_args(Aggregation)) - {"count", "count_distinct"}
# What a concept the name of a definition says is of its calculation: all it counts is of it
# already, or some; or none of it, which is then to narrow it, or (`either`) may be what the
# name calls by another column.
type _Part = Literal["all", "some", "none", "either"]


@dataclass(eq=False)
class _Figure:
    """A figure of a definition: the table whose rows it counts, what it counts or adds up of
    them, the conditions it counts them on, and how many times each (`times`, of the first
    rows it is of; None: by a number of its own). `apart`: those of its conditions not every
    figure of the definition has."""

    start: str
    counts: tuple[Hashable, str]
    own: tuple[Rows, ...]
    times: tuple[tuple[Rows, Decimal | None], ...]
    apart: tuple[Rows, ...] = ()


@dataclass(frozen=True, eq=False)
class _Number:
    """A number made of figures, or of numbers so made: by a derive's `op`; or the greatest,
    the least or a middle one of constants (`op` that aggregation), one whatever the data hold
    where the average of the constants is. One written in a formula is made of none (_WRITTEN)."""

    op: str
    of: tuple[_Number | _Figure, ...]


# What a formula of figures makes of two of them, by a derive's operation, or their product;
# and a number written in one, but where it only scales what is beside it.
_BY_FORMULA = {"+": "sum", "-": "difference", "*": "product", "/": "ratio"}
_WRITTEN = "number"


def _computed(formula: FigureFormula, made: Sequence[_Number | _Figure]) -> _Number | _Figure:
    """A formula of the figures `made`. A rate times 100 is of the rows the rate is: a number
    that multiplies or divides what is beside it, or adds nothing to it, says nothing of them."""
    if formula.measure is not None:
        return made[formula.measure]
    if formula.left is None or formula.right is None or formula.op is None:
        return _Number(_WRITTEN, ())
    left, right = (_computed(x, made) for x in (formula.left, formula.right))
    one, other = _constant(formula.left), _constant(formula.right)
    if other is not None and (other != 0) == (formula.op in ("*", "/")):
        return left
    if one is not None and formula.op != "/" and (one != 0) == (formula.op == "*"):
        return right
    return _Number(_BY_FORMULA[formula.op], (left, right))


def _constant(formula: FigureFormula) -> Decimal | None:
    """The number a formula reading no figure is; None of any other, or of one over 0."""
    if formula.number is not None:
        return Decimal(str(formula.number))
    if formula.left is None or formula.right is None:
        return None
    left, right = _constant(formula.left), _constant(formula.right)
    if left is None or right is None or (formula.op == "/" and not right):
        return None
    match formula.op:
        case "+":
            return left + right
        case "-":
            return left - right
        case "*":
            return left * right
    return left / right


def _rate(derive: Derived) -> tuple[int, int | None, Decimal] | None:
    """The places of the two figures a derived one is the ratio of, and what it is times; of
    one figure times a number, that one alone. None of any other."""
    if derive.formula is None:
        ratio = derive.op == "ratio" and derive.other is not None
        return (derive.of, derive.other, ONE) if ratio else None
    if (read := _product(derive.formula)) is None:
        return None
    of, by, times = read
    return (of[0], by[0] if by else None, times) if len(of) == 1 and len(by) < 2 else None


def _product(formula: FigureFormula) -> tuple[list[int], list[int], Decimal] | None:
    """A formula that multiplies and divides alone, as the figures above its line, those below
    and the number it is times. None of any other."""
    if formula.measure is not None:
        return [formula.measure], [], ONE
    if (number := _constant(formula)) is not None:
        return [], [], number
    if formula.left is None or formula.right is None or formula.op not in ("*", "/"):
        return None
    left, right = _product(formula.left), _product(formula.right)
    if left is None or right is None or (formula.op == "/" and not right[2]):
        return None
    if formula.op == "/":
        return left[0] + right[1], left[1] + right[0], left[2] / right[2]
    return left[0] + right[0], left[1] + right[1], left[2] * right[2]


def _figures(number: _Number | _Figure) -> list[_Figure]:
    """Each figure a number is made of, once."""
    if isinstance(number, _Figure):
        return [number]
    return list(dict.fromkeys(f for x in number.of for f in _figures(x)))


def _counted(f: _Figure, kind: Kind) -> Decimal | None:
    """How many times a figure counts a row (0: not at all), or None: by its own number."""
    if not _keep_all(f.own, kind):
        return ZERO
    return next((times for rows, times in f.times if _keeps(rows, kind)), None)


class _Reader:
    """What is said of rows, read by one knowledge: each condition as tests of a row, and
    whether something holds of every kind of row there may be."""

    def __init__(
        self,
        snapshot: KnowledgeSnapshot,
        held: Mapping[str, HeldDefinition],
        about: Iterable[BaseModel] = (),
    ) -> None:
        """`about`: what is read beside each other, the question and the definitions of it."""
        self.snapshot = snapshot
        self.held = held
        self._about = tuple(about)
        self._tables = {t.id: t for t in snapshot.tables}
        self._terms = by_word(snapshot)
        self._names = note_names(snapshot)
        self._values: dict[tuple[str, str], _Values] = {}
        self._rows: dict[tuple[_Said, str], Rows | None] = {}
        self._numbers: dict[tuple[str, frozenset[_Flag]], _Number | _Figure] = {}
        self._to_look_at = _MOST_KINDS

    # As tests of a row of a table.

    def rows(self, said: _Said, start: str) -> Rows | None:
        """What `said` keeps of the rows of `start`; None for a name of no concept people
        defined, which keeps every row (defined_concepts: the spec's own word)."""
        if (said, start) not in self._rows:
            self._rows[said, start] = self._read(said, start)
        return self._rows[said, start]

    def term(self, said: _Said) -> TermKnowledge | None:
        """The concept `said` counts within, or outside of, where it is one people defined."""
        return _listed(self.snapshot, self._terms, said.item) if _is_term(said) else None

    def of_rows(self, said: _Said) -> bool:
        """Whether `said` is of rows at all: not a name of no concept people defined, as the
        definition's own is (the spec's word for what it computes)."""
        return not _is_term(said) or _listed(self.snapshot, self._terms, said.item) is not None

    def every(self, said: Iterable[_Said], start: str) -> list[Rows]:
        return [rows for x in said if (rows := self.rows(x, start)) is not None]

    def _read(self, said: _Said, start: str) -> Rows | None:
        if said.field == "filters":
            return self._condition(said.item, start)
        if said.field == "rows_in":
            return self._required(said.item, start)
        term = self._term(said.item, start)
        if term is None or said.field == "used_terms":
            return term
        return Group("none", (term,))

    def _term(self, name: str, start: str) -> Rows | None:
        term = _listed(self.snapshot, self._terms, name)
        if term is None:
            return None
        whole = whole_of(self.snapshot, term)
        if whole.undecidable:
            return Test(frozenset(), "", (term.term,))  # no column says it: refused as such
        if not (whole.related or whole.relations):
            conditions = [_condition(c, term.term) for c in whole.conditions]
            return Group("all", tuple(self._condition(c, start) for c in conditions))
        reads = frozenset((c.table, c.column, None) for c in whole.conditions).union(
            *(self._there(r.table, r.conditions, start) for r in whole.related)
        )
        return Test(reads, "", (term.term,))

    def _required(self, r: RowsIn, start: str) -> Rows:
        plain = r.model_copy(update={"present": True, "defined": None})
        rows = Test(self._there(r.table, r.filters, start), "", (plain.model_dump_json(),))
        return rows if r.present else Group("none", (rows,))

    def _there(
        self, table: str, filters: Iterable[Condition | DefinitionCondition], start: str
    ) -> frozenset[Column]:
        """What rows required of `table` read: that there are such, and of a row of `start`
        what they are held to where it points to that table. Any others are not its own row's
        ("the repairs of the machines reworked once"), the table counted itself among them."""
        pointed = table != start and candidate_paths(self.snapshot, start, table)
        return frozenset(
            {(table, "", None), *((table, c.column, None) for c in filters if pointed)}
        )

    def _condition(self, c: Condition | ConditionTree, start: str) -> Rows:
        if isinstance(c, Condition):
            return self._column(c, start)
        if c.items:
            kind = "all" if c.all_of else "any" if c.any_of else "none"
            return Group(kind, tuple(self._condition(x, start) for x in c.items))
        if c.thing_rows is not None:
            return self._required(c.thing_rows, start)
        d = self.held.get(c.definition or "")
        if d is not None and d.kind == "condition":
            if d.rows_in:  # decided by the rows of each thing: those, and its own condition
                own = [] if d.condition is None else [self._condition(d.condition, start)]
                rows = [self._required(r, start) for r in d.rows_in]
                return Group("all", (*own, *rows))
            inside = expanded(d, self.held)
            assert isinstance(inside, ConditionTree)
            return self._condition(inside, start)
        reads = frozenset((t, name, None) for t, name in condition_columns(c))
        return Test(reads, "", (canonical(c),))

    def _column(self, c: Condition, start: str) -> Rows:
        if c.op in _OPPOSITE:
            positive = c.model_copy(update={"op": _OPPOSITE[c.op]})
            return Group("none", (self._column(positive, start),))
        way = tuple(c.via) or self._way(start, c.table)
        column = frozenset({(c.table, c.column, way)})
        written = c.value if isinstance(c.value, list) else [c.value]
        known = self._of(c.table, c.column)
        values = [known.read(v) for v in written]
        unread = Test(column, "", (canonical(c.model_copy(update={"via": []})),))
        if way is None or c.code_set or c.reading:
            return unread
        if c.op == "is null":
            return Test(column, c.op, ())
        if c.op == "like" and known.kind == "text":
            return Test(column, c.op, (written[0].lower(),))
        if c.op == "like" or None in values or not values:
            return unread
        if c.op == "between" and len(values) == 2:
            low, high = values
            return Group("all", (Test(column, ">=", (low,)), Test(column, "<=", (high,))))
        if c.op in ("=", "in"):
            return Test(column, "in", tuple(sorted(set(values))))
        if c.op in _COMPARES and len(values) == 1 and known.kind != "truth":
            return Test(column, c.op, tuple(values))
        return unread

    def _way(self, start: str, table: str) -> tuple[str, ...] | None:
        """The relationships from `start` to `table` where they are one. Of several that are
        (plan/same_rows.py), what names none is of the one named beside it, or of the one
        followed for them all where none is; None where two are named, which are two roles."""
        ways = candidate_paths(self.snapshot, start, table)
        if len(ways) != 1:
            return None
        named = self._roles(start, table)
        return next(iter(named or ways)) if len(named) < 2 else None

    def _roles(self, start: str, table: str) -> set[tuple[str, ...]]:
        """Of the relationships from `start` to `table`, where they are one, those that what is
        read beside each other names."""
        groups = relationships(self.snapshot, start, table)
        ways = groups[0] if len(groups) == 1 else ()
        return self._named.intersection(tuple(j.id for j in chain) for chain in ways)

    @cached_property
    def _named(self) -> set[tuple[str, ...]]:
        """The relationships that what is read beside each other names."""
        return {tuple(ref.via) for x in self._about for _, ref in references(x) if ref.via}

    def of_neither(self, said: _Said, start: str) -> bool:
        """Whether `said` names no relationship to a table of which two are named beside it. They
        are one to the plan, which asks nothing then and would read it by either."""
        return any(
            way is None and len(self._roles(start, table)) > 1
            for table, _, way in _columns(self.every([said], start))
        )

    def of_the_others(self, rows: Rows) -> Rows:
        """`rows` with a column that is of none of some values read as of one of the others it
        holds (`_others`): "not the counter's", where the knowledge lists the counter and online."""
        if isinstance(rows, Test):
            return rows
        if rows.kind != "none":
            return Group(rows.kind, tuple(map(self.of_the_others, rows.items)))
        none = [x for item in rows.items for x in _either(item)]
        called: dict[frozenset[Column], set[Any]] = {}
        for x in none:
            if isinstance(x, Test) and x.op == "in":
                called.setdefault(x.reads, set()).update(x.values)
        others = {
            reads: Test(reads, "in", tuple(sorted(left)))
            for reads, values in called.items()
            if (left := self._others(*reads) - values)
        }
        rest = [x for x in none if not (isinstance(x, Test) and x.op == "in" and x.reads in others)]
        return Group("all", (*others.values(), *([Group("none", tuple(rest))] if rest else [])))

    def _others(self, column: Column) -> frozenset[Any]:
        """The values of a column where the knowledge says what every row holds: it lists each of
        them, of all the table's rows and not of its newest days, and says of no row that it
        holds none."""
        table = self._tables[column[0]]
        known = next(c for c in table.columns if c.name == column[1])
        if table.temporal_partition_keys or known.empty_means is not None:
            return frozenset()
        values = self._of(*column[:2])
        return values.listed if values.whole else frozenset()

    def _of(self, table: str, column: str) -> _Values:
        if (table, column) not in self._values:
            of = self._tables.get(table)
            self._values[table, column] = _Values(None) if of is None else _values_of(of, column)
        return self._values[table, column]

    # What holds of every row.

    def always(
        self,
        holds: Callable[[Kind], bool],
        own: Sequence[Rows],
        said: Sequence[Rows] = (),
    ) -> bool | None:
        """Whether `holds` is true of every row there may be, read by the conditions of a
        definition (`own`) and what is said beside it: False where it fails of a kind of row
        the knowledge says there is, None where only of one it does not tell."""
        of: dict[Hashable, list[Test]] = {}
        for test in dict.fromkeys(_tests([*own, *said])):
            of.setdefault(next(iter(test.reads)) if test.op else test, []).append(test)
        doubted = _bounds(own) & _bounds(said)
        kinds = [self._kinds(tests, doubted) for tests in of.values()]
        doubt = False
        for row in itertools.product(*kinds):
            if not self._to_look_at:
                return None
            self._to_look_at -= 1
            if holds({test: met for one, _ in row for test, met in one}):
                continue
            if all(known for _, known in row):
                return False
            doubt = True
        return None if doubt else True

    def _kinds(
        self, tests: list[Test], doubted: set[tuple[Column, Any]]
    ) -> list[tuple[tuple[tuple[Test, bool], ...], bool]]:
        """The kinds of values `tests`, of one column, tell apart: which of them each meets,
        and whether one of the kind is known to be there."""
        if not tests[0].op:
            return [(((tests[0], met),), False) for met in (True, False)]
        [column] = tests[0].reads
        values = self._of(*column[:2])
        found: dict[tuple[bool, ...], bool] = {}
        shared = frozenset(value for of, value in doubted if of == column)
        for value, known in values.met(tests, shared):
            met = tuple(_met(test, value) for test in tests)
            found[met] = found.get(met, False) or known
        if values.untried(tests):
            # Any other is none of the texts called. No more than may be looked at: with the row
            # of no value, too many for `always` to say so of every one.
            ways = [(False,) if t.op in ("in", "is null") else (True, False) for t in tests]
            for met in itertools.islice(itertools.product(*ways), self._to_look_at):
                found.setdefault(met, False)
        return [(tuple(zip(tests, met, strict=True)), known) for met, known in found.items()]

    # Of a definition.

    def number(self, d: HeldDefinition, flags: frozenset[_Flag] = frozenset()) -> _Number | _Figure:
        """The definition's own number, by its figures, each of `flags` read as one. One made of
        each thing's own (HeldDefinition.over) is by the figures of those."""

        def by(
            measures: Sequence[Measure], figure: Callable[[Measure], _Number | _Figure]
        ) -> list[_Number | _Figure]:
            made: list[_Number | _Figure] = []
            for m in measures:
                if m.derive is not None:
                    of = (m.derive.of, m.derive.other)
                    made.append(
                        _computed(m.derive.formula, made)
                        if m.derive.formula is not None
                        else _Number(m.derive.op, tuple(made[i] for i in of if i is not None))
                    )
                    continue
                made.append(figure(m))
            return made

        def counted(m: Measure, *also: Condition) -> _Number | _Figure:
            m = m.model_copy(update={"filters": [*also, *m.filters]}) if also else m
            return self.made(m, m.table or d.table, flags)

        each: list[_Number | _Figure] = []

        def of_each(m: Measure) -> _Number | _Figure:
            place = INNER_NAME.match(m.column or "")
            assert place is not None and place[1] == "m"  # as the definition is read
            return _Number(f"{m.aggregation} of each", (each[int(place[2])],))

        if (d.id, flags) not in self._numbers:
            if (of := d.over) is not None:
                each = by(of.measures, lambda m: counted(m, *of.filters))
            made = by(d.measures, counted if of is None else of_each)
            self._numbers[d.id, flags] = made[-1]
            self._tell_apart(_figures(made[-1]))
        return self._numbers[d.id, flags]

    def flags(self, d: HeldDefinition, said: Iterable[_Said]) -> frozenset[_Flag]:
        """The columns no number is listed of (but 0) that `said` holds to one each: of the rows
        it leaves, a number made of one is as a flag's is."""
        tests = [
            test
            for start in dict.fromkeys(f.start for f in _figures(self.number(d)))
            for rows in self.every(said, start)
            for test in _each(rows)
            if isinstance(test, Test) and test.op == "in" and len(test.values) == 1
        ]
        return frozenset(
            (table, column, test.values[0])
            for test in tests
            for table, column, _ in test.reads
            if (known := self._of(table, column)).kind == "number" and not any(known.listed)
        )

    def _tell_apart(self, figures: Sequence[_Figure]) -> None:
        several = len({f.start for f in figures}) > 1

        def has(rows: tuple[Rows, ...], x: Rows) -> bool:
            # A condition that is `x` by another writing too ("> 4" of a whole number, "5 or
            # more"). Two tables reach one column each by its own relationships.
            if several:
                return _any_way(x) in map(_any_way, rows)
            return x in rows or any(self._same(x, y) for y in rows)

        for f in figures:
            f.apart = tuple(x for x in f.own if not all(has(other.own, x) for other in figures))

    def made(
        self, m: Measure, start: str, flags: frozenset[_Flag] = frozenset()
    ) -> _Number | _Figure:
        """A measure by the rows it counts, those its number chooses among them: the average
        of 1 where reworked, else 0, is the count of the reworked over the count of all."""
        own = tuple(x for rows in self.every(_said_by(m), start) for x in _each(rows))
        e = m.expression
        if e is None and m.column is not None:
            e = Expression(column=ColumnRef(table=start, column=m.column))
        # What else it says: another's rows are not counted as its are.
        rest = repr(sorted(m.model_dump(exclude=_COUNTED_BY, exclude_defaults=True).items()))

        def figure(
            counts: Hashable,
            conditions: Sequence[Rows] = (),
            times: Sequence[tuple[Rows, Decimal | None]] = ((_EVERY, ONE),),
        ) -> _Figure:
            return _Figure(start, (counts, rest), (*own, *conditions), tuple(times))

        table = self._tables.get(start)
        if m.aggregation in ("count", "count_distinct"):
            if table is not None and table.key_verified and table.key_columns == [m.column]:
                return figure(_ROWS)  # the key of a table counted is its rows counted
            if m.aggregation == "count" and m.column is None:
                return figure(_ROWS)
            if m.aggregation == "count":  # of a column, the rows it has a value on
                valued = Condition(table=start, column=m.column, op="is not null")
                return figure(_ROWS, [self._condition(valued, start)])
        text = "" if e is None else e.model_dump_json(exclude_none=True)
        as_written = figure((m.aggregation, text, m.denominator_scope))
        if e is None or m.aggregation not in _OF_NUMBERS:
            return as_written

        def listed(c: ColumnRef) -> Collection[Decimal]:
            known = self._of(c.table, c.column)
            if known.kind == "number" and any(known.listed):
                return known.listed
            return [value for *column, value in flags if column == [c.table, c.column]]

        parts = [(self._meeting(met, start), number) for met, number in numbers(e, listed)]
        numbered = [(rows, number) for rows, number in parts if number is not None]
        kinds = {number for _, number in numbered}
        some = () if len(numbered) == len(parts) else _any_of([rows for rows, _ in numbered])
        constant = not any(number.of for number in kinds)

        def total(conditions: Sequence[Rows]) -> _Figure:
            """The sum of the rows' numbers, by those not 0."""
            added = [(rows, n) for rows, n in numbered if n.of or n.times]
            of = {n.of for _, n in added}
            counts = ("sum", *of) if len(of) == 1 and () not in of else _ROWS
            if len({n for _, n in added}) == 1:
                among = () if len(added) == len(parts) else _any_of([rows for rows, _ in added])
                return figure(counts, [*conditions, *among], [(_EVERY, added[0][1].times)])
            each = [(rows, n.times if len(of) == 1 or not n.of else None) for rows, n in added]
            return figure(counts, conditions, [*each, (_EVERY, ZERO)])

        only = next(iter(kinds)) if len(kinds) == 1 else None
        every = m.denominator_scope == "all_rows"
        if m.aggregation == "sum":
            return total(())
        if only is not None and only.of and not every:
            return figure((m.aggregation, only.of), some, [(_EVERY, only.times)])
        if m.aggregation == "avg" or constant:
            among = () if every else some
            over = figure(_ROWS if constant or every else ("count", text), among)
            op = "ratio" if m.aggregation == "avg" else m.aggregation
            return _Number(op, (total(among), over))
        return as_written

    def _meeting(self, met: Iterable[tuple[Condition | ConditionTree, bool]], start: str) -> Rows:
        conditions = [(self._condition(c, start), holds) for c, holds in met]
        return Group("all", tuple(x if holds else Group("none", (x,)) for x, holds in conditions))

    def _same(self, x: Rows, y: Rows) -> bool:
        """Whether two conditions of one column keep the same rows, whatever a row holds."""
        return _columns([x]) == _columns([y]) and bool(
            self.always(lambda kind: _keeps(x, kind) == _keeps(y, kind), (x, y))
        )

    def tells_apart(self, said: _Said, figures: Iterable[_Figure]) -> bool:
        """Whether `said` reads a column the figures are told apart by."""
        return any(_meet(_columns(self.every([said], f.start)), _columns(f.apart)) for f in figures)

    def counted_already(self, said: _Said, own: Sequence[Rows], start: str) -> bool:
        """Whether every row counted on `own` is of `said`."""
        rows = self.every([said], start)
        return bool(
            self.always(lambda kind: not _keep_all(own, kind) or _keep_all(rows, kind), own, rows)
        )

    def _within(
        self, said: _Said, figures: Iterable[_Figure], beside: Collection[_Said] = ()
    ) -> list[bool]:
        """Of the rows each figure counts, held to what is said `beside` it, whether all are
        of `said`."""
        return [
            self.counted_already(said, [*f.own, rows, *self.every(beside, f.start)], f.start)
            for f in figures
            for rows, times in f.times
            if times != ZERO
        ]

    def of_already(self, m: Measure, said: _Said, beside: Collection[_Said] = ()) -> bool:
        """Whether a figure of the spec counts rows of `said` alone, by what it says itself and
        held to what is said `beside` it."""
        d = self.held.get(m.definition or "")
        if d is not None and d.kind == "measures":
            return all(self._within(said, _figures(self.number(d)), [*_said_by(m), *beside]))
        if m.table is None:
            return False
        return all(self._within(said, _figures(self.made(m, m.table)), beside))

    def part(self, d: HeldDefinition, x: _Said, beside: Collection[_Said] = ()) -> _Part:
        """What the rows of a term (`x`) are of a calculation, held to what else is said
        `beside` it: of which of its figures they are the rows already."""
        figures = _figures(self.number(d))
        within = self._within(x, figures)
        if any(within):
            return "all" if all(within) else "some"
        return "none" if all(self._within(x, figures, beside)) else "either"

    def its_own(self, d: HeldDefinition, x: _Said, rest: list[_Said]) -> bool:
        """Whether a calculation held to `x`, with the `rest`, is a share of one set of rows
        over itself: said of it, it is what the share is of."""
        share = _share(self.number(d))
        return share is not None and _said_again(self, share, [x], rest)

    # In words.

    def words(self, said: Iterable[_Said]) -> str:
        return ", ".join(dict.fromkeys(self._words(x) for x in said))

    def _words(self, said: _Said) -> str:
        if said.field == "filters":
            return self._condition_words(said.item)
        if said.field == "rows_in":
            r = said.item
            of = ", ".join(self._condition_words(c) for c in r.filters)
            name = self._names.get(r.table, r.table)
            return f"{'' if r.present else '≠ '}{name}{f' ({of})' if of else ''}"
        return said.item if said.field == "used_terms" else f"≠ {said.item}"

    def _condition_words(self, c: Condition | ConditionTree) -> str:
        """A condition as it is read in any language: a column, its sign and its values; a
        comma for all of several, a stroke for any of them."""
        if isinstance(c, Condition):
            values = c.value if isinstance(c.value, list) else [c.value]
            of = c.code_set or ", ".join(values)
            return f"{self._label(c.table, c.column)} {_SIGNS.get(c.op, c.op)} {of}".strip()
        if c.items:
            joined = (", " if c.all_of else " / ").join(self._condition_words(x) for x in c.items)
            return f"≠ ({joined})" if c.none_of else joined
        if (d := self.held.get(c.definition or "")) is not None:
            return d.term
        if (x := c.columns) is not None:
            one, other = (self._label(ref.table, ref.column) for ref in (x.column, x.other))
            return f"{one} {_SIGNS.get(x.op, x.op)} {other}"
        if (n := c.compared) is not None:
            to = self._number_words(n.other) if n.other is not None else ""
            if n.value is not None:
                time = n.expression.elapsed
                to = number_said(n.value) if time is None else _so_long(n.value, time.unit)
            return f"{self._number_words(n.expression)} {_SIGNS.get(n.op, n.op)} {to}"
        if (one := c.one_row) is not None:
            each = ", ".join(self._label(one.table, name) for name in one.each)
            if one.by is None:
                return f"1 / {each}"
            by = self._label(one.table, one.by)
            return f"{by} = {'min' if one.earliest else 'max'}({by}) / {each}"
        return c.definition or ""  # one held no more

    def _number_words(self, e: Expression, inside: bool = False) -> str:
        """A number computed on a row, as it is made: a definition and a column by its name."""
        if (d := self.held.get(e.definition or "")) is not None:
            return d.term
        if e.number is not None:
            return number_said(e.number)
        if e.left is not None and e.right is not None:
            left, right = (self._number_words(x, inside=True) for x in (e.left, e.right))
            return f"({left} {e.op} {right})" if inside else f"{left} {e.op} {right}"
        if e.sqrt is not None:
            return f"√({self._number_words(e.sqrt)})"
        if e.applied is not None:
            of = [self._number_words(x) for x in e.applied_to()]
            if e.applied.name == "abs":
                return f"|{of[0]}|"
            return f"({') ^ ('.join(of)})" if of[1:] else f"{e.applied.name}({of[0]})"
        if (r := e.rounded) is not None:
            start, end = _ROUNDED_SIGNS[r.way]
            to = "" if r.unit == 1 else f" [{r.unit:g}]"
            return f"{start}{self._number_words(r.of)}{end}{to}"
        if (x := e.elapsed) is not None:
            apart = " - ".join(filter(None, map(self._moment_words, (x.end, x.start))))
            return f"({apart}, {_UNIT_SIGNS[x.unit]})" if inside else apart
        return ", ".join(dict.fromkeys(self._label(t, name) for t, name in e.columns()))

    def _moment_words(self, m: Moment) -> str:
        """A moment as it is read in any language; the day a question is asked of, by none."""
        if m.column is not None:
            return self._label(m.column.table, m.column.column)
        each = [x for x in map(self._moment_words, m.among) if x]
        if m.first_of:
            return " / ".join(each)
        if each:
            return f"{'max' if m.latest_of else 'min'}({', '.join(each)})"
        return m.day.isoformat() if m.day is not None else ""

    def _label(self, table: str, column: str) -> str:
        return labelled(self.snapshot, table, column) if table in self._tables else column


_UNIT_SIGNS = {"year": "y", "month": "mo", "day": "d", "hour": "h", "minute": "min", "second": "s"}
# A number brought down, up or to the nearest, as mathematics writes each.
_ROUNDED_SIGNS = {"down": "⌊⌋", "up": "⌈⌉", "nearest": "⌊⌉"}


def number_said(value: float) -> str:
    """A number as people write it, in all its digits (1234567, never 1.23457e+06)."""
    return format(Decimal(repr(value)).normalize(), "f")


def in_words(
    snapshot: KnowledgeSnapshot,
    held: Mapping[str, HeldDefinition],
    kept: Condition | ConditionTree | RowsIn,
) -> str:
    """What keeps rows, as it is read in any language."""
    field: _Field = "rows_in" if isinstance(kept, RowsIn) else "filters"
    return _Reader(snapshot, held).words([_Said(field, kept)])


def kept_among(
    snapshot: KnowledgeSnapshot,
    start: str,
    said: Iterable[QuerySpec | Measure | Condition],
    kept: Iterable[Condition],
) -> bool | None:
    """Of the rows of `start` that all of `said` keeps, whether each is one `kept` keeps (True)
    or none is (False), whatever rows there may be. None: some may be, or no value tells. A row
    said to be of none of some values is of one of the others, where these are all known."""
    said, kept = [*said], [*kept]
    reader = _Reader(snapshot, {}, [*said, *kept])
    of = [reader._condition(c, start) for c in kept]
    each = [_Said("filters", x) if isinstance(x, Condition) else x for x in said]
    every = [x for one in each for x in ([one] if isinstance(one, _Said) else _said_by(one))]
    asked = _bearing(of, [reader.of_the_others(x) for x in reader.every(every, start)])

    def always(holds: Callable[[Kind], bool]) -> bool:
        return reader.always(holds, of, asked) is True

    if always(lambda kind: _keep_all(of, kind) or not _keep_all(asked, kind)):
        return True
    if always(lambda kind: not (_keep_all(of, kind) and _keep_all(asked, kind))):
        return False
    return None


def none_left(
    snapshot: KnowledgeSnapshot, start: str, said: Iterable[Condition | ConditionTree]
) -> bool:
    """Whether no row of `start` is one all of `said` keep, whatever rows there may be."""
    said = [*said]
    reader = _Reader(snapshot, {}, said)
    rows = [reader._condition(c, start) for c in said]
    return reader.always(lambda kind: not _keep_all(rows, kind), (), rows) is True


def _so_long(value: float, unit: str) -> str:
    """A length of time in the longest unit it is whole in (86,400 s are 24 h); days, months and
    years are of two dates, and no hours."""
    for longer, seconds in (("hour", 3_600), ("minute", 60)):
        if unit == "second" and value and value % seconds == 0:
            value, unit = value / seconds, longer
    return f"{value:g} {_UNIT_SIGNS[unit]}"


def _bounds(rows: Iterable[Rows]) -> set[tuple[Column, Any]]:
    """The values these conditions are bounded by, each of its column."""
    return {
        (column, value)
        for test in _tests(rows)
        if test.op in _COMPARES
        for column in test.reads
        for value in test.values
    }


# A definition and what is said beside it.


@dataclass
class _Read:
    """What is said of a definition's rows, read: what is its own, said again, or what is not
    settled, and whether by leaving it one number."""

    again: list[_Said] = field(default_factory=list)
    unsettled: list[_Said] = field(default_factory=list)
    constant: bool = False


def _alike(number: _Number | _Figure) -> tuple[_Figure, _Figure] | None:
    """The two figures a number is made of, where they count one thing, each on its rows."""
    match number:
        case _Number(of=(_Figure() as one, _Figure() as other)):
            same = (one.start, one.counts) == (other.start, other.counts)
            return (one, other) if same else None
    return None


def _share(number: _Number | _Figure) -> tuple[_Figure, _Figure] | None:
    """The two figures whose ratio the number is, where they count one thing on two sets of
    rows (the reworked, of the repairs), each row as many times as any."""
    two = _alike(number)
    if two is None or isinstance(number, _Figure) or number.op != "ratio":
        return None
    return two if all(len(f.times) == 1 for f in two) else None


def _said_again(
    reader: _Reader, share: tuple[_Figure, _Figure], said: list[_Said], beside: list[_Said]
) -> bool:
    """Whether `said` is what makes the one figure of a share of the other: of the rows of
    the wider, and what else is said, it keeps those of the narrower, no more and no less."""
    start = share[0].start
    rows = reader.every(said, start)

    def makes(narrow: _Figure, wide: _Figure) -> bool:
        if reader.always(lambda kind: not _keep_all(narrow.own, kind), narrow.own):
            return False  # a calculation of no row at all: nothing said is what makes it so
        given = _bearing([*narrow.own, *wide.own, *rows], reader.every(beside, start))
        same = reader.always(
            lambda kind: (
                not _keep_all(given, kind)
                or _keep_all([*wide.own, *rows], kind) == _keep_all(narrow.own, kind)
            ),
            [*narrow.own, *wide.own],
            [*rows, *given],
        )
        return bool(same)

    return makes(*share) or makes(share[1], share[0])


def _of_one_figure(
    reader: _Reader, figures: Sequence[_Figure], said: list[_Said], beside: list[_Said]
) -> bool:
    """Whether some of `said` is, or may be, a condition one figure alone has, or some of its
    together, and says anything beside the rest: the same words then ask for the definition,
    and for it of those rows alone."""

    def same(
        f: _Figure, rows: list[Rows], own: Sequence[Rows], near: Sequence[Rows]
    ) -> bool | None:
        # Of the rows those `near` that bear on them keep, `rows` keeps the ones `own` does.
        given = _bearing([*rows, *own], near)
        return reader.always(
            lambda kind: (
                not _keep_all(given, kind) or _keep_all(rows, kind) == _keep_all(own, kind)
            ),
            [*own, *(x for x in given if x in f.own)],
            [*rows, *(x for x in given if x not in f.own)],
        )

    if any(len(x) > _MOST_CONDITIONS for x in (said, *(f.apart for f in figures))):
        return True
    for f, some in itertools.product(figures, _parts(said)):
        rows = reader.every(some, f.start)
        others = reader.every([*beside, *(x for x in said if x not in some)], f.start)
        if same(f, rows, (), others):
            continue
        near = [*others, *(x for x in f.own if x not in f.apart)]
        if any(same(f, rows, own, near) is not False for own in _parts(f.apart)):
            return True
    return False


def _parts[T](of: Sequence[T]) -> Iterator[tuple[T, ...]]:
    """Each one of these, then each two together, up to all of them."""
    for n in range(1, len(of) + 1):
        yield from itertools.combinations(of, n)


# Whether something holds of every data (None: not known), and what is said that makes it so.
type _Found = tuple[bool | None, list[_Said]]


def _any(found: Sequence[_Found]) -> _Found:
    for holds in (True, None):
        if said := [x for one, of in found if one is holds for x in of]:
            return holds, said
    return False, []


def _all(found: Sequence[_Found]) -> _Found:
    known = [holds for holds, _ in found]
    if False in known:
        return False, []
    return (None if None in known else True), [x for _, of in found for x in of]


def _left(reader: _Reader, number: _Number | _Figure, said: list[_Said]) -> tuple[_Found, _Found]:
    """What `said` leaves of the definition's number, where it is not so without it: one
    whatever the data hold (a ratio of no rows, or of rows in one proportion; a difference of
    the same), and one of what it is made of alone, another left no row."""

    def found(parts: Sequence[_Figure], holds: Callable[[Kind], bool]) -> _Found:
        own = [x for f in parts for x in (*f.own, *(rows for rows, _ in f.times))]
        start = parts[0].start
        near = _bearing(own, reader.every(said, start))
        by = [x for x in said if reader.rows(x, start) in near]
        if not by:
            return False, []
        given = reader.every(by, start)
        if reader.always(lambda kind: holds(kind) or _keep_all(given, kind), own, given):
            return False, []  # every row that keeps it from being so is left
        kept = reader.always(lambda kind: not _keep_all(given, kind) or holds(kind), own, given)
        return kept, [] if kept is False else by

    def empty(x: _Number | _Figure) -> _Found:
        if isinstance(x, _Figure):
            return found([x], lambda kind: _counted(x, kind) == 0)
        parts = [empty(y) for y in x.of]
        return _all(parts) if x.op in ("sum", "difference") else _any(parts)

    def one(x: _Number | _Figure) -> _Found:
        if isinstance(x, _Figure):
            return empty(x)
        rates: Iterable[tuple[Decimal, Decimal]] = ()
        if (two := _alike(x)) is not None and x.op not in ("sum", "product"):
            each = ([times for _, times in f.times if times] for f in two)
            rates = [(ONE, ONE)] if x.op == "difference" else itertools.product(*each)
        same = [found(two, _in(two, *rate)) for rate in dict.fromkeys(rates)] if two else []
        return _any([empty(x), *same, _all([one(y) for y in x.of if _figures(y)])])

    def parts(x: _Number | _Figure) -> Iterator[_Number | _Figure]:
        for y in () if isinstance(x, _Figure) else x.of:
            yield y
            yield from parts(y)

    return one(number), _any([one(x) for x in [*parts(number)] or [number]])


def _in(two: tuple[_Figure, _Figure], times: Decimal, by: Decimal) -> Callable[[Kind], bool]:
    """Whether of a kind of row the one counts `times` where the other counts `by`."""

    def holds(kind: Kind) -> bool:
        one, other = (_counted(f, kind) for f in two)
        return one is not None and other is not None and one * by == other * times

    return holds


def _beside(
    reader: _Reader, d: HeldDefinition, beside: list[_Said], wide: list[_Said], meant: bool
) -> _Read:
    """What is said beside a reference (`beside`) and of the whole question (`wide`), read
    against the definition (module doc, 2 and 3). `meant`: the writer was told of it, so
    what would be sent back as either of two readings narrows."""
    if not beside and not wide:
        return _Read()
    number = reader.number(d)
    figures = _figures(number)
    for start in dict.fromkeys(f.start for f in figures):
        rows = reader.every([*wide, *beside], start)
        while rows:
            group = [rows[0], *_bearing(rows[:1], rows[1:])]
            if reader.always(lambda kind, group=group: not _keep_all(group, kind), (), group):
                return _Read()  # no row is all of these: as any question saying so is told
            rows = [x for x in rows if x not in group]
    apart = [x for x in (*beside, *wide) if reader.tells_apart(x, figures)]
    rest = [x for x in (*beside, *wide) if x not in apart]

    def known(by: list[_Said]) -> bool:
        # Of the whole question, on a column nothing is known of, it is as it is written; not
        # where what is not known is which of two relationships said beside it is its own.
        if any(x in beside or any(reader.of_neither(x, f.start) for f in figures) for x in by):
            return True
        return any(
            reader.always(lambda kind, kept=kept: not _keep_all(kept, kind), (), kept) is False
            for kept in (reader.every(by, f.start) for f in figures)
        )

    def not_narrowing(said: list[_Said], own: list[_Said]) -> _Read | None:
        # Why the definition held to `said`, and the rest, is no number of those rows: None
        # where it is. `own`: those of them no figure of it may have already.
        others = [*rest, *(x for x in said if x not in own)]
        if own and not meant and _of_one_figure(reader, figures, own, others):
            return _Read(unsettled=own)
        (one, by), (_, alone) = _left(reader, number, [*said, *rest])
        if one or meant:
            return _Read(unsettled=by, constant=True) if one else None
        if one is None and any(x in by for x in said) and known(by):
            return _Read(unsettled=by)
        # Of a sum or a difference one figure left no row leaves the other's number: what a
        # question of those rows asks, and beside the definition's id either of the two.
        return _Read(unsettled=alone) if any(x in alone for x in own) else None

    why = not_narrowing([], []) or not_narrowing(apart, [x for x in apart if x in beside])
    if why is None and (flags := reader.flags(d, [*beside, *wide])):
        (one, by), _ = _left(reader, reader.number(d, flags), [*beside, *wide])
        if one:
            return _Read(unsettled=by, constant=True)
        ones = frozenset(flag for flag in flags if flag[-1] == ONE)
        own = [x for x in beside if ones & reader.flags(d, [x])]
        others = [x for x in (*beside, *wide) if x not in own]
        by_flag = _figures(reader.number(d, ones))
        if own and not meant and _of_one_figure(reader, by_flag, own, others):
            return _Read(unsettled=own)
        return _Read()
    share = _share(number)
    if why is None or share is None or len(apart) > _MOST_CONDITIONS:
        return why or _Read()
    # Some of it is the definition's own, said again, and the rest narrows: the fewest that
    # are, where they are one set alone (two would each leave a number of its own).
    found: list[list[_Said]] = []
    for some in _parts(apart):
        if found and len(some) > len(found[0]):
            break
        left = [x for x in apart if x not in some]
        if _said_again(reader, share, [*some], [*left, *rest]) and not not_narrowing(left, left):
            found.append([*some])
    return _Read(again=found[0]) if len(found) == 1 else why


# The definitions' names in the question.


def _says(text: str, words: Iterable[str]) -> bool:
    """Whether `text` holds one of `words`, spaces and hyphens aside: one of Latin letters
    where a word of the text begins ("rework" in "reworked", "CR" not in "increase"), any other
    anywhere (a name follows any word in a language written without spaces)."""
    said = _norm(text)
    for word in words:
        letters = r"[\s\-]*".join(re.escape(c) for c in _norm(word) if c.isalnum())
        pattern = (r"(?<![a-z0-9])" if word.isascii() else "") + letters
        if letters and re.search(pattern, said):
            return True
    return False


class NamesSaid:
    """The definitions a question is read with, by where it says their names, and what it
    says beside them (module doc, 1)."""

    def __init__(
        self, snapshot: KnowledgeSnapshot, definitions: Iterable[HeldDefinition], question: str
    ) -> None:
        self._snapshot = snapshot
        # Each by the names it goes by: its document's word, in any language, its short form.
        self._names = {
            d.id: [
                d.term,
                *(
                    name
                    for x in snapshot._document_definitions
                    if document_id(x.document_id, x.word) == d.id
                    for name in called(x)
                ),
            ]
            for d in definitions
        }
        self._concepts = concept_names(snapshot)
        self._named, rest = self._cut(self._names, [question], exact=True)
        # By its name without the count it ends with ("신규 고객" of "신규 고객 수") only where
        # nothing else calls it: said beside the name, it is the term's own word.
        short, self._rest = self._cut(
            {of: words for of, words in self._names.items() if of not in self._named}, rest
        )
        self._named |= short

    def _cut(
        self, names: Mapping[str, Sequence[str]], texts: Iterable[str], exact: bool = False
    ) -> tuple[dict[str, list[str]], list[str]]:
        """Where `texts` say each definition by one of `names`, the longest first, and the
        rest of them."""

        def at(name: str, piece: str) -> tuple[int, int] | None:
            if not exact:
                return definition_said_at(self._snapshot, name, piece, names=self._concepts)
            found = (said_at(self._snapshot, x, piece, exact=True) for x in word_forms(name))
            return max(filter(None, found), key=lambda at: at[1] - at[0], default=None)

        said: dict[str, list[str]] = {}
        left, rest = [*texts], []
        while left:
            piece = _norm(left.pop())
            places = [
                (place, of)
                for of, words in names.items()
                for word in dict.fromkeys(words)
                if (place := at(word, piece)) is not None
            ]
            if not places:
                rest.append(piece)
                continue
            start, end = max((x for x, _ in places), key=lambda x: x[1] - x[0])
            for place, of in places:
                if place == (start, end):
                    said.setdefault(of, []).append(piece[start:end])
            left += [piece[:start], piece[end:]]
        return said, rest

    def within(self, term: TermKnowledge, d: HeldDefinition) -> bool:
        """Whether the question says `term` as a part of a name of `d`."""
        return any(_says(piece, _words(term)) for piece in self._named.get(d.id, ()))

    def beside(self, term: TermKnowledge) -> bool:
        """Whether the question says `term` outside of the definitions' names."""
        return any(_says(piece, _words(term)) for piece in self._rest)

    def says(self, d: HeldDefinition) -> bool:
        """Whether the question says a name of `d`."""
        return d.id in self._named

    def holds(self, d: HeldDefinition, term: TermKnowledge) -> bool:
        """Whether a name of `d` says `term`, said by the question or not."""
        names = [*self._names[d.id], *self._named.get(d.id, ())]
        return any(_says(name, _words(term)) for name in names)

    def labelled(self, label: str, term: TermKnowledge) -> bool:
        """Whether the label of a figure of the spec says `term`, outside of the definitions'
        names."""
        _, rest = self._cut(self._names, [label], exact=True)
        return any(_says(piece, _words(term)) for piece in rest)


def names_own(
    snapshot: KnowledgeSnapshot,
    held: Mapping[str, HeldDefinition],
    definitions: Sequence[HeldDefinition],
    question: str,
    terms: Iterable[TermKnowledge],
) -> list[TermKnowledge]:
    """Those of `terms` the question says in the names of these definitions alone, and whose
    rows one so named counts by already (module doc, 1)."""
    reader = _Reader(snapshot, held, definitions)
    names = NamesSaid(snapshot, definitions, question)
    return [
        term
        for term in terms
        if not names.beside(term)
        and any(
            names.within(term, d)
            and reader.part(d, _Said("used_terms", term.term)) in ("all", "some")
            for d in definitions
        )
    ]


# The spec.


def _with(holder: Any, said: Sequence[_Said]) -> Any:
    """`holder` saying `said` of its rows, and nothing else."""
    fields = [name for name in _FIELDS if name in type(holder).model_fields]
    return holder.model_copy(
        update={name: [x.item for x in said if x.field == name] for name in fields}
    )


# Derived across the rows an answer shows, by which comes before or how many there are.
_ACROSS = frozenset(
    {"previous", "moving_average", "rank", "dense_rank", "percent_rank", "cume_dist", "ntile"}
)


def _as_its_own(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, measures: Sequence[Measure], of: Sequence[int]
) -> bool:
    """Whether the figures `of` are the same held each to a condition of its own as to one of
    the whole question: a group with no row of it is then one of none. Not where the groups
    are counted over, or a figure is derived across them; nor of one divided by another
    metric, which the figure's own conditions do not hold."""
    metrics = {x.id: x for x in snapshot.metrics}

    def divided(m: Measure) -> bool:
        metric = metrics.get(m.metric or "")
        return m.divide_by is not None or (metric is not None and metric.divide_by is not None)

    def across(m: Measure) -> bool:
        d = m.derive
        if d is None or not (d.op in _ACROSS or (d.op == "change_rate" and d.other is None)):
            return False
        return any(i in of for i in comes_to(measures, d.of))

    return spec.over is None and not any(
        across(m) or (i in of and divided(m)) for i, m in enumerate(measures)
    )


def rows_read(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    held: Mapping[str, HeldDefinition],
    question: str,
    told: Collection[str] = (),
) -> RowsRead:
    """`spec`, its references to calculations over many rows not written in their place yet,
    with what is said of their rows read (module doc). `told`: the definitions the writer was
    told of before it wrote this (RowsTold): what would be sent back as either of two readings
    is as it is written, a condition of every figure, and the rest is read as before."""
    layer = spec.over or spec
    asked = {
        i: d
        for i, m in enumerate(layer.measures)
        if (d := held.get(m.definition or "")) is not None
        and d.kind == "measures"
        and not other_number(m, d)
    }
    if not asked:
        return RowsRead(spec)
    reader = _Reader(snapshot, held, [spec, *asked.values()])
    names = NamesSaid(snapshot, {d.id: d for d in asked.values()}.values(), question)
    beside = {i: _said_by(layer.measures[i]) for i in asked}
    # A term of the whole question is counted within where its rows are: the inner query's.
    wide = _said_by(layer) + ([x for x in _said_by(spec) if _is_term(x)] if spec.over else [])
    others = [i for i, m in enumerate(layer.measures) if m.derive is None and m.labels is None]
    moves = _as_its_own(snapshot, spec, layer.measures, [i for i in others if i not in asked])
    first = dict(beside)
    changed: dict[int, list[_Said]] = {}
    again: dict[str, list[_Said]] = {}
    unsettled: list[Unsettled] = []
    doubts: list[_Said] = []

    def left_out(d: HeldDefinition, said: Iterable[_Said]) -> None:
        again.setdefault(d.id, []).extend(said)

    def not_read(i: int, said: Sequence[_Said], code: str, by: str = "") -> None:
        at = f"{'over.' if spec.over else ''}measures[{i}]"
        unsettled.append(Unsettled(asked[i], at, reader.words(said), code, by))
        doubts.extend(said)

    def saying(of: Mapping[int, Sequence[_Said]], whole: Sequence[_Said]) -> QuerySpec:
        """The spec, each figure of these saying this of its rows, and the whole question."""
        measures = [_with(m, of[i]) if i in of else m for i, m in enumerate(layer.measures)]
        found = layer.model_copy(update={"measures": measures})
        if whole != wide:
            found = _with(found, whole)
        if spec.over is None:
            assert isinstance(found, QuerySpec)
            return found
        terms = {
            name: [x.item for x in whole if x.field == name]
            for name in ("used_terms", "excluded_terms")
        }
        return spec.model_copy(update={"over": found} | (terms if whole != wide else {}))

    def written(i: int) -> list[_Said]:
        """The conditions a figure is held to as they are written, its own and those of the
        whole question."""
        return [x for x in (*wide, *_said_by(layer.measures[i])) if not _is_term(x)]

    def held_to(i: int, x: _Said) -> bool:
        """Whether the conditions written keep a calculation to the rows of a term."""
        return all(reader._within(x, _figures(reader.number(asked[i])), written(i)))

    def of_another(i: int, x: _Said, term: TermKnowledge) -> bool:
        """Whether what the question says beside a calculation's name, a term of it, may be of a
        figure beside: one called so, or of it already."""
        near = [layer.measures[j] for j in others if j != i]
        return (
            x.field == "used_terms"
            and names.holds(asked[i], term)
            and any(names.labelled(m.label, term) or reader.of_already(m, x) for m in near)
        )

    # 1. A term of a definition's name, or that the question says nowhere else.
    def in_name(i: int, x: _Said) -> _Part | None:
        """What a term is of the calculation; None where it is read as any condition is."""
        d, term = asked[i], reader.term(x)
        if term is None:
            return None
        outside = names.beside(term)
        if outside and (x.field == "excluded_terms" or not names.holds(d, term)):
            return None
        doubt: _Part = "none" if d.id in told else "either"
        part = reader.part(d, x, written(i))
        if part != "some":
            return doubt if part == "either" else part
        if outside and names.says(d) and not of_another(i, x, term):
            return None  # said beside the name too, it is of the rows
        # What it is a share of is its own. Of any other the words do not tell: they may say the
        # rows by others than the term's. Its condition written too says them.
        if reader.its_own(d, x, [y for y in (*wide, *beside[i]) if y.item != x.item]):
            return part
        return None if held_to(i, x) else doubt

    # What of these may be the definition's own or the rows it is counted on.
    doubted: dict[int, list[_Said]] = {i: [] for i in asked}
    for i, d in asked.items():
        for x, part in [(x, in_name(i, x)) for x in beside[i]]:
            if part == "some":
                left_out(d, [x])
            elif part == "either":
                doubted[i].append(x)
            else:
                continue
            beside[i] = changed[i] = [y for y in beside[i] if y != x]
    kept = list(wide)
    # Those a definition counts by already, where a figure beside it takes none of its own; and
    # those said of a definition as beside its id: the question says them of no rows, or maybe of
    # a figure beside, and the condition of theirs that is written may be the definition's own.
    fixed: dict[int, list[_Said]] = {i: [] for i in asked}
    as_beside: dict[int, list[_Said]] = {i: [] for i in asked}
    for x in wide:
        if (term := reader.term(x)) is None:
            continue
        parts = {i: in_name(i, x) for i in asked}
        if either := [i for i, part in parts.items() if part == "either"]:
            kept.remove(x)
            for i in either:
                doubted[i].append(x)
            continue
        owners = [i for i, part in parts.items() if part == "some"]
        if not owners:
            for i in asked:
                if not names.beside(term) or of_another(i, x, term):
                    as_beside[i].append(x)
            continue  # every figure is held to it, as it is written
        # The other figures: held to it where the label, or a definition's name, says it, or
        # of it already; of any other it is not known.
        rest = [i for i in others if i not in owners]
        its = [
            i
            for i in rest
            if parts.get(i) == "none" or names.labelled(layer.measures[i].label, term)
        ]
        unknown = [
            i
            for i in rest
            if i not in its and not reader.of_already(layer.measures[i], x, written(i))
        ]
        if (its or unknown) and not moves:
            for i in owners:
                fixed[i].append(x)
            continue
        kept.remove(x)
        if unknown:
            labels = ", ".join(f"'{layer.measures[i].label}'" for i in unknown)
            not_read(owners[0], [x], BESIDE, labels)
            continue
        left_out(asked[owners[0]], [x])
        for i in its:
            said = changed.get(i, _said_by(layer.measures[i]))
            if (x.field, x.item) in ((y.field, y.item) for y in said):
                continue  # it says so itself
            changed[i] = [*said, x]
            if i in asked:
                beside[i] = changed[i]
    # 2 and 3. By the rows.
    own: dict[int, list[_Said]] = {}
    for i, d in asked.items():
        of_all = [x for x in kept if x not in as_beside[i]]
        read = _beside(reader, d, [*beside[i], *as_beside[i]], of_all, d.id in told)
        own[i] = [x for x in read.again if x in kept]
        if own[i] and not moves:
            read = _Read(unsettled=own[i], constant=True)  # held to it, it is one number
        elif fixed[i] and not read.unsettled and d.id not in told:
            read = _Read(unsettled=fixed[i])
        if of_it := [*doubted[i], *read.unsettled]:
            # Told as what it is where the writer says these are the rows it is counted on.
            narrowed = _beside(reader, d, [*beside[i], *doubted[i]], kept, meant=True)
            constant = read.constant or narrowed.constant
            not_read(i, of_it, CONSTANT if constant else UNSETTLED)
            continue
        left_out(d, read.again)
        if any(x in beside[i] for x in read.again):
            beside[i] = changed[i] = [x for x in beside[i] if x not in read.again]
    if unsettled:
        left = {i: [x for x in said if x not in doubts] for i, said in first.items()}
        without = saying(left, [x for x in wide if x not in doubts])
        both = frozenset(u.definition.id for u in unsettled if u.code != BESIDE)
        return RowsRead(spec, unsettled=tuple(unsettled), told=RowsTold(both, without))
    # What the whole question says that is a definition's own stays with the other figures.
    moved = [x for x in kept if any(x in said for said in own.values())]
    for i in others if moved else ():
        said = changed.get(i, _said_by(layer.measures[i]))
        changed[i] = [*said, *(x for x in moved if x not in own.get(i, ()))]
    kept = [x for x in kept if x not in moved]
    if not changed and kept == wide:
        return RowsRead(spec)
    return RowsRead(
        saying(changed, kept),
        tuple(
            note("held.restated", term=held[of].term, said=reader.words(said))
            for of, said in again.items()
            if said
        ),
        restated=tuple(
            dict.fromkeys(x.item for said in again.values() for x in said if _is_term(x))
        ),
        conditions=tuple(x.item for x in moved if x.field == "filters"),
    )


def _is_term(said: _Said) -> bool:
    return said.field in ("used_terms", "excluded_terms")


def _all_of_both(
    reader: _Reader, spec: QuerySpec, i: int, rows: Sequence[Sequence[str | None]]
) -> bool:
    """Whether every row a share counted is of both its figures, in each row of the answer
    (`rows`: its figures alone): by the numbers of the two; or, of a rate written as one
    average, by its own, the one a row of the numerator has, where it is not shown rounded."""
    derive = spec.measures[i].derive
    read = (i, None, ONE) if derive is None else _rate(derive)
    if read is None:
        return False
    of, over, scale = read
    m = spec.measures[of]
    made = reader.made(m, m.table or "")
    counted: list[tuple[str | None, str | None]]
    if over is None:
        share = _share(made)
        if m.decimals is not None or (share is not None and {*share[0].own} == {*share[1].own}):
            return False
        counted = [(row[of], "1") for row in rows if row[of] is not None]
    else:
        other = spec.measures[over]
        share = _share(_Number("ratio", (made, reader.made(other, other.table or ""))))
        counted = [(row[of], row[over]) for row in rows]
    if share is None:
        return False
    times, by = (f.times[0][1] or ZERO for f in share)
    return (
        times * scale in (by, 100 * by)
        and all(Decimal(a or 0) * by == Decimal(b or 0) * times for a, b in counted)
        and any(Decimal(b or 0) for _, b in counted)  # a group may have no such row
    )


def answer_notes(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec | None,
    columns: Sequence[str],
    rows: Sequence[Sequence[str | None]],
) -> list[Note]:
    """What an answer says of the calculations it counted on the rows its question says
    beside them: which these are, and where they left both figures of a share the same rows
    (which the knowledge does not tell before they are counted)."""
    if spec is None:
        return []
    layers = [spec, *([spec.over] if spec.over else [])]
    if not any(tag_of(m) for layer in layers for m in layer.measures):
        return []
    reader = _Reader(snapshot, held_in(snapshot), [spec])

    def narrowed(m: Measure) -> list[_Said]:
        if m.narrowed is None:
            return []
        said = _said_by(Measure.model_validate({**m.narrowed.said, "label": m.label}))
        return [x for x in said if reader.of_rows(x)]

    notes = [
        note("held.narrowed", measure=m.label, conditions=reader.words(said))
        for layer in layers
        for m in layer.measures
        if (said := narrowed(m))
    ]
    first = len(columns) - len(spec.measures)
    if first != len(spec.dimensions):
        return notes
    figures = [row[first:] for row in rows]
    return notes + [
        note("held.same_rows", measure=m.label)
        for i, m in enumerate(spec.measures)
        if tag_of(m)
        and any(map(reader.of_rows, [*narrowed(m), *_said_by(spec)]))
        and _all_of_both(reader, spec, i, figures)
    ]
