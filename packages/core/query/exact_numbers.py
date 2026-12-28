"""Numbers in SQL a model or Ontop wrote, computed as the data writes them and rounded only
where they are shown. The plan compiler rounds only the answer's own figures a question
asks in so many decimals, a DOUBLE as below (decimal_round: definition table
measure.decimals), and divides in DOUBLE already, its figures compared and ordered as the
plan defines them (the oracle's): of its SQL, an output shown computed in DOUBLE from
exact numbers (shown_in_double) is read back as the short decimal it stands for
(as_short_decimal), as the outputs below are shown, and one whose decimal does not end (a
third) is the double the oracle computes.

What Athena does (each recorded in tests/conformance/trino.json): a literal with a point
is a DOUBLE (100.0); ROUND of a DOUBLE rounds its binary value, so a figure whose decimal
ends in 5 can round down (0.285 to 0.28, 17.475 computed to 17.47); a DECIMAL divided or
averaged keeps its scale (0.062 / 9 is 0.007); an integer divided by one is its whole
part (7 / 2 is 3).

So, before the SQL runs:
- A value compared (<, <=, >, >=, BETWEEN) or ordered by is the value, not its rounding:
  ROUND(x, 2) > 8 keeps the rows whose x is above 8, and an order is the values' own (a
  tie of two rounded values is no tie), a window's order (a rank) as the query's. A
  figure a CTE or a subquery rounds is rounded where it is shown instead, when what reads
  it only shows, compares, orders or partitions by it (a partition by its rounding, as a
  GROUP BY). An ORDER BY name is read as the engine reads it: the output of that name
  first, its case aside, so the value it orders by is named by its source where an output
  shares its name (a subquery read without a name is given one first). An equality keeps
  its rounding: a rounded value asked to be one.
- A DOUBLE rounded is rounded as the decimal its 15 significant digits write (what a
  double holds exactly): 0.285 to 0.29, as the data's decimals round.
- A division of exact numbers (integers, decimals) and an average of decimals are taken
  in DOUBLE where the quotient is a value: not where its whole part is meant (a grouping
  key, FLOOR, %, an integer cast, a function's argument, or a division whose remainder the
  same SELECT takes too: x / 100 beside x % 100 are the two parts of x).
- A value compared, ordered or partitioned by keeps the ties its exact numbers make: a
  sum or a difference of decimals or integers the SQL casts to DOUBLE or REAL is read
  without those casts (the exact sum: 0.10 + 0.20 is 0.30 + 0.00), and any other value
  computed in DOUBLE at its 15 significant digits, so that two equal decimals computed
  apart in their last binary digits rank, sort and compare as one.
- A shown output computed in DOUBLE from exact numbers only (an average of decimals, a
  quotient of integers) is shown at its 15 significant digits: 0.485, not the
  0.48499999999999993 the arithmetic's last binary digits make. An output reading a
  DOUBLE the data stores is shown as stored, and a group key or a rounded output as
  written.

SQL that does not parse, or holds none of these, is returned as it was.
"""

import math
import re
from collections.abc import Iterable, Mapping
from decimal import Decimal, InvalidOperation
from itertools import count

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.scope import Scope, traverse_scope

from core.knowledge.model import KnowledgeSnapshot
from core.query.spec import Spread
from core.sqltree import DIALECT, fragment

INTEGER, DECIMAL, DOUBLE = "integer", "decimal", "double"
# The significant digits a double holds exactly (DBL_DIG): a figure computed in DOUBLE is
# the decimal they write, its last binary digits the arithmetic's, not the data's.
DOUBLE_DIGITS = 15
# A double whose 15 digits end in two zeros or more stands for the decimal of this many
# significant digits or fewer they write, missed by the arithmetic's last binary digits
# (264.475); a decimal that does not end (a third) has its 15 digits end so once in a
# hundred.
SHORT_DIGITS = DOUBLE_DIGITS - 2
_KINDS = {
    "tinyint": INTEGER,
    "smallint": INTEGER,
    "int": INTEGER,
    "integer": INTEGER,
    "bigint": INTEGER,
    "decimal": DECIMAL,
    "numeric": DECIMAL,
    "double": DOUBLE,
    "double precision": DOUBLE,
}
_COMPARED = (exp.GT, exp.GTE, exp.LT, exp.LTE)
_ALIKE = (exp.EQ, exp.NEQ)
_ARITHMETIC = (exp.Add, exp.Sub, exp.Mul, exp.Div)
_SAME_KIND = (exp.Abs, exp.Sum, exp.Min, exp.Max, exp.Round)
_WHOLE = (exp.Count, exp.DateDiff, exp.Length, exp.RowNumber, exp.Rank, exp.DenseRank)
# How far apart many values lie (definition table agg.spread), by the function that gives it:
# VARIANCE and STDDEV are SQL's other names for a sample's.
SPREAD_FUNCTIONS: dict[type[exp.Expr], Spread] = {
    exp.VariancePop: "var_pop",
    exp.Variance: "var_samp",
    exp.StddevPop: "stddev_pop",
    exp.StddevSamp: "stddev_samp",
    exp.Stddev: "stddev_samp",
}
_FRACTION = (exp.Pow, exp.Sqrt, exp.Ln, exp.Log, exp.Exp, *SPREAD_FUNCTIONS)
_CHOICE = (exp.Coalesce, exp.Greatest, exp.Least)
# Where a quotient stays a value on its way to the query's clause.
_VALUE_HOLDERS = (
    exp.Paren,
    exp.Neg,
    *_ARITHMETIC,
    *_COMPARED,
    exp.EQ,
    exp.NEQ,
    exp.Between,
    exp.And,
    exp.Or,
    exp.Not,
    exp.Abs,
    exp.Round,
    exp.Sum,
    exp.Avg,
    exp.Min,
    exp.Max,
    exp.Coalesce,
    exp.Nullif,
    exp.Greatest,
    exp.Least,
    exp.Case,
    exp.If,
    exp.Alias,
    exp.Where,
    exp.Having,
    exp.Ordered,
    exp.Order,
    exp.Join,
)


def kind_of_type(text: str) -> str | None:
    """A column or cast type's kind of number (integer, decimal, double); None for any
    other type, REAL among them (its 7 digits are no double's)."""
    base = text.strip().lower().split("(", 1)[0].strip()
    return _KINDS.get(base)


def _bare(node: exp.Expr | None) -> exp.Expr | None:
    while isinstance(node, exp.Paren):
        node = node.this
    return node


def _whole_number(node: exp.Expr | None) -> int | None:
    node = _bare(node)
    if isinstance(node, exp.Cast | exp.TryCast):
        node = _bare(node.this)
    if isinstance(node, exp.Literal) and node.is_number:
        try:
            value = Decimal(node.name)
        except InvalidOperation:
            return None
        return int(value) if value == value.to_integral_value() else None
    return None


def _power_of_ten(node: exp.Expr | None) -> int | None:
    value = _whole_number(node)
    if value is None or value < 10:
        return None
    digits = str(value)
    return len(digits) - 1 if digits == "1" + "0" * (len(digits) - 1) else None


def rounding(node: exp.Expr | None) -> tuple[exp.Expr, int] | None:
    """What `node` rounds and to how many decimals: ROUND(x, n), or ROUND(x * 10^n) /
    10^n as SPARQL's ROUND (whole numbers only) is written to keep n decimals."""
    node = _bare(node)
    if isinstance(node, exp.Round):
        digits = node.args.get("decimals")
        places = 0 if digits is None else _whole_number(digits)
        if places is None or not 0 <= places < DOUBLE_DIGITS:
            return None
        return node.this, places
    if isinstance(node, exp.Div):
        inner = _bare(node.this)
        places = _power_of_ten(node.expression)
        if places is None or not isinstance(inner, exp.Round) or inner.args.get("decimals"):
            return None
        scaled = _bare(inner.this)
        if not isinstance(scaled, exp.Mul) or places >= DOUBLE_DIGITS:
            return None
        if _power_of_ten(scaled.expression) == places:
            return scaled.this, places
        if _power_of_ten(scaled.this) == places:
            return scaled.expression, places
    return None


def _joined(kinds: list[str | None]) -> str | None:
    """The kind arithmetic over these gives: a DOUBLE makes it one, integers stay integer."""
    if DOUBLE in kinds:
        return DOUBLE
    if not kinds or None in kinds:
        return None
    return DECIMAL if DECIMAL in kinds else INTEGER


class NumberKinds:
    """Each numeric expression's kind, a column read through the scope it is in: a table's
    column by its type, a CTE's or a subquery's by what it computes."""

    def __init__(self, tree: exp.Expr, columns: Mapping[str, Mapping[str, str]]) -> None:
        self._columns = columns
        self.scopes = list(traverse_scope(tree))
        self._scopes = {id(scope.expression): scope for scope in self.scopes}

    def scope_of(self, node: exp.Expr) -> Scope | None:
        found = node if isinstance(node, exp.Select) else node.find_ancestor(exp.Select)
        while found is not None:
            if id(found) in self._scopes:
                return self._scopes[id(found)]
            found = found.find_ancestor(exp.Select)
        return None

    def _table_columns(self, source: exp.Table) -> Mapping[str, str] | None:
        return self._columns.get(f"{source.db}.{source.name}".lower())

    def projection(self, scope: Scope, name: str) -> exp.Expr | None:
        """What a CTE's or a subquery's output `name` computes, as its own projection
        names it (beside a star too: a star's column of that name would make the name
        ambiguous, which the engine refuses); None when it may be another (only a star's,
        a set operation)."""
        select = scope.expression
        if not isinstance(select, exp.Select):
            return None
        found = [p for p in select.expressions if not p.is_star and p.alias_or_name.lower() == name]
        if len(found) != 1:
            return None
        value = found[0]
        return value.this if isinstance(value, exp.Alias) else value

    def source(self, scope: Scope, column: exp.Column) -> tuple[str, Scope | exp.Table] | None:
        """The source of `scope` a column of it reads, by the name `scope` knows it by (a
        table's alias or name, a subquery's or a CTE's); None when that is not known."""
        name = column.name.lower()
        sources = {k.lower(): (k, v[1]) for k, v in scope.selected_sources.items()}
        if column.table:
            found = sources.get(column.table.lower())
            return found if found is not None and isinstance(found[1], Scope | exp.Table) else None
        candidates: list[tuple[str, Scope | exp.Table]] = []
        for key, source in sources.values():
            if isinstance(source, exp.Table):
                known = self._table_columns(source)
                if known is None:
                    return None
                if any(c.lower() == name for c in known):
                    candidates.append((key, source))
            elif isinstance(source, Scope):
                if self._named(source, name) is not None:
                    candidates.append((key, source))
                elif not isinstance(source.expression, exp.Select) or any(
                    p.is_star for p in source.expression.expressions
                ):
                    return None
            else:
                return None
        return candidates[0] if len(candidates) == 1 else None

    def read(self, column: exp.Column) -> tuple[Scope, str] | tuple[None, str] | None:
        """The source a column reads: (the CTE's or subquery's scope, the name), or (None,
        its table type) for a table's column; None when that is not known."""
        scope = self.scope_of(column)
        found = None if scope is None else self.source(scope, column)
        if found is None:
            return None
        name, source = column.name.lower(), found[1]
        if isinstance(source, Scope):
            return self._named(source, name)
        known = self._table_columns(source) or {}
        typed = next((t for c, t in known.items() if c.lower() == name), None)
        return None if typed is None else (None, typed)

    def _named(
        self, scope: Scope, name: str, depth: int = 0
    ) -> tuple[Scope, str] | tuple[None, str] | None:
        """Where a CTE's or a subquery's output `name` is computed: its own projection, or,
        where its star passes it on (SELECT *, x AS y), the one source of the star's that
        holds it, read the same way; None when that is not known."""
        if self.projection(scope, name) is not None:
            return scope, name
        select = scope.expression
        if depth > 16 or not isinstance(select, exp.Select):
            return None
        stars = [p for p in select.expressions if p.is_star]
        if not stars or any(
            p.alias_or_name.lower() == name for p in select.expressions if not p.is_star
        ):
            return None
        qualified = {s.table.lower() for s in stars if isinstance(s, exp.Column) and s.table}
        if len(qualified) != sum(isinstance(s, exp.Column) and bool(s.table) for s in stars):
            return None
        whole = any(not (isinstance(s, exp.Column) and s.table) for s in stars)
        found: list[tuple[Scope, str] | tuple[None, str]] = []
        for key, (_, source) in scope.selected_sources.items():
            if not whole and key.lower() not in qualified:
                continue
            if isinstance(source, exp.Table):
                known = self._table_columns(source)
                if known is None:
                    return None
                typed = next((t for c, t in known.items() if c.lower() == name), None)
                if typed is not None:
                    found.append((None, typed))
            elif isinstance(source, Scope):
                held = self._named(source, name, depth + 1)
                if held is not None:
                    found.append(held)
                elif not isinstance(source.expression, exp.Select) or any(
                    p.is_star for p in source.expression.expressions
                ):
                    return None
            else:
                return None
        return found[0] if len(found) == 1 else None

    def kind(self, node: exp.Expr | None, depth: int = 0) -> str | None:
        node = _bare(node)
        if node is None or depth > 64:
            return None
        if isinstance(node, exp.Literal):
            if not node.is_number:
                return None
            return INTEGER if node.is_int else DOUBLE
        if isinstance(node, exp.Neg):
            return self.kind(node.this, depth + 1)
        if isinstance(node, exp.Cast | exp.TryCast):
            return kind_of_type(node.to.sql(dialect=DIALECT))
        if isinstance(node, exp.Column):
            read = self.read(node)
            if read is None:
                return None
            scope, name = read
            if scope is None:
                return kind_of_type(name)
            return self.kind(self.projection(scope, name), depth + 1)
        if isinstance(node, (*_ARITHMETIC, exp.Mod)):
            return _joined([self.kind(node.this, depth + 1), self.kind(node.expression, depth + 1)])
        if isinstance(node, exp.Window):
            return self.kind(node.this, depth + 1)
        if isinstance(node, exp.Avg):
            inner = self.kind(node.this, depth + 1)
            return inner if inner == DECIMAL else DOUBLE if inner else None
        if isinstance(node, (*_SAME_KIND, exp.Floor, exp.Ceil, exp.Nullif)):
            return self.kind(node.this, depth + 1)
        if isinstance(node, _WHOLE):
            return INTEGER
        if isinstance(node, _FRACTION):
            return DOUBLE
        if isinstance(node, _CHOICE):
            return self._choice([node.this, *node.expressions], depth)
        if isinstance(node, exp.If):
            return self._choice([node.args.get("true"), node.args.get("false")], depth)
        if isinstance(node, exp.Case):
            values = [i.args.get("true") for i in node.args.get("ifs") or []]
            return self._choice([*values, node.args.get("default")], depth)
        return None

    def _choice(self, values: list[exp.Expr | None], depth: int) -> str | None:
        """The kind one of these values is: NULL takes the others'."""
        present = [v for v in values if v is not None and not isinstance(_bare(v), exp.Null)]
        return _joined([self.kind(v, depth + 1) for v in present]) if present else None

    def computed(self, node: exp.Expr | None, depth: int = 0) -> bool:
        """Whether a value is computed (arithmetic, a sum, an average, a fraction), here or
        in the CTE or subquery a column of it reads; a table's column, a literal or a cast
        of one is not."""
        node = _bare(node)
        if node is None or depth > 64:
            return False
        if isinstance(node, exp.Column):
            read = self.read(node)
            if read is None or read[0] is None:
                return False
            return self.computed(self.projection(read[0], read[1]), depth + 1)
        if isinstance(node, (*_ARITHMETIC, exp.Mod, exp.Sum, exp.Avg, *_FRACTION)):
            return True
        return any(self.computed(c, depth + 1) for c in node.iter_expressions())


def _attached(node: exp.Expr, tree: exp.Expr) -> bool:
    return node.root() is tree


def _operand(node: exp.Expr) -> exp.Expr:
    copied = node.copy()
    if isinstance(copied, exp.Column | exp.Literal | exp.Func | exp.Paren):
        return copied
    return exp.Paren(this=copied)


def _ordinal(key: exp.Expr) -> int | None:
    """A GROUP BY's or an ORDER BY's position (1, 2, ...), when the key is one."""
    bare = _bare(key)
    return _whole_number(bare) if isinstance(bare, exp.Literal) else None


def _grouped(select: exp.Select, projection: exp.Expr) -> bool:
    """Whether a projection of `select` is one of its GROUP BY keys (by name, position or
    expression)."""
    group = select.args.get("group")
    if not isinstance(group, exp.Group):
        return False
    value = projection.this if isinstance(projection, exp.Alias) else projection
    position = next((i for i, p in enumerate(select.expressions) if p is projection), None)
    name = projection.alias_or_name.lower()
    for key in group.expressions:
        if position is not None and _ordinal(key) == position + 1:
            return True
        if isinstance(key, exp.Column) and not key.table and key.name.lower() == name:
            return True
        if key == value:
            return True
    return False


def _climbed(node: exp.Expr) -> exp.Expr:
    """`node` with the parentheses around it."""
    while isinstance(node.parent, exp.Paren):
        node = node.parent
    return node


def _names_output(column: exp.Column) -> bool:
    """Whether a column of a query's ORDER BY is one of its outputs: the engine reads an
    unqualified name there as the output of that name first, its case aside (a window's
    ORDER BY reads the rows', never an output)."""
    order = column.find_ancestor(exp.Order, exp.Select, exp.Window)
    if column.table or not isinstance(order, exp.Order):
        return False
    select = order.parent
    if not isinstance(select, exp.Select):
        return False
    return column.name.lower() in {p.alias_or_name.lower() for p in select.expressions}


def _use(column: exp.Column) -> str | None:
    """How a query reads a column: compared, ordered by (by its query or a window),
    partitioned by (a window's), or shown (a projection of a query that neither groups
    nor deduplicates by it); None for any other reading."""
    node = _climbed(column)
    parent = node.parent
    if isinstance(parent, (*_COMPARED, exp.Between)):
        return "compared"
    if (
        isinstance(parent, exp.Ordered)
        and isinstance(parent.parent, exp.Order)
        and isinstance(parent.parent.parent, exp.Select | exp.Window)
    ):
        return "ordered"
    if isinstance(parent, exp.Window) and node.arg_key == "partition_by":
        return "partitioned"
    projection = parent if isinstance(parent, exp.Alias) else node
    select = projection.parent
    if (
        isinstance(select, exp.Select)
        and projection.arg_key == "expressions"
        and not select.args.get("distinct")
        and not select.args.get("group")
    ):
        return "shown"
    return None


def _lift_one(tree: exp.Expr, kinds: NumberKinds) -> bool:
    """Move one rounding out of a CTE or a subquery into the projections showing it, when
    every reading of it shows, compares, orders by or partitions by it (a partition by
    its rounding). Whether one was moved."""
    scopes = kinds.scopes
    for scope in scopes:
        select = scope.expression
        if not (scope.is_cte or scope.is_derived_table) or not isinstance(select, exp.Select):
            continue
        if select.args.get("distinct") or isinstance(select.parent, exp.SetOperation):
            continue
        for projection in select.expressions:
            if not isinstance(projection, exp.Alias) or _grouped(select, projection):
                continue
            rounded = rounding(projection.this)
            if rounded is None:
                continue
            name = projection.alias_or_name.lower()
            readers = _readers(scopes, scope, name, kinds)
            if readers is None or not readers:
                continue
            uses = [_use(c) for c in readers]
            if None in uses:
                continue
            value, places = rounded
            projection.set("this", value.copy())
            for column, use in zip(readers, uses, strict=True):
                read = _climbed(column)
                round_it = exp.Round(this=read.copy(), decimals=exp.Literal.number(places))
                if use == "shown" and not isinstance(read.parent, exp.Alias):
                    read.replace(exp.Alias(this=round_it, alias=column.this.copy()))
                elif use in ("shown", "partitioned"):
                    # A partition keeps the groups the rounded value makes, as a GROUP BY.
                    read.replace(round_it)
            return True
    return False


def _readers(
    scopes: list[Scope], inner: Scope, name: str, kinds: NumberKinds
) -> list[exp.Column] | None:
    """The columns reading `inner`'s output `name`; None when some column of that name
    may read it unseen (one not resolved, a star over it)."""
    found = []
    for scope in scopes:
        if scope is inner:
            continue
        reads_inner = any(entry[1] is inner for entry in scope.selected_sources.values())
        select = scope.expression
        starred = isinstance(select, exp.Select) and any(p.is_star for p in select.expressions)
        if reads_inner and starred:
            return None
        for column in scope.columns:
            if column.name.lower() != name or _names_output(column):
                continue  # an output named so reads its own projection (ordered after)
            read = kinds.read(column)
            if read is None:
                return None
            if read[0] is inner:
                found.append(column)
    return found


def _ordered_by(
    value: exp.Expr, select: exp.Select, kinds: NumberKinds, written: bool
) -> exp.Expr | None:
    """`value`, what a rounding `select` orders by rounds, as its ORDER BY is to read it:
    a name of the rows' columns that one of the query's outputs is named too, qualified by
    its source, so that the engine does not read the output (rounded) for it. `written`:
    the rounding is the ORDER BY's own, whose names an output of the same name already
    reads (one that is that column is qualified, any other output leaves it as written).
    None where its source is not known."""
    outputs = {p.alias_or_name.lower(): p for p in select.expressions if p.alias_or_name}
    scope = kinds.scope_of(select)
    copied = _operand(value)
    names = [copied] if isinstance(copied, exp.Column) else list(copied.find_all(exp.Column))
    for column in names:
        output = outputs.get(column.name.lower())
        if column.table or output is None:
            continue
        if written:
            read = _bare(output.this if isinstance(output, exp.Alias) else output)
            if not isinstance(read, exp.Column) or read.name.lower() != column.name.lower():
                return None
            if read.table:
                column.set("table", read.args["table"].copy())
                continue
        if scope is None:
            return None
        sources = list(scope.selected_sources)
        found = kinds.source(scope, column)
        key = found[0] if found is not None else sources[0] if len(sources) == 1 else None
        if key is None:
            return None
        column.set("table", exp.to_identifier(key))
    return copied


def _unround_compared_and_ordered(tree: exp.Expr, kinds: NumberKinds) -> bool:
    changed = False
    for node in list(tree.find_all(*_COMPARED, exp.Between)):
        keys = ("this", "low", "high") if isinstance(node, exp.Between) else ("this", "expression")
        for key in keys:
            rounded = rounding(node.args.get(key))
            if rounded is not None:
                node.set(key, _operand(rounded[0]))
                changed = True
    # A window orders by the rows' values: no output is named there.
    for window in list(tree.find_all(exp.Window)):
        order = window.args.get("order")
        for ordered in order.expressions if isinstance(order, exp.Order) else []:
            rounded = rounding(ordered.this)
            if rounded is not None:
                ordered.set("this", _operand(rounded[0]))
                changed = True
    for select in list(tree.find_all(exp.Select)):
        order = select.args.get("order")
        if not isinstance(order, exp.Order) or select.args.get("distinct"):
            continue
        outputs = {p.alias_or_name.lower(): p for p in select.expressions if p.alias_or_name}
        for ordered in order.expressions:
            key = ordered.this
            rounded = rounding(key)
            written = rounded is not None
            if rounded is None:
                # An ORDER BY name is the output of that name first, its case aside.
                projection = None
                position = _ordinal(key)
                if isinstance(key, exp.Column) and not key.table:
                    projection = outputs.get(key.name.lower())
                elif position is not None and 1 <= position <= len(select.expressions):
                    projection = select.expressions[position - 1]
                if projection is not None:
                    value = projection.this if isinstance(projection, exp.Alias) else projection
                    rounded = rounding(value)
            unrounded = None if rounded is None else _ordered_by(rounded[0], select, kinds, written)
            if unrounded is not None:
                ordered.set("this", unrounded)
                changed = True
    return changed


def _whole_part_meant(div: exp.Div) -> bool:
    """Whether a division's whole part is what its query reads: a grouping key, a
    partition, FLOOR or CEIL of it, %, an integer cast, any function's argument."""
    node: exp.Expr = div
    while True:
        parent = node.parent
        if parent is None:
            return False
        if isinstance(parent, exp.Select):
            if node.arg_key == "expressions":
                return _grouped(parent, node)
            return node.arg_key not in ("where", "having", "order", "joins", "qualify")
        if isinstance(parent, exp.Group | exp.Floor | exp.Ceil | exp.Mod):
            return True
        if isinstance(parent, exp.Window):
            if node.arg_key != "this":
                return True
        elif isinstance(parent, exp.Cast | exp.TryCast):
            if kind_of_type(parent.to.sql(dialect=DIALECT)) not in (DOUBLE, DECIMAL):
                return True
        elif not isinstance(parent, _VALUE_HOLDERS):
            return True
        node = parent


def _split(node: exp.Div | exp.Mod) -> tuple[int, str, str]:
    """The SELECT a division or a remainder is in, what it divides and by what (tables
    and parentheses aside)."""
    parts = []
    for side in (node.this, node.expression):
        read = side.copy()
        for held in [*read.find_all(exp.Paren)]:
            if held.parent is not None:
                held.replace(held.this)
        for column in read.find_all(exp.Column):
            column.set("table", None)
        parts.append((_bare(read) or read).sql(dialect=DIALECT).lower())
    return id(node.find_ancestor(exp.Select)), parts[0], parts[1]


def _double(node: exp.Expr) -> exp.Cast:
    return exp.Cast(this=node.copy(), to=exp.DataType.build("DOUBLE"))


def _divided_and_averaged_in_double(tree: exp.Expr, kinds: NumberKinds) -> bool:
    changed = False
    remainders = {_split(taken) for taken in tree.find_all(exp.Mod)}
    # Innermost first: a quotient made a DOUBLE is one to the division around it.
    for div in reversed(list(tree.find_all(exp.Div))):
        exact = (INTEGER, DECIMAL)
        if kinds.kind(div.this) not in exact or kinds.kind(div.expression) not in exact:
            continue
        if rounding(div) is not None or _whole_part_meant(div):
            continue
        if remainders and kinds.kind(div.this) == INTEGER and _split(div) in remainders:
            continue  # the whole part beside its remainder
        div.set("this", _double(div.this))
        changed = True
    for average in list(tree.find_all(exp.Avg)):
        if kinds.kind(average.this) == DECIMAL:
            average.set("this", _double(average.this))
            changed = True
    return changed


_EXACT = (INTEGER, DECIMAL)


def _binary(node: exp.Expr) -> bool:
    """A cast to a binary floating type: DOUBLE, or REAL (FLOAT), whose 7 digits keep less."""
    if not isinstance(node, exp.Cast | exp.TryCast):
        return False
    text = node.to.sql(dialect=DIALECT)
    return kind_of_type(text) == DOUBLE or text.lower().split("(", 1)[0] in ("real", "float")


def _exact_sum(node: exp.Expr | None, kinds: NumberKinds) -> tuple[exp.Expr, bool] | None:
    """A sum or a difference of exact numbers some cast to DOUBLE or REAL, rebuilt without
    those casts, and whether one was dropped; None for any other value (a product, a
    quotient, a DOUBLE of the data's own)."""
    bare = _bare(node)
    if bare is None:
        return None
    if _binary(bare):
        return (_operand(bare.this), True) if kinds.kind(bare.this) in _EXACT else None
    if isinstance(bare, exp.Add | exp.Sub):
        left, right = _exact_sum(bare.this, kinds), _exact_sum(bare.expression, kinds)
        if left is None or right is None:
            return None
        both = bare.__class__(this=left[0], expression=right[0])
        return exp.Paren(this=both), left[1] or right[1]
    if isinstance(bare, exp.Neg | exp.Abs):
        inner = _exact_sum(bare.this, kinds)
        return None if inner is None else (bare.__class__(this=inner[0]), inner[1])
    return (_operand(bare), False) if kinds.kind(bare) in _EXACT else None


def double_digits(value: exp.Expr) -> exp.Expr:
    """A DOUBLE as the decimal its 15 significant digits write (what a double holds
    exactly): two computed values that differ only in the arithmetic's last binary digits
    are one value. NULL, NaN and the infinities are themselves."""
    return fragment(f"TRY_CAST(format('%.{DOUBLE_DIGITS - 1}e', :x) AS DOUBLE)", x=value)


def _at_double_digits(node: exp.Expr | None) -> bool:
    bare = _bare(node)
    return isinstance(bare, exp.TryCast) and isinstance(_bare(bare.this), exp.Format)


def at_double_digits(node: exp.Expr) -> exp.Expr | None:
    """What double_digits wrote at its 15 significant digits (the value its format reads);
    None for any other node."""
    written = _bare(node.this) if isinstance(node, exp.TryCast) else None
    read = written.expressions if isinstance(written, exp.Format) else []
    return read[0] if len(read) == 1 else None


def reach(written: Decimal) -> tuple[Decimal, Decimal]:
    """How far from a number the DOUBLEs lie that are it at their 15 digits, below (under 0) and
    above: half a unit of its 15th digit, a tenth of that on the side of 0 of a power of ten. One
    is above the number at its digits where it is above the number and this."""
    return _to_the_last(written, -math.inf), _to_the_last(written, math.inf)


def _to_the_last(written: Decimal, away: float) -> Decimal:
    """So much, in the fewest digits that, added to the number, are the last of them that way
    (some forty at most)."""
    held = last = float(written)
    while float(f"{(further := math.nextafter(last, away)):.{DOUBLE_DIGITS - 1}e}") == held:
        last = further
    exactly = last - held
    digits = (Decimal(f"{exactly:.{more}e}") for more in range(DOUBLE_DIGITS + 2))
    return next(said for said in digits if held + float(said) == last)


def moved(value: exp.Expr, by: Decimal) -> exp.Expr:
    """A number written, and so much added to it as a DOUBLE."""
    size = exp.Literal.number(f"{abs(by).normalize():E}")
    return (exp.Add if by >= 0 else exp.Sub)(this=value.copy(), expression=size)


def unmoved(node: exp.Expr) -> exp.Expr | None:
    """The number `moved` by its reach a value is compared with; None for any other node."""
    if not isinstance(node, exp.Add | exp.Sub):
        return None
    written, by = _number_written(node.this), _number_written(node.expression)
    if written is None or by is None:
        return None
    return node.this if (by if isinstance(node, exp.Add) else -by) in reach(written) else None


def _number_written(node: exp.Expr) -> Decimal | None:
    """A number a plan writes: a literal, one under a minus sign, or a text cast to a DECIMAL
    (None for one past every DOUBLE)."""
    if isinstance(node, exp.Neg):
        of = _number_written(node.this)
        return None if of is None else -of
    text = node.this if isinstance(node, exp.Cast) and node.to.is_type("decimal") else node
    try:
        number = Decimal(text.this) if isinstance(text, exp.Literal) else None
    except InvalidOperation:
        return None
    return number if number is not None and math.isfinite(float(number)) else None


def told(node: exp.Expr) -> exp.Expr:
    """What a plan's SQL asks, as a person or a model is told it: what it orders by or compares
    without the digits it does so at (double_digits; a key that is an output, by its place), and
    the number beside one as it was asked (moved)."""
    asked = node.copy()
    for key in list(asked.find_all(exp.Ordered)):
        if (value := _read_at_digits(key.this)) is not None:
            of = key.parent.parent if key.parent is not None else None
            outputs = [x.unalias() for x in of.expressions] if isinstance(of, exp.Select) else []
            place = outputs.index(value) + 1 if value in outputs else 0
            key.set("this", exp.Literal.number(place) if place else value)
    for reads in list(asked.find_all(*_COMPARED, *_ALIKE, exp.Between, exp.In)):
        for name in ("this", "expression", "low", "high"):
            side = reads.args.get(name)
            if isinstance(side, exp.Expr) and (plain := _read_at_digits(side) or unmoved(side)):
                reads.set(name, plain)
        low, high = reads.args.get("low"), reads.args.get("high")
        if low is not None and low == high:  # from a little below a number to a little above
            alike = exp.EQ(this=reads.this, expression=low)
            asked = alike if reads is asked else asked
            reads.replace(alike)
    return asked


def _read_at_digits(node: exp.Expr) -> exp.Expr | None:
    """What a number double_digits reads at its 15 digits is; None for any other node."""
    value = at_double_digits(node)
    return value if value is not None and double_digits(value) == node else None


def as_told(sql: str) -> str:
    """A plan's SQL so told; as it is where it compares nothing at its digits, or is not read."""
    try:
        tree = sqlglot.parse_one(sql, dialect=DIALECT)
    except SqlglotError:
        return sql
    asked = told(tree)
    return sql if asked == tree else asked.sql(dialect=DIALECT)


def _exact_key(value: exp.Expr | None, kinds: NumberKinds) -> exp.Expr | None:
    """A value a reader compares, orders or partitions by, as it keeps the ties its exact
    numbers make: a sum of exact numbers cast to DOUBLE or REAL without the casts (the
    exact sum), a DOUBLE computed at its 15 significant digits (double_digits). None where
    it is kept as written (a value of the data's own, one read so already)."""
    if value is None or _at_double_digits(value):
        return None
    summed = _exact_sum(value, kinds)
    if summed is not None and summed[1]:
        return summed[0]
    if kinds.kind(value) == DOUBLE and kinds.computed(value):
        return double_digits(value)
    return None


def _bound_of_a_rounding(node: exp.Expr) -> bool:
    """The magnitude test decimal_round writes (abs(x) < 1E13), not a reader."""
    case = node.parent.parent if isinstance(node.parent, exp.If) else None
    return isinstance(case, exp.Case) and any(
        isinstance(n, exp.Format) for i in case.args.get("ifs") or [] for n in i.walk()
    )


def _exact_ties(tree: exp.Expr, kinds: NumberKinds) -> bool:
    """Each value compared (<, <=, >, >=, BETWEEN), ordered by (a query's ORDER BY or a
    window's) or partitioned by, as its exact numbers are (_exact_key): ties the data's
    decimals make are ties, a rank of two equal decimals one rank. Innermost first, so that
    a key copied keeps its readers made exact."""
    changed = False
    readers = (*_COMPARED, exp.Between, exp.Window, exp.Select)
    for node in reversed(list(tree.find_all(*readers))):
        if not _attached(node, tree):
            continue
        if isinstance(node, exp.Window):
            order = node.args.get("order")
            keyed = list(order.expressions) if isinstance(order, exp.Order) else []
            for ordered in keyed:
                if (key := _exact_key(ordered.this, kinds)) is not None:
                    ordered.set("this", key)
                    changed = True
            for part in list(node.args.get("partition_by") or []):
                if (key := _exact_key(part, kinds)) is not None:
                    part.replace(key)
                    changed = True
        elif isinstance(node, exp.Select):
            changed = _exact_order(node, kinds) or changed
        elif not _bound_of_a_rounding(node):
            sides = ("this", "low", "high") if isinstance(node, exp.Between) else None
            for side in sides or ("this", "expression"):
                if (key := _exact_key(node.args.get(side), kinds)) is not None:
                    node.set(side, key)
                    changed = True
    return changed


def _exact_order(select: exp.Select, kinds: NumberKinds) -> bool:
    """A query's ORDER BY keys as _exact_key reads them: a name of an output or a
    position is that output's value, named by its sources (_ordered_by)."""
    order = select.args.get("order")
    if not isinstance(order, exp.Order) or select.args.get("distinct"):
        return False
    outputs = {p.alias_or_name.lower(): p for p in select.expressions if p.alias_or_name}
    changed = False
    for ordered in order.expressions:
        key = ordered.this
        position = _ordinal(key)
        output = None
        if isinstance(key, exp.Column) and not key.table:
            output = outputs.get(key.name.lower())
        elif position is not None and 1 <= position <= len(select.expressions):
            output = select.expressions[position - 1]
        if output is None:
            exact = _exact_key(key, kinds)
        else:
            value = output.this if isinstance(output, exp.Alias) else output
            found = _exact_key(value, kinds)
            exact = None if found is None else _ordered_by(found, select, kinds, False)
        if exact is not None:
            ordered.set("this", exact)
            changed = True
    return changed


def _exact_inputs(value: exp.Expr, kinds: NumberKinds, depth: int = 0) -> bool:
    """Whether every column `value` reads is an exact number the data stores (an integer,
    a decimal) or one a CTE or subquery computes from such only; a column of another type
    (text a condition reads) counts as none. False where a column is not known, or one
    holds a DOUBLE or a REAL of the data's own."""
    if depth > 64:
        return False
    for column in value.find_all(exp.Column):
        read = kinds.read(column)
        if read is None:
            return False
        scope, name = read
        if scope is None:
            base = name.strip().lower().split("(", 1)[0].strip()
            if kind_of_type(name) == DOUBLE or base in ("real", "float"):
                return False
            continue
        inner = kinds.projection(scope, name)
        if inner is None or not _exact_inputs(inner, kinds, depth + 1):
            return False
    return True


# What a value is chosen or placed by, none of what it is.
_READ_NOT_SHOWN = (*_COMPARED, *_ALIKE, exp.Between, exp.In, exp.Order)


def _shown_as_computed(value: exp.Expr, kinds: NumberKinds) -> bool:
    """Whether a shown value is one rounded or at its 15 digits already, here or where the
    CTE or subquery it names computes it (decimal_round, double_digits, a ROUND): not one a
    condition chooses, or a window orders by, at the digits of another."""
    for _ in range(64):
        made_of = value.walk(prune=lambda n: isinstance(n, _READ_NOT_SHOWN))
        if any(isinstance(n, exp.Format) for n in made_of):
            return True
        if rounding(value) is not None or isinstance(_bare(value), exp.Round):
            return True
        bare = _bare(value)
        if not isinstance(bare, exp.Column):
            return False
        read = kinds.read(bare)
        inner = None if read is None or read[0] is None else kinds.projection(*read)
        if inner is None:
            return False
        value = inner
    return False


def _shown_selects(tree: exp.Expr) -> list[exp.Select]:
    """The selects whose outputs the query shows: its own, or each branch of a set
    operation."""
    if isinstance(tree, exp.Select):
        return [tree]
    if isinstance(tree, exp.SetOperation):
        return [*_shown_selects(tree.this), *_shown_selects(tree.expression)]
    return []


def _computed_in_double(select: exp.Select, projection: exp.Expr, kinds: NumberKinds) -> bool:
    """Whether a shown output is computed in DOUBLE from exact numbers only: not a group key
    (it is the group's), not one rounded (decimal_round shows it so already) or at its 15
    digits already, not a value the data stores."""
    value = projection.this if isinstance(projection, exp.Alias) else projection
    if projection.is_star or _grouped(select, projection) or _shown_as_computed(value, kinds):
        return False
    if kinds.kind(value) != DOUBLE or not kinds.computed(value):
        return False
    return _exact_inputs(value, kinds)


def shown_in_double(sql: str, columns: Mapping[str, Mapping[str, str]]) -> frozenset[int]:
    """The positions of the outputs `sql` shows computed in DOUBLE from exact numbers only
    (in each branch of a set operation): those whose values as_short_decimal reads back as
    the decimals they stand for. None where it does not parse."""
    try:
        tree = sqlglot.parse_one(sql, dialect=DIALECT)
        kinds = NumberKinds(tree, columns)
        selects = _shown_selects(tree)
        found = [
            {i for i, p in enumerate(s.expressions) if _computed_in_double(s, p, kinds)}
            for s in selects
        ]
    except SqlglotError, KeyError, ValueError, RecursionError:
        return frozenset()
    return frozenset(found[0].intersection(*found[1:])) if found else frozenset()


def as_short_decimal(value: str | float | None) -> str | float | None:
    """A DOUBLE an output computed from exact numbers shows, as the short decimal it stands
    for (SHORT_DIGITS): 264.475, not the 264.47499999999997 its last binary digits make. A
    third stays 0.3333333333333333, the double the arithmetic makes (15 digits of it are no
    nearer). Text stays text; NULL, NaN, the infinities and a value that decimal is already
    are as they were."""
    if value is None or isinstance(value, bool):
        return value
    try:
        number = float(value)
    except ValueError:
        return value
    if not math.isfinite(number):
        return value
    written = f"{number:.{DOUBLE_DIGITS - 1}e}"
    shown = float(written)
    digits = written.partition("e")[0].replace(".", "").lstrip("-").rstrip("0")
    if shown == number or len(digits) > SHORT_DIGITS:
        return value
    return repr(shown) if isinstance(value, str) else shown


def _shown_at_double_digits(tree: exp.Expr, kinds: NumberKinds) -> bool:
    """Each shown output computed in DOUBLE from exact numbers only (_computed_in_double),
    at its 15 significant digits (double_digits), its name kept."""
    changed = False
    for select in _shown_selects(tree):
        for projection in list(select.expressions):
            if not _computed_in_double(select, projection, kinds):
                continue
            value = projection.this if isinstance(projection, exp.Alias) else projection
            shown = double_digits(value.copy())
            if isinstance(projection, exp.Alias):
                projection.set("this", shown)
            elif isinstance(value, exp.Column):
                projection.replace(exp.alias_(shown, value.name))
            else:
                projection.replace(shown)
            changed = True
    return changed


def decimal_round(value: exp.Expr, places: int) -> exp.Expr:
    """ROUND of a DOUBLE as the decimal its 15 significant digits write (format's %.14e
    rounds them half up from its shortest form), cast to a DECIMAL of `places` decimals,
    which rounds half up as the data's decimals do. A value of more digits than a double
    holds at those places, or none (NULL, NaN, an infinity), is rounded as before."""
    bound = f"1E{DOUBLE_DIGITS - places}"
    return fragment(
        f"CASE WHEN abs(:x) < {bound} THEN CAST(CAST(format('%.{DOUBLE_DIGITS - 1}e', :x) "
        f"AS DECIMAL(38, {places})) AS DOUBLE) ELSE round(:x, {places}) END",
        x=value,
    )


def decimal_rounded(node: exp.Expr) -> exp.Expr | None:
    """What a rounding decimal_round wrote rounds (the value its ELSE's ROUND reads); None
    for any other node."""
    fallback = node.args.get("default") if isinstance(node, exp.Case) else None
    if isinstance(fallback, exp.Round) and _rounded_already(fallback):
        return fallback.this
    return None


def _rounded_already(node: exp.Expr) -> bool:
    """A ROUND decimal_round falls back to (its ELSE)."""
    case = node.parent
    if not isinstance(case, exp.Case) or node.arg_key != "default":
        return False
    return any(isinstance(n, exp.Format) for i in case.args.get("ifs") or [] for n in i.walk())


def _rounded_as_decimals(tree: exp.Expr, kinds: NumberKinds) -> bool:
    changed = False
    # Innermost first, so that a rounding of a rounded value reads it rounded as decimals;
    # the ROUND of a scaled rounding is the division's (rounding), taken with it.
    for node in reversed(list(tree.find_all(exp.Round, exp.Div))):
        if not _attached(node, tree) or _rounded_already(node):
            continue
        above = _climbed(node).parent
        if isinstance(node, exp.Round) and isinstance(above, exp.Div) and rounding(above):
            continue
        rounded = rounding(node)
        if rounded is None or kinds.kind(rounded[0]) != DOUBLE:
            continue
        node.replace(decimal_round(rounded[0], rounded[1]))
        changed = True
    return changed


def column_types(snapshot: KnowledgeSnapshot) -> dict[str, dict[str, str]]:
    """Each table's columns and their types, by database.table."""
    return {
        f"{t.database}.{t.name}".lower(): {c.name: c.type for c in t.columns}
        for t in snapshot.tables
    }


def final_rounding(words: Iterable[str]) -> str:
    """The single name whose final display precision the speaker specified. A ranking
    by rounded values retains the writer's rounding and its ties.
    """
    # Require a whole instruction in the speaker's own words. The original query and
    # current replies all have a say: unfamiliar wording about ranking or ties keeps
    # the writer's existing semantics instead of guessing at their meaning.
    lines = [
        s.strip()
        for words_one in words
        for s in re.split(r"(?<=[.!?])\s+|[\n;]+", words_one.casefold())
        if s.strip()
    ]
    display = re.compile(
        r"round the final ([a-z][\w-]*(?: [\w-]+){0,3}?) to \d{1,2} decimal(?:s| places?)[.]?"
    )
    fields = {m[1] for line in lines if (m := display.fullmatch(line))}
    if len(fields) != 1:
        return ""
    field = fields.pop()
    name = re.escape(field.removesuffix(" score"))
    rank = re.compile(
        rf"rank (?:[a-z ]{{1,55}}? )?by (?:the )?{name}(?: score)?"
        r"(?: from highest to lowest| from lowest to highest| descending| ascending)?[.]?"
    )
    if not any(rank.fullmatch(line) for line in lines):
        return ""
    for line in lines:
        if (
            display.fullmatch(line)
            or rank.fullmatch(line)
            or re.fullmatch(
                rf"(?:{name}(?: score)? should be rounded|round it) to \d{{1,2}} decimals?[.]?",
                line,
            )
        ):
            continue
        if re.search(
            r"\b(?:round|rounded|precision|displayed|leaderboard|places|place"
            r"|decimal|decimals|values match)\b",
            line,
        ):
            return ""
        if re.search(
            r"[가-힣ぁ-ヿ一-龯]|\b(?:tie|ties|tied|equal|identical|position|positions"
            r"|instead|another report|example)\b",
            line,
        ):
            return ""
        if re.search(
            r"\b(?:rank|ranks|ranking|ranked|sort|sorting|sorted|order|ordered)\b", line
        ) and re.search(
            r"\b(?:round|rounded|decimal|displayed|shown|equal|same|after|before|precision)\b", line
        ):
            return ""
    return field


def narrowing_ranked_report(question: str) -> bool:
    """A follow-up explicitly limiting the preceding report's rows, with no change to
    its precision or ranking. Read only that previous answer's visible instructions.
    """
    text = question.casefold().strip()
    return bool(
        re.fullmatch(
            r"(?:restrict|limit) (?:the|this|that) (?:report|results) to [^.!?;]+[.]?", text
        )
    ) and not re.search(
        r"\b(?:rank|ranks|sort|order|precision|decimal|round|rounded|tie|ties"
        r"|only show|instead|except|also)\b",
        text,
    )


def _rank_input(tree: exp.Expr, kinds: NumberKinds, field: str) -> bool:
    """Keep a named displayed rounding where written; only rank by its underlying value.

    The private column travels through a linear chain of single-source SELECT * CTEs
    to a final explicit projection. A branch, DISTINCT, ordinal schema contract or
    observable star may change what adding a column means, so leave those queries alone.
    """
    if not field or not isinstance(tree, exp.Select):
        return False
    scopes = kinds.scopes
    if any(not isinstance(s.expression, exp.Select) for s in scopes):
        return False
    targets = []
    for window in tree.find_all(exp.Window):
        if not isinstance(window.this, (exp.Rank, exp.DenseRank)):
            continue
        order = window.args.get("order")
        if not isinstance(order, exp.Order) or len(order.expressions) != 1:
            continue
        key = order.expressions[0].this
        if isinstance(key, exp.TryCast) and isinstance(key.this, exp.Format):
            rendered = key.this
            if (
                key.to.sql(dialect=DIALECT) != "DOUBLE"
                or not isinstance(rendered.this, exp.Literal)
                or rendered.this.this != "%.14e"
                or len(rendered.expressions) != 1
            ):
                continue
            key = rendered.expressions[0]
        if not isinstance(key, exp.Column):
            continue
        read = kinds.read(key)
        if not read or read[0] is None:
            continue
        origin, name = read
        projected = kinds.projection(origin, name)
        rounded = rounding(projected)
        if rounded is None and isinstance(projected, exp.Case):
            fallback = projected.args.get("default")
            unpacked = rounding(fallback)
            if unpacked and projected == decimal_round(*unpacked):
                rounded = unpacked
        if rounded is None:
            continue
        if name not in {field, field.removesuffix(" score")}:
            continue
        targets.append((origin, key, rounded[0]))
    if len(targets) != 1:
        return False
    origin, key, value = targets[0]
    # Bind the named displayed field to the same physical projection as the analytic
    # key; an output can reuse that label for an entirely different measure.
    display_names = {field, field.removesuffix(" score"), field.removesuffix(" score") + " score"}
    displayed = [p for p in tree.expressions if p.alias_or_name.casefold() in display_names]
    if len(displayed) != 1:
        return False
    measured = displayed[0].this if isinstance(displayed[0], exp.Alias) else displayed[0]
    if not isinstance(measured, exp.Column) or kinds.read(measured) != (origin, key.name.lower()):
        return False
    producer = origin.expression
    if (
        not isinstance(producer, exp.Select)
        or not (origin.is_cte or origin.is_derived_table)
        or producer.args.get("distinct")
        or producer.args.get("group")
        or producer.args.get("qualify")
        or producer.args.get("limit")
        or producer.args.get("offset")
        or producer.args.get("into")
    ):
        return False
    # Duplicate evaluation would give a different value for volatile or opaque calls.
    allowed = (
        exp.Column,
        exp.Identifier,
        exp.DataType,
        exp.Literal,
        exp.Paren,
        exp.Cast,
        exp.Add,
        exp.Sub,
        exp.Mul,
        exp.Div,
        exp.Neg,
    )
    if any(not isinstance(node, allowed) for node in value.walk()):
        return False
    forwarding = {origin}
    consumers = []
    rank_scope = kinds.scope_of(key)
    for scope in scopes:
        if scope is origin:
            continue
        names = list(scope.selected_sources.values())
        if not any(source in forwarding for _, source in names):
            continue
        # Never add an observable output, bind a positional table alias, or alter a
        # grouping. An extra column must remain internal even if a CTE is reused.
        select = scope.expression
        if (
            len(names) != 1
            or not isinstance(select, exp.Select)
            or any(relation.alias_column_names for relation, _ in names)
        ):
            return False
        if select.args.get("distinct") or select.args.get("group") or select.args.get("into"):
            return False
        stars = [p for p in select.expressions if p.is_star]
        if any(
            isinstance(n, exp.Star)
            and n not in stars
            and n.parent not in stars
            and not isinstance(n.parent, exp.Count)
            for n in select.find_all(exp.Star)
            if n.find_ancestor(exp.Select) is select
        ):
            return False
        if stars:
            aliases = {alias.casefold() for alias in scope.selected_sources}
            if not (scope.is_cte or scope.is_derived_table):
                return False
            for star in stars:
                if isinstance(star, exp.Column) and star.table.casefold() in aliases:
                    star = star.this
                if not isinstance(star, exp.Star) or any(star.args.values()):
                    return False
            forwarding.add(scope)
        consumers.append(scope)
    if rank_scope not in consumers or any(
        s.expression.parent and s.expression.parent.alias_column_names for s in forwarding
    ):
        return False
    reserved = {i.name.casefold() for i in tree.find_all(exp.Identifier)}
    reserved.update(col.casefold() for cols in kinds._columns.values() for col in cols)
    index = 0
    while (alias := f"__rank_value_{index}") in reserved:
        index += 1
    origin.expression.append("expressions", exp.alias_(value.copy(), alias))
    key.set("this", exp.to_identifier(alias))
    return True


def _name_subqueries(tree: exp.Expr) -> None:
    """Give each subquery a FROM or a JOIN reads without a name one that the SQL uses nowhere. A
    value it is ordered by is named by its source (_ordered_by), and Trino, which reads a subquery
    without a name, reads no column named by none ("".x)."""
    unnamed = [
        s
        for s in tree.find_all(exp.Subquery)
        if isinstance(s.parent, exp.From | exp.Join)
        and isinstance(s.unnest(), exp.Select | exp.SetOperation)
        and not s.alias
    ]
    if not unnamed:
        return
    used = {i.name.casefold() for i in tree.find_all(exp.Identifier)}
    names = (name for n in count(1) if (name := f"unnamed_{n}") not in used)
    for subquery, name in zip(unnamed, names, strict=False):
        subquery.set("alias", exp.TableAlias(this=exp.to_identifier(name)))


def exact_numbers(sql: str, snapshot: KnowledgeSnapshot, *, final_precision: str = "") -> str:
    """`sql` with its values compared and ordered unrounded, its DOUBLE roundings
    decimal, and its exact divisions and decimal averages in DOUBLE (module docstring)."""
    return exact_numbers_of(sql, column_types(snapshot), final_precision=final_precision)


def exact_numbers_of(
    sql: str, columns: Mapping[str, Mapping[str, str]], *, final_precision: str = ""
) -> str:
    try:
        tree = sqlglot.parse_one(sql, dialect=DIALECT)
        _name_subqueries(tree)
        changed = bool(final_precision) and _rank_input(
            tree, NumberKinds(tree, columns), final_precision
        )
        for _ in range(16):
            if not _lift_one(tree, NumberKinds(tree, columns)):
                break
            changed = True
        changed = _unround_compared_and_ordered(tree, NumberKinds(tree, columns)) or changed
        changed = _divided_and_averaged_in_double(tree, NumberKinds(tree, columns)) or changed
        changed = _exact_ties(tree, NumberKinds(tree, columns)) or changed
        changed = _rounded_as_decimals(tree, NumberKinds(tree, columns)) or changed
        changed = _shown_at_double_digits(tree, NumberKinds(tree, columns)) or changed
        return tree.sql(dialect=DIALECT) if changed else sql
    except SqlglotError, KeyError, ValueError, RecursionError:
        return sql
