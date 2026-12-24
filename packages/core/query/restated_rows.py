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

1. A term (`used_terms`) that is a word of the definition's name ("재작업" in "재작업률은?") is
   read by what the calculation counts of its rows (`_Reader.part`). Where a figure counts rows
   of the term alone, and another does not, it is the definition's own: the name says what the
   document defined, not a second condition. Where every figure does, it takes nothing away,
   and stays. Where none does, the document and the person may mean two things by one word
   ("신규 고객 비율", by the day they joined and by a flag), and both conditions together would
   give the number of neither. It narrows, as any condition does, only where these are the
   person's own number (the rows the document counts are all of one condition, and the person's
   some of them: "신규 고객 수" with the test accounts, and without), or where what the
   calculation counts over (of a ratio, what it is divided by; of any other number, each of its
   figures) is all there are, by no condition, of what the term calls:
   - by the knowledge: a row of the table, or what is counted once each, is an instance of the
     concept that goes by the term, as the rows the person's are some of are ("고객", no test
     account, of "고객 이탈률" over the rows of the customers, and of "고객당 반품액");
   - by the document: a count of the rows the person's are some of, or of their keys, is called
     so ("전체 고객 수"). One whose label only speaks of it is not ("전체 건수(신규 고객
     포함)"), nor is a sum.
   Else it is sent back, unless a condition written beside it holds the figures to its rows. A
   condition the document counts over by may be what it means by the word ("총 고객 수", of
   those who bought), or may not ("VIP 고객 수"): that is the writer's to read. So it is where
   any figure so chosen is called by the term alone.
   All by the names a definition, a concept and a term go by, in any language, and no other
   words. Said outside of the name too, a term is of the figure beside that is called by it, or
   held to it ("the rework rate, and the hours of a rework"), and the definition reads it by
   its name still. Where no figure is, it is read as any condition is, but one the calculation
   does not say is sent back here too; and one it counts by already is its own in a question
   that names no definition (a follow-up: "and the share of reworks by line?").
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
   of the average of a column no value is listed of, held to one number ("= 1"): where it is a
   flag, that is the definition's own condition.

What the values do not tell is not guessed: "!= N" keeps the rows of no value and of a value
not listed, which "= Y" does not, and "like Y%" those of a text beginning so, and the knowledge
says neither that there are such rows nor that there is none; so of a condition that reads such
a column it is sent back, and of any other column nothing is lost by narrowing. What is sent
back is written once more, told both readings; written so again it is refused, the person told
what to settle.

What the whole question says holds every figure of it to its rows, the definition's too: it is
read as what is said beside is, but

- one that is the definition's own goes to the other figures of the question alone ("the
  repairs and the rework rate, of the reworked": 2, and 2 of 8), or is sent back where one of
  these would be another figure so (`_as_its_own`). A term said in the name alone goes to those
  its words are said of, by their label or by the name of a definition that does not count by
  it; where of one figure nothing says whether it is of the term, it is sent back, never lost
  of it unsaid;
- a number of its own it gives ("the hours per repair, of the reworked") is as it is written,
  and so is one on a column nothing is known of.
"""

import itertools
import operator
import re
from collections.abc import Callable, Collection, Hashable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Any, Literal, get_args

from core.analysis.interpret import Aggregation
from core.knowledge.document_definitions import called, concept_names, named, said_at, stem
from core.knowledge.labels import labelled, note_names
from core.knowledge.model import (
    Concept,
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
from core.query.notes import Note, note
from core.query.plan.held import canonical, decimal_of, expanded, other_number
from core.query.plan.resolve_tables import candidate_paths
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
    QuerySpec,
    RowsIn,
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

# What is told, and what a person is told where it is written so again.
UNSETTLED, CONSTANT = "held.rows_unsettled", "held.rows_constant"
NAME, BESIDE = "held.name_unsettled", "held.beside_unsettled"


@dataclass(frozen=True)
class Unsettled:
    """What is said beside a reference (`at`) to a definition that is not read: the
    conditions (`said`), and why (`code`): they ask for either of two numbers, or leave the
    definition one whatever the data hold, or are a word of its name its calculation does not
    count by, or its own and may be of the figures `beside` it too, by their labels."""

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
class RowsRead:
    """A spec with what its references say of their rows read (module doc): the conditions of
    a definition's own left out, the notes saying each, what is sent back, the terms left
    out, by the names the spec wrote (`restated`: said of the question's words, as used), and
    the whole question's conditions left out of it (`conditions`: held to its other figures,
    and still what the question says)."""

    spec: QuerySpec
    notes: tuple[Note, ...] = ()
    unsettled: tuple[Unsettled, ...] = ()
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
        said = {"said" if first.code in (NAME, BESIDE) else "conditions": first.said}
        if first.code == BESIDE:
            said["measures"] = first.beside
        return first.code, {"term": first.definition.term, **said}


_BOTH_READINGS = (
    "\n정의 그대로의 수를 묻는 질문이면 그 조건을 빼세요. 그 조건인 행만으로 정의의 모든 수를 센 "
    "값을 묻는 질문이면 id로 가리키지 말고, 정의의 수치들과 그 계산(derive)을 measures에 직접 쓰고 "
    "수치마다 그 조건을 함께 거세요. 질문이 어느 쪽인지 말하지 않으면 clarify로 물어보세요."
)
_TOLD = {
    UNSETTLED: (
        f"[{UNSETTLED}] 자료가 정한 계산을 id로 가리키면서, 그 계산의 일부 수에만 이미 든 조건과 "
        "겹치는 조건을 함께 썼습니다. 정의의 조건을 다시 말한 것인지, 정의의 모든 수를 그 행만으로 "
        "세라는 것인지 정할 수 없습니다:\n{said}" + _BOTH_READINGS
    ),
    CONSTANT: (
        f"[{CONSTANT}] 자료가 정한 계산을 id로 가리키면서 함께 쓴 조건의 행만 세면, 그 계산은 "
        "데이터와 상관없이 늘 같은 값이 됩니다(분자와 분모가 같은 행을 세거나 한쪽에 셀 행이 "
        "없습니다):\n{said}" + _BOTH_READINGS
    ),
    NAME: (
        f"[{NAME}] 자료가 정한 계산의 이름에 든 용어를 그 계산에 걸었는데, 정의의 계산에는 이 "
        "조건이 없고, 세는 대상이 그 용어라는 근거도 없습니다. 정의의 이름일 뿐인지, 그 조건인 "
        "행만 세라는 것인지 정할 수 없습니다:\n{said}\n정의 그대로의 수를 묻는 질문이면 그 용어를 "
        "빼세요. "
        "질문 전체에 쓴 용어이면 거기서 빼고, 그 용어의 행만 세는 옆 수치의 used_terms에 쓰세요. "
        "그 조건인 행만 세는 질문이면 용어를 그대로 두고 그 조건을 filters에도 쓰세요. 질문이 "
        "어느 쪽인지 말하지 않으면 clarify로 물어보세요."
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


def _asked(conditions: Iterable[Condition | ConditionTree]) -> Iterator[Condition | ConditionTree]:
    """The conditions every row kept meets, those of an all_of one by one."""
    for c in conditions:
        if isinstance(c, ConditionTree) and c.all_of:
            yield from _asked(c.all_of)
        else:
            yield c


def _said_by(holder: QuerySpec | InnerQuery | Measure) -> list[_Said]:
    """What `holder` says of its rows, each condition they all meet on its own."""
    return [
        _Said(name, item)
        for name in _FIELDS
        for item in (_asked(holder.filters) if name == "filters" else getattr(holder, name, []))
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
# condition calls either, a sign where a pattern takes any one and a letter of a longer word.
_OTHER, _NEXT, _ANY, _BESIDE = "\U0010ffff", "\x00", "\ue000", "\u3400"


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
    rows it is of; None: by a number of its own). `every`: whether that is all there are, by
    no condition. `apart`: those of its conditions not every figure of the definition has.
    `label`: what the definition calls it, a figure of its own. `thing`: the column whose values
    it counts once each (None: those of an expression)."""

    start: str
    counts: tuple[Hashable, str]
    own: tuple[Rows, ...]
    times: tuple[tuple[Rows, Decimal | None], ...]
    every: bool = False
    apart: tuple[Rows, ...] = ()
    label: str = ""
    thing: tuple[str, str | None] | None = None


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


def _above(number: _Number | _Figure) -> list[_Figure]:
    """The figures above the line of a number."""
    if isinstance(number, _Figure):
        return [number]
    of = number.of[:1] if number.op == "ratio" else number.of
    return [f for x in of for f in _above(x)]


def _over(number: _Number | _Figure) -> list[_Figure]:
    """The figures a number is counted over: those a ratio is divided by, every one of a number
    divided by none ("the hours of rework, less those of repair")."""
    if isinstance(number, _Figure):
        return [number]
    below = [f for x in number.of[1:] for f in _above(x)] if number.op == "ratio" else []
    return below or [f for x in number.of for f in _over(x)]


def _counted(f: _Figure, kind: Kind) -> Decimal | None:
    """How many times a figure counts a row (0: not at all), or None: by its own number."""
    if not _keep_all(f.own, kind):
        return ZERO
    return next((times for rows, times in f.times if _keeps(rows, kind)), None)


class _Reader:
    """What is said of rows, read by one knowledge: each condition as tests of a row, and
    whether something holds of every kind of row there may be."""

    def __init__(self, snapshot: KnowledgeSnapshot, held: Mapping[str, HeldDefinition]) -> None:
        self.snapshot = snapshot
        self.held = held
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
        """The concept `said` counts within, where it is one people defined."""
        if said.field != "used_terms":
            return None
        return _listed(self.snapshot, self._terms, said.item)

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
        d = self.held.get(c.definition or "")
        if d is not None and d.kind == "condition":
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
        """The relationships from `start` to `table` where they are one."""
        ways = candidate_paths(self.snapshot, start, table)
        return ways[0] if len(ways) == 1 else None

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
        """The definition's own number, by its figures, each of `flags` read as one."""
        if (d.id, flags) not in self._numbers:
            made: list[_Number | _Figure] = []
            for m in d.measures:
                if m.derive is not None:
                    of = (m.derive.of, m.derive.other)
                    made.append(
                        _computed(m.derive.formula, made)
                        if m.derive.formula is not None
                        else _Number(m.derive.op, tuple(made[i] for i in of if i is not None))
                    )
                    continue
                one = self.made(m, m.table or d.table, flags)
                if isinstance(one, _Figure):
                    one.label = m.label  # of one made of two, neither's
                made.append(one)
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
            every = not (own or conditions) and len(times) == 1
            return _Figure(start, (counts, rest), (*own, *conditions), tuple(times), every)

        table = self._tables.get(start)
        if m.aggregation in ("count", "count_distinct"):
            if table is not None and table.key_verified and table.key_columns == [m.column]:
                return figure(_ROWS)  # the key of a table counted is its rows counted
            if m.aggregation == "count" and m.column is None:
                return figure(_ROWS)
            if m.aggregation == "count":  # of a column, the rows it has a value on
                valued = Condition(table=start, column=m.column, op="is not null")
                of_column = figure(_ROWS, [self._condition(valued, start)])
                of_column.every = not own
                return of_column
        text = "" if e is None else e.model_dump_json(exclude_none=True)
        as_written = figure((m.aggregation, text, m.denominator_scope))
        if m.aggregation == "count_distinct":
            as_written.thing = (start, m.column)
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

    def part(
        self,
        d: HeldDefinition,
        term: TermKnowledge,
        names: NamesSaid,
        beside: Collection[_Said] = (),
    ) -> _Part:
        """What a concept the definition's name says is of its calculation, held to what else
        is said `beside` it."""
        said, figures = _Said("used_terms", term.term), _figures(self.number(d))
        within = self._within(said, figures)
        if any(within):
            return "all" if all(within) else "some"
        if all(self._within(said, figures, beside)):
            return "none"
        # The table whose rows the person's are some of.
        its = whole_of(self.snapshot, term).table
        # Of the rows of it the document counts, all by one condition, those the person means
        # alone are the person's number.
        if not any(f.apart for f in figures) and all(
            f.start == its and self._narrower(said, f) for f in figures
        ):
            return "none"
        # Rows it chooses and calls by the concept alone are what the document means by it.
        another = any(not f.every and names.is_of(f.label, term) for f in figures)
        return "none" if not another and self._counted_over(d, term, its, names) else "either"

    def _narrower(self, said: _Said, f: _Figure) -> bool:
        """Whether every row of `said` is one the figure counts, each as many times, by a
        condition of its own; or by none, of a count: what a sum, or an average, of all there
        are is of, it does not say."""
        if len(f.times) > 1 or (f.every and f.counts[0] != _ROWS and f.thing is None):
            return False
        rows = self.every([said], f.start)
        return bool(
            self.always(
                lambda kind: not _keep_all(rows, kind) or _keep_all(f.own, kind), f.own, rows
            )
        )

    def _counted_over(
        self, d: HeldDefinition, term: TermKnowledge, its: str | None, names: NamesSaid
    ) -> bool:
        """Whether the knowledge, or the document, says that what the calculation counts over
        is all there are of what the term, some of the rows of `its`, calls (module doc, 1)."""
        number = self.number(d)
        whole = isinstance(number, _Figure)
        bindings = [
            b
            for c in names.concepts(term)
            if any(b.identity and b.table == its for b in c.bindings)
            for b in c.bindings
        ]
        instances = {b.table for b in bindings if b.identity}
        named = {(b.table, b.columns[0]) for b in bindings if len(b.columns) == 1}
        keys = {
            (j.child_table, j.pairs[0][0])
            for j in self.snapshot.joins
            if j.parent_table == its and len(j.pairs) == 1
        }

        def called(f: _Figure) -> bool:
            """Whether a figure is of all there are, by no condition, of what the term calls."""
            counted = f.start == its if f.counts[0] == _ROWS else f.thing in keys
            return f.every and (
                f.start in instances
                or f.thing in named
                or (counted and names.calls(f.label, term, d, whole))
            )

        return all(map(called, _over(number)))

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
            to = self._number_words(n.other) if n.other is not None else f"{n.value:g}"
            return f"{self._number_words(n.expression)} {_SIGNS.get(n.op, n.op)} {to}"
        return c.definition or ""  # one held no more

    def _number_words(self, e: Expression, inside: bool = False) -> str:
        """A number computed on a row, as it is made: a definition and a column by its name."""
        if (d := self.held.get(e.definition or "")) is not None:
            return d.term
        if e.number is not None:
            return f"{e.number:g}"
        if e.left is not None and e.right is not None:
            left, right = (self._number_words(x, inside=True) for x in (e.left, e.right))
            return f"({left} {e.op} {right})" if inside else f"{left} {e.op} {right}"
        if e.sqrt is not None:
            return f"√({self._number_words(e.sqrt)})"
        return ", ".join(dict.fromkeys(self._label(t, name) for t, name in e.columns()))

    def _label(self, table: str, column: str) -> str:
        return labelled(self.snapshot, table, column) if table in self._tables else column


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


def _beside(reader: _Reader, d: HeldDefinition, beside: list[_Said], wide: list[_Said]) -> _Read:
    """What is said beside a reference (`beside`) and of the whole question (`wide`), read
    against the definition (module doc, 2 and 3)."""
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
        # Of the whole question, on a column nothing is known of, it is as it is written.
        return any(x in beside for x in by) or any(
            reader.always(lambda kind, kept=kept: not _keep_all(kept, kind), (), kept) is False
            for kept in (reader.every(by, f.start) for f in figures)
        )

    def not_narrowing(said: list[_Said], own: list[_Said]) -> _Read | None:
        # Why the definition held to `said`, and the rest, is no number of those rows: None
        # where it is. `own`: those of them no figure of it may have already.
        others = [*rest, *(x for x in said if x not in own)]
        if own and _of_one_figure(reader, figures, own, others):
            return _Read(unsettled=own)
        (one, by), (_, alone) = _left(reader, number, [*said, *rest])
        if one or (one is None and any(x in by for x in said) and known(by)):
            return _Read(unsettled=by, constant=bool(one))
        # Of a sum or a difference one figure left no row leaves the other's number: what a
        # question of those rows asks, and beside the definition's id either of the two.
        return _Read(unsettled=alone) if any(x in alone for x in own) else None

    why = not_narrowing([], []) or not_narrowing(apart, [x for x in apart if x in beside])
    if why is None and (flags := reader.flags(d, [*beside, *wide])):
        (one, by), _ = _left(reader, reader.number(d, flags), [*beside, *wide])
        return _Read(unsettled=by, constant=True) if one else _Read()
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


def _says(text: str, words: Iterable[str], *, last: bool = False) -> bool:
    """Whether `text` holds one of `words` (`last`: ends with it), spaces and hyphens aside: one
    of Latin letters where a word of the text begins ("rework" in "reworked", "CR" not in
    "increase"), any other anywhere (a name follows any word in a language written without
    spaces)."""
    said = _norm(text)
    for word in words:
        letters = r"[\s\-]*".join(re.escape(c) for c in _norm(word) if c.isalnum())
        pattern = (r"(?<![a-z0-9])" if word.isascii() else "") + letters
        if letters and re.search(pattern + (r"\s*$" if last else ""), said):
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

    def concepts(self, term: TermKnowledge) -> list[Concept]:
        """The concepts of the knowledge that go by `term`, by a name no other one has."""
        return [
            c
            for c in self._snapshot.concepts
            if any(named(word, name) for word in _words(term) for name in self._concepts[c.name])
        ]

    def holds(self, d: HeldDefinition, term: TermKnowledge) -> bool:
        """Whether a name of `d` says `term`, said by the question or not."""
        names = [*self._names[d.id], *self._named.get(d.id, ())]
        return any(_says(name, _words(term)) for name in names)

    def is_of(self, label: str, term: TermKnowledge) -> bool:
        """Whether a figure's label is `term` itself, with no more than a count's ending."""
        return any(named(word, form) for word in _words(term) for form in word_forms(label))

    def calls(self, label: str, term: TermKnowledge, d: HeldDefinition, whole: bool) -> bool:
        """Whether a figure of `d` is called by `term` or by a word more before it: its label
        ends with the term, or with it and a count's ending ("전체 고객 수"). What a bracket adds
        is not what it is called, nor is the definition's name, but of its one figure (`whole`)."""
        _, rest = self._cut({d.id: self._names[d.id]}, [label], exact=True)
        texts = [_norm(x).partition("(")[0] for x in (*rest, *(self._names[d.id] if whole else ()))]
        return any(_says(x, _words(term), last=True) for t in texts for x in (t, stem(t.strip())))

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
    reader, names = _Reader(snapshot, held), NamesSaid(snapshot, definitions, question)
    return [
        term
        for term in terms
        if not names.beside(term)
        and any(
            names.within(term, d) and reader.part(d, term, names) in ("all", "some")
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
        if d is None or d.of not in of:
            return False
        return d.op in _ACROSS or (d.op == "change_rate" and d.other is None)

    return spec.over is None and not any(
        across(m) or (i in of and divided(m)) for i, m in enumerate(measures)
    )


def rows_read(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    held: Mapping[str, HeldDefinition],
    question: str,
) -> RowsRead:
    """`spec`, its references to calculations over many rows not written in their place yet,
    with what is said of their rows read (module doc)."""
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
    reader = _Reader(snapshot, held)
    names = NamesSaid(snapshot, {d.id: d for d in asked.values()}.values(), question)
    beside = {i: _said_by(layer.measures[i]) for i in asked}
    # A term of the whole question is counted within where its rows are: the inner query's.
    wide = _said_by(layer) + ([x for x in _said_by(spec) if _is_term(x)] if spec.over else [])
    others = [i for i, m in enumerate(layer.measures) if m.derive is None and m.labels is None]
    moves = _as_its_own(snapshot, spec, layer.measures, [i for i in others if i not in asked])
    changed: dict[int, list[_Said]] = {}
    again: dict[str, list[_Said]] = {}
    unsettled: list[Unsettled] = []

    def left_out(d: HeldDefinition, said: Iterable[_Said]) -> None:
        again.setdefault(d.id, []).extend(said)

    def not_read(i: int, said: Sequence[_Said], code: str, by: str = "") -> None:
        at = f"{'over.' if spec.over else ''}measures[{i}]"
        unsettled.append(Unsettled(asked[i], at, reader.words(said), code, by))

    def written(i: int) -> list[_Said]:
        """The conditions a figure is held to as they are written, its own and those of the
        whole question."""
        return [x for x in (*wide, *_said_by(layer.measures[i])) if not _is_term(x)]

    # 1. A term that is a word of a definition's name.
    def in_name(i: int, x: _Said) -> _Part | None:
        """What a term is of the calculation it is a word of the name of; None where it is
        read as any condition is."""
        d, term = asked[i], reader.term(x)
        if term is None or not names.holds(d, term):
            return None
        part, outside = reader.part(d, term, names, written(i)), names.beside(term)
        # Asked of by no name, what the definition counts by already is what it is asked by.
        if part == "either" or (part == "some" and outside and not names.says(d)):
            return part
        # Said beside the name too, it is said of a figure beside that is of it.
        near = [layer.measures[j] for j in others if j != i]
        alone = not outside or any(
            names.labelled(m.label, term) or reader.of_already(m, x) for m in near
        )
        return part if alone and names.within(term, d) else None

    for i, d in asked.items():
        for x, part in [(x, in_name(i, x)) for x in beside[i]]:
            if part == "some":
                left_out(d, [x])
            elif part == "either":
                not_read(i, [x], NAME)
            else:
                continue
            beside[i] = changed[i] = [y for y in beside[i] if y != x]
    kept = list(wide)
    # Those a definition counts by already, where a figure beside it takes none of its own.
    fixed: dict[int, list[_Said]] = {i: [] for i in asked}
    for x in wide:
        if (term := reader.term(x)) is None:
            continue
        parts = {i: in_name(i, x) for i in asked}
        if untold := [i for i, part in parts.items() if part == "either"]:
            kept.remove(x)
            for i in untold:
                not_read(i, [x], NAME)
            continue
        owners = [i for i, part in parts.items() if part == "some"]
        if not owners:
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
            changed[i] = [*changed.get(i, _said_by(layer.measures[i])), x]
            if i in asked:
                beside[i] = changed[i]
    # 2 and 3. By the rows.
    own: dict[int, list[_Said]] = {}
    for i, d in asked.items():
        read = _beside(reader, d, beside[i], kept)
        own[i] = [x for x in read.again if x in kept]
        if own[i] and not moves:
            read = _Read(unsettled=own[i], constant=True)  # held to it, it is one number
        elif fixed[i] and not read.unsettled:
            read = _Read(unsettled=fixed[i])
        if read.unsettled:
            not_read(i, read.unsettled, CONSTANT if read.constant else UNSETTLED)
            continue
        left_out(d, read.again)
        if any(x in beside[i] for x in read.again):
            beside[i] = changed[i] = [x for x in beside[i] if x not in read.again]
    if unsettled:
        return RowsRead(spec, unsettled=tuple(unsettled))
    # What the whole question says that is a definition's own stays with the other figures.
    moved = [x for x in kept if any(x in said for said in own.values())]
    for i in others if moved else ():
        said = changed.get(i, _said_by(layer.measures[i]))
        changed[i] = [*said, *(x for x in moved if x not in own.get(i, ()))]
    kept = [x for x in kept if x not in moved]
    if not changed and kept == wide:
        return RowsRead(spec)
    measures = [_with(m, changed[i]) if i in changed else m for i, m in enumerate(layer.measures)]
    layer = layer.model_copy(update={"measures": measures})
    if kept != wide:
        layer = _with(layer, kept)
        if spec.over:
            spec = spec.model_copy(
                update={
                    name: [x.item for x in kept if x.field == name]
                    for name in ("used_terms", "excluded_terms")
                }
            )
    found = spec.model_copy(update={"over": layer}) if spec.over else layer
    assert isinstance(found, QuerySpec)
    return RowsRead(
        found,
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
    reader = _Reader(snapshot, held_in(snapshot))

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
