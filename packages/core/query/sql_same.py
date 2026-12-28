"""Whether two pieces of SQL compute the same, as a query is compared with the one it edits
(previous_answer.unkept).

`normal` is an expression with what changes no value of it left out: its columns' tables,
quote marks and letter case, casts, parentheses, a number's decimals, which side of an
equality or a comparison each value is on (a < b is b > a), the order of the parts of a
sum, a product, an AND or an OR, the NULLIF(x, 0) guarding a division, and what the host
writes around a number it compares or rounds (exact_numbers). Written the same, two
expressions are one figure or one condition; written otherwise they may still be: a reader
of this says what it found the same, never that two things differ.

`Steps` reads a query's columns through the CTEs and subqueries computing them: a condition
on `score`, an inner step's a / b, is a condition on a / b. `one_row_each` is whether a
query level shows each row of a table once at most, by the columns counted unique.
"""

from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field

from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.scope import Scope, traverse_scope

from core.knowledge.model import KnowledgeSnapshot
from core.query.exact_numbers import decimal_rounded, unmoved
from core.query.text_match import said_not

# What a column is read as: the expression an inner step computes it by, and how that one's
# own columns are read; None: a table's own.
type Read = Callable[[exp.Column], tuple[exp.Expr, Read] | None]

# Each table (database.table, as the SQL names it, lower case) to the column sets counted
# to hold one value a row (lower case).
type Unique = Mapping[str, Iterable[frozenset[str]]]

# An expression read through its steps longer than this is read as its name: one step
# naming another's figure several times over grows with each.
_LONGEST = 20_000

_EITHER_SIDE = (exp.EQ, exp.NEQ, exp.NullSafeEQ, exp.NullSafeNEQ)
# A comparison by its lower side first: a > b is b < a.
_COMPARED = {
    exp.LT: ("<", False),
    exp.LTE: ("<=", False),
    exp.GT: ("<", True),
    exp.GTE: ("<=", True),
}
_NUMBERS = tuple(exp.DataType.NUMERIC_TYPES)


def normal(node: exp.Expr, read: Read | None = None) -> str:
    """`node` as two expressions are compared (module docstring); a column by its name, or
    by what `read` says computes it."""
    node, read = _meant(node, read)
    if isinstance(node, exp.Column):
        return node.name.casefold()
    if isinstance(node, exp.Literal):
        return repr(node.this.casefold()) if node.is_string else _number(node.this)
    if isinstance(node, _EITHER_SIDE):
        sides = sorted((normal(node.this, read), normal(node.expression, read)))
        return f"({node.key} {' '.join(sides)})"
    if isinstance(node, exp.Between):
        low, high = (normal(node.args[side], read) for side in ("low", "high"))
        if low == high:  # from a number to itself
            return f"({exp.EQ.key} {' '.join(sorted((normal(node.this, read), low)))})"
    if type(node) in _COMPARED:
        by, turned = _COMPARED[type(node)]
        low, high = normal(node.this, read), normal(node.expression, read)
        return f"({by} {high} {low})" if turned else f"({by} {low} {high})"
    if isinstance(node, exp.And | exp.Or):
        parts = sorted({normal(*part) for part in _chain(node, type(node), read)})
        return f"({node.key} {' '.join(parts)})"
    if isinstance(node, exp.Add | exp.Sub):
        return _signed("sum", _terms(node, read))
    if isinstance(node, exp.Mul | exp.Div):
        return _signed("product", _factors(node, read))
    said = [
        f"{key}={_argument(value, read)}"
        for key, value in node.args.items()
        if value is not None and value is not False and value != [] and key != "negate"
    ]
    written = f"({node.key} {' '.join(said)})"
    # d NOT LIKE 'a' is NOT d LIKE 'a'.
    return f"({exp.Not.key} this={written})" if said_not(node) else written


def _argument(value: object, read: Read | None) -> str:
    if isinstance(value, exp.Expr):
        return normal(value, read)
    if isinstance(value, list):
        return "[" + " ".join(_argument(v, read) for v in value) + "]"
    return str(value).casefold()


def plain(node: exp.Expr) -> exp.Expr:
    """`node` without what is written around the value it computes: parentheses, a name, a
    cast (a number written as a text and cast to one, the number), the host's own reading
    of a number at the digits a double holds (exact_numbers.double_digits, or of the one it is
    compared with: moved), and its rounding as a decimal, the ROUND it stands for
    (exact_numbers.decimal_round)."""
    while True:
        if isinstance(node, exp.Cast):
            to, inner = node.to, node.this
            if isinstance(inner, exp.Literal) and inner.is_string and to.is_type(*_NUMBERS):
                return exp.Literal.number(inner.this)
            node = inner
        elif isinstance(node, exp.Paren | exp.Alias):
            node = node.this
        elif _at_digits(node):
            node = node.expressions[0]
        elif (written := unmoved(node)) is not None:
            node = written
        elif decimal_rounded(node) is not None:
            node = node.args["default"]
        else:
            return node


def _meant(node: exp.Expr, read: Read | None) -> tuple[exp.Expr, Read | None]:
    """`node` as the value it computes (plain), a column as the step's expression it is, and
    how the columns of what is returned are read."""
    node = plain(node)
    while read is not None and isinstance(node, exp.Column):
        found = read(node)
        if found is None:
            break
        node, read = plain(found[0]), found[1]
    return node, read


def _at_digits(node: exp.Expr) -> bool:
    return (
        isinstance(node, exp.Format)
        and isinstance(node.this, exp.Literal)
        and node.this.this.startswith("%.")
        and node.this.this.endswith("e")
        and len(node.expressions) == 1
    )


def _number(text: str) -> str:
    try:
        return repr(float(text))
    except ValueError:
        return text


def _chain(
    node: exp.Expr, kind: type[exp.Expr], read: Read | None = None
) -> Iterator[tuple[exp.Expr, Read | None]]:
    """The parts an AND or an OR (`kind`) joins, each with how its columns are read."""
    node, read = _meant(node, read)
    if type(node) is kind:
        yield from _chain(node.this, kind, read)
        yield from _chain(node.args["expression"], kind, read)
    else:
        yield node, read


# A part of a sum or a product: added or multiplied by (+), taken away or divided by (-).
type _Part = tuple[str, exp.Expr, Read | None]


def _terms(node: exp.Expr, read: Read | None, sign: str = "+") -> Iterator[_Part]:
    node, read = _meant(node, read)
    if isinstance(node, exp.Add | exp.Sub):
        yield from _terms(node.this, read, sign)
        turned = sign if isinstance(node, exp.Add) else "-+"[sign == "-"]
        yield from _terms(node.expression, read, turned)
    else:
        yield sign, node, read


def _factors(node: exp.Expr, read: Read | None, sign: str = "+") -> Iterator[_Part]:
    """A product's parts, a divisor without the NULLIF(x, 0) that keeps it from being 0."""
    node, read = _meant(node, read)
    if sign == "-" and isinstance(node, exp.Nullif):
        guard = plain(node.expression)
        if isinstance(guard, exp.Literal) and _number(guard.this) == "0.0":
            node, read = _meant(node.this, read)
    if isinstance(node, exp.Mul | exp.Div):
        yield from _factors(node.this, read, sign)
        turned = sign if isinstance(node, exp.Mul) else "-+"[sign == "-"]
        yield from _factors(node.expression, read, turned)
    else:
        yield sign, node, read


def _signed(name: str, parts: Iterable[_Part]) -> str:
    return f"({name} {' '.join(sorted(sign + normal(node, read) for sign, node, read in parts))})"


def _computed_by(level: Scope, column: exp.Column) -> tuple[Scope, exp.Expr] | None:
    """The step `column` is selected from in `level`, and its output of that name. None: a
    table's column, or one named with no table where a table is read too (it may be its)."""
    sources = list(level.selected_sources.items())
    if column.table:
        sources = [(name, s) for name, s in sources if name == column.table]
    steps = [s for _, (_, s) in sources]
    if any(not isinstance(s, Scope) or not isinstance(s.expression, exp.Select) for s in steps):
        return None
    wanted = column.name.casefold()
    found = [
        (step, output)
        for step in steps
        for output in step.expression.selects
        if output.alias_or_name.casefold() == wanted
    ]
    return found[0] if len(found) == 1 else None


@dataclass
class Steps:
    """A query's levels, each column read through the steps that compute it."""

    levels: list[Scope]
    # Whether an output of a step (by its id) is short enough to be read in place.
    _short: dict[int, bool] = field(default_factory=dict)

    @classmethod
    def of(cls, query: exp.Query) -> Steps:
        """`query`'s levels, innermost first; none when sqlglot cannot tell them, or what
        each selects from, apart."""
        try:
            levels = [s for s in traverse_scope(query) if isinstance(s.expression, exp.Select)]
            for level in levels:
                level.selected_sources  # noqa: B018 (read once here, where it may raise)
            return cls(levels)
        except SqlglotError, KeyError, ValueError:
            return cls([])

    def reader(self, level: Scope) -> Read:
        """How `level`'s columns are read: as what the CTE or subquery each is selected
        from computes it by, and so on through that one's own."""

        def read(column: exp.Column) -> tuple[exp.Expr, Read] | None:
            found = _computed_by(level, column)
            if found is None or not self._read_in_place(*found):
                return None
            inner, projection = found
            return projection, self.reader(inner)

        return read

    def _read_in_place(self, inner: Scope, projection: exp.Expr) -> bool:
        if id(projection) not in self._short:
            # Not until it is read: a step that names itself ends there.
            self._short[id(projection)] = False
            said = normal(projection, self.reader(inner))
            self._short[id(projection)] = len(said) <= _LONGEST
        return self._short[id(projection)]

    def conditions(self) -> Iterator[str]:
        """Every condition and value of the query, read through its steps."""
        for level in self.levels:
            read = self.reader(level)
            for node in level.walk():
                if isinstance(node, exp.Condition):
                    yield normal(node, read)

    def output(self, projection: exp.Expr) -> list[str]:
        """An output of one of the query's SELECTs, as written and read through its steps."""
        said = [normal(projection)]
        for level in self.levels:
            if level.expression is projection.parent:
                said.append(normal(projection, self.reader(level)))
        return said

    def groupings(self) -> set[str]:
        """What the query's levels make one row of each of (grouped_by), as written and
        read through its steps."""
        return {
            said
            for level in self.levels
            for key in grouped_by(level.expression)
            for said in (normal(key), normal(key, self.reader(level)))
        }

    def once(self, table: str, unique: Unique) -> bool:
        """Whether a level of the query reads `table`'s rows once each (one_row_each)."""
        return any(
            one_row_each(level, name, unique)
            for level in self.levels
            for name, (_, source) in level.selected_sources.items()
            if isinstance(source, exp.Table) and physical_name(source) == table
        )


def physical_name(table: exp.Table) -> str:
    return f"{table.db}.{table.name}".lower()


def unique_sets(snapshot: KnowledgeSnapshot) -> dict[str, list[frozenset[str]]]:
    """The tables' column sets counted to hold one value a row (Unique): a verified key,
    the sets counted unique beside it."""
    found: dict[str, list[frozenset[str]]] = {}
    for table in snapshot.tables:
        sets = [*table.unique_sets, *([table.key_columns] if table.key_verified else [])]
        name = f"{table.database}.{table.name}".lower()
        found[name] = [frozenset(c.lower() for c in columns) for columns in sets if columns]
    return found


def one_row_each(level: Scope, alias: str, unique: Unique) -> bool:
    """Whether `level` shows each row of its source `alias` once at most: it groups
    nothing, and each other source meets the row by columns that hold one value a row of
    it (`unique`; what a subquery groups by, or shows once), themselves met so."""
    select = level.expression
    if not isinstance(select, exp.Select) or select.args.get("group") is not None:
        return False
    joins = select.args.get("joins") or []
    if any(j.side in ("RIGHT", "FULL") for j in joins):
        return False
    if any(a.find_ancestor(exp.Window, exp.Select) is select for a in select.find_all(exp.AggFunc)):
        return False  # one row of them all
    met = {alias}
    sources = {name: source for name, (_, source) in level.selected_sources.items()}
    equal = list(_equalities(select, [j.args.get("on") for j in joins]))
    grown = True
    while grown:
        grown = False
        for name, source in sources.items():
            if name in met:
                continue
            by = {
                one.name.lower()
                for a, b in equal
                for one, other in ((a, b), (b, a))
                if isinstance(one, exp.Column)
                and one.table == name
                and (not isinstance(other, exp.Column) or other.table in met)
            }
            if any(s <= by for s in _once(source, unique)):
                met.add(name)
                grown = True
    return met >= set(sources)


def _equalities(
    select: exp.Select, conditions: list[exp.Expr | None]
) -> Iterator[tuple[exp.Expr, exp.Expr]]:
    where = select.args.get("where")
    for condition in [*conditions, where.this if where is not None else None]:
        if condition is None:
            continue
        for part, _ in _chain(condition, exp.And):
            if isinstance(part, exp.EQ):
                yield plain(part.this), plain(part.expression)


def _once(source: object, unique: Unique) -> Iterator[frozenset[str]]:
    """The column sets of a joined source that hold one value a row of it."""
    if isinstance(source, exp.Table):
        yield from unique.get(physical_name(source), ())
        return
    select = source.expression if isinstance(source, Scope) else None
    if not isinstance(select, exp.Select):
        return
    outputs = {p.alias_or_name.lower(): p for p in select.selects}
    if select.args.get("distinct") is not None:
        yield frozenset(outputs)
    keys = [_grouped(select, k) for k in _group_keys(select)]
    if keys:
        shown = {normal(p): name for name, p in outputs.items()}
        names = [shown.get(normal(k)) for k in keys if k is not None]
        if len(names) == len(keys) and all(names):
            yield frozenset(n for n in names if n)
    elif select.args.get("group") is None and all(
        p.find(exp.AggFunc) is not None and p.find(exp.Window) is None for p in outputs.values()
    ):
        yield frozenset()  # one row of the whole


def _group_keys(select: exp.Select) -> list[exp.Expr]:
    group = select.args.get("group")
    return list(group.expressions) if group is not None else []


def _grouped(select: exp.Select, key: exp.Expr) -> exp.Expr | None:
    """What a GROUP BY's `key` groups by: the output at its position (GROUP BY 1) or of
    its name, else itself; None for a position there is no output at."""
    target = key
    if isinstance(key, exp.Literal) and key.is_int:
        if not 0 < int(key.this) <= len(select.selects):
            return None
        target = select.selects[int(key.this) - 1]
    elif isinstance(key, exp.Column) and not key.table:
        named = [s for s in select.selects if s.alias_or_name.casefold() == key.name.casefold()]
        target = named[0] if named else key
    return target.this if isinstance(target, exp.Alias) else target


def grouped_by(select: exp.Select) -> list[exp.Expr]:
    """What a SELECT makes one row of each of: its GROUP BY's keys (`_grouped`), or, one
    that groups nothing and keeps each row once (SELECT DISTINCT), its outputs."""
    keys = _group_keys(select)
    if keys:
        return [k for k in (_grouped(select, key) for key in keys) if k is not None]
    if select.args.get("distinct") is None or select.args.get("group") is not None:
        return []
    return [s.this if isinstance(s, exp.Alias) else s for s in select.selects]
