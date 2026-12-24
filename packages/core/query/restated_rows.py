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

It is read so:

1. A term (`used_terms`) the question says only as a part of the definition's name ("재작업"
   in "재작업률은?") is the definition's, whichever figure has it: the name says what the
   document defined, not a second condition. Found by the names a definition and a term go
   by, in any language, and no other words; where the question names no definition (a
   follow-up), or says the term outside of the name too, it is read as any condition is.
2. A condition that reads a column the figures are told apart by is compared by the kinds of
   rows the knowledge says there may be (`_Reader.always`): each value of each column the
   conditions tell apart. Where the definition is a share (the ratio of one count, or sum, on
   two sets of rows) and the condition leaves of the one set exactly the other, it is said
   again: it alone, what is said with it narrowing ("5 hours or more" and "100 or less",
   beside the share of 5 hours or more). Where it is the condition of one of the figures
   otherwise (a sum of the reworked over a count of all, one of two conditions, a
   difference), the same words ask for either number: it is sent back.
3. Any other narrows. Not to nothing: where no row of a figure could be left, or both
   figures of a share would count the same rows, the number is one whatever the data hold
   (always 0, always 1), and it is sent back.

What the values do not tell is not guessed: "!= N" keeps the rows of no value and of a value
not listed, which "= Y" does not, and "like Y%" those of a text beginning so, and the knowledge
says neither that there are such rows nor that there is none; so of a condition that reads such
a column it is sent back, and of any other column nothing is lost by narrowing. What is sent
back is written once more, told both readings; written so again it is refused, the person told
what to settle.

What the whole question says holds every figure of it to its rows, the definition's too: it is
read as what is said beside is, but one that is the definition's own goes to the other figures
of the question alone ("the repairs and the rework rate, of the reworked": 2, and 2 of 8), or
is sent back where one of these would be another figure so (`_as_its_own`); and a number of
its own it gives ("the hours per repair, of the reworked") is as it is written.
"""

import itertools
import operator
import re
from collections.abc import Callable, Hashable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Any, Literal

from core.knowledge.document_definitions import called, concept_names
from core.knowledge.labels import labelled, note_names
from core.knowledge.model import (
    DefinitionCondition,
    KnowledgeSnapshot,
    TableKnowledge,
    TermKnowledge,
)
from core.knowledge.semantics import _norm
from core.query.defined_concepts import _SIGNS, _condition, _listed, _words, by_word, whole_of
from core.query.definition_choice import definition_said_at
from core.query.document_held import document_id
from core.query.held import HeldDefinition, held_in, tag_of
from core.query.notes import Note, note
from core.query.plan.held import canonical, decimal_of, expanded, other_number
from core.query.plan.resolve_tables import candidate_paths
from core.query.spec import (
    Condition,
    ConditionTree,
    Expression,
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


@dataclass(frozen=True)
class Unsettled:
    """What is said beside a reference (`at`) to a definition that is not read: the
    conditions (`said`), and whether they leave the definition one number whatever the data
    hold (`constant`), or ask for either of two."""

    definition: HeldDefinition
    at: str
    said: str
    constant: bool

    @property
    def code(self) -> str:
        return CONSTANT if self.constant else UNSETTLED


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
            _TOLD[code].format(
                said="\n".join(
                    f'- {u.at}: {{"definition": "{u.definition.id}"}} '
                    f"('{u.definition.term}')와 {u.said}"
                    for u in self.unsettled
                    if u.code == code
                )
            )
            for code in dict.fromkeys(u.code for u in self.unsettled)
        )

    def refused(self) -> tuple[str, dict[str, Any]]:
        """What the person is told of the first, written so again."""
        first = self.unsettled[0]
        return first.code, {"term": first.definition.term, "conditions": first.said}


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
}


# What is said of rows, as tests of one row.

# A column as a row reaches it: its table, its name and the relationships to it; none where
# they are not known to be one (two ways to the table and none named, or no way).
type Column = tuple[str, str, tuple[str, ...] | None]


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
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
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
    (`many`: a value a condition calls, or none does, is there to be met)."""

    kind: Literal["text", "number", "day", "truth"] | None
    step: Decimal | None = None
    listed: frozenset[Any] = frozenset()
    whole: bool = False
    many: bool = False

    def read(self, text: str) -> Any | None:
        """A value written as the column's own: a text (a blank after it is none), a number
        by its value, a day by its place; None for one it cannot hold."""
        if self.kind == "text":
            return text.rstrip()
        if self.kind == "number":
            return decimal_of(text)
        if self.kind == "truth":
            return _TRUTHS.get(text.strip().casefold())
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
    of one read by nothing here (a day written as text, an array)."""
    column = next((c for c in table.columns if c.name == name), None)
    if column is None:
        return _Values(None)
    type_ = column.type.lower()
    base = type_.partition("(")[0].strip()
    step = None
    kind: Literal["text", "number", "day", "truth"] | None = None
    if base in _WHOLE_NUMBERS:
        kind, step = "number", Decimal(1)
    elif base in _NUMBERS:
        kind = "number"
        if scale := _SCALE.search(type_):
            step = Decimal(1).scaleb(-int(scale[1]))
    elif base == "boolean":
        kind = "truth"
    elif base.startswith(("date", "timestamp")):
        kind, step = "day", Decimal(1)
    elif base in _TEXTS and column.role != "time":
        kind = "text"
    plain = _Values(kind, step)
    listed = frozenset(v for text in column.values if (v := plain.read(text)) is not None)
    # Values are listed where the profile read each of them: of a table it read, a column
    # with none listed holds more than a list.
    many = kind == "truth" or (
        not listed and (table.rows is not None or column.role == "measure" or kind == "day")
    )
    return _Values(kind, step, listed, bool(listed) and listed_whole(table, name), many)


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


@dataclass(frozen=True)
class _Figure:
    """A figure of a definition: the table whose rows it counts, what it counts of them, the
    conditions it counts them on, and those of these not every figure of it has."""

    start: str
    counts: Hashable
    own: tuple[Rows, ...]
    apart: tuple[Rows, ...]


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

    def figures(self, d: HeldDefinition) -> list[_Figure]:
        counted = [m for m in d.measures if m.derive is None]
        starts = [m.table or d.table for m in counted]
        own = [
            tuple(x for rows in self.every(_said_by(m), start) for x in _each(rows))
            for m, start in zip(counted, starts, strict=True)
        ]
        several = len(set(starts)) > 1

        def has(rows: tuple[Rows, ...], x: Rows) -> bool:
            # A condition that is `x` by another writing too ("> 4" of a whole number, "5 or
            # more"). Two tables reach one column each by its own relationships.
            if several:
                return _any_way(x) in map(_any_way, rows)
            return x in rows or any(self._same(x, y) for y in rows)

        return [
            _Figure(
                start,
                self.counts(m),
                rows,
                tuple(x for x in rows if not all(has(others, x) for others in own)),
            )
            for m, start, rows in zip(counted, starts, own, strict=True)
        ]

    def _same(self, x: Rows, y: Rows) -> bool:
        """Whether two conditions of one column keep the same rows, whatever a row holds."""
        return _columns([x]) == _columns([y]) and bool(
            self.always(lambda kind: _keeps(x, kind) == _keeps(y, kind), (x, y))
        )

    def counts(self, m: Measure) -> Hashable:
        """What a figure computes of its rows, whichever they are. The key of a table counted
        is its rows counted."""
        said = m.model_dump(exclude={"label", "decimals", "held", "narrowed", "stated", *_FIELDS})
        table = self._tables.get(m.table or "")
        if (
            table is not None
            and m.aggregation in ("count", "count_distinct")
            and table.key_verified
            and table.key_columns == [m.column]
        ):
            said |= {"aggregation": "count", "column": None}
        return repr(sorted(said.items()))

    def tells_apart(self, said: _Said, figures: Iterable[_Figure]) -> bool:
        """Whether `said` reads a column the figures are told apart by."""
        return any(_meet(_columns(self.every([said], f.start)), _columns(f.apart)) for f in figures)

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


def _number(d: HeldDefinition, figures: Sequence[_Figure]) -> tuple[str, list[_Figure]]:
    """How the definition's number is made (`derive`'s op; none: it is a figure counted) and of
    which of its figures."""
    last = len(d.measures) - 1
    made = d.measures[last].derive
    places = [last] if made is None else [i for i in (made.of, made.other) if i is not None]
    # A figure's place among those counted: before it, those derived count nothing.
    of = [figures[sum(m.derive is None for m in d.measures[:i])] for i in places]
    return "" if made is None else made.op, of


def _share(d: HeldDefinition, figures: Sequence[_Figure]) -> tuple[_Figure, _Figure] | None:
    """The two figures whose ratio the definition's number is, where they count one thing on
    two sets of rows (the reworked, of the repairs)."""
    op, of = _number(d, figures)
    if op != "ratio" or len(of) != 2 or not _alike(*of):
        return None
    return of[0], of[1]


def _alike(one: _Figure, other: _Figure) -> bool:
    """Whether two figures count one thing, each on its rows."""
    return (one.start, one.counts) == (other.start, other.counts)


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


def _left(
    reader: _Reader, d: HeldDefinition, figures: Sequence[_Figure], said: list[_Said]
) -> tuple[_Found, _Found]:
    """What `said` leaves of the definition's number, where it is not so without it: one
    whatever the data hold (a ratio of no rows, or of the same rows; a difference of the
    same), and one of its figures alone, another left no row."""
    op, of = _number(d, figures)

    def found(parts: Sequence[_Figure], holds: Callable[[Kind], bool]) -> _Found:
        own, start = [x for f in parts for x in f.own], parts[0].start
        near = _bearing(own, reader.every(said, start))
        by = [x for x in said if reader.rows(x, start) in near]
        if not by:
            return False, []
        given = reader.every(by, start)
        if reader.always(lambda kind: holds(kind) or _keep_all(given, kind), own, given):
            return False, []  # every row that keeps it from being so is left
        kept = reader.always(lambda kind: not _keep_all(given, kind) or holds(kind), own, given)
        return kept, [] if kept is False else by

    def none(f: _Figure) -> _Found:
        return found([f], lambda kind: not _keep_all(f.own, kind))

    empty, same = [none(f) for f in of], (False, list[_Said]())
    if len(of) == 2 and _alike(*of):
        one, other = of
        same = found(of, lambda kind: _keep_all(one.own, kind) == _keep_all(other.own, kind))
    number = {"sum": _all(empty), "difference": _any([_all(empty), same])}
    return number.get(op, _any([*empty, same])), _any(empty)


def _beside(reader: _Reader, d: HeldDefinition, beside: list[_Said], wide: list[_Said]) -> _Read:
    """What is said beside a reference (`beside`) and of the whole question (`wide`), read
    against the definition (module doc, 2 and 3)."""
    if not beside and not wide:
        return _Read()
    figures = reader.figures(d)
    for start in dict.fromkeys(f.start for f in figures):
        rows = reader.every([*wide, *beside], start)
        while rows:
            group = [rows[0], *_bearing(rows[:1], rows[1:])]
            if reader.always(lambda kind, group=group: not _keep_all(group, kind), (), group):
                return _Read()  # no row is all of these: as any question saying so is told
            rows = [x for x in rows if x not in group]
    apart = [x for x in (*beside, *wide) if reader.tells_apart(x, figures)]
    rest = [x for x in (*beside, *wide) if x not in apart]

    def not_narrowing(said: list[_Said], own: list[_Said]) -> _Read | None:
        # Why the definition held to `said`, and the rest, is no number of those rows: None
        # where it is. `own`: those of them no figure of it may have already.
        others = [*rest, *(x for x in said if x not in own)]
        if own and _of_one_figure(reader, figures, own, others):
            return _Read(unsettled=own)
        (one, by), (_, alone) = _left(reader, d, figures, [*said, *rest])
        if one or (one is None and any(x in by for x in said)):
            return _Read(unsettled=by, constant=bool(one))
        # Of a sum or a difference one figure left no row leaves the other's number: what a
        # question of those rows asks, and beside the definition's id either of the two.
        return _Read(unsettled=alone) if any(x in alone for x in own) else None

    why = not_narrowing([], []) or not_narrowing(apart, [x for x in apart if x in beside])
    share = _share(d, figures)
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
    where a word of the text begins ("rework" in "reworked", "CR" not in "increase"), any
    other anywhere (a name follows any word in a language written without spaces)."""
    said = _norm(text)
    for word in words:
        letters = r"[\s\-]*".join(re.escape(c) for c in _norm(word) if c.isalnum())
        if letters and re.search(f"(?<![a-z0-9]){letters}" if word.isascii() else letters, said):
            return True
    return False


def _names_said(
    snapshot: KnowledgeSnapshot, definitions: Iterable[HeldDefinition], text: str
) -> tuple[dict[str, list[str]], list[str]]:
    """Where `text` says each definition by a name it goes by (its document's word, in any
    language, its short form too), the longest first, and the rest of the text."""
    names = {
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
    concepts = concept_names(snapshot)
    said: dict[str, list[str]] = {}
    left, rest = [_norm(text)], []
    while left:
        piece = _norm(left.pop())
        places = [
            (at, of)
            for of, words in names.items()
            for word in dict.fromkeys(words)
            if (at := definition_said_at(snapshot, word, piece, names=concepts)) is not None
        ]
        if not places:
            rest.append(piece)
            continue
        start, end = max((at for at, _ in places), key=lambda at: at[1] - at[0])
        for at, of in places:
            if at == (start, end):
                said.setdefault(of, []).append(piece[start:end])
        left += [piece[:start], piece[end:]]
    return said, rest


class NamesSaid:
    """The definitions a question is read with, by where it says their names, and what it
    says beside them (module doc, 1)."""

    def __init__(
        self, snapshot: KnowledgeSnapshot, definitions: Sequence[HeldDefinition], question: str
    ) -> None:
        self._snapshot = snapshot
        self._definitions = definitions
        self._named, self._rest = _names_said(snapshot, definitions, question)

    def alone_says(self, term: TermKnowledge, among: Iterable[HeldDefinition]) -> bool:
        """Whether the question says `term` as a part of a name of one of `among`, and says
        it nowhere else."""
        words = _words(term)
        return any(
            _says(piece, words) for d in among for piece in self._named.get(d.id, ())
        ) and not any(_says(piece, words) for piece in self._rest)

    def labelled(self, m: Measure, term: TermKnowledge) -> bool:
        """Whether a figure's own label says `term`, outside of the definitions' names."""
        _, rest = _names_said(self._snapshot, self._definitions, m.label)
        return any(_says(piece, _words(term)) for piece in rest)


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
    definitions = list({d.id: d for d in asked.values()}.values())
    names = NamesSaid(snapshot, definitions, question)
    beside = {i: _said_by(layer.measures[i]) for i in asked}
    # A term of the whole question is counted within where its rows are: the inner query's.
    wide = _said_by(layer) + ([x for x in _said_by(spec) if _is_term(x)] if spec.over else [])
    others = [i for i, m in enumerate(layer.measures) if m.derive is None and m.labels is None]
    beside_it = [i for i in others if i not in asked]
    moves = _as_its_own(snapshot, spec, layer.measures, beside_it)
    changed: dict[int, list[_Said]] = {}
    again: dict[str, list[_Said]] = {}

    def left_out(d: HeldDefinition, said: Iterable[_Said]) -> None:
        again.setdefault(d.id, []).extend(said)

    # 1. A term of the name alone.
    for i, d in asked.items():
        named = [
            x for x in beside[i] if (t := reader.term(x)) is not None and names.alone_says(t, [d])
        ]
        if named:
            left_out(d, named)
            beside[i] = changed[i] = [x for x in beside[i] if x not in named]
    kept = list(wide)
    for x in wide:
        term = reader.term(x)
        of = [d for d in definitions if term is not None and names.alone_says(term, [d])]
        if term is None or not of:
            continue
        counted = [i for i in beside_it if names.labelled(layer.measures[i], term)]
        if counted and not moves:
            continue
        left_out(of[0], [x])
        kept.remove(x)
        for i in counted:
            changed[i] = [*changed.get(i, _said_by(layer.measures[i])), x]
    # 2 and 3. By the rows.
    unsettled = []
    own: dict[int, list[_Said]] = {}
    for i, d in asked.items():
        read = _beside(reader, d, beside[i], kept)
        own[i] = [x for x in read.again if x in kept]
        if own[i] and not moves:
            read = _Read(unsettled=own[i], constant=True)  # held to it, it is one number
        if read.unsettled:
            at = f"{'over.' if spec.over else ''}measures[{i}]"
            unsettled.append(Unsettled(d, at, reader.words(read.unsettled), read.constant))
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
    for m in spec.measures if first == len(spec.dimensions) else ():
        number = m.derive
        if not tag_of(m) or number is None or number.op != "ratio" or number.other is None:
            continue
        over, under = spec.measures[number.of], spec.measures[number.other]
        counted = [(row[first + number.of], row[first + number.other]) for row in rows]
        if (
            (over.table, reader.counts(over)) == (under.table, reader.counts(under))
            and any(map(reader.of_rows, [*narrowed(m), *_said_by(spec)]))
            and all(a == b for a, b in counted)
            and any(float(b or 0) for _, b in counted)  # a group may have no such row
        ):
            notes.append(note("held.same_rows", measure=m.label))
    return notes
