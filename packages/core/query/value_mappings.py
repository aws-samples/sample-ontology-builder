"""The numbers a query reads a column's values as, and whether anything given says them.

A formula may read each value of a column as a number (a grade A, B, C, D as 1, 2, 3, 4).
That number is never assumed (2026-12-05 ruling): an order of the values says nothing of
the gaps between their numbers. It is the question's, a person's answer's (one they
agreed to among Knoria's proposals too), a document's or a definition's, never the
writer's own.

Read as structure, never from the words around it: a CASE that compares one column with
values and gives a number for each (CASE grade WHEN 'A' THEN 1 ..., CASE WHEN grade = 'A'
THEN 1 ...), a VALUES list of a value and a number, a QuerySpec measure's `mapped`. Each
number is traced to a text given beside the question that writes it together with what
it maps: one of the mapped values, or the column's name or label (a piece of it: a
sentence, a line), in figures (30% says 0.3 too), or in words a model read it to say
(given_numbers: `read`). A mapping of 0 and 1 alone marks the rows kept (a count of them),
as one of 0 and 100 averaged over the rows does (a percentage of them): no scale of
anyone's; a number that only orders the rows (ORDER BY CASE ..., a VALUES list's
second column no more than ordered by) is no figure; a value writing its own number ('125'
as 125) reads nothing into it, nor does the 1 of a factor, which leaves its rows' figure as
it is (words * CASE kind WHEN 'P' THEN 0.5 ELSE 1 END): none of them is read.

Where a text given pairs the mapped values with numbers ("A=1, B=2, C=3, D=4", "1 for A,
2 for B", "A, B, C, D as 1, 2, 3, 4"), each value is held to the number that text pairs it
with, not only to a number it writes (`paired`): a mapping writing A=4 .. D=1, or any pair
moved, writes every number given and none where it was given (`Unsourced.moved`). The
pairs are read from where the values and the numbers stand in one piece of the text, never
from its words: each value once, a number after each (or before each, or the values listed
and then as many numbers), of two values or more. A value's part of the text may write
several (a formula's branch, "0.9 - loss / 10 if Good"): their places do not say which of
them the value is read as, so it is held to being one of them. Two pieces with none in
common for a value say nothing of it.

What a person gave is never moved. A piece that pairs its values in two ways ("1.2 if web, 1.0
if app, 0 for the rest": the number before each, or after it) pairs none by itself, but a
mapping that is one of its ways whole is as given, whatever another text pairs the same values
with (a document's points for them). And a number the person's own words write with one of the
values alone ("what if web were 1.5?") is theirs for it, before every number given earlier.

told_parts holds what this finds to every path, as it holds a definition's numbers: the
writer is sent back once, told which mapping no one gave and what to do instead (ask with
concrete proposals, or answer the rest and name the figure left out).
"""

import re
from collections.abc import Collection, Iterable, Iterator, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from itertools import chain, combinations

import sqlglot
from sqlglot import exp

from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot
from core.query.held import tag_of
from core.query.spec import Case, Condition, Expression, Measure, QuerySpec, expressions_of

# A number as a pairing reads it: a letter of another script after it ends it ("1점", "2는").
_PAIRED = re.compile(
    r"(?<![A-Za-z0-9_.])(\d{1,3}(?:,\d{3})+(?!\d)|\d+)(?:\.(\d+))?(?![A-Za-z0-9_])"
)
# Where one part of a text ends: a sentence's end followed by space, a line.
_PIECE = re.compile(r"(?<=[.;!?。])\s+|\n+")
# A number as a person writes it: its digits, a unit's letters of any script after them
# ("1점", "2点") no part of it; never a part of a name (q3, x2).
_NUMBER = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{3})+(?!\d)|\d+)(?:\.(\d+))?(?![A-Za-z0-9_])")
# A minus sign right before a number, of no range before it ("1-5"): the number is negative.
_NEGATIVE = re.compile(r"(?<![\w.)\]])[-\u2212]$")
# A percent sign after a number: its hundredth is said as well ("30%": 30, and 0.3).
_PERCENT = re.compile(r"\s?[%\uff05]")
# A Japanese number written immediately after its value and particle, a score or the number alone
# ("Fineを3点", "webは1.2、", "webに2を掛ける").
_POINTS = re.compile(
    r"\s*[をはに]\s*([0-9]+(?:\.[0-9]+)?)\s*[点倍]?"
    r"(?=$|[\s、。,.;()\uFF08\uFF09]|として|とする|とし|です|を[掛か乗])"
)
_DENIED_POINTS = re.compile(r"ではなく|でなく|しない|いない|ません|除外|以外|違う|異なる")
# A value or a name this short is read with its letters' case, as a whole: one or two
# letters folded are words of any sentence ("a", "an", "I").
_CASED = 2
# The marks of rows a mapping of these alone makes (a count of those kept): no scale.
_MARKS = frozenset({0.0, 1.0})
# The same marks averaged over the rows, as a percentage.
_PERCENT_MARKS = frozenset({0.0, 100.0})
_SHOWN = 8
# The calls a column or a literal is written through as itself.
_ITSELF = (exp.Cast, exp.TryCast, exp.Paren, exp.Lower, exp.Upper, exp.Trim)
# A mapped value's number as read out of the texts given (given_numbers): the column ('' for
# none), the value ('' for every other row) and the number.
type NumberRead = tuple[str, str, float]


@dataclass(frozen=True)
class Mapping:
    """A column's values read as numbers: the column ('' for a VALUES list, which names
    none), its table as the query names it, each value and its number, and the number of
    every other row (None: none). `factor`: another figure of the row is multiplied or
    divided by it. `averaged`: it is averaged over the rows, or summed and the sum divided."""

    column: str
    table: str
    pairs: tuple[tuple[str, float], ...]
    otherwise: float | None = None
    factor: bool = False
    averaged: bool = False

    def numbers(self) -> list[float]:
        found = [n for _, n in self.pairs]
        if self.otherwise is not None:
            found.append(self.otherwise)
        return list(dict.fromkeys(found))

    def written(self) -> str:
        said = [f"'{v}' → {n:g}" for v, n in self.pairs[:_SHOWN]]
        if len(self.pairs) > _SHOWN:
            said.append("…")
        if self.otherwise is not None:
            said.append(f"else → {self.otherwise:g}")
        return ", ".join(said)

    def named(self) -> str:
        if not self.column:
            return "VALUES"
        return f"{self.table}.{self.column}" if self.table else self.column

    def readings(self, number: float) -> list[NumberRead]:
        """What it reads as `number`: each value, and every other row ('')."""
        values = [v for v, n in self.pairs if n == number]
        rest = [""] if self.otherwise == number else []
        return [(self.column.casefold(), value, number) for value in [*values, *rest]]


@dataclass(frozen=True)
class Unsourced:
    """A mapping some of whose numbers nothing given says (`missing`), or whose values a
    text given pairs with other numbers than it does (`moved`: the value, the number the
    mapping reads it as, the numbers given for it)."""

    mapping: Mapping
    missing: tuple[float, ...]
    moved: tuple[tuple[str, float, tuple[float, ...]], ...] = ()

    def said(self) -> str:
        """What of it no one gave: the numbers, then each pair moved and what was given."""
        return ", ".join(
            [
                *(f"{n:g}" for n in self.missing),
                *(
                    f"'{v}' → {n:g} (받은 대응: '{v}' → {' 또는 '.join(f'{g:g}' for g in given)})"
                    for v, n, given in self.moved
                ),
            ]
        )


def _itself(node: exp.Expr | None) -> exp.Expr | None:
    while isinstance(node, _ITSELF):
        node = node.this
    return node


def _number(node: exp.Expr | None) -> float | None:
    """A number written as itself (5, -5, 2.0, CAST(5 AS DOUBLE)), or as the text of an exact
    one (DECIMAL '0.5', CAST('0.5' AS DECIMAL(2, 1))); None otherwise."""
    typed = False
    while isinstance(node, _ITSELF):
        typed = typed or (isinstance(node, exp.Cast) and node.is_type(*exp.DataType.NUMERIC_TYPES))
        node = node.this
    if isinstance(node, exp.Neg):
        inner = _number(node.this)
        return -inner if inner is not None else None
    if isinstance(node, exp.Literal) and (typed or not node.is_string):
        try:
            return float(str(node.this))
        except ValueError:
            return None
    return None


def _value(node: exp.Expr | None) -> str | None:
    """The value a literal writes, as text; None for anything else."""
    node = _itself(node)
    return str(node.this) if isinstance(node, exp.Literal) else None


def _false(node: exp.Expr) -> bool:
    return isinstance(node, exp.Boolean) and not node.this


def _tested(test: exp.Expr) -> tuple[exp.Expr, list[str]] | None:
    """What a searched CASE branch compares with values, and those values (= or IN), alone or
    false where it is unknown, as a condition is compiled (COALESCE(x = 'v', FALSE))."""
    while isinstance(test, exp.Paren) or (
        isinstance(test, exp.Coalesce) and [_false(e) for e in test.expressions] == [True]
    ):
        test = test.this
    if isinstance(test, exp.EQ):
        left, right = _itself(test.left), _itself(test.right)
        for side, other in ((left, right), (right, left)):
            if side is not None and _value(side) is None and (v := _value(other)) is not None:
                return side, [v]
        return None
    if isinstance(test, exp.In):
        side = _itself(test.this)
        values = [_value(v) for v in test.expressions]
        if side is not None and values and None not in values:
            return side, [v for v in values if v is not None]
    return None


def _same(one: exp.Expr, other: exp.Expr) -> bool:
    if isinstance(one, exp.Column) and isinstance(other, exp.Column):
        return one.name.casefold() == other.name.casefold() and one.table == other.table
    return one == other


def compared(case: exp.Case) -> tuple[exp.Expr, Mapping] | None:
    """The one thing whose values a CASE reads as numbers (a column, a field of its JSON
    text), and the numbers, named by the column where it is one: each branch compares that
    thing with values (the simple CASE's operand with one value), each result a number, its
    default a number or none."""
    operand = _itself(case.args.get("this"))
    thing = operand
    pairs: list[tuple[str, float]] = []
    for branch in case.args.get("ifs") or []:
        number = _number(branch.args.get("true"))
        if number is None:
            return None
        if operand is not None:
            value = _value(branch.this)
            if value is None:
                return None
            values = [value]
        else:
            tested = _tested(branch.this)
            if tested is None:
                return None
            side, values = tested
            if thing is None:
                thing = side
            elif not _same(side, thing):
                return None
        pairs += [(v, number) for v in values]
    if thing is None or not pairs:
        return None
    default = case.args.get("default")
    otherwise = None
    if default is not None and not isinstance(_itself(default), exp.Null):
        otherwise = _number(default)
        if otherwise is None:
            return None
    # A SQL names its table by an alias, no name of the catalog's: the column alone.
    name = thing.name if isinstance(thing, exp.Column) else ""
    read = Mapping(name, "", tuple(pairs), otherwise, _multiplies(case), _averaged(case))
    return thing, read


def _case(case: exp.Case) -> Mapping | None:
    """A CASE reading one column's values as numbers (compared)."""
    found = compared(case)
    return found[1] if found is not None and isinstance(found[0], exp.Column) else None


def _multiplies(node: exp.Expr) -> bool:
    """Whether a figure of the row that is no number written out is multiplied or divided by
    `node`."""
    while isinstance(node.parent, _ITSELF):
        node = node.parent
    by = node.parent
    if not isinstance(by, exp.Mul | exp.Div):
        return False
    other = by.expression if by.this is node else by.this
    return _number(other) is None and (isinstance(by, exp.Mul) or by.expression is node)


def _averaged(node: exp.Expr) -> bool:
    """Whether the numbers of `node` are averaged over the rows, or summed and that divided."""
    while isinstance(node.parent, _ITSELF):
        node = node.parent
    by = node.parent
    if not isinstance(by, exp.Sum):
        return isinstance(by, exp.Avg)
    total: exp.Expr = by
    while isinstance(total.parent, _ITSELF):
        total = total.parent
    return isinstance(total.parent, exp.Div) and total.parent.this is total


def _listed(values: exp.Values) -> Mapping | None:
    """A VALUES list whose every row is one text and one number (a mapping joined in)."""
    pairs: list[tuple[str, float]] = []
    for row in values.expressions:
        items = row.expressions if isinstance(row, exp.Tuple) else []
        bare = [_itself(i) for i in items]
        texts = [str(i.this) for i in bare if isinstance(i, exp.Literal) and i.is_string]
        numbers = [n for i in items if (n := _number(i)) is not None]
        if len(items) != 2 or len(texts) != 1 or len(numbers) != 1:
            return None
        pairs.append((texts[0], numbers[0]))
    return Mapping("", "", tuple(pairs)) if pairs else None


def _results(tree: exp.Expr | None) -> list[exp.Select]:
    """The selects whose columns a query's result shows: its own, both sides' of a union."""
    if isinstance(tree, exp.Subquery):
        return _results(tree.this)
    if isinstance(tree, exp.SetOperation):
        return [*_results(tree.this), *_results(tree.expression)]
    return [tree] if isinstance(tree, exp.Select) else []


def _named_number(node: exp.Case | exp.Values) -> str:
    """The name the number of a CASE or of a VALUES list is read by outside it: a CASE's
    alias where a select shows it, the list's second column's as its alias, or the alias of
    the subquery it is all of, names it. '' for none."""
    if isinstance(node, exp.Case):
        shown = node.parent
        while isinstance(shown, _ITSELF):
            shown = shown.parent
        return shown.alias if isinstance(shown, exp.Alias) else ""
    at: exp.Expr | None = node
    while at is not None and not isinstance(at, exp.With):
        alias = at.args.get("alias")
        columns = alias.columns if isinstance(alias, exp.TableAlias) else []
        if columns:
            first = node.expressions[0].expressions if node.expressions else []
            place = next((i for i, v in enumerate(first) if _number(v) is not None), None)
            return columns[place].name if place is not None and place < len(columns) else ""
        at = at.parent
    return ""


def _starred(tree: exp.Expr, names: AbstractSet[str]) -> bool:
    """Whether a star of a query's result shows a column by one of `names`. It shows each of the
    source it names, or of all it reads: those a list or a select written here gives, by a star
    of its own in turn. A table's are the catalog's."""
    named = {w.alias.casefold(): w for w in tree.find_all(exp.CTE)}
    stars = [(s, e) for s in _results(tree) for e in s.expressions if e.is_star]
    read: set[int] = set()
    while stars:
        select, star = stars.pop()
        of = star.table.casefold() if isinstance(star, exp.Column) else ""
        for at in select.find_all(exp.Table, exp.Subquery, exp.Values):
            if at.parent_select is not select or of not in ("", at.alias_or_name.casefold()):
                continue
            source: exp.Expr | None = at
            if isinstance(at, exp.Table):
                source = None if at.db else named.get(at.name.casefold())
            if source is None or id(source) in read:
                continue
            read.add(id(source))
            shown = [(s, e) for s in _results(source.this) for e in s.expressions]
            called = [*source.alias_column_names, *(e.alias_or_name for _, e in shown)]
            if any(name.casefold() in names for name in called):
                return True
            stars += [(s, e) for s, e in shown if e.is_star]
    return False


def _orders_only(tree: exp.Expr, node: exp.Case | exp.Values) -> bool:
    """Whether the numbers of `node` do no more than order the rows: named (_named_number),
    and by that name, or one a select on the way gives it, only ordered or grouped by, or
    passed on by a select whose columns are no result (its least or greatest too). Shown,
    computed with, or compared, they are figures."""
    name = _named_number(node).casefold()
    if not name:
        return False
    results = {id(s) for s in _results(tree)}
    if isinstance(node, exp.Case) and id(node.parent_select) in results:
        return False
    names = {name}
    while True:
        passed: set[str] = set()
        for column in tree.find_all(exp.Column):
            if column.name.casefold() not in names or column.find_ancestor(exp.Order, exp.Group):
                continue
            at: exp.Expr | None = column.parent
            while isinstance(at, (*_ITSELF, exp.Min, exp.Max)):
                at = at.parent
            shown = at.parent if isinstance(at, exp.Alias) else at
            if not isinstance(shown, exp.Select) or id(shown) in results:
                return False
            if isinstance(at, exp.Alias):
                passed.add(at.alias.casefold())
        if passed <= names:
            return not _starred(tree, names)
        names |= passed


def scales_in(tree: exp.Expr) -> Iterator[tuple[exp.Case, exp.Expr, Mapping]]:
    """Each CASE of a query that reads one thing's values as numbers (compared), but for one
    that only orders the rows: the CASE, the thing, the numbers."""
    for case in tree.find_all(exp.Case):
        if case.find_ancestor(exp.Order) is not None:
            continue
        found = compared(case)
        if found is not None and not _orders_only(tree, case):
            yield case, *found


def marks_rows(mapping: Mapping) -> bool:
    """Whether a mapping's numbers do no more than mark the rows it keeps (0 and 1, or 0 and
    100 averaged): no scale of anyone's."""
    numbers = set(mapping.numbers())
    return numbers <= (_PERCENT_MARKS if mapping.averaged and 100 in numbers else _MARKS)


def sql_mappings(sql: str) -> list[Mapping]:
    """The value mappings a SQL holds, in the order written, each once; none of a SQL that
    does not parse (its run says why), nor of an ordering."""
    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
    except sqlglot.errors.SqlglotError:
        return []
    if tree is None:
        return []
    found: list[Mapping] = []
    for node in tree.find_all(exp.Case, exp.Values):
        if node.find_ancestor(exp.Order) is not None:
            continue
        mapping = _case(node) if isinstance(node, exp.Case) else _listed(node)
        if mapping is None or mapping in found or _orders_only(tree, node):
            continue
        found.append(mapping)
    return found


def _spec_case(case: Case) -> Mapping | None:
    """A spec's case reading one column's values as numbers, as a CASE does (_case)."""
    column: tuple[str, str] | None = None
    pairs: list[tuple[str, float]] = []
    for branch in case.branches:
        c, number = branch.when, branch.then.number
        if number is None or not isinstance(c, Condition) or c.op not in ("=", "in"):
            return None
        if c.code_set or column not in (None, (c.table, c.column)):
            return None
        column = (c.table, c.column)
        pairs += [(v, number) for v in ([c.value] if isinstance(c.value, str) else c.value)]
    other = case.otherwise
    if column is None or not pairs or (other is not None and other.number is None):
        return None
    return Mapping(column[1], column[0], tuple(pairs), other.number if other else None)


def spec_mappings(spec: QuerySpec) -> list[Mapping]:
    """The value mappings a spec's measures read (Expression.mapped, or a case of them), its
    inner query's too. None of a definition held by its id, a whole figure or a part of one:
    its numbers are its own."""

    def walk(node: Expression | None, factor: bool = False) -> Iterator[Mapping]:
        if node is None or node.held is not None:
            return
        if (m := node.mapped) is not None:
            pairs = tuple((n.value, n.number) for n in m.numbers)
            yield Mapping(m.column, m.table, pairs, m.otherwise, factor)
        if node.case is not None:
            if (read := _spec_case(node.case)) is not None:
                yield replace(read, factor=factor)
            for branch in node.case.branches:
                yield from walk(branch.then)
                for compared in expressions_of(branch.when):
                    yield from walk(compared)
            yield from walk(node.case.otherwise)
        left, right = node.left, node.right
        yield from walk(left, node.op == "*" and right is not None and right.number is None)
        yield from walk(right, node.op in ("*", "/") and left is not None and left.number is None)
        yield from walk(node.sqrt)
        yield from walk(node.rounded.of if node.rounded is not None else None)
        for number in node.applied_to():
            yield from walk(number)

    def averaged(m: Measure) -> bool:
        whole = m.expression
        return m.aggregation == "avg" and whole is not None and bool(whole.case or whole.mapped)

    measures = [*spec.measures, *(spec.over.measures if spec.over else ())]
    return [
        replace(found, averaged=averaged(m))
        for m in measures
        if tag_of(m) is None
        for found in walk(m.expression)
    ]


def _says(written: re.Match[str]) -> tuple[float, ...]:
    """The numbers one written in a text says: itself, its sign with it, and its hundredth
    as a percentage."""
    whole, part = written.group(1).replace(",", ""), written.group(2)
    number = Decimal(f"{whole}.{part}" if part else whole)
    if _NEGATIVE.search(written.string, max(0, written.start() - 2), written.start()):
        number = -number
    if _PERCENT.match(written.string, written.end()):
        return float(number), float(number / 100)
    return (float(number),)


def _numbers(text: str) -> set[float]:
    return {n for m in _NUMBER.finditer(text) for n in _says(m)}


def _own(value: str, number: float) -> bool:
    """Whether a value writes `number` itself ('125' read as 125): no number given to it."""
    try:
        return Decimal(value.strip()) == Decimal(repr(number))
    except InvalidOperation:
        return False


def _writes(word: str, piece: str) -> bool:
    """Whether `piece` writes `word` whole: a short one with its case, as written, a
    particle of a script written without spaces after it no part of it ("A는")."""
    from core.query.document_statements import said as _said

    word = word.strip()
    if not word:
        return False
    if len(word) <= _CASED:
        return bool(_spans(word, piece))
    return _said(word, [piece])


def _columns(mapping: Mapping, snapshot: KnowledgeSnapshot | None) -> list[ColumnKnowledge]:
    """The columns the mapped one may be: every column of its name, in the tables it may be
    of (its table's, when it is named by id)."""
    if not mapping.column or snapshot is None:
        return []
    return [
        column
        for table in snapshot.tables
        if "." not in mapping.table or mapping.table in (table.id, f"{table.database}.{table.name}")
        for column in table.columns
        if column.name.casefold() == mapping.column.casefold()
    ]


def column_names(mapping: Mapping, snapshot: KnowledgeSnapshot | None) -> set[str]:
    """What a text names the mapped column by: its name, its labels."""
    found = _columns(mapping, snapshot)
    return ({mapping.column} if mapping.column else set()) | {c.label for c in found if c.label}


def value_meanings(mapping: Mapping, snapshot: KnowledgeSnapshot | None) -> dict[str, str]:
    """What the catalog says each value of the mapped column is."""
    return {
        value: f"{label.display}. {label.meaning}".strip()
        for column in _columns(mapping, snapshot)
        for value, label in column.value_labels.items()
    }


def column_words(mapping: Mapping, snapshot: KnowledgeSnapshot | None) -> list[str]:
    """The catalog's own words of the mapped column, themselves texts given: its
    descriptions, its values' labels."""
    said = [
        words
        for column in _columns(mapping, snapshot)
        for words in (column.description, column.source_description)
        if words
    ]
    return [*said, *(f"{v}: {m}" for v, m in value_meanings(mapping, snapshot).items())]


def _spans(value: str, piece: str) -> list[int]:
    """Where `piece` writes `value` whole (_writes' reading): a short one with its case."""
    from core.query.document_statements import UNSPACED as _UNSPACED

    word = value.strip()
    if not word:
        return []
    spaced = r"[^\W" + _UNSPACED.pattern[1:-1] + "]"
    before = "" if _UNSPACED.match(word[0]) else rf"(?<!{spaced})"
    after = "" if _UNSPACED.match(word[-1]) else rf"(?!{spaced})"
    flags = 0 if len(word) <= _CASED else re.IGNORECASE
    return [m.start() for m in re.finditer(before + re.escape(word) + after, piece, flags)]


def paired(piece: str, values: Sequence[str]) -> dict[str, tuple[float, ...]]:
    """The numbers `piece` pairs each of `values` with, where it can be read in one way alone
    (_ways): none otherwise."""
    ways = _ways(piece, values)
    return ways[0] if len(ways) == 1 else {}


def _ways(piece: str, values: Sequence[str]) -> list[dict[str, tuple[float, ...]]]:
    """Every way `piece` may pair `values` with its numbers, read from where they stand (module
    doc), the nearest first: each value written once (one written twice: none), numbers
    after each value (before the next), or before each, or the values listed and then as
    many numbers (or the numbers, then the values). Of two values or more."""
    at: list[tuple[int, str]] = []
    for value in dict.fromkeys(values):
        found = _spans(value, piece)
        if len(found) > 1:
            return []  # a value written twice: which number is its, its place does not say
        at += [(found[0], value)] if found else []
    if len(at) < 2:
        return []
    at.sort()
    numbers = [
        (m.start(), _says(m))
        for m in _PAIRED.finditer(piece)
        # A digit of a value itself is none (as it is written: a CHAR column fills it up with
        # spaces).
        if not any(start <= m.start() < start + len(v.strip()) for start, v in at)
    ]
    # The numbers between a value and the next, before the first, after the last.
    edges = [p for p, _ in at]
    gaps: list[list[tuple[float, ...]]] = [[] for _ in range(len(at) + 1)]
    for p, says in numbers:
        gaps[sum(1 for e in edges if e < p)].append(says)
    k = len(at)

    def said(gap: Iterable[tuple[float, ...]]) -> tuple[float, ...]:
        return tuple(dict.fromkeys(chain.from_iterable(gap)))

    ways: list[dict[str, tuple[float, ...]]] = []
    if all(gaps[i + 1] for i in range(k)):
        ways.append({v: said(gaps[i + 1]) for i, (_, v) in enumerate(at)})
    if all(gaps[i] for i in range(k)):
        ways.append({v: said(gaps[i][::-1]) for i, (_, v) in enumerate(at)})
    if not any(gaps[1:k]) and len(gaps[k]) == k:
        ways.append({v: gaps[k][i] for i, (_, v) in enumerate(at)})
    if not any(gaps[1 : k + 1]) and len(gaps[0]) == k:
        ways.append({v: gaps[0][i] for i, (_, v) in enumerate(at)})
    return ways


def _pairs_given(pieces_: Iterable[str], values: Sequence[str]) -> dict[str, tuple[float, ...]]:
    """The numbers the pieces pair each value with, every piece's; none for a value two
    pieces pair with nothing in common (they say other things of it)."""
    given: dict[str, dict[tuple[float, ...], None]] = {}
    for piece in pieces_:
        for value, numbers in paired(piece, values).items():
            given.setdefault(value, {})[numbers] = None
    return {
        value: tuple(dict.fromkeys(n for numbers in ways for n in numbers))
        for value, ways in given.items()
        if all(set(one) & set(other) for one, other in combinations(ways, 2))
    }


def pieces(texts: Iterable[str]) -> list[str]:
    """The texts in parts: sentences and lines."""
    return [p for t in texts for p in _PIECE.split(t) if p.strip()]


def _stated_points(piece: str, value: str, number: float) -> bool:
    if _DENIED_POINTS.search(piece):
        return False
    for start in _spans(value, piece):
        found = _POINTS.match(piece, start + len(value))
        if found and float(found[1]) == number:
            return True
    return False


def _written_in(piece: str) -> set[float]:
    """The numbers `piece` writes, right after a letter of another script too ("を1.5に")."""
    return {n for m in _PAIRED.finditer(piece) for n in _says(m)}


def writes_both(value: str, number: float, piece: str) -> bool:
    return bool(_spans(value, piece)) and number in _written_in(piece)


def numbers_beside(value: str, values: Iterable[str], words: Iterable[str]) -> set[float]:
    """The numbers the pieces `words` write with `value` and none other of `values`."""
    others = {v for v in values if v != value}
    return {
        n
        for piece in words
        if _spans(value, piece) and not any(_spans(v, piece) for v in others)
        for n in _written_in(piece)
    }


def own_pairs(mapping: Mapping, words: Iterable[str]) -> set[tuple[str, float]]:
    """The pairs of `mapping` the person's own words say of the value alone: a piece of them
    writes that value, none other of those mapped, and the number ("what if web were 1.5?")."""
    parts, values = pieces(words), [v for v, _ in mapping.pairs]
    return {(v, n) for v, n in mapping.pairs if n in numbers_beside(v, values, parts)}


def _as_told(pairs: Collection[tuple[str, float]], values: Sequence[str], piece: str) -> bool:
    """Whether `pairs`, all of them, are one of the ways `piece` may pair `values` with its
    numbers: "1.2 if web, 1.0 if app, 0 for the rest" pairs web with the number before it or
    with the one after. A value it does not write is of the rest, any number of it."""
    numbers = _written_in(piece)
    return any(all(n in way.get(v, numbers) for v, n in pairs) for way in _ways(piece, values))


def unsourced(
    mappings: Sequence[Mapping],
    given: Sequence[str],
    snapshot: KnowledgeSnapshot | None = None,
    read: Collection[NumberRead] = (),
    own_words: Sequence[str] = (),
) -> list[Unsourced]:
    """Each mapping some of whose numbers no piece of `given` (nor of the catalog's words of
    its column) writes beside one of its values or the column's name or label, nor `read`
    holds of each value read so, or one of whose values such a piece pairs with another
    number (`paired`), where the mapping is not as one piece may say it, whole (_as_told); a
    mapping that marks the rows kept alone is none (0 and 1, or 0 and 100 averaged), nor is a
    value's own number, nor a pair the person's `own_words` say of that value alone, whatever
    else was given for it (own_pairs)."""
    parts = pieces(given)
    found: list[Unsourced] = []
    for mapping in mappings:
        numbers = mapping.numbers()
        if marks_rows(mapping):
            continue
        names, own = column_names(mapping, snapshot), column_words(mapping, snapshot)
        values = list(dict.fromkeys(v for v, _ in mapping.pairs))
        sayers = [
            p
            for p in [*parts, *pieces(own)]
            if any(_writes(v, p) for v in values) or any(_writes(n, p) for n in names)
        ]
        theirs = own_pairs(mapping, own_words)
        said = {n for p in sayers for n in _numbers(p)} | {n for _, n in theirs}
        given_pairs = _pairs_given(sayers, values)
        # Each additional number is credited only to the pair it was given for.
        # A rank, a percentage, an unrelated number or an otherwise default
        # cannot acquire the score of a different value.
        for number in set(numbers) - said:
            used = [v for v, n in mapping.pairs if n == number]
            if (
                used
                and mapping.otherwise != number
                and all(
                    number in given_pairs.get(v, ())
                    and any(_stated_points(p, v, number) for p in sayers)
                    for v in used
                )
            ):
                said.add(number)
        # Every other row counted as 0 (nothing) is no number of a scale; a value's 0 is.
        listed = {n for v, n in mapping.pairs if not _own(v, n)}
        rest = {mapping.otherwise} - {None, 0.0}
        missing = tuple(
            n
            for n in numbers
            if n not in said
            and n in listed | rest
            and not (mapping.factor and n == 1)
            and not all(r in read for r in mapping.readings(n) if not _own(r[1], n))
        )
        # A value given with its number is read as that number, the pair exactly.
        others = [pair for pair in mapping.pairs if pair not in theirs]
        moved = tuple(
            (v, n, given_pairs[v]) for v, n in others if n not in given_pairs.get(v, (n,))
        )
        if moved and any(_as_told(others, values, p) for p in sayers):
            moved = ()
        if missing or moved:
            found.append(Unsourced(mapping, missing, moved))
    return found
