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
sentence, a line). A mapping of 0 and 1 alone marks the rows kept (a count of them), no
scale of anyone's, and an ordering (ORDER BY CASE ...) is no figure: neither is read.

told_parts holds what this finds to every path, as it holds a definition's numbers: the
writer is sent back once, told which mapping no one gave and what to do instead (ask with
concrete proposals, or answer the rest and name the figure left out).
"""

import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass

import sqlglot
from sqlglot import exp

from core.knowledge.model import KnowledgeSnapshot
from core.query.spec import Expression, QuerySpec

# Where one part of a text ends: a sentence's end followed by space, a line.
_PIECE = re.compile(r"(?<=[.;!?。])\s+|\n+")
# A number as a person writes it: its digits, a unit's letters of any script after them
# ("1점", "2点") no part of it; never a part of a name (q3, x2).
_NUMBER = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{3})+(?!\d)|\d+)(?:\.(\d+))?(?![A-Za-z0-9_])")
# A value or a name this short is read with its letters' case, as a whole: one or two
# letters folded are words of any sentence ("a", "an", "I").
_CASED = 2
# The marks of rows a mapping of these alone makes (a count of those kept): no scale.
_MARKS = frozenset({0.0, 1.0})
_SHOWN = 8
# The calls a column or a literal is written through as itself.
_ITSELF = (exp.Cast, exp.TryCast, exp.Paren, exp.Lower, exp.Upper, exp.Trim)


@dataclass(frozen=True)
class Mapping:
    """A column's values read as numbers: the column ('' for a VALUES list, which names
    none), its table as the query names it, each value and its number, and the number of
    every other row (None: none)."""

    column: str
    table: str
    pairs: tuple[tuple[str, float], ...]
    otherwise: float | None = None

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


@dataclass(frozen=True)
class Unsourced:
    """A mapping some of whose numbers nothing given says: those numbers."""

    mapping: Mapping
    missing: tuple[float, ...]


def _itself(node: exp.Expr | None) -> exp.Expr | None:
    while isinstance(node, _ITSELF):
        node = node.this
    return node


def _number(node: exp.Expr | None) -> float | None:
    """A number written as itself (5, -5, 2.0, CAST(5 AS DOUBLE)); None otherwise."""
    node = _itself(node)
    if isinstance(node, exp.Neg):
        inner = _number(node.this)
        return -inner if inner is not None else None
    if isinstance(node, exp.Literal) and not node.is_string:
        try:
            return float(str(node.this))
        except ValueError:
            return None
    return None


def _value(node: exp.Expr | None) -> str | None:
    """The value a literal writes, as text; None for anything else."""
    node = _itself(node)
    return str(node.this) if isinstance(node, exp.Literal) else None


def _tested(test: exp.Expr) -> tuple[exp.Column, list[str]] | None:
    """The column a searched CASE branch compares with values, and those values (= or IN)."""
    if isinstance(test, exp.EQ):
        left, right = _itself(test.left), _itself(test.right)
        if isinstance(left, exp.Column) and (value := _value(right)) is not None:
            return left, [value]
        if isinstance(right, exp.Column) and (value := _value(left)) is not None:
            return right, [value]
        return None
    if isinstance(test, exp.In):
        side = _itself(test.this)
        values = [_value(v) for v in test.expressions]
        if isinstance(side, exp.Column) and values and None not in values:
            return side, [v for v in values if v is not None]
    return None


def _same(one: exp.Column, other: exp.Column) -> bool:
    return one.name.casefold() == other.name.casefold() and one.table == other.table


def _case(case: exp.Case) -> Mapping | None:
    """A CASE reading one column's values as numbers: each branch compares that column with
    values (the simple CASE's operand with one value), each result a number, its default a
    number or none."""
    operand = _itself(case.args.get("this"))
    if case.args.get("this") is not None and not isinstance(operand, exp.Column):
        return None
    column = operand if isinstance(operand, exp.Column) else None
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
            if column is None:
                column = side
            elif not _same(side, column):
                return None
        pairs += [(v, number) for v in values]
    if column is None or not pairs:
        return None
    default = case.args.get("default")
    otherwise = None
    if default is not None and not isinstance(_itself(default), exp.Null):
        otherwise = _number(default)
        if otherwise is None:
            return None
    # A SQL names its table by an alias, no name of the catalog's: the column alone.
    return Mapping(column.name, "", tuple(pairs), otherwise)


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
        if mapping is not None and mapping not in found:
            found.append(mapping)
    return found


def spec_mappings(spec: QuerySpec) -> list[Mapping]:
    """The value mappings a spec's measures read (Expression.mapped), its inner query's too."""

    def walk(node: Expression | None) -> Iterator[Mapping]:
        if node is None:
            return
        if (m := node.mapped) is not None:
            pairs = tuple((n.value, n.number) for n in m.numbers)
            yield Mapping(m.column, m.table, pairs, m.otherwise)
        yield from walk(node.left)
        yield from walk(node.right)

    measures = [*spec.measures, *(spec.over.measures if spec.over else ())]
    return [found for m in measures for found in walk(m.expression)]


def _numbers(text: str) -> set[float]:
    found: set[float] = set()
    for m in _NUMBER.finditer(text):
        whole, part = m.group(1).replace(",", ""), m.group(2)
        found.add(float(f"{whole}.{part}" if part else whole))
    return found


def _writes(word: str, piece: str) -> bool:
    """Whether `piece` writes `word` whole: a short one with its case, as written."""
    from core.query.untold_values import _said

    word = word.strip()
    if not word:
        return False
    if len(word) <= _CASED:
        return re.search(rf"(?<![^\W_]){re.escape(word)}(?![^\W_])", piece) is not None
    return _said(word, [piece])


def _column_words(
    mapping: Mapping, snapshot: KnowledgeSnapshot | None
) -> tuple[set[str], list[str]]:
    """What a text names the mapped column by (its name, its labels), and the catalog's own
    words of it (its descriptions, its values' labels), themselves texts given: of every
    column of its name in the tables it may be (its table's, when it is named by id)."""
    if not mapping.column or snapshot is None:
        return ({mapping.column} if mapping.column else set()), []
    names, words = {mapping.column}, []
    for table in snapshot.tables:
        if "." in mapping.table and mapping.table not in (
            table.id,
            f"{table.database}.{table.name}",
        ):
            continue
        for column in table.columns:
            if column.name.casefold() != mapping.column.casefold():
                continue
            names |= {label for label in (column.label,) if label}
            words += [column.description, column.source_description]
            words += [
                f"{value}: {label.display}. {label.meaning}"
                for value, label in column.value_labels.items()
            ]
    return names, [w for w in words if w]


def pieces(texts: Iterable[str]) -> list[str]:
    """The texts in parts: sentences and lines."""
    return [p for t in texts for p in _PIECE.split(t) if p.strip()]


def unsourced(
    mappings: Sequence[Mapping], given: Sequence[str], snapshot: KnowledgeSnapshot | None = None
) -> list[Unsourced]:
    """Each mapping some of whose numbers no piece of `given` (nor of the catalog's words of
    its column) writes beside one of its values or the column's name or label; a mapping of
    0 and 1 alone is none."""
    parts = pieces(given)
    found: list[Unsourced] = []
    for mapping in mappings:
        numbers = mapping.numbers()
        if set(numbers) <= _MARKS:
            continue
        names, own = _column_words(mapping, snapshot)
        values = list(dict.fromkeys(v for v, _ in mapping.pairs))
        sayers = [
            p
            for p in [*parts, *pieces(own)]
            if any(_writes(v, p) for v in values) or any(_writes(n, p) for n in names)
        ]
        said = {n for p in sayers for n in _numbers(p)}
        # Every other row counted as 0 (nothing) is no number of a scale; a value's 0 is.
        listed = {n for _, n in mapping.pairs}
        missing = tuple(n for n in numbers if n not in said and (n != 0 or n in listed))
        if missing:
            found.append(Unsourced(mapping, missing))
    return found
