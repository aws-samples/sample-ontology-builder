"""A calculation written as SQL, read into the structures a QuerySpec computes with. None of it
is run: what is read here is bound and compiled as any spec is.

A model that reads a document's definition (core.query.document_calculation) knows SQL as it
knows the document's own formulas, and miscounts the brackets of the same thing nested as a
spec's JSON objects: of 486 recorded readings of a public benchmark's definitions 16 held no
object where a figure was due, each written the same way again when told (2026-12-24). A limit,
a sign taken off or the largest of several, which SQL says in a word, it had to spell out as a
case besides. So it writes one SQL expression a field, and code reads it (`Reader`):

- `number`: a number of one row, an Expression;
- `rows`: which rows, a Condition or a tree of them;
- `figures`: aggregates and what is made of them, Measures, the last one the number asked for;
- `things`: a condition that may hold a number made of each thing's many rows against a limit
  (`EACH(runs.belt_id, AVG(runs.heat)) > 80`). SQL says it by a query within the query, which
  an expression has no room for: the one word it does not have. A figure may be made of such
  numbers too (`AVG(EACH(...))`, `Reader.over`).

What it writes is said, never guessed. An expression that is no SQL, or names what the catalog
does not hold, is told back (`NotRead`). One of an operation no spec computes, a logarithm, a
rank among groups, is well written and not computed (`NotComputed`): what is lacking is the
compiler's, and writing it again changes nothing.

Where SQL and a spec part, a spec's own sense is kept: `<>` and NOT IN keep the rows of no value
as a complement does (definition table cond.complement), a quotient is never a whole number cut
short, and dividing by nothing gives no number, so `x / NULLIF(y, 0)` is x / y. Not so of a
number that is not 0, which is a number, as SQL has it (`Reader._told_by`).
"""

import math
import operator
import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence, Set
from dataclasses import dataclass, field, replace
from decimal import Decimal, InvalidOperation
from difflib import get_close_matches
from typing import TYPE_CHECKING, Any, Literal, NamedTuple, get_args

import sqlglot
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, ValidationError
from sqlglot import exp
from sqlglot.errors import SqlglotError

from core.knowledge.days import day_of
from core.knowledge.json_columns import field_of
from core.knowledge.model import ColumnKnowledge, JoinKnowledge, KnowledgeSnapshot
from core.knowledge.sql import date_form
from core.literals import exact_literal
from core.query.exact_numbers import SPREAD_FUNCTIONS
from core.query.plan.expression import EXPRESSION_AGGREGATIONS, MOST_POWER, exact, value_kind
from core.query.plan.held import case_mapping
from core.query.spec import (
    COUNTED_BY_DATE,
    ROWS_FIGURES,
    SPREADS,
    Applied,
    Between,
    CalendarPeriod,
    Case,
    CaseBranch,
    ColumnRef,
    ColumnsCompared,
    CompareOp,
    Condition,
    ConditionTree,
    DatePoint,
    Derived,
    ElapsedTime,
    ElapsedUnit,
    Expression,
    FigureFormula,
    Mapped,
    Measure,
    Moment,
    NumbersCompared,
    OneRow,
    RowsIn,
    Spread,
)
from core.query.text_match import said_not

if TYPE_CHECKING:
    from core.query.document_dates import OfDate
    from core.query.written_parts import Parts

type Rows = Condition | ConditionTree


class NotRead(Exception):
    """What is no SQL expression over this catalog, in the words its writer is told. `column`:
    the name it writes as a column's, of none the catalog holds."""

    def __init__(self, told: str, column: str = ""):
        super().__init__(told)
        self.column = column


class NotComputed(Exception):
    """An operation no spec computes, as SQL writes it: the writing is right."""

    def __init__(self, operation: str):
        super().__init__(operation)
        self.operation = operation


class Through(BaseModel):
    """A table read through a relation the words choose, by a name of its own in the SQL."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(description="a name you give it, written in the SQL in place of its table's")
    table: str = Field(description="the table it is, by its name or its id")
    via: list[str] = Field(
        min_length=1, max_length=32, description="the ids of the joins it is reached by, in order"
    )
    said: str = Field(
        description="the words that tell it is that relation (the table it goes through, or the "
        "column it goes by), copied exactly; empty where no words do"
    )


# What answers a column's own name, where text holds it.
_YES = frozenset({"y", "yes", "t", "true"})
_NO = frozenset({"n", "no", "f", "false"})
# The longest expression read: past it nothing a document says of one figure is.
_MOST_WRITTEN = 12_000

# A column or a table as SQL writes it, of two parts at least: "orders.amount",
# plant."Unit".readings.heat, checks.payload.items[0].noise, visits.*.
_PART = r'(?:"(?:[^"]|"")+"|`[^`]+`|[^\W\d]\w*)'
_PATH = re.compile(
    rf"(?P<text>'(?:[^']|'')*')"
    rf"|(?P<path>{_PART}(?:\s*\.\s*(?:{_PART}|\*)|\s*\[\s*\d+\s*\])+)"
    rf"|(?P<one>{_PART})"
)
_PIECE = re.compile(rf"{_PART}|\*|\[\s*\d+\s*\]")
_COMPARISONS: dict[type[exp.Expr], CompareOp] = {
    exp.EQ: "=",
    exp.NEQ: "!=",
    exp.GT: ">",
    exp.GTE: ">=",
    exp.LT: "<",
    exp.LTE: "<=",
}
_FLIPPED: dict[CompareOp, CompareOp] = {
    "=": "=",
    "!=": "!=",
    ">": "<",
    ">=": "<=",
    "<": ">",
    "<=": ">=",
}
_OPPOSITE: dict[CompareOp, CompareOp] = {
    "=": "!=",
    "!=": "=",
    ">": "<=",
    ">=": "<",
    "<": ">=",
    "<=": ">",
}
_HOLDS: dict[CompareOp, Callable[[Any, Any], bool]] = {
    "=": operator.eq,
    "!=": operator.ne,
    ">": operator.gt,
    ">=": operator.ge,
    "<": operator.lt,
    "<=": operator.le,
}
_MADE_OF: dict[str, Callable[[float, float], float]] = {
    "+": operator.add,
    "-": operator.sub,
    "*": operator.mul,
    "/": operator.truediv,
}
_SIGNS: dict[type[exp.Expr], Literal["+", "-", "*", "/"]] = {
    exp.Add: "+",
    exp.Sub: "-",
    exp.Mul: "*",
    exp.Div: "/",
}
_NAMED_SHARES: dict[Decimal, Literal["median", "p90", "p95", "p99"]] = {
    Decimal("0.5"): "median",
    Decimal("0.9"): "p90",
    Decimal("0.95"): "p95",
    Decimal("0.99"): "p99",
}
type _Aggregate = Literal["sum", "avg", "min", "max", "median"] | Spread
_AGGREGATES: dict[type[exp.Expr], _Aggregate] = {
    exp.Sum: "sum",
    exp.Avg: "avg",
    exp.Min: "min",
    exp.Max: "max",
    exp.Median: "median",
    **SPREAD_FUNCTIONS,
}
# The standard deviation the square root of a variance is.
_ROOTS: dict[str, Spread] = {"var_pop": "stddev_pop", "var_samp": "stddev_samp"}
# What the rows a thing has elsewhere can come to by one aggregate (spec.RowsHaving), and those
# of them a thing of no such row has: 0.
_COMES_TO = frozenset({"sum", "count", "count_distinct", "avg", "min", "max"})
_COUNTS = frozenset({"count", "count_distinct"})
_UNITS: dict[str, ElapsedUnit] = {unit.upper(): unit for unit in get_args(ElapsedUnit)}
# The seconds of each unit a length of time is written in, and the months of each that is of no
# one length.
_LENGTHS = {"SECOND": 1, "MINUTE": 60, "HOUR": 3_600, "DAY": 86_400, "WEEK": 604_800}
_MONTHS = {"MONTH": 1, "QUARTER": 3, "YEAR": 12}
_MADE: dict[str, Literal["ratio", "sum", "difference"]] = {
    "/": "ratio",
    "+": "sum",
    "-": "difference",
}
_MADE_BY: dict[str, Literal["/", "+", "-"]] = {"ratio": "/", "sum": "+", "difference": "-"}


def yes_or_no(column: ColumnKnowledge) -> bool:
    """A column answering its own name: a boolean, or one of text holding nothing else that
    no document names the values of (named, they are codes: Y for "went")."""
    held = {v.casefold() for v in column.values}
    return column.type == "boolean" or (
        bool(held) and held <= (_YES | _NO) and len(held) <= 2 and not column.value_labels
    )


class Each(BaseModel):
    """A number of each thing by itself, made of its own rows: `by`, the column whose value
    says which thing a row is of; its figures, the last of them the number; and the words that
    have every row of a thing count, whenever it is of (`ever`), "" where none are written.
    `zero`: a thing that has no such number has 0 (COALESCE(n, 0)). `sql`: how it is written."""

    by: ColumnRef
    measures: list[Measure]
    ever: str = ""
    zero: bool = False
    sql: str = ""

    def figures(self) -> list[Measure]:
        """The aggregates the number is made of: itself, where it is one."""
        return [m for m in self.measures if m.derive is None]


class Limit(BaseModel):
    """The things whose number passes a limit."""

    of: Each
    op: CompareOp
    value: FiniteFloat


# The table the figures of an inner query are read on (spec.InnerQuery).
OVER = "over"
# Before the place of a limit (Reader.limits), where a condition of a row holds it among others:
# whose rows they are is told of all of them together (core.query.document_things).
_THING = "#"


def limit_of(rows: RowsIn) -> int:
    """The place of the limit a leaf of a condition stands for, as it was read."""
    return int((rows.subject or "").removeprefix(_THING))


@dataclass
class Reader:
    """Reads what is written over one catalog (`view`: its JSON fields as columns). `through`:
    the tables the writer names a relation of. What it wrote is kept as it is read:
    `numbers`, every number of it; `free`, those a structure needs that SQL does not write
    (the 0 a sign is taken off by, the 1 and 0 of whether something holds, the 14 days of
    INTERVAL '2' WEEK); `lengths`, those of the lengths of time, which a structure may hold in
    another unit than they are written in (that 2). `over`: the numbers of each thing the
    figures read are made of, by their places the columns "m0", "m1" of the table "over".
    `one_row`: the one row its writer says is counted of each thing, told apart from the SQL
    (core.query.document_one_row): what is written is of that row alone. `limits`: what the
    conditions hold a number made of each thing's many rows to."""

    view: KnowledgeSnapshot
    through: Sequence[Through] = ()
    one_row: OneRow | None = None
    numbers: set[Decimal] = field(default_factory=set)
    free: set[Decimal] = field(default_factory=set)
    lengths: set[Decimal] = field(default_factory=set)
    over: Each | None = None
    limits: list[Limit] = field(default_factory=list)
    # Whether a limit may stand among the conditions being read.
    _limited: bool = False
    _paths: list[str] = field(default_factory=list)
    _parts: Parts = field(init=False)

    def __post_init__(self) -> None:
        from core.query.written_parts import Parts

        self._columns = {t.id: {c.name.casefold(): c for c in t.columns} for t in self.view.tables}
        self._tables: dict[str, list[tuple[str, tuple[str, ...]]]] = {}
        for t in self.view.tables:
            for name in {t.id, t.name, f"{t.database}.{t.name}"}:
                self._tables.setdefault(name.casefold(), []).append((t.id, ()))
        for alias, of in self.view.table_aliases.items():
            if of in self._columns:
                self._tables.setdefault(alias.casefold(), []).append((of, ()))
        for one in self.through:
            table = self._table(one.table)
            self._tables[one.name.casefold()] = [(table, tuple(one.via))]
        self._times = _Times(self)
        self._parts = Parts(self)

    @property
    def dates(self) -> Mapping[tuple[str, str], OfDate]:
        """The columns it has named for parts of dates (HOUR(x)), each with the date it is of."""
        return self._parts.dates

    def _table(self, name: str) -> str:
        found = {t for t, _ in self._tables.get(name.casefold(), [])}
        if len(found) != 1:
            raise NotRead(f"no one table of the catalog is {name}")
        return next(iter(found))

    # ---- what is written -------------------------------------------------------------

    def number(self, sql: str) -> Expression:
        """A number of one row."""
        return self._whole(lambda: self._number(self._parsed(sql)))

    def rows(self, sql: str) -> Rows:
        """The rows a condition holds on."""
        return self._whole(lambda: self._rows(self._parsed(sql)))

    def column(self, sql: str) -> ColumnRef:
        """A column written by itself."""

        def read() -> ColumnRef:
            tree = self._parsed(sql)
            if self._parts.at(tree) is not None or (found := self._column(tree)) is None:
                raise NotRead(f"{sql.strip()[:200]} is more than a column, table.column")
            return found

        return self._whole(read)

    def things(self, sql: str) -> tuple[Rows | None, list[Limit]]:
        """A condition as the one on the thing's own row (None: there is none), and the limits
        it holds numbers made of each thing's many rows to (EACH). A thing passes them all, but
        those a leaf of the condition stands for: one of several that is enough, and one in what
        the condition leaves out (`among`). One such number against one of another thing, no spec
        has."""

        def read() -> tuple[Rows | None, list[Limit]]:
            own: list[Rows] = []
            for part in _together(self._parsed(sql)):
                if _of_things(part) and not _of_several(part) and _outside(part) is None:
                    self.limits += self._limits(part)
                else:
                    own.append(self._with_things(part))
            return self._every(own) if own else None, self.limits

        return self._whole(read)

    def among(self, sql: str) -> Rows:
        """The rows a condition holds on, each limit it holds a number of the row's thing to (EACH)
        a leaf that stands for it (`limit_of`)."""
        return self._whole(lambda: self._with_things(self._parsed(sql)))

    def _with_things(self, e: exp.Expr) -> Rows:
        self._limited = True
        try:
            return self._rows(e)
        finally:
            self._limited = False

    def figures(self, written: Sequence[tuple[str, str]]) -> list[Measure]:
        """The measures `written` (each a label and its SQL) says, the last one's number last:
        an aggregate, or what is made of those before it by their labels or of aggregates in
        place. One nothing of the last is made of is left out. Of aggregates of the numbers of
        each thing, those are `over`."""

        def read() -> list[Measure]:
            measures, self.over = _Figures(self).over(written)
            return measures

        return self._whole(read)

    def _whole[T](self, read: Callable[[], T]) -> T:
        try:
            return read()
        except ValidationError as error:
            kinds = {e["type"] for e in error.errors()}
            if kinds & {"expression_size", "applied_nested", "too_long"}:
                raise NotComputed("a formula of so many operations") from error
            raise NotRead(f"it is of no form a figure has ({error.errors()[0]['msg']})") from error
        except RecursionError as error:
            raise NotComputed("a formula of so many operations") from error

    def _parsed(self, sql: str) -> exp.Expr:
        """`sql` as a tree, each column of two names or more in it a place of `_paths`: names
        the parser takes for its own words ("orders.order") are the catalog's. So is each part of
        a date (HOUR(x)), the column a spec has for it (core.query.written_parts)."""

        def placed(m: re.Match[str]) -> str:
            if m["path"] is None:
                return m[0]
            self._paths.append(_joined(m["path"]))
            return f'"{_PLACE}{len(self._paths) - 1}"'

        if len(sql) > _MOST_WRITTEN:
            raise NotComputed("a formula of so many operations")
        try:
            tree = sqlglot.parse_one(_PATH.sub(placed, sql.strip().rstrip(";")), read="trino")
        except SqlglotError as error:
            said = str(error).splitlines()[0] if str(error) else "not SQL"
            raise NotRead(f"it is not one SQL expression ({self._named(said)[:160]})") from error
        if isinstance(tree, exp.Alias):
            tree = tree.this
        if isinstance(tree, exp.Query | exp.DDL | exp.DML):
            raise NotRead("write the expression alone, with no SELECT around it")
        return self._parts.placed(tree)

    def _named(self, text: str) -> str:
        """Words of the parser's with the columns as they were written."""
        return re.sub(
            rf'"?{_PLACE}(\d+)"?',
            lambda m: self._paths[int(m[1])] if int(m[1]) < len(self._paths) else m[0],
            text,
        )

    def _written(self, e: exp.Expr) -> str:
        return self._named(e.sql(dialect="trino"))[:200]

    # ---- names -----------------------------------------------------------------------

    def _path(self, e: exp.Expr) -> str | None:
        """The path a column, or a field of one (`payload ->> 'noise'`), is written by."""
        e = _open(e)
        if isinstance(e, exp.Column):
            name = str(e.name)
            if name.startswith(_PLACE):
                return self._paths[int(name.removeprefix(_PLACE))]
            return ".".join(str(p.name) for p in e.parts)
        if isinstance(e, exp.JSONExtract | exp.JSONExtractScalar):
            base, inside = self._path(e.this), e.expression
            if base is None or not isinstance(inside, exp.JSONPath):
                return None
            for step in inside.expressions:
                if isinstance(step, exp.JSONPathKey) and isinstance(step.this, str):
                    base += f".{step.this}"
                elif isinstance(step, exp.JSONPathSubscript) and isinstance(step.this, int):
                    base += f"[{step.this}]"
                elif not isinstance(step, exp.JSONPathRoot):
                    return None
            return base
        return None

    def _column(self, e: exp.Expr) -> ColumnRef | None:
        """The column `e` is; None where it is another expression. A name the catalog holds
        no column of is told back with those near it."""
        if (part := self._parts.column(e)) is not None:
            return part
        path = self._path(e)
        if path is None:
            return None
        found = self._found(path)
        if len(found) == 1:
            return found[0]
        if found:
            named = ", ".join(f"{self._name(r.table)}.{r.column}" for r in found[:6])
            raise NotRead(f"{path} is a column of several tables: write which ({named})")
        near = self._near(path)
        told = f"the catalog has no column {path}" + (f": is it {near}?" if near else "")
        raise NotRead(told, column=path)

    def _found(self, path: str) -> list[ColumnRef]:
        folded = path.casefold()
        dots = [i for i, c in enumerate(folded) if c == "."]
        for at in reversed(dots):
            found = [
                ColumnRef(table=t, column=c.name, via=list(via))
                for t, via in self._tables.get(folded[:at], [])
                if (c := self._columns[t].get(folded[at + 1 :])) is not None
            ]
            if found:
                return found
        return [
            ColumnRef(table=t, column=c.name)
            for t, columns in self._columns.items()
            if (c := columns.get(folded)) is not None
        ]

    def _near(self, path: str) -> str:
        """The columns a name the catalog does not hold is near: of its own table where it
        names one, else of any."""
        folded = path.casefold()
        at = next((i for i in range(len(folded)) if folded[:i] in self._tables), None)
        tables = [t for t, _ in self._tables[folded[:at]]] if at is not None else self._columns
        last = folded.rpartition(".")[2]
        names = {
            f"{self._name(t)}.{c.name}": c.name.casefold()
            for t in tables
            for c in self._columns[t].values()
        }
        same = [full for full, c in names.items() if last in (c, c.rpartition(".")[2])]
        rest = folded[at + 1 :] if at is not None else last
        close = get_close_matches(rest, list(names.values()), n=4, cutoff=0.6)
        same += [full for full, c in names.items() if c in close]
        return " or ".join(list(dict.fromkeys(same))[:5])

    def _name(self, table: str) -> str:
        return next((t.name for t in self.view.tables if t.id == table), table)

    def known(self, of: ColumnRef | Mapped) -> ColumnKnowledge:
        part = self._parts.columns.get((of.table, of.column))
        return self._columns[of.table][of.column.casefold()] if part is None else part

    # ---- a number of one row ---------------------------------------------------------

    def _number(self, e: exp.Expr) -> Expression:
        e = _open(e)
        if (written := self._literal(e)) is not None:
            return Expression(number=written)
        if (column := self._column(e)) is not None:
            if self._parts.at(e) is not None and not self._parts.is_number(e):
                raise NotComputed(self._written(e))
            return self._whether(column) or Expression(column=column)
        if isinstance(e, exp.Neg):
            self.free.add(Decimal(0))
            return _op("-", Expression(number=0), self._number(e.this))
        if isinstance(e, exp.Cast):  # TRY_CAST too
            return self._cast(e)
        if (lasted := self._times.elapsed(e)) is not None:
            return Expression(elapsed=lasted)
        if (sign := _SIGNS.get(type(e))) is not None:
            return self._arithmetic(sign, e)
        if isinstance(e, exp.Sqrt):
            return Expression(sqrt=self._number(e.this))
        if isinstance(e, exp.Pow):
            return self._power(e)
        if isinstance(e, exp.Ln):
            return self._function("ln", e.this)
        if isinstance(e, exp.Log):
            return self._logarithm(e)
        if isinstance(e, exp.Exp):
            return self._function("exp", e.this)
        if isinstance(e, exp.Abs):
            return self._unsigned(self._number(e.this))
        if isinstance(e, exp.Least | exp.Greatest):
            of = [self._number(x) for x in (e.this, *e.expressions)]
            return self._outermost(of, "<=" if isinstance(e, exp.Least) else ">=")
        if isinstance(e, exp.Case | exp.If):
            return self._chosen(e)
        if isinstance(e, exp.Coalesce):
            return self._first_held([self._number(x) for x in (e.this, *e.expressions)])
        if isinstance(e, exp.Nullif):
            return self._but(e)
        if isinstance(e, exp.Boolean) or self._is_condition(e):
            return self._holding(e)
        if self._each(e) is not None:
            raise NotComputed(self._written(e))  # a number of many rows, where one row's stands
        raise self._not_a_number(e)

    def _each(self, e: exp.Expr) -> Each | None:
        """`EACH(runs.belt_id, AVG(runs.heat))`: a number of each thing, made of its rows; and
        the words that have all of them count, whenever they are of, as a text after it. What is
        taken for 0 where there is none is so of the number (`zero`): of a figure it is made of,
        no spec has such a word."""
        if not _is_each(e):
            return None
        if len(e.expressions) not in (2, 3):
            raise NotRead(
                "EACH takes two things: the column whose value says which thing a row is of, "
                "and one aggregate of the rows of each; and after them, in a condition, the words "
                "that say every row counts whenever it is of, where there are any"
            )
        key, made, *more = e.expressions
        by = self._column(_open(key))
        if by is None or self._parts.at(key) is not None:
            raise NotRead(f"EACH begins with a column, and {self._written(key)} is none")
        said = [_open(x) for x in more]
        if any(not (isinstance(x, exp.Literal) and x.is_string and str(x.this)) for x in said):
            raise NotRead("what stands third in EACH is words, copied, in single quotes")
        figures, (number, zero) = self._of_rows(made, by), self._bare(made)
        filled = any(self._made_0(x, by) for x in number.walk())
        if filled or any(m.table == OVER for m in figures):
            raise NotComputed(self._written(e))
        ever = "".join(str(x.this) for x in said)
        return Each(by=by, measures=figures, ever=ever, zero=zero, sql=self._written(e))

    def _of_one(self, e: exp.Expr) -> exp.Expr:
        """What is made of numbers of one thing as a number of it, which it is:
        `EACH(k, a) / EACH(k, b)` is `EACH(k, a / b)`. `e` itself where they are by more than
        one column, only some count every row whenever it is of, or a value of the thing's own
        row stands beside them."""
        e = _open(e)
        numbers = [x for x in e.walk() if _is_each(x)]
        if _is_each(e) or not numbers or any(len(x.expressions) < 2 for x in numbers):
            return e
        beside = e.transform(lambda x: exp.Literal.number(1) if _is_each(x) else x)
        said = {tuple(map(self._written, (key, *more))) for key, _, *more in map(_given, numbers)}
        if len(said) > 1 or any(isinstance(x, exp.Column) for x in beside.walk()):
            return e
        made = e.transform(lambda x: exp.Paren(this=_given(x)[1]) if _is_each(x) else x)
        key, _, *more = _given(numbers[0])
        return exp.Anonymous(this="EACH", expressions=[key, made, *more])

    def _of_rows(self, e: exp.Expr, by: ColumnRef) -> list[Measure]:
        """The figures of the rows of each thing that `e` is made of."""
        return _Figures(self, key=by).read([("", self._named(e.sql(dialect="trino")))])

    def _bare(self, e: exp.Expr) -> tuple[exp.Expr, bool]:
        """`e` without what stands around it and leaves it the number it is: a cast to a number,
        a factor of 1 (as of a row: `_arithmetic`), and what is taken for it where there is none
        (COALESCE(x, 0)); and whether that last was written."""
        e, zero = _open(e), False
        while True:
            two = [e.this, e.expression] if isinstance(e, exp.Mul) else []
            ones = [self._literal(_open(x)) == 1 for x in two]
            if isinstance(e, exp.Cast) and _numeric(e.to) and not _whole_number(e):
                e = _open(e.this)
            elif any(ones):
                e = _open(two[ones.index(False)] if False in ones else two[0])
            elif isinstance(e, exp.Coalesce) and [self._literal(x) for x in e.expressions] == [0]:
                e, zero = _open(e.this), True
            else:
                return e, zero

    # ---- which things ----------------------------------------------------------------

    def _limits(self, e: exp.Expr) -> list[Limit]:
        """What a comparison holds the number of each thing to. (NOT of one is its opposite, as
        it is of a number of one row: `_not`.)"""
        from core.query.written_firsts import by_its_rows

        if (of_its_dates := by_its_rows(self, e)) is not None:
            return of_its_dates
        whole, so = e, True
        e = _open(e)
        while isinstance(e, exp.Not):
            e, so = _open(e.this), not so
        held: list[tuple[CompareOp, exp.Expr]] = []
        of = e.this
        if isinstance(e, exp.EQ):
            self._no_row_picked(of, e.expression)
        if isinstance(e, exp.Between) and so:
            held = [(">=", e.args["low"]), ("<=", e.args["high"])]
        elif (op := _COMPARISONS.get(type(e))) is not None:
            other = e.expression
            if self._literal(_open(of)) is not None:
                of, op, other = other, _FLIPPED[op], of
            elif self._literal(_open(other)) is None:
                # One number of a thing against another of it: what is between them, against 0.
                of = exp.Sub(
                    this=exp.Paren(this=of.copy()), expression=exp.Paren(this=other.copy())
                )
                other = exp.Literal.number(0)
            held = [(op if so else _OPPOSITE[op], other)]
        elif isinstance(e, exp.Is) and _nothing(e.expression):
            # Of no value: none of its rows holds one.
            self.free.add(Decimal(0))
            valued = self._valued(self._of_a_thing(of, whole), whole)
            return [self._limit(valued, "=" if so else ">", 0.0, whole)]
        numbers = [(op, self._literal(_open(x))) for op, x in held]
        if not numbers or any(n is None for _, n in numbers):
            raise NotComputed(self._written(whole))
        each = self._of_a_thing(of, whole)
        return [self._limit(each, op, _some(n), whole) for op, n in numbers]

    def _asked(self, e: exp.Expr) -> Rows:
        """What a comparison asks of the row's thing, a leaf for each limit: which of its rows are
        gathered asks nothing of another thing's. A thing with no such number is outside no
        range (NOT BETWEEN), as of a number of one row SQL has it."""
        ends: list[exp.Expr] = [e]
        if (left_out := _outside(e)) is not None:
            of, low, high = (left_out.args[name].copy() for name in ("this", "low", "high"))
            ends = [exp.LT(this=of, expression=low), exp.GT(this=of.copy(), expression=high)]
        self._limited = False
        try:
            each = [self._limits(x) for x in ends]
        finally:
            self._limited = True
        return _any([_all([self._leaf(limit) for limit in limits]) for limits in each])

    def _leaf(self, limit: Limit) -> Rows:
        self.limits.append(limit)
        rows = next(m.table for m in limit.of.measures if m.table is not None)
        place = f"{_THING}{len(self.limits) - 1}"
        return ConditionTree(thing_rows=RowsIn(table=rows, subject=place))

    def _of_a_thing(self, e: exp.Expr, whole: exp.Expr) -> Each:
        """The number of each thing `e` is, a cast to a number aside: an aggregate of its rows,
        or what is made of a few (spec.RowsHaving), all of them of one table's and none of one
        row picked among them. `whole`: the comparison it is in."""
        e, zero = self._bare(e)
        each = self._each(self._of_one(e))
        if each is None:
            raise NotComputed(self._written(whole))
        figures = each.figures()
        picked = any(m.by is not None for m in figures)
        if picked or len({m.table for m in figures}) > 1 or len(figures) > ROWS_FIGURES:
            raise NotComputed(self._written(whole))
        return each.model_copy(update={"zero": each.zero or zero})

    def _made_0(self, e: exp.Expr, by: ColumnRef) -> bool:
        """Whether a figure is taken for 0 where it has no value (COALESCE(SUM(x), 0)). How
        many rows there are always has one, and nothing is taken for it."""
        if not isinstance(e, exp.Coalesce) or not any(map(_aggregate, e.this.walk())):
            return False
        return not always_there(self._of_rows(e.this, by))

    def _valued(self, each: Each, whole: exp.Expr) -> Each:
        """How many of its rows hold a value of what a number of each thing is made of."""
        if always_there(each.measures):
            raise NotRead(f"{self._written(whole)}: a count is never missing")
        [m, *more] = each.measures
        if more or m.column is None or each.zero:
            raise NotComputed(self._written(whole))
        counted = m.model_copy(update={"aggregation": "count"})
        return each.model_copy(update={"measures": [counted]})

    def _limit(self, each: Each, op: CompareOp, value: float, whole: exp.Expr) -> Limit:
        if each.measures[-1].aggregation in _COUNTS and len(set(met_by_a_count(op, value))) == 1:
            so = met_by_a_count(op, value)[0]
            raise NotRead(
                f"{self._written(whole)} is {'always' if so else 'never'} so of a number of rows"
            )
        limit = Limit(of=each, op=op, value=value)
        if value == 0 and _between(each.measures[-1]):
            self.free.add(Decimal(0))  # one of the two is more than the other
        if met_by_none(limit) is None:
            raise NotComputed(self._written(whole))
        return limit

    def _not_a_number(self, e: exp.Expr) -> Exception:
        if isinstance(e, exp.Literal):
            return NotRead(f"{self._written(e)} is text where a number is computed")
        if isinstance(e, exp.Null):
            return NotRead("NULL stands only as what a CASE gives, or beside IS")
        if isinstance(e, exp.Round | exp.Floor | exp.Ceil | exp.Trunc) or _whole_number(e):
            if isinstance(e, exp.Round):
                return NotRead(
                    "how a number is rounded is how it is shown: write it unrounded, and the "
                    "rule that rounds it is asked"
                )
        elif isinstance(e, exp.BitwiseXor):
            return NotRead("write a power as POWER(x, n)")
        elif isinstance(e, exp.TimestampDiff | exp.TimeToUnix) or _part_of_a_length(e):
            return NotRead(f"{self._written(e)} is not read: {_HOW_LONG}")
        elif isinstance(e, exp.AggFunc) and not isinstance(e, exp.Rank | exp.DenseRank):
            return NotRead(
                f"{self._written(e)} is of many rows, and this is a number of one: its kind is "
                "measures"
            )
        return NotComputed(self._written(e))

    def _literal(self, e: exp.Expr) -> float | None:
        """A number written: its digits, less than none, or a whole power of one (10^6)."""
        sign = 1.0
        while isinstance(e, exp.Neg | exp.Paren):
            sign = -sign if isinstance(e, exp.Neg) else sign
            e = e.this
        if isinstance(e, exp.Pow):
            base, power = self._literal(e.this), self._literal(e.expression)
            if base is None or power is None or not power.is_integer() or abs(power) > 30:
                return None
            raised = float(Decimal(repr(base)) ** int(power))
            self.numbers.add(exact(sign * raised))
            return sign * raised
        if isinstance(e, exp.Cast) and _numeric(e.to):
            inside = self._literal(e.this)
            return None if inside is None else sign * inside
        if isinstance(e, exp.Pi):
            self.free.add(exact(math.pi))
            return sign * math.pi
        if not isinstance(e, exp.Literal) or e.is_string:
            return None
        try:
            value = sign * float(e.this)
        except ValueError:
            return None
        if not math.isfinite(value):
            raise NotRead(f"{e.this} is past every number a figure holds")
        self.numbers.add(exact(value))
        return value

    def _whether(self, column: ColumnRef) -> Expression | None:
        """A yes or no column where a number is computed, as SQL's own cast reads it: 1 where
        it is so, 0 where it is not, none where it is not said."""
        known = self.known(column)
        if not yes_or_no(known):
            return None
        self.free |= {Decimal(0), Decimal(1)}
        return self._case(
            [(self._is(column, so), Expression(number=n)) for so, n in ((True, 1), (False, 0))]
        )

    def _is(self, column: ColumnRef, so: bool) -> Condition:
        """The rows a yes or no column says so of (or says not so)."""
        known = self.known(column)
        value = "true" if so else "false"
        if known.type != "boolean":
            of = _YES if so else _NO
            value = next((v for v in known.values if v.casefold() in of), value)
        return _condition(column, "=", value)

    def _case(
        self, branches: Sequence[tuple[Rows, Expression]], otherwise: Expression | None = None
    ) -> Expression:
        """A number chosen by conditions; several values of one column each given its own are
        that column's values read as numbers (spec.Mapped), but the two of a yes or no one, and
        those of a part of a date, which are no values the column was measured to hold."""
        case = Case(
            branches=[CaseBranch(when=when, then=then) for when, then in branches],
            otherwise=otherwise,
        )
        given = {b.then.number for b in case.branches}
        mapped = case_mapping(case) if len(given) > 1 else None
        if mapped is None or yes_or_no(self.known(mapped)) or self._parts.holds(mapped):
            return Expression(case=case)
        return Expression(mapped=mapped)

    def _cast(self, e: exp.Cast) -> Expression:
        if not _numeric(e.to):
            raise NotComputed(self._written(e))
        inside = self._number(e.this)
        if _whole_number(e) and not self._is_whole(inside):
            raise NotComputed(self._written(e))
        return inside

    def _is_whole(self, x: Expression) -> bool:
        """Whether a number is a whole one already: a column of them, or one chosen among some."""
        if x.column is not None:
            whole = self.known(x.column).type.startswith(("bigint", "int", "smallint", "tinyint"))
            return whole or self._is_whole_field(x.column)
        if x.mapped is not None:
            given = [*(n.number for n in x.mapped.numbers), x.mapped.otherwise or 0]
            return all(n.is_integer() for n in map(float, given))
        if x.case is None:
            return x.number is not None and x.number.is_integer()
        chosen = [b.then for b in x.case.branches]
        return all(
            map(self._is_whole, [*chosen, *([x.case.otherwise] if x.case.otherwise else [])])
        )

    def _is_whole_field(self, of: ColumnRef) -> bool:
        """Whether a JSON field holds whole numbers, by every value of it that was recorded:
        JSON has one kind of number, so its values alone say which. None recorded, or one with
        a fraction, which a cast would round: not said to be."""
        table = next((t for t in self.view.tables if t.id == of.table), None)
        found = field_of(table, of.column) if table is not None else None
        values = found[1].values if found is not None else []
        return bool(values) and all(re.fullmatch(r"[-+]?\d+(\.0*)?", v.strip()) for v in values)

    def _arithmetic(self, sign: Literal["+", "-", "*", "/"], e: exp.Expr) -> Expression:
        below = e.expression
        divisor = _open(below)
        if sign == "/" and isinstance(divisor, exp.Nullif) and self._is_nothing(divisor):
            below = divisor.this
        left, right = self._number(e.this), self._number(below)
        # What SQL needs a 1.0 beside to divide as numbers, a spec divides so.
        if sign == "*" and left.number == 1:
            return right
        if sign in "*/" and right.number == 1:
            return left
        made = _op(sign, left, right)
        if right.number is not None and _length_of_one(made) is not None:
            self.free.add(exact(right.number))  # minutes / 60, hours: no words write the 60
        return made

    def _is_nothing(self, e: exp.Nullif) -> bool:
        """Whether a NULLIF takes the 0 out alone: dividing by it gives no number anyway."""
        return self._literal(_open(e.expression)) == 0

    def _power(self, e: exp.Pow) -> Expression:
        of, power = self._number(e.this), self._literal(_open(e.expression))
        if power == 0.5:
            return Expression(sqrt=of)
        if power == -1:
            self.free.add(Decimal(1))
            return _op("/", Expression(number=1), of)
        if power is None or not power.is_integer() or not 1 <= power <= MOST_POWER:
            by = self._number(e.expression) if power is None else Expression(number=power)
            return Expression(applied=Applied(name="power", of=of, by=by))
        raised = of
        for _ in range(int(power) - 1):
            raised = _op("*", raised, of)
        return raised

    def _function(self, name: Literal["ln", "log10", "log2", "exp"], of: exp.Expr) -> Expression:
        return Expression(applied=Applied(name=name, of=self._number(of)))

    def _logarithm(self, e: exp.Log) -> Expression:
        base, of = _open(e.this), e.args.get("expression")
        if of is None:
            raise NotRead(
                "LOG takes its base before the number, LOG(base, x), and the natural one is "
                "LN(x): which of them it is, the words say, or missing asks"
            )
        if isinstance(base, exp.Literal) and base.name in ("2", "10"):
            return self._function("log2" if base.name == "2" else "log10", of)
        return _op("/", self._function("ln", of), self._function("ln", base))

    def _unsigned(self, x: Expression) -> Expression:
        self.free.add(Decimal(0))
        below = _op("-", Expression(number=0), x)
        return self._case([(compared(x, "<", Expression(number=0)), below)], x)

    def _outermost(self, of: list[Expression], op: CompareOp) -> Expression:
        """The least (`<=`) or the greatest of several numbers of a row, none where one of
        them is missing. A number written among them is a limit: past it, the limit."""
        numbers = [x.number for x in of if x.number is not None]
        columns = [x for x in of if x.number is None]
        if len(columns) == 1 and numbers:
            limit = Expression(number=(min if op == "<=" else max)(numbers))
            past: CompareOp = ">" if op == "<=" else "<"
            return self._case([(compared(columns[0], past, limit), limit)], columns[0])
        return self._case(
            [
                (_all([compared(x, op, o) for j, o in enumerate(of) if j != i]), x)
                for i, x in enumerate(of)
            ]
        )

    def _chosen(self, e: exp.Case | exp.If) -> Expression:
        branches: list[tuple[Rows, Expression]] = []
        nothing: list[Rows] = []  # the rows given no number before a branch

        def but(when: Rows | None) -> Rows | None:
            if not nothing:
                return when
            left = ConditionTree(none_of=nothing)
            return left if when is None else _all([when, left])

        for when, then in self._branches(e):
            if _nothing(then):
                nothing.append(when)
            else:
                branches.append((_some(but(when)), self._number(then)))
        last = e.args.get("default") if isinstance(e, exp.Case) else e.args.get("false")
        otherwise = None if last is None or _nothing(last) else self._number(last)
        if otherwise is not None and nothing:
            branches.append((_some(but(None)), otherwise))
            otherwise = None
        if not branches:
            raise NotRead(f"{self._written(e)} gives no row a number")
        marks = {branches[0][1].number, None if otherwise is None else otherwise.number}
        if len(branches) == 1 and marks == {0, 1}:
            self.free |= {Decimal(0), Decimal(1)}
        return self._case(branches, otherwise)

    def _branches(self, e: exp.Case | exp.If) -> Iterator[tuple[Rows, exp.Expr]]:
        if isinstance(e, exp.If):
            yield self._rows(e.this), e.args["true"]
            return
        for one in e.args["ifs"]:
            if e.this is None:
                yield self._rows(one.this), one.args["true"]
            else:
                same = exp.EQ(this=e.this.copy(), expression=one.this.copy())
                yield self._rows(same), one.args["true"]

    def _first_held(self, of: list[Expression]) -> Expression:
        """The first of several numbers a row holds."""
        *earlier, last = of
        branches = [(self._held(x), x) for x in earlier]
        kept = [(when, x) for when, x in branches if when is not None]
        # One that every row holds is where the choice ends.
        whole = next((x for when, x in branches if when is None), last)
        kept = kept[: next((i for i, (w, _) in enumerate(branches) if w is None), len(kept))]
        return self._case(kept, whole) if kept else whole

    def _held(self, x: Expression) -> Rows | None:
        """The rows a number is one on; None: every row."""
        parts = _all_or_none(list(self._needs(x)))
        return parts

    def _needs(self, x: Expression) -> Iterator[Rows]:
        if x.column is not None:
            yield _condition(x.column, "is not null", "")
        elif x.op is not None and x.left is not None and x.right is not None:
            yield from self._needs(x.left)
            yield from self._needs(x.right)
            if x.op == "/" and x.right.number is None:
                yield compared(x.right, "!=", Expression(number=0))
        elif x.elapsed is not None:
            for m in (x.elapsed.start, x.elapsed.end):
                if (told := self._told(m)) is not None:
                    yield told
        elif x.rounded is not None:
            yield from self._needs(x.rounded.of)
        elif x.sqrt is not None:
            yield from self._needs(x.sqrt)
            yield compared(x.sqrt, ">=", Expression(number=0))
        elif x.applied is not None:
            if x.applied.name in ("exp", "power"):  # no number past every DOUBLE
                raise NotComputed("COALESCE of a power")
            yield from self._needs(x.applied.of)
            if x.applied.name != "abs":
                yield compared(x.applied.of, ">", Expression(number=0))
        elif x.case is not None and x.case.otherwise is None:
            for b in x.case.branches:
                if b.then.number is None:
                    raise NotComputed("COALESCE of a choice by conditions")
            whens = [b.when for b in x.case.branches]
            yield whens[0] if len(whens) == 1 else ConditionTree(any_of=whens)
        elif x.case is not None or (x.mapped is not None and x.mapped.otherwise is None):
            raise NotComputed("COALESCE of a choice by conditions")

    def _told(self, m: Moment) -> Rows | None:
        """The rows a moment is told on; None: every row."""
        if m.column is not None:
            return _condition(m.column, "is not null", "")
        each = [self._told(x) for x in m.among]
        held = [x for x in each if x is not None]
        if m.first_of:
            return _any(held) if len(held) == len(each) else None
        return _all_or_none(held)

    def _but(self, e: exp.Nullif) -> Expression:
        x, never = self._number(e.this), self._number(e.expression)
        return self._case([(compared(x, "!=", never), x)])

    def _holding(self, e: exp.Expr) -> Expression:
        """Whether something holds, where a number is computed: 1, else 0."""
        self.free |= {Decimal(0), Decimal(1)}
        if isinstance(e, exp.Boolean):
            return Expression(number=1 if e.this else 0)
        return self._case([(self._rows(e), Expression(number=1))], Expression(number=0))

    # ---- which rows ------------------------------------------------------------------

    def _is_condition(self, e: exp.Expr) -> bool:
        return type(e) in _COMPARISONS or isinstance(
            e,
            exp.And
            | exp.Or
            | exp.Not
            | exp.In
            | exp.Between
            | exp.Is
            | exp.Like
            | exp.ILike
            | exp.NullSafeEQ
            | exp.NullSafeNEQ,
        )

    def _every(self, rows: Sequence[Rows]) -> Rows:
        """Conditions that hold together. A night written `HOUR(x) >= 22 AND HOUR(x) < 6` holds
        for no row, and is told back."""
        self._parts.together(_each_of(every := _all(rows)))
        return every

    def _rows(self, e: exp.Expr) -> Rows:
        e = _open(e)
        if self._limited and _of_things(e) and not _of_several(e):
            return self._asked(e)
        if isinstance(e, exp.And):
            return self._every([self._rows(x) for x in e.flatten()])
        if isinstance(e, exp.Or):
            return _any([self._rows(x) for x in e.flatten()])
        if isinstance(e, exp.Not):
            return self._not(_open(e.this))
        if (op := _COMPARISONS.get(type(e))) is not None:
            return self._compared(e.this, op, e.expression)
        if isinstance(e, exp.In):
            return self._among(e, "in")
        if isinstance(e, exp.Between):
            return self._between(e)
        if isinstance(e, exp.Is):
            return self._is_what(e, so=True)
        if isinstance(e, exp.Like | exp.ILike):
            return self._like(e, "not like" if said_not(e) else "like")
        if isinstance(e, exp.NullSafeEQ | exp.NullSafeNEQ):
            return self._same(e, so=isinstance(e, exp.NullSafeEQ))
        if (column := self._column(e)) is not None:
            if not yes_or_no(self.known(column)):
                raise NotRead(f"{self._written(e)} is no condition: say what it is compared with")
            return self._is(column, True)
        if isinstance(e, exp.Boolean | exp.Literal | exp.Null):
            raise NotRead(f"{self._written(e)} is no condition on a row")
        raise NotComputed(self._written(e))

    def _not(self, e: exp.Expr) -> Rows:
        if isinstance(e, exp.Not):
            return self._rows(e.this)
        if (op := _COMPARISONS.get(type(e))) is not None:
            return self._compared(e.this, _OPPOSITE[op], e.expression)
        if isinstance(e, exp.In):
            return self._among(e, "not in")
        if isinstance(e, exp.Is):
            return self._is_what(e, so=False)
        if isinstance(e, exp.Like | exp.ILike):
            return self._like(e, "like" if said_not(e) else "not like")
        if isinstance(e, exp.Or):
            return ConditionTree(none_of=[self._rows(x) for x in e.flatten()])
        column = None if self._is_condition(e) else self._column(e)
        if column is not None and yes_or_no(self.known(column)):
            return self._is(column, False)
        return ConditionTree(none_of=[self._rows(e)])

    def _compared(self, left: exp.Expr, op: CompareOp, right: exp.Expr) -> Rows:
        left, right = _open(left), _open(right)
        if _a_value(left) and not _a_value(right):
            left, op, right = right, _FLIPPED[op], left
        if isinstance(right, exp.Null) or isinstance(left, exp.Null):
            raise NotRead("whether a value is missing is IS NULL or IS NOT NULL")
        if op == "=":
            self._no_row_picked(left, right)
        if (part := self._parts.compared(left, op, right)) is not None:
            return part
        if (timed := self._times.compared(left, op, right)) is not None:
            return timed
        if _a_value(right) and (read := self._read_as(left)) is not None:
            of, column, text = read
            [value] = self._values(column, [right])
            return self._with_none(column, self._compared(of, op, right), _HOLDS[op](text, value))
        folded = isinstance(left, exp.Lower | exp.Upper | exp.Trim)
        column = self._column(_open(left.this) if folded else _uncast(left))
        if _a_value(right) and column is not None:
            values = self._values(column, [right], folded=folded)
            if len(values) == 1:
                return self._told_by(column, op, self._times.by_its_day(column, op, values[0]))
            if op not in ("=", "!="):
                raise NotRead(f"{self._written(left)} is compared with a value it does not hold")
            return self._told_by(column, "in" if op == "=" else "not in", values)
        other = self._column(_uncast(right))
        if column is not None and other is not None:
            return ConditionTree(columns=ColumnsCompared(column=column, op=op, other=other))
        return compared(self._number(left), op, self._number(right))

    def _read_as(self, e: exp.Expr) -> tuple[exp.Expr, ColumnRef, str] | None:
        """A column of texts that is read as one of them where it holds none, a day of no state
        as an idle one (`COALESCE(state, 'idle')`): as it is written, the column, that text."""
        e = _uncast(e)
        if not isinstance(e, exp.Coalesce) or len(e.expressions) != 1:
            return None
        column, text = self._column(_uncast(e.this)), _uncast(e.expressions[0])
        if column is None or not text.is_string or value_kind(self.known(column).type) != "text":
            return None
        return e.this, column, str(text.this)

    def _with_none(self, column: ColumnRef, rows: Rows, so: bool) -> Rows:
        """The rows of a condition on a column, and with them those it holds nothing for where
        the text they are read as meets it (`so`). Those are of the others by themselves where a
        value is left out (`_told_by`)."""
        if isinstance(rows, Condition) and rows.op in ("!=", "not in"):
            return rows if so else _all([rows, _condition(column, "is not null", "")])
        return _any([rows, _condition(column, "is null", "")]) if so else rows

    def _no_row_picked(self, left: exp.Expr, right: exp.Expr) -> None:
        """Tell back a comparison that picks the last or the first of a thing's rows: the row
        whose value is the most of them, or the first by an order of its own
        (`ROW_NUMBER() OVER (PARTITION BY ...) = 1`)."""
        for one, other in ((left, right), (right, left)):
            one, other = _open(one), _open(other)
            if isinstance(other, exp.Window) and other.args.get("partition_by"):
                ranked = isinstance(_open(other.this), exp.RowNumber | exp.Rank | exp.DenseRank)
                if ranked and self._literal(one) == 1:
                    raise NotRead(_ROW_PICKED)
            if _is_each(other) and len(other.expressions) > 1:
                most = _open(_given(other)[1])
                its_own = isinstance(most, exp.Max | exp.Min) and self._path(most.this)
                if its_own and its_own == self._path(one):
                    raise NotRead(_ROW_PICKED)

    def _told_by(self, column: ColumnRef, op: str, value: str | list[str]) -> Rows:
        """The rows of a column's values. "A stay with children", `children <> 0`, is none of
        those for which nobody wrote how many: a number other than 0 is a number (2026-12-27:
        the rows of no number were counted as those with some). A code, of which more than what
        0 is called is known, is another by its name, and a row with none is of the others."""
        rows, known = _condition(column, op, value), self.known(column)
        if op not in ("!=", "not in") or value_kind(known.type) != "number":
            return rows
        if known.role in ("code", "identifier") or known.value_labels.keys() - {"0"}:
            return rows
        if "0" not in map(exact_literal, [value] if isinstance(value, str) else value):
            return rows
        return _all([rows, _condition(column, "is not null", "")])

    def _values(
        self, column: ColumnRef, of: Sequence[exp.Expr], *, folded: bool = False
    ) -> list[str]:
        """The values written beside a column, as it holds them."""
        known, found = self.known(column), []
        for e in of:
            e = _uncast(_open(e))
            if isinstance(e, exp.Boolean) or (
                yes_or_no(known) and isinstance(e, exp.Literal) and e.this in ("0", "1")
            ):
                so = bool(e.this) if isinstance(e, exp.Boolean) else e.this == "1"
                found.append(str(self._is(column, so).value))
            elif isinstance(e, exp.Literal) and e.is_string:
                same = [v for v in known.values if v.casefold() == str(e.this).casefold()]
                found += same if folded and same else [str(e.this)]
            elif (number := self._literal(e)) is not None:
                found.append(f"{exact(number):f}")
            else:
                raise NotComputed(self._written(e))
        return list(dict.fromkeys(found))

    def _among(self, e: exp.In, op: Literal["in", "not in"]) -> Rows:
        of = _open(e.this)
        folded = isinstance(of, exp.Lower | exp.Upper | exp.Trim)
        if not e.expressions or e.args.get("query") is not None:
            raise NotComputed(self._written(e))
        if (part := self._parts.among(of, e.expressions, op)) is not None:
            return part
        column = self._column(_open(of.this) if folded else _uncast(of))
        if (read := self._read_as(of)) is not None:
            inside, column, text = read
            same = e.copy()
            same.set("this", inside.copy())
            so = text in self._values(column, e.expressions)
            return self._with_none(column, self._among(same, op), so == (op == "in"))
        if column is None:
            number = self._number(of)
            each = [compared(number, "=", self._number(x)) for x in e.expressions]
            return _any(each) if op == "in" else ConditionTree(none_of=each)
        values = self._values(column, e.expressions, folded=folded)
        if len(values) == 1:
            return self._told_by(column, "=" if op == "in" else "!=", values[0])
        return self._told_by(column, op, values)

    def _between(self, e: exp.Between) -> Rows:
        low, high = e.args["low"], e.args["high"]
        if (part := self._parts.between(e.this, low, high)) is not None:
            return part
        column = self._column(_uncast(_open(e.this)))
        if column is not None and _a_value(_open(low)) and _a_value(_open(high)):
            return _condition(
                column, "between", [self._values(column, [x])[0] for x in (low, high)]
            )
        return _all([self._compared(e.this, ">=", low), self._compared(e.this, "<=", high)])

    def _is_what(self, e: exp.Is, *, so: bool) -> Rows:
        what = _open(e.expression)
        column = self._column(_uncast(_open(e.this)))
        if isinstance(what, exp.Null):
            if column is not None:
                return _condition(column, "is null" if so else "is not null", "")
            if self._read_as(e.this) is not None:
                raise NotRead(f"{self._written(e.this)} is never missing")
            moment = self._times.when(e.this)
            held = self._told(moment.moment) if moment else self._held(self._number(e.this))
            if held is None:
                raise NotRead(f"{self._written(e.this)} is never missing")
            return ConditionTree(none_of=[held]) if so else held
        if isinstance(what, exp.Boolean) and column is not None and yes_or_no(self.known(column)):
            one = self._is(column, bool(what.this))
            return one if so else one.model_copy(update={"op": "!="})
        raise NotComputed(self._written(e))

    def _same(self, e: exp.Expr, *, so: bool) -> Rows:
        """The rows of `x IS NOT DISTINCT FROM 3` (`so`), or of `x IS DISTINCT FROM 3`: those of
        another value and those of none, whatever the value (a plain `<> 0` leaves these out)."""
        said = _open(e.expression)
        if isinstance(said, exp.Boolean | exp.Null):
            return self._is_what(exp.Is(this=e.this.copy(), expression=said.copy()), so=so)
        if not isinstance(said, exp.Literal):
            raise NotComputed(self._written(e))
        same = self._compared(e.this, "=", said)
        if so:
            return same
        if isinstance(same, Condition) and same.op == "=":
            return same.model_copy(update={"op": "!="})
        return ConditionTree(none_of=[same])

    def _like(self, e: exp.Expr, op: Literal["like", "not like"]) -> Rows:
        of, pattern = _open(e.this), _open(e.expression)
        if isinstance(of, exp.Lower | exp.Upper):
            of = _open(of.this)
        column = self._column(_uncast(of))
        text = isinstance(pattern, exp.Literal) and pattern.is_string
        if column is None or not text or self._parts.at(_uncast(of)) is not None:
            raise NotComputed(self._written(e))
        return _condition(column, op, str(pattern.this))


# ---- aggregates ----------------------------------------------------------------------


@dataclass
class _Figures:
    """The measures of one definition as they are read, each once."""

    reader: Reader
    out: list[Measure] = field(default_factory=list)
    places: dict[str, int] = field(default_factory=dict)
    # The numbers of each thing its figures are made of (EACH), what they are by, and the first
    # of them as it is written.
    inner: _Figures | None = None
    by: ColumnRef | None = None
    each: str = ""
    # Of figures that are the numbers of each thing: the column their rows are gathered by, one
    # of the rows counted where nothing else says which those are.
    key: ColumnRef | None = None

    def over(self, written: Sequence[tuple[str, str]]) -> tuple[list[Measure], Each | None]:
        """The measures, and the numbers of each thing that those on the table "over" are
        figures of, each by its place. What each thing's rows come to stands on one table, and
        no figure of the rows themselves beside: the two are counted on other rows."""
        measures = self.read(written)
        places = [m.column for m in measures if m.table == OVER]
        if self.inner is None or self.by is None or not places:
            return measures, None
        used = {name: int(name[1:]) for name in places if name is not None}
        numbers, now = self.inner._made_of(*sorted(used.values()))
        tables = [{m.table for m in of if m.derive is None} for of in (measures, numbers)]
        if any(len(each) > 1 for each in tables):
            raise NotComputed(self.each)
        measures = [
            m.model_copy(update={"column": f"m{now[used[m.column]]}"}) if m.column in used else m
            for m in measures
        ]
        return measures, Each(by=self.by, measures=numbers, sql=self.each)

    def read(self, written: Sequence[tuple[str, str]]) -> list[Measure]:
        last = -1
        for label, sql in written:
            last = self._place(self.reader._parsed(sql), label)
            self.places.setdefault(label.strip().casefold(), last)
        if last < 0:
            raise NotRead("no measure is written")
        return self._made_of(last)[0]

    def _made_of(self, *of: int) -> tuple[list[Measure], dict[int, int]]:
        """The measures at `of` and those they are made of, the last of `of` the last; and the
        place of each by the one it had."""
        *_, last = of
        needed, at = {*of}, [*of]
        for i in at:
            derive = self.out[i].derive
            for j in derive.reads() if derive is not None else ():
                if j not in needed:
                    needed.add(j)
                    at.append(j)
        order = [*sorted(needed - {last}), last]
        places = {old: new for new, old in enumerate(order)}
        found = []
        for i in order:
            m = self.out[i]
            if m.derive is not None:
                m = m.model_copy(update={"derive": m.derive.moved(places.__getitem__)})
            found.append(m)
        return found, places

    def _place(self, e: exp.Expr, label: str | None = None) -> int:
        """Where the measure `e` is stands, put there where it was not yet."""
        e = self._itself(e)
        if (named := self._named(e)) is not None:
            return named
        if _aggregate(e):
            return self._put(self._aggregate(e), label or self.reader._written(e))
        if isinstance(e, exp.Sqrt) and (root := self._deviation(e.this)) is not None:
            return self._put(root, label or self.reader._written(e))
        if isinstance(e, exp.Neg) or type(e) in _SIGNS:
            made = Measure(label="", derive=self._derived(e))
            return self._put(made, label or self.reader._written(e))
        if _is_each(e):
            raise NotRead(
                f"{self.reader._written(e)} is one number for each thing, and a measure is one of "
                "them all: aggregate it again, or, where the words say how the number of one "
                "thing is computed, write its aggregate alone: which thing is the question's"
            )
        if isinstance(e, exp.Round):
            raise self.reader._not_a_number(e)
        label = isinstance(e, exp.Column) and self.reader._parts.at(e) is None
        if label and not self.reader._found(self.reader._path(e) or ""):
            raise NotRead(f"no measure before it has the label {self.reader._written(e)}")
        if isinstance(e, exp.Column) or self.reader._path(e) is not None:
            raise NotRead(
                f"{self.reader._written(e)} is a value of one row: a measure is an aggregate, or "
                "made of measures before it, each by its label in double quotes"
            )
        raise NotComputed(self.reader._written(e))

    def _deviation(self, e: exp.Expr) -> Measure | None:
        """The standard deviation the square root of `e`, a variance, is."""
        e = self._itself(e)
        at = self._named(e)
        of = self.out[at] if at is not None else self._aggregate(e) if _aggregate(e) else None
        root = _ROOTS.get(of.aggregation or "") if of is not None else None
        if of is None or root is None:
            return None
        return of.model_copy(update={"aggregation": root})

    def _itself(self, e: exp.Expr) -> exp.Expr:
        """`e` with nothing around it that a figure does not say: a cast to a number, and
        what a group of no rows shows (COALESCE(x, 0)), the question's to say."""
        return self.reader._bare(e)[0]

    def _derived(self, e: exp.Expr) -> Derived:
        """What `e` makes of measures: of two of them the one operation a spec has for it,
        else a formula. Two are added so where both are totals or counts, the figures that
        are added again (definition table I5); the sum of two averages is a formula."""
        made = self._formula(e)
        of = made.reads()
        if not of:
            raise NotRead(f"{self.reader._written(e)} is computed from no measure")
        left, right = (x.measure if x is not None else None for x in (made.left, made.right))
        if left is not None and right is not None and made.op in _MADE:
            added = {self.out[i].aggregation for i in (left, right)}
            if made.op != "+" or added <= {"sum", "count"}:
                return Derived(op=_MADE[made.op], of=left, other=right)
        return Derived(op="formula", of=of[0], formula=made)

    def _formula(self, e: exp.Expr) -> FigureFormula:
        """`e` as a formula of the measures that are aggregates, one made of others as what
        it is made of."""
        e = self._itself(e)
        if (number := self._constant(e)) is not None:
            return FigureFormula(number=number)
        if isinstance(e, exp.Neg):
            self.reader.free.add(Decimal(0))
            return FigureFormula(op="-", left=FigureFormula(number=0), right=self._formula(e.this))
        if (sign := _SIGNS.get(type(e))) is not None:
            below = _open(e.expression)
            if sign == "/" and isinstance(below, exp.Nullif):
                if self._constant(below.expression) != 0:
                    raise NotComputed(self.reader._written(e))
                below = below.this
            return FigureFormula(op=sign, left=self._formula(e.this), right=self._formula(below))
        at = self._place(e)
        derive = self.out[at].derive
        return FigureFormula(measure=at) if derive is None else formula_of(derive)

    def _constant(self, e: exp.Expr) -> float | None:
        return self.reader._literal(_open(e))

    def _named(self, e: exp.Expr) -> int | None:
        if not isinstance(e, exp.Column) or e.args.get("table") is not None:
            return None
        return self.places.get(str(e.name).strip().casefold())

    def _put(self, m: Measure, label: str) -> int:
        """`m` under its own name; one that computes the same stands once."""
        same = m.model_copy(update={"label": ""})
        for i, x in enumerate(self.out):
            if x.model_copy(update={"label": ""}) == same:
                return i
        self.out.append(m.model_copy(update={"label": label.strip()[:200]}))
        return len(self.out) - 1

    def _aggregate(self, e: exp.Expr) -> Measure:
        read = self.reader
        kept: list[Rows] = []
        if isinstance(e, exp.Filter):
            kept.append(read._rows(e.expression.this))
            e = _open(e.this)
        if isinstance(e, exp.WithinGroup):
            [ordered] = e.expression.expressions
            return self._share(_open(e.this).this, ordered.this, kept, e)
        if isinstance(e, exp.ApproxQuantile | exp.PercentileCont | exp.PercentileDisc):
            return self._share(e.args.get("quantile") or e.expression, e.this, kept, e)
        if isinstance(e, exp.CountIf):
            return self._rows_counted([*kept, read._rows(e.this)], None, e)
        if isinstance(e, exp.ArgMax | exp.ArgMin):
            return self._picked(e, kept)
        inside = _open(e.this) if e.this is not None else exp.Star()
        distinct = isinstance(inside, exp.Distinct)
        if distinct:
            if len(inside.expressions) != 1:
                self._no_pairs(e, exp.Tuple(expressions=inside.expressions))
                raise NotComputed(read._written(e))
            inside = _open(inside.expressions[0])
        # "CASE WHEN ... THEN x END": x of the rows it holds on.
        inside, when = self._of_some(inside)
        if distinct:
            self._no_pairs(e, inside)
        kept += [read._rows(w) for w in when]
        if _is_each(numbered := read._of_one(self._as_a_number(inside))):
            if distinct or kept or type(e) not in _AGGREGATES:
                raise NotComputed(read._written(e))
            return self._of_each(numbered, _AGGREGATES[type(e)])
        if isinstance(e, exp.Count):
            if distinct:
                column = read._column(_uncast(inside))
                if column is not None and read._times.cut(inside):
                    column = read._parts.day(column)  # they are fewer than its times
                if column is None:
                    raise NotComputed(read._written(e))
                return self._over(
                    column.table, kept, aggregation="count_distinct", column=column.column
                )
            return self._counted(inside, kept, e)
        aggregation = _AGGREGATES[type(e)]
        if distinct:
            raise NotComputed(read._written(e))
        if aggregation in SPREADS:  # the 2 of the words' squares, and the 1 of their "n - 1"
            read.numbers |= {Decimal(2)} | (
                {Decimal(1)} if aggregation.endswith("_samp") else set()
            )
        if (lasting := self._lasting(inside)) is not None:
            return self._over(lasting.start.table, kept, aggregation=aggregation, between=lasting)
        number = read._number(inside)
        if aggregation == "sum" and (mark := _mark(number)) is not None:
            return self._rows_counted([*kept, mark], None, e)
        if number.column is not None:
            return self._over(
                number.column.table,
                kept,
                aggregation=aggregation,
                column=number.column.column,
                via=number.column.via,
                expression=number,
            )
        if aggregation not in EXPRESSION_AGGREGATIONS:
            raise NotComputed(read._written(e))
        if not number.columns():
            if aggregation == "sum" and number.number == 1:
                return self._rows_counted(kept, None, e)
            raise NotComputed(read._written(e))
        return self._over(self._home(number), kept, aggregation=aggregation, expression=number)

    def _no_pairs(self, e: exp.Expr, inside: exp.Expr) -> None:
        """Tells how the different values of several columns of a table together are counted
        ("by site and day"), where `e` counts them. Not of the numbers of each thing: those
        rows are of one of each pair of that thing's own."""
        if not isinstance(e, exp.Count) or self.key is not None:
            return
        of = [*_put_together(inside)]
        parts = (self.reader._parts.at(_uncast(x)) for x in of)
        if any(p is not None for p in parts) or any(map(self.reader._times.cut, of)):
            return
        columns = [self.reader._column(_uncast(x)) for x in of]
        if any(c is None for c in columns):
            return
        named = {(c.table, c.column) for c in columns if c is not None}
        if len(named) > 1 and len({table for table, _ in named}) == 1:
            raise NotRead(f"{self.reader._written(e)}: {_PAIRS}")

    def _as_a_number(self, e: exp.Expr) -> exp.Expr:
        """`e` with no cast to a number around it."""
        e = _open(e)
        while isinstance(e, exp.Cast) and _numeric(e.to) and not _whole_number(e):
            e = _open(e.this)
        return e

    def _of_each(self, e: exp.Expr, aggregation: _Aggregate) -> Measure:
        """An aggregate of the numbers of each thing: of one row a thing, that number on it."""
        each = _some(self.reader._each(e))
        if each.ever:
            raise NotRead(
                f"{self.reader._written(e)}: which days its rows are of is the question's. What "
                "stands third in EACH is written only where it is held against a limit"
            )
        self.each = self.each or self.reader._written(e)
        if self.by not in (None, each.by):
            raise NotComputed(self.each)
        self.by, self.inner = each.by, self.inner or _Figures(self.reader)
        places: list[int] = []
        for m in each.measures:
            if m.derive is not None:
                m = m.model_copy(update={"derive": m.derive.moved(places.__getitem__)})
            places.append(self.inner._put(m, m.label))
        # Of a thing none of whose rows is kept a count is 0, and a spec has no such thing: its
        # rows are of those with one alone (definition table over.population).
        if all(m.filters for m in each.figures()) and told_by_none(each.measures, aggregation):
            raise NotComputed(self.reader._written(e))
        # Nor has it one that has rows and no number, taken for 0: that adds nothing to a total,
        # and is another number of them in every other aggregate.
        if each.zero and aggregation != "sum" and not always_there(each.measures):
            raise NotComputed(self.reader._written(e))
        return Measure(label="", table=OVER, aggregation=aggregation, column=f"m{places[-1]}")

    def _of_some(self, e: exp.Expr) -> tuple[exp.Expr, list[exp.Expr]]:
        """What a CASE of one branch and no ELSE gives, and the rows it gives it on."""
        when: list[exp.Expr] = []
        while isinstance(e, exp.Case | exp.If):
            last = e.args.get("default") if isinstance(e, exp.Case) else e.args.get("false")
            branches = e.args["ifs"] if isinstance(e, exp.Case) else [e]
            if (last is not None and not _nothing(last)) or len(branches) != 1:
                break
            if isinstance(e, exp.Case) and e.this is not None:
                break
            when.append(branches[0].this)
            e = _open(branches[0].args["true"])
        return e, when

    def _counted(self, inside: exp.Expr, kept: list[Rows], e: exp.Expr) -> Measure:
        """COUNT of rows, or of the rows holding a value."""
        read = self.reader
        if isinstance(inside, exp.Star) or self._constant(inside) is not None:
            return self._rows_counted(kept, None, e)
        path = read._path(inside)
        if path is not None and path.endswith(".*"):
            return self._rows_counted(kept, read._table(path[:-2]), e)
        column = read._column(_uncast(inside))
        if column is None:
            raise NotComputed(read._written(e))
        return self._over(column.table, kept, aggregation="count", column=column.column)

    def _rows_counted(self, kept: list[Rows], table: str | None, e: exp.Expr) -> Measure:
        table = table or self._only_table(kept)
        if table is None:
            raise NotRead(f"{self.reader._written(e)} says no table: write COUNT(table.*)")
        return self._over(table, kept, aggregation="count")

    def _only_table(self, kept: Iterable[Rows]) -> str | None:
        """The table whose rows are counted where only its conditions say it (and the column
        they are gathered by): the one every other they read is reached from, or the one table
        read so far."""
        gathered = [] if self.key is None else [(self.key.table, self.key.column)]
        columns = [c for rows in kept for c in _columns(rows)]
        if columns:
            return self._root([*columns, *gathered])
        tables = {m.table for m in self.out if m.table and m.table != OVER}
        tables = tables or {table for table, _ in gathered}
        return next(iter(tables)) if len(tables) == 1 else None

    def _home(self, number: Expression) -> str:
        """The table whose rows a number is computed on."""
        return self._root(number.columns())

    def _root(self, columns: Sequence[tuple[str, str]]) -> str:
        """Of the tables of several columns, the one from whose row each other's is reached;
        of more such, the one most of the columns are of, then the first written."""
        from core.query.plan.resolve_tables import candidate_paths

        tables = list(dict.fromkeys(t for t, _ in columns))
        view = self.reader.view
        whole = [t for t in tables if all(o == t or candidate_paths(view, t, o) for o in tables)]
        if not whole:
            names = ", ".join(self.reader._name(t) for t in tables)
            raise NotRead(
                f"one aggregate reads {names}, and from a row of none of them one row of each "
                "other is reached: aggregate each on its own table, and make the figure of those"
            )
        counts = {t: len({c for of, c in columns if of == t}) for t in whole}
        return max(whole, key=lambda t: counts[t])  # the first of those alike

    def _over(
        self,
        table: str,
        kept: list[Rows],
        *,
        via: Sequence[str] = (),
        expression: Expression | None = None,
        **said: object,
    ) -> Measure:
        if via:  # a column of a table a relation is named for is read from the row it is of
            said.pop("column")
        elif (tie := self._by_its_row(table, kept, said, expression)) is not None:
            if said.pop("column", None) is None and tie.coverage != 1:
                # A row that belongs to none of `table` counts for no row of it.
                own = Condition(table=table, column=tie.pairs[0][1], op="is not null", value="")
                kept = [*kept, own]
            table = tie.child_table
        elif "column" in said:
            expression = None
        filters: list[Rows] = []
        for rows in kept:
            one = isinstance(rows, ConditionTree) and rows.all_of
            filters += rows.all_of if one and isinstance(rows, ConditionTree) else [rows]
        return Measure.model_validate(
            {"label": "", "table": table, "filters": filters, "expression": expression, **said}
        )

    def _by_its_row(
        self,
        table: str,
        kept: Sequence[Rows],
        said: Mapping[str, object],
        number: Expression | None,
    ) -> JoinKnowledge | None:
        """The relation by which a figure of the rows of `table` is counted by the one row kept
        of each thing (Reader.one_row): where its condition is on that row, and each belongs to
        a row of `table` of its own. "The weight sent out, of the crates whose last weighing
        says one" is added up by those weighings: a crate has one such at most. A row of `table`
        that has none meets no such condition; one it would meet (that no weight is there) is
        of the table by itself."""
        row = self.reader.one_row
        if row is None or row.table == table or not said.keys() <= {"aggregation", "column"}:
            return None
        if "column" in said and number is None:  # its different values, or those there are
            return None
        if not any(_of_a_row_of(row.table, c) for rows in kept for c in _each_of(rows)):
            return None
        ties = [
            j
            for j in self.reader.view.joins
            if (j.child_table, j.parent_table) == (row.table, table)
            and j.cardinality in ("N:1", "1:1")
            and {*row.each} <= {child for child, _ in j.pairs}
        ]
        return ties[0] if len(ties) == 1 else None

    def _share(self, at: exp.Expr, of: exp.Expr, kept: list[Rows], e: exp.Expr) -> Measure:
        """The value a share of the rows lie below: the median, or a percentile kept."""
        share = self._constant(at)
        name = _NAMED_SHARES.get(exact(share)) if share is not None else None
        part = self.reader._parts.at(_uncast(_open(of)))
        if share is not None:  # the 0.9 of the words' "90th", said by which one it is
            self.reader.free.add(exact(share))
            self.reader.numbers.add(exact(share) * 100)
        column = self.reader._column(_uncast(_open(of)))
        if name is None or column is None or (part and not self.reader._parts.is_number(of)):
            raise NotComputed(self.reader._written(e))
        return self._over(column.table, kept, aggregation=name, column=column.column)

    def _picked(self, e: exp.ArgMax | exp.ArgMin, kept: list[Rows]) -> Measure:
        """MAX_BY(x, y): the x of the row of the last y."""
        column = self.reader._column(_uncast(_open(e.this)))
        by = self.reader._column(_uncast(_open(e.expression)))
        parts = [self.reader._parts.at(_uncast(x)) for x in (e.this, e.expression)]
        if column is None or by is None or column.table != by.table or e.args.get("count"):
            raise NotComputed(self.reader._written(e))
        if any(p is not None for p in parts):  # of a day with several rows no one is its last
            raise NotComputed(self.reader._written(e))
        return self._over(
            column.table,
            kept,
            aggregation="last" if isinstance(e, exp.ArgMax) else "first",
            column=column.column,
            by=by.column,
        )

    def _lasting(self, e: exp.Expr) -> Between | None:
        """The time from one date of a row to another, as a measure has it by itself. One
        between other moments, or in seconds, months or years, is a number of the row."""
        e = _uncast(e) if isinstance(e, exp.Cast) and _numeric(e.to) else e
        lasted = self.reader._times.elapsed(e)
        if lasted is None or lasted.unit == "second":
            return None
        if lasted.unit == "month" or lasted.unit == "year":
            return None
        start, end = lasted.start.column, lasted.end.column
        if start is None or end is None or start.table != end.table or start.via or end.via:
            return None
        points = [DatePoint(table=c.table, column=c.column) for c in (start, end)]
        return Between(start=points[0], end=points[1], unit=lasted.unit)


# ---- a time of a row -----------------------------------------------------------------

_HOW_LONG = (
    "how long it is from one time to another is DATE_DIFF('minute', start, end), and a limit on "
    "it end <= start + INTERVAL '10' MINUTE"
)
_DATES_OR_CLOCK = (
    "days from one time to another are counted by their dates, DATE(start) and DATE(end), or by "
    "the clock, in hours: write the one the words mean"
)
_BY_THEIR_DATES = (
    "months and years from one time to another are counted by their dates: write DATE(start) and "
    "DATE(end)"
)
_NOW = (exp.CurrentTimestamp, exp.Localtimestamp)
_ROW_PICKED = (
    "which of a thing's several rows counts is told in `one_row`, by what those rows are alike in "
    "and in what order they come, and the rest is written as if the table held that row alone"
)
_PAIRS = (
    "the different values of several columns together are counted by the one row of each, told in "
    "`one_row`: its `each` holds those columns, its `order` is empty where the words say no more, "
    "and COUNT(table.*) counts the rows it leaves"
)


class _Length(NamedTuple):
    """How long a time is: its days by the calendar, its seconds by the clock, or its months."""

    days: Decimal = Decimal(0)
    clock: Decimal = Decimal(0)
    months: int = 0

    def back(self) -> _Length:
        return _Length(-self.days, -self.clock, -self.months)


def told_as(view: KnowledgeSnapshot, table: str, column: str) -> Literal["day", "time"] | None:
    """What a column's values tell: a day, or a time of one, as the compiler reads them (a text
    whose form was not measured is of days); None: neither."""
    of = next(t for t in view.tables if t.id == table)
    known = next((c for c in of.columns if c.name == column), None)
    if known is None:
        return None  # a part of a date, which is none
    kind, form = value_kind(known.type), date_form(of, known)
    if kind == "timestamp" or form in ("iso_time", "compact_time"):
        return "time"
    return "day" if kind == "date" or form is not None else None


# A day written with its first instant.
_MIDNIGHT = re.compile(r"(\d{4}-\d{2}-\d{2})[ T]00:00(?::00(?:\.0+)?)?")


@dataclass(frozen=True)
class _When:
    """A moment as SQL writes it: which one of the row's, or a day; whether it is told by its
    day alone; and how long after it (`days`, `clock` in seconds, `months`), below zero before it.
    So many months from the day a question is asked on are its own (Moment.months)."""

    moment: Moment
    by_day: bool
    days: Decimal = Decimal(0)
    clock: Decimal = Decimal(0)
    months: int = 0

    def moved(self) -> bool:
        return bool(self.days or self.clock or self.months)

    def later(self, by: _Length) -> _When | None:
        """The moment so long after it; None where no spec has it. A month from the last day of
        one is the last of the next, so that months put on one after another, or beside days, are
        not as many put on at once: but from the first day of one."""
        if not by.months:
            return replace(self, days=self.days + by.days, clock=self.clock + by.clock)
        m = self.moment
        if self.moved() or (m.months and m.first_of_its not in _FIRSTS):
            return None
        if not m.today:
            return replace(self, months=by.months)
        counted = {"first_of_its": m.first_of_its, "months": m.months + by.months}
        return replace(self, moment=Moment.model_validate({"today": True} | counted))


# What a day is cut to the first day of; and those that begin with a month's, by how many months
# each is.
_PERIODS: dict[str, CalendarPeriod] = {
    period.upper(): period for period in get_args(CalendarPeriod)
}
_FIRSTS: dict[CalendarPeriod | None, int] = {"month": 1, "quarter": 3, "year": 12}


def _first_of(m: Moment, unit: CalendarPeriod) -> Moment | None:
    """The first day of the `unit` a day counted to from today is in; None where which one that is
    depends on the day asked on (of the quarter of the month before this one)."""
    size, own = _FIRSTS.get(unit, 0), _FIRSTS.get(m.first_of_its, 0)
    if not size or m.first_of_its == "week":
        first_of_it = Moment(today=True, first_of_its=unit)
        return first_of_it if m in (Moment(today=True), first_of_it) else None
    if own < size and m.months % size:
        return None
    first = m.first_of_its if own >= size else unit
    return Moment(today=True, first_of_its=first, months=m.months // size * size)


# What says a month's state, where a table keeps one for each day.
_OF_A_MONTH = (
    "The record that stands for a month is the last one in it, MAX_BY(value, day), and which month "
    "is the question's; of several things that each have one, it is an aggregate of each one's, "
    "SUM(EACH(key, MAX_BY(value, day))) for their total"
)


@dataclass
class _Times:
    """The moments of a row and how long it is from one to another, as SQL writes them: a
    column's, DATE(x) of one, CURRENT_DATE, a day written out; the first of several that has
    a value (COALESCE), the latest or the earliest of them (GREATEST, LEAST); each so long
    after or before (INTERVAL, DATE_ADD); the first day of the month, or such, the day a question
    is asked on is in (DATE_TRUNC). Nothing is taken for what it may not be: a day of
    two times is by their dates or by the clock as the writer says, and a time is held against
    a day only where the day's first instant tells them apart as their dates do."""

    reader: Reader

    def when(self, e: exp.Expr) -> _When | None:
        """The moment `e` is; None where it is none (a number, a text)."""
        e = _open(e)
        if (of := _to_day(e)) is not None:
            return self._day(_open(of), e)
        if isinstance(e, exp.CurrentDate):
            return _When(Moment(today=True), by_day=True)
        if isinstance(e, _NOW):
            raise NotRead(
                "the time of day a question is asked at is not known: count by days, with "
                "CURRENT_DATE and DATE(x)"
            )
        if (part := self.reader._parts.at(e)) is not None:
            if part.way == "first":
                raise NotComputed(self.reader._written(e))
            return None
        if isinstance(e, exp.LastDay):
            if (its_last := self._last(e)) is not None:
                return its_last
            raise NotRead(
                f"{self.reader._written(e)}: a date is held against the end of its own month, "
                "DATE(x) = LAST_DAY_OF_MONTH(x), and against another's by the months of the two, "
                f"DATE_TRUNC('month', a) <= DATE_TRUNC('month', b). {_OF_A_MONTH}"
            )
        if isinstance(e, exp.TimestampTrunc | exp.DateTrunc):
            return self._first(e)
        if isinstance(e, exp.Cast):
            return self.when(e.this) if e.to.this in exp.DataType.TEMPORAL_TYPES else None
        if isinstance(e, exp.Coalesce | exp.Greatest | exp.Least):
            return self._chosen(e)
        if isinstance(e, exp.Case | exp.If):
            return self._none_by_conditions(e)
        if isinstance(e, exp.Add | exp.Sub | exp.DateAdd):
            return self._moved(e)
        column = self.reader._column(e)
        told = self._told_as(column) if column is not None else None
        return _When(Moment(column=column), by_day=told == "day") if told else None

    def cut(self, e: exp.Expr) -> bool:
        """Whether `e` is a time's column by its days alone."""
        of = _to_day(_open(e))
        column = self.reader._column(_uncast(of)) if of is not None else None
        return column is not None and self._told_as(column) == "time"

    def by_its_day(self, column: ColumnRef, op: CompareOp, value: str) -> str:
        """The value a column is held against: the day alone where it is the first instant of one
        and tells the rows apart as their dates do. Before midnight of the 1st is before the
        1st; after it is not after the 1st, but of a column that holds days."""
        if (m := _MIDNIGHT.fullmatch(value.strip())) is None:
            return value
        told = self._told_as(column)
        return m[1] if told == "day" or (told == "time" and op in ("<", ">=")) else value

    def _told_as(self, column: ColumnRef) -> Literal["day", "time"] | None:
        return told_as(self.reader.view, column.table, column.column)

    def _day(self, of: exp.Expr, e: exp.Expr) -> _When:
        """A moment by its date alone (`e` writes the date of `of`)."""
        if isinstance(of, _NOW):
            return _When(Moment(today=True), by_day=True)
        if isinstance(of, exp.Literal):
            if (day := day_of(str(of.this))) is None:
                raise NotRead(f"{self.reader._written(e)} is no day")
            return _When(Moment(day=day), by_day=True)
        found = self.when(of)
        if found is None:
            column = self.reader._column(_uncast(of))
            if column is None:
                raise NotComputed(self.reader._written(e))
            return _When(Moment(column=column), by_day=True)  # of no date: refused as compiled
        if found.clock:
            raise NotComputed(self.reader._written(e))
        return replace(found, by_day=True)

    def _first(self, e: exp.TimestampTrunc | exp.DateTrunc) -> _When:
        """The first day of the week, the month, the quarter or the year a day is in, where it is
        one for every row (of a row's own date, see core.query.written_parts)."""
        unit = _PERIODS.get(_unit(e.args.get("unit")))
        found = self.when(e.this) if unit is not None else None
        first = None
        if unit is not None and found is not None and found.moment.today and not found.moved():
            first = _first_of(found.moment, unit)
        if first is None:
            raise NotComputed(self.reader._written(e))
        return _When(first, by_day=True)

    def _last(self, e: exp.LastDay) -> _When | None:
        """The last day of the month a day is in: the one before the first of the next. None: it is
        not one for every row."""
        found = self.when(e.this)
        if found is None or not found.moment.today or found.moved():
            return None
        first = _first_of(found.moment, "month")
        after = None if first is None else _When(first, by_day=True).later(_Length(months=1))
        return None if after is None else after.later(_Length(days=Decimal(-1)))

    def in_its(
        self, column: ColumnRef, unit: CalendarPeriod, op: CompareOp, right: exp.Expr
    ) -> Rows | None:
        """The first day of the month, or such, a row's date is in held against that of the one the
        day asked on is in, or of one so many before it: by the date itself, from the first day of
        the one or before the first of the next. None: `right` is no such day."""
        end = self.when(right)
        if end is None or not end.moment.today or end.moved():
            return None
        if _first_of(end.moment, unit) != end.moment:
            return None
        following = _some(end.later(_Length(months=_FIRSTS[unit])))
        date = _When(Moment(column=column), by_day=self._told_as(column) == "day")
        whole = exp.Tuple(expressions=[right.copy()])

        def held(op: CompareOp, day: _When) -> Rows:
            return self._apart(date, op, day, whole)

        match op:
            case "=":
                return _all([held(">=", end), held("<", following)])
            case "!=":
                return _any([held("<", end), held(">=", following)])
            case ">=" | "<":
                return held(op, end)
        return held(">=" if op == ">" else "<", following)

    def _chosen(self, e: exp.Coalesce | exp.Greatest | exp.Least) -> _When | None:
        """One of several moments; None where they are numbers or texts."""
        found = [self.when(x) for x in (e.this, *e.expressions)]
        of = [w for w in found if w is not None]
        if not of:
            return None
        if len(of) < len(found):
            raise NotRead(f"{self.reader._written(e)} chooses among times and what is no time")
        if any(w.moved() for w in of):
            raise NotComputed(self.reader._written(e))
        first, latest = isinstance(e, exp.Coalesce), isinstance(e, exp.Greatest)
        among = "first_of" if first else "latest_of" if latest else "earliest_of"
        moment = Moment.model_validate({among: [w.moment for w in of]})
        return _When(moment, by_day=all(w.by_day for w in of))

    def _none_by_conditions(self, e: exp.Case | exp.If) -> None:
        """A choice by conditions is of numbers or texts, not of times."""
        branches, last = ([e], "false") if isinstance(e, exp.If) else (e.args["ifs"], "default")
        given = [*(b.args["true"] for b in branches), e.args.get(last)]
        if any(self.when(x) is not None for x in given if x is not None and not _nothing(x)):
            raise NotRead(
                f"{self.reader._written(e)} chooses a time by conditions: the first of several "
                "that has a value is COALESCE(a, b), the later of them GREATEST(a, b), the "
                "earlier LEAST(a, b); chosen by anything else, it goes to `missing`"
            )

    def _moved(self, e: exp.Add | exp.Sub | exp.DateAdd) -> _When | None:
        """A moment so long after another, or before it; None: numbers added up."""
        of, by = e.this, e.expression
        if isinstance(e, exp.DateAdd):
            length: _Length | None = self._length(by, e.args.get("unit"), e)
        else:
            if isinstance(e, exp.Add) and isinstance(_open(of), exp.Interval):
                of, by = by, of
            length = self._interval(by)
        if length is None:
            return None
        found = self.when(of)
        if found is None:
            raise NotRead(f"{self.reader._written(of)} is no date or time to put a length on")
        return self._later(found, length.back() if isinstance(e, exp.Sub) else length, e)

    def _later(self, one: _When, by: _Length, e: exp.Expr) -> _When:
        if (found := one.later(by)) is None:
            raise NotComputed(self.reader._written(e))
        return found

    def _interval(self, e: exp.Expr) -> _Length | None:
        """The length of time an INTERVAL is; None where `e` is none."""
        sign, e = 1, _open(e)
        while isinstance(e, exp.Neg):
            sign, e = -sign, _open(e.this)
        if isinstance(e, exp.Mul):
            if any(isinstance(_open(x), exp.Interval) for x in (e.this, e.expression)):
                raise self._as_a_column_says(e)
            return None
        if not isinstance(e, exp.Interval):
            return None
        length = self._length(e.this, e.args.get("unit"), e)
        return length.back() if sign < 0 else length

    def _length(self, amount: exp.Expr, unit: exp.Expr | None, e: exp.Expr) -> _Length:
        name, sign, amount = _unit(unit), 1, _open(amount)
        if name not in _LENGTHS and name not in _MONTHS:
            raise NotComputed(self.reader._written(e))
        while isinstance(amount, exp.Neg):
            sign, amount = -sign, _open(amount.this)
        if not isinstance(amount, exp.Literal):
            raise self._as_a_column_says(e)
        try:
            told = Decimal(str(amount.this).strip())
        except InvalidOperation:
            told = Decimal("nan")
        if not told.is_finite() or (name in _MONTHS and told != told.to_integral_value()):
            raise NotRead(f"{self.reader._written(e)} is no length of time in one unit")
        self.reader.numbers.add(abs(told))
        if abs(told) != 1:  # one of a unit is said by the unit alone ("an hour")
            self.reader.lengths.add(abs(told))
        if name in _MONTHS:
            return _Length(months=sign * int(told) * _MONTHS[name])
        long = sign * told * _LENGTHS[name]
        by_day = name in ("DAY", "WEEK")
        return _Length(days=long / _LENGTHS["DAY"]) if by_day else _Length(clock=long)

    def _as_a_column_says(self, e: exp.Expr) -> NotRead:
        return NotRead(
            f"{self.reader._written(e)} is as long as a column says: hold DATE_DIFF(unit, start, "
            "end) against that column"
        )

    # ---- how long it is ----------------------------------------------------------------

    def elapsed(self, e: exp.Expr) -> ElapsedTime | None:
        """How long it is from one moment to another, where `e` writes that."""
        e = _open(e)
        if isinstance(e, exp.DateDiff):
            unit = _UNITS.get(_unit(e.args.get("unit")))
            if unit is None:
                raise NotComputed(self.reader._written(e))
            start, end = self._end(e.expression), self._end(e.this)
        elif isinstance(e, exp.Sub):
            ends = [self.when(x) for x in (e.expression, e.this)]
            if ends[0] is None or ends[1] is None:
                return None
            [start, end], unit = ends, "day"
            if not (start.by_day and end.by_day):
                raise NotRead(f"{self.reader._written(e)} is not read: {_HOW_LONG}")
        else:
            return None
        if any(w.moved() for w in (start, end)):
            raise NotRead(
                f"{self.reader._written(e)} counts to a time moved by a length: put the length "
                "beside what is counted, or hold the two times against each other"
            )
        by_date = unit in COUNTED_BY_DATE
        if by_date and not (start.by_day and end.by_day):
            told = _DATES_OR_CLOCK if unit == "day" else _BY_THEIR_DATES
            raise NotRead(f"{self.reader._written(e)}: {told}")
        if not by_date:
            self._by_clock(start, end, e)
        return ElapsedTime(start=start.moment, end=end.moment, unit=unit, whole=not by_date)

    def _end(self, e: exp.Expr) -> _When:
        if (found := self.when(e)) is None:
            raise NotRead(f"{self.reader._written(e)} is no date or time of a row")
        return found

    def _by_clock(self, one: _When, other: _When, e: exp.Expr) -> None:
        """Both have a time of day, stored as one."""
        columns = [
            ColumnRef(table=t, column=c) for w in (one, other) for t, c in w.moment.columns()
        ]
        if one.by_day or other.by_day or any(self._told_as(c) == "day" for c in columns):
            raise NotRead(
                f"{self.reader._written(e)}: one of them is a day, with no time of day. Count the "
                "days, DATE_DIFF('day', DATE(start), DATE(end))"
            )
        if any(value_kind(self.reader.known(c).type) != "timestamp" for c in columns):
            raise NotComputed(self.reader._written(e))

    def compared(self, left: exp.Expr, op: CompareOp, right: exp.Expr) -> Rows | None:
        """Two moments held against each other, or the time between two against an INTERVAL,
        as how long it is from the one to the other. None: neither says more of a time than a
        column or a value written out, which are compared as any two are."""
        for a, held, b in ((left, op, right), (right, _FLIPPED[op], left)):
            if (length := self._interval(b)) is not None:
                a = _open(a)
                ends = [self.when(x) for x in (a.this, a.expression)] if type(a) is exp.Sub else []
                if not ends or ends[0] is None or ends[1] is None:
                    raise NotRead(
                        f"{self.reader._written(a)} is held against an INTERVAL: {_HOW_LONG}"
                    )
                return self._apart(ends[0], held, self._later(ends[1], length, a), a)
        if self._plain(left) and self._plain(right):
            return None
        one, other = self.when(left), self.when(right)
        if one is None and other is None:
            return None
        whole = exp.Tuple(expressions=[left.copy(), right.copy()])
        return self._apart(
            one or self._written_day(left), op, other or self._written_day(right), whole
        )

    def _plain(self, e: exp.Expr) -> bool:
        """A column by itself, or a value written out."""
        if _a_value(e):
            return True
        e = _open(e)
        while isinstance(e, exp.Cast) and _to_day(e) is None:
            e = _open(e.this)
        return self.reader._path(e) is not None

    def _written_day(self, e: exp.Expr) -> _When:
        """A day written as a text, where a time is held against it."""
        of = _uncast(e)
        if isinstance(of, exp.Literal) and of.is_string:
            return self._day(of, e)
        raise NotRead(f"{self.reader._written(e)} is no date or time, and one is held against it")

    def _apart(self, one: _When, op: CompareOp, other: _When, e: exp.Expr) -> Rows:
        """`one` held against `other` (`e` writes the two)."""
        if one.months or other.months:
            return self._months_apart(one, op, other, e)
        days, clock = other.days - one.days, other.clock - one.clock
        if one.by_day and other.by_day:
            if clock:
                raise NotRead(
                    f"{self.reader._written(e)}: a day has no hours. Put days on it, or hold the "
                    "times themselves against each other"
                )
            if not days and (plain := self._as_columns(one.moment, op, other.moment)):
                return plain
            return self._longer(one.moment, op, other.moment, "day", days, e)
        if one.by_day or other.by_day:
            # A day is its first instant: a time is at it or after it, or before it, as its own
            # date is; at it or before it, or after it, is another thing of a time than of a date.
            if clock:
                raise NotComputed(self.reader._written(e))
            if (op if other.by_day else _FLIPPED[op]) not in (">=", "<"):
                raise NotRead(
                    f"{self.reader._written(e)}: a time is held against a day. Write DATE(x) of "
                    "the time, to hold its date against it"
                )
            return self._longer(one.moment, op, other.moment, "day", days, e)
        if days:
            raise NotRead(f"{self.reader._written(e)}: {_DATES_OR_CLOCK}")
        self._by_clock(one, other, e)
        # In the unit a length is said in: 24 hours, not 86,400 seconds; 90 minutes for 1.5 hours.
        unit = next((u for u in ("HOUR", "MINUTE") if clock and clock % _LENGTHS[u] == 0), "SECOND")
        return self._longer(one.moment, op, other.moment, _UNITS[unit], clock / _LENGTHS[unit], e)

    def _months_apart(self, one: _When, op: CompareOp, other: _When, e: exp.Expr) -> Rows:
        """`one` held against so many months after `other`: at that day or after it so many whole
        ones are over, before it they are not (definition table expression.elapsed). What is only
        after it, or at it and before, and so many months before a row's own date, are no number
        of months."""
        if one.months:
            one, op, other = other, _FLIPPED[op], one
        months = other.months
        if one.moved() or other.days or other.clock or months < 0 or op not in (">=", "<"):
            raise NotComputed(self.reader._written(e))
        if not other.by_day:
            raise NotRead(f"{self.reader._written(e)}: {_BY_THEIR_DATES}")
        unit: ElapsedUnit = "month" if months % _MONTHS["YEAR"] else "year"
        by = Decimal(months if unit == "month" else months // _MONTHS["YEAR"])
        return self._longer(one.moment, op, other.moment, unit, by, e)

    def _as_columns(self, one: Moment, op: CompareOp, other: Moment) -> Rows | None:
        """Two days compared as a spec compares them already: a column with a day written out,
        or with another column, of which one at least holds days."""
        if one.day is not None:
            one, op, other = other, _FLIPPED[op], one
        if one.column is None:
            return None
        if other.day is not None:
            return _condition(one.column, op, other.day.isoformat())
        if other.column is None or {self._told_as(one.column), self._told_as(other.column)} == {
            "time"
        }:
            return None
        return ConditionTree(columns=ColumnsCompared(column=one.column, op=op, other=other.column))

    def _longer(
        self, one: Moment, op: CompareOp, other: Moment, unit: ElapsedUnit, by: Decimal, e: exp.Expr
    ) -> Rows:
        """`one` held against the moment `by` units after `other`: how long it is from the one
        to the other, told the way round that is not below zero."""
        if by != by.to_integral_value():
            raise NotComputed(self.reader._written(e))
        if by < 0 or (by == 0 and op in ("<", "<=")):
            one, op, other, by = other, _FLIPPED[op], one, abs(by)
        self.reader.free.add(by)
        lasted = Expression(elapsed=ElapsedTime(start=other, end=one, unit=unit))
        return compared(lasted, op, Expression(number=float(by)))


# ---- pieces --------------------------------------------------------------------------

# What a column of two names or more is in the tree, with its place among those written.
_PLACE = "\u00a7"


def _joined(path: str) -> str:
    """A path as the catalog names a column: its parts by dots, an index in brackets."""
    found = ""
    for part in _PIECE.findall(path):
        if part.startswith("["):
            found += "[" + part.strip("[] \t\n") + "]"
            continue
        name = part[1:-1].replace('""', '"') if part[0] in '"`' else part
        found += f".{name}" if found else name
    return found


def _open(e: exp.Expr) -> exp.Expr:
    while isinstance(e, exp.Paren):
        e = e.this
    return e


def _put_together(e: exp.Expr) -> Iterator[exp.Expr]:
    """The values that a row of several is made of, or a text they are written into; a value
    by itself."""
    e = _open(e)
    while isinstance(e, exp.Cast) and _to_day(e) is None:
        e = _open(e.this)
    if isinstance(e, exp.DPipe):
        parts = [e.this, e.expression]
    elif isinstance(e, exp.Tuple | exp.Struct | exp.Concat | exp.ConcatWs):
        parts = e.expressions
    else:
        if not isinstance(e, exp.Literal):
            yield e
        return
    for part in parts:
        yield from _put_together(part)


def _uncast(e: exp.Expr) -> exp.Expr:
    """What a value is cast from: the compiler reads a column as its kind is compared."""
    e = _open(e)
    while (of := e.this if isinstance(e, exp.Cast) else _to_day(e)) is not None:
        e = _open(of)
    return e


def _to_day(e: exp.Expr) -> exp.Expr | None:
    """What `e` writes the date of: DATE(x), CAST(x AS DATE), DATE_TRUNC('day', x)."""
    by_date = isinstance(e, exp.Date) and not e.expressions and e.args.get("zone") is None
    by_cast = isinstance(e, exp.Cast) and e.to.this == exp.DataType.Type.DATE
    by_trunc = isinstance(e, exp.TimestampTrunc) and _unit(e.args.get("unit")) == "DAY"
    return e.this if by_date or by_cast or by_trunc else None


def _unit(e: exp.Expr | None) -> str:
    """A unit of time as it is named, one of it or several ("MINUTE", "MINUTES")."""
    return str(e.name).upper().removesuffix("S") if e is not None else ""


def _numeric(to: exp.DataType) -> bool:
    return to.this in exp.DataType.NUMERIC_TYPES


def _whole_number(e: exp.Expr) -> bool:
    return isinstance(e, exp.Cast) and e.to.this in exp.DataType.INTEGER_TYPES


def _nothing(e: exp.Expr) -> bool:
    return isinstance(_uncast(e), exp.Null)


def _a_value(e: exp.Expr) -> bool:
    """A value written out: a text, a number, a day, whether a thing is so."""
    e = _uncast(e)
    while isinstance(e, exp.Neg):
        e = _open(e.this)
    return isinstance(e, exp.Literal | exp.Boolean)


def _part_of_a_length(e: exp.Expr) -> bool:
    """EXTRACT(EPOCH FROM b - a): how long a time is, by a part of it."""
    return isinstance(e, exp.Extract) and isinstance(_open(e.expression), exp.Sub)


def _length_of_one(x: Expression) -> int | None:
    """The seconds one of a number is, where the number is how long a time is in some unit:
    counted so, or turned from a shorter one (seconds / 60 / 60)."""
    if x.elapsed is not None:
        return _LENGTHS.get(x.elapsed.unit.upper())
    if x.op != "/" or x.left is None or x.right is None or x.right.number is None:
        return None
    one = _length_of_one(x.left)
    longer = one * x.right.number if one is not None else None
    return next((n for n in _LENGTHS.values() if n == longer), None)


def _aggregate(e: exp.Expr) -> bool:
    if isinstance(e, exp.Filter | exp.WithinGroup):
        return _aggregate(_open(e.this)) if isinstance(e, exp.Filter) else True
    return type(e) in _AGGREGATES or isinstance(
        e,
        exp.Count
        | exp.CountIf
        | exp.ApproxQuantile
        | exp.PercentileCont
        | exp.PercentileDisc
        | exp.ArgMax
        | exp.ArgMin,
    )


def _is_each(e: exp.Expr) -> bool:
    return isinstance(e, exp.Anonymous) and str(e.this).upper() == "EACH"


def _of_things(e: exp.Expr) -> bool:
    """Whether a condition reads a number made of each thing's many rows."""
    return any(map(_is_each, e.walk()))


def _said_or_not(e: exp.Expr) -> tuple[exp.Expr, bool]:
    """What a condition says, and whether it says it or that it is not so."""
    e, so = _open(e), True
    while isinstance(e, exp.Not):
        e, so = _open(e.this), not so
    return e, so


def _of_several(e: exp.Expr) -> bool:
    """Whether a condition is made of others: all of them, one of them, or none."""
    return isinstance(_said_or_not(e)[0], exp.And | exp.Or)


def _outside(e: exp.Expr) -> exp.Between | None:
    """The range a condition keeps what is outside of (NOT x BETWEEN 5 AND 10)."""
    said, so = _said_or_not(e)
    return said if isinstance(said, exp.Between) and not so else None


def _given(each: exp.Expr) -> list[exp.Expr]:
    """What stands in an EACH, each by itself."""
    return [x.copy() for x in each.expressions]


def _together(e: exp.Expr) -> Iterator[exp.Expr]:
    """The conditions `e` is all of."""
    e = _open(e)
    if isinstance(e, exp.And):
        yield from _together(e.this)
        yield from _together(e.expression)
    else:
        yield e


def _between(m: Measure) -> bool:
    """Whether a number is what is between two others, each made of figures."""
    made = None if m.derive is None else formula_of(m.derive)
    if made is None or made.op != "-" or made.left is None or made.right is None:
        return False
    return bool(made.left.reads() and made.right.reads())


def met_by_a_count(op: CompareOp, value: float) -> tuple[bool, ...]:
    """Whether a number of rows compares so: 0 first, then those about `value`, where it
    changes; the last as any more of them."""
    about = {max(0, math.floor(value) + n) for n in (-1, 0, 1, 2)}
    return tuple(_HOLDS[op](n, value) for n in sorted({0, *about}))


def any_or_none(limit: Limit) -> bool:
    """Whether a limit says of a number of rows only that there is one, or that there is none:
    words that say so ("never", "at least once") need no number."""
    if limit.of.measures[-1].aggregation not in _COUNTS:
        return False
    none, *some = met_by_a_count(limit.op, limit.value)
    return all(x is not none for x in some)


def formula_of(derive: Derived) -> FigureFormula:
    """What a figure makes of others, as a formula of them by their places."""
    if derive.formula is not None:
        return derive.formula
    two = [FigureFormula(measure=i) for i in (derive.of, derive.other) if i is not None]
    return FigureFormula(op=_MADE_BY[derive.op], left=two[0], right=two[-1])


def of_their_parts(measures: Sequence[Measure], each: Each) -> list[Measure]:
    """Figures of the numbers of each thing (`Reader.over`), one of a number made of others as
    one of what is computed of those: each of them is a number of the thing too."""

    def number(e: FigureFormula) -> Expression:
        if e.measure is not None:
            return Expression(column=ColumnRef(table=OVER, column=f"m{e.measure}"))
        if e.number is not None:
            return Expression(number=e.number)
        return _op(_some(e.op), number(_some(e.left)), number(_some(e.right)))

    def of(m: Measure) -> Measure:
        at = m.column if m.table == OVER else None
        made = None if at is None else each.measures[int(at[1:])].derive
        if made is None:
            return m
        return m.model_copy(update={"column": None, "expression": number(formula_of(made))})

    return [of(m) for m in measures]


def always_there(measures: Sequence[Measure]) -> bool:
    """Whether the last of these figures has a value for any rows: how many there are, or what
    is made of that alone and divided by nothing but a number."""

    def there(e: FigureFormula) -> bool:
        if e.measure is not None:
            return found[e.measure]
        if e.left is None or e.right is None:
            return True
        return there(e.left) and there(e.right) and (e.op != "/" or bool(e.right.number))

    found: list[bool] = []
    for m in measures:
        counted = m.aggregation in _COUNTS
        found.append(counted if m.derive is None else there(formula_of(m.derive)))
    return found[-1]


def passes(limit: Limit, number: float | None) -> bool:
    """Whether a number of a thing passes a limit: none does, but where that is taken for 0."""
    number = 0.0 if number is None and limit.of.zero else number
    return number is not None and _HOLDS[limit.op](number, limit.value)


def met_by_none(limit: Limit) -> bool | None:
    """Whether a thing no row is of passes a limit. None: what has rows and no such number does
    otherwise, and a spec keeps the two together or neither."""
    so = passes(limit, of_no_row(limit.of.measures))
    return so if always_there(limit.of.measures) or so == passes(limit, None) else None


def of_no_row(measures: Sequence[Measure], none: Set[str] = _COUNTS) -> float | None:
    """What the last of these figures is where there is no row: 0 of the aggregates `none` names
    (how many there are), no number of any other, and of what is made of them what that makes."""

    def of(e: FigureFormula) -> float | None:
        if e.measure is not None:
            return found[e.measure]
        if e.number is not None:
            return e.number
        left, right = of(_some(e.left)), of(_some(e.right))
        if left is None or right is None or (e.op == "/" and right == 0):
            return None
        return _MADE_OF[_some(e.op)](left, right)

    found: list[float | None] = []
    for m in measures:
        if m.derive is None:
            found.append(0.0 if m.aggregation in none else None)
        else:
            found.append(of(formula_of(m.derive)))
    return found[-1]


def told_by_none(measures: Sequence[Measure], aggregation: str | None) -> bool:
    """Whether an aggregate of the number of each thing, the last of `measures`, is another with
    the things of no row than without: not where they have no number, nor where it adds up their
    0, nor of the most of a count."""
    none = of_no_row(measures)
    if none is None or (aggregation == "sum" and none == 0):
        return False
    return aggregation != "max" or measures[-1].derive is not None


def _dated(column: ColumnKnowledge) -> bool:
    return column.type.startswith(("date", "timestamp"))


def _op(op: Literal["+", "-", "*", "/"], left: Expression, right: Expression) -> Expression:
    return Expression(op=op, left=left, right=right)


def _condition(column: ColumnRef, op: str, value: str | list[str]) -> Condition:
    return Condition.model_validate(
        {
            "table": column.table,
            "column": column.column,
            "via": column.via,
            "op": op,
            "value": value,
        }
    )


def compared(x: Expression, op: CompareOp, other: Expression) -> Rows:
    """Two numbers of a row compared, a column with a number as a filter on it is."""
    if other.number is not None:
        if x.column is not None:
            return _condition(x.column, op, f"{exact(other.number):f}")
        return ConditionTree(compared=NumbersCompared(expression=x, op=op, value=other.number))
    if x.number is not None:
        return compared(other, _FLIPPED[op], x)
    if x.column is not None and other.column is not None:
        return ConditionTree(columns=ColumnsCompared(column=x.column, op=op, other=other.column))
    return ConditionTree(compared=NumbersCompared(expression=x, op=op, other=other))


def _mark(x: Expression) -> Rows | None:
    """The rows a number is 1 on, where it is 0 on every other: summed, they are counted."""
    if x.case is None or len(x.case.branches) != 1 or x.case.otherwise is None:
        return None
    [only] = x.case.branches
    return only.when if (only.then.number, x.case.otherwise.number) == (1, 0) else None


def _all(rows: Sequence[Rows]) -> Rows:
    flat = [
        x for r in rows for x in (r.all_of if isinstance(r, ConditionTree) and r.all_of else [r])
    ]
    return flat[0] if len(flat) == 1 else ConditionTree(all_of=flat)


def _any(rows: Sequence[Rows]) -> Rows:
    flat = [
        x for r in rows for x in (r.any_of if isinstance(r, ConditionTree) and r.any_of else [r])
    ]
    return flat[0] if len(flat) == 1 else ConditionTree(any_of=flat)


def _each_of(rows: Rows) -> list[Rows]:
    """The conditions a row of these meets, every one."""
    return [*rows.all_of] if isinstance(rows, ConditionTree) and rows.all_of else [rows]


def _of_a_row_of(table: str, rows: Rows) -> bool:
    """Whether a condition reads a value of a row of `table`, and holds for none that is not
    there: a complement does."""
    if isinstance(rows, Condition):
        return rows.table == table and rows.op not in ("is null", "!=", "not in", "not like")
    told = rows.compared is not None or rows.columns is not None
    return told and table in {t for t, _ in _columns(rows)}


def _all_or_none(rows: Sequence[Rows]) -> Rows | None:
    return _all(rows) if rows else None


def _columns(rows: Rows) -> list[tuple[str, str]]:
    from core.query.spec import condition_columns

    return condition_columns(rows)


def _some[T](x: T | None) -> T:
    assert x is not None
    return x
