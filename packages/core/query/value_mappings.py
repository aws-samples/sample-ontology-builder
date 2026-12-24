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

told_parts holds what this finds to every path, as it holds a definition's numbers: the
writer is sent back once, told which mapping no one gave and what to do instead (ask with
concrete proposals, or answer the rest and name the figure left out).
"""

import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from itertools import combinations

import sqlglot
from sqlglot import exp

from core.knowledge.model import KnowledgeSnapshot
from core.query.spec import Expression, QuerySpec

# A number as a pairing reads it: a letter of another script after it ends it ("1점", "2는").
_PAIRED = re.compile(
    r"(?<![A-Za-z0-9_.])(\d{1,3}(?:,\d{3})+(?!\d)|\d+)(?:\.(\d+))?(?![A-Za-z0-9_])"
)
# Where one part of a text ends: a sentence's end followed by space, a line.
_PIECE = re.compile(r"(?<=[.;!?。])\s+|\n+")
# A number as a person writes it: its digits, a unit's letters of any script after them
# ("1점", "2点") no part of it; never a part of a name (q3, x2).
_NUMBER = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{3})+(?!\d)|\d+)(?:\.(\d+))?(?![A-Za-z0-9_])")
# A Japanese score written immediately after its value and particle ("Fineを3点").
_POINTS = re.compile(
    r"\s*[をはに]\s*([0-9]+(?:\.[0-9]+)?)\s*点(?=$|[\s、。,.;()\uFF08\uFF09]|として|とする)"
)
_DENIED_POINTS = re.compile(r"ではなく|でなく|しない|いない|ません|除外|以外|違う|異なる")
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
        yield from walk(node.sqrt)

    measures = [*spec.measures, *(spec.over.measures if spec.over else ())]
    return [found for m in measures for found in walk(m.expression)]


def _numbers(text: str) -> set[float]:
    found: set[float] = set()
    for m in _NUMBER.finditer(text):
        whole, part = m.group(1).replace(",", ""), m.group(2)
        found.add(float(f"{whole}.{part}" if part else whole))
    return found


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
    """The numbers `piece` pairs each of `values` with, read from where they stand (module
    doc), the nearest first: each value written once (one written twice: none), numbers
    after each value (before the next), or before each, or the values listed and then as
    many numbers (or the numbers, then the values). Of two values or more, and of one way
    alone: none otherwise."""
    at: list[tuple[int, str]] = []
    for value in dict.fromkeys(values):
        found = _spans(value, piece)
        if len(found) > 1:
            return {}  # a value written twice: which number is its, its place does not say
        at += [(found[0], value)] if found else []
    if len(at) < 2:
        return {}
    at.sort()
    numbers: list[tuple[int, float]] = []
    for m in _PAIRED.finditer(piece):
        if any(start <= m.start() < start + len(v) for start, v in at):
            continue  # a digit of a value itself
        whole, part = m.group(1).replace(",", ""), m.group(2)
        numbers.append((m.start(), float(f"{whole}.{part}" if part else whole)))
    # The numbers between a value and the next, before the first, after the last.
    edges = [p for p, _ in at]
    gaps: list[list[float]] = [[] for _ in range(len(at) + 1)]
    for p, n in numbers:
        gaps[sum(1 for e in edges if e < p)].append(n)
    k = len(at)
    ways: list[dict[str, tuple[float, ...]]] = []
    if all(gaps[i + 1] for i in range(k)):
        ways.append({v: tuple(dict.fromkeys(gaps[i + 1])) for i, (_, v) in enumerate(at)})
    if all(gaps[i] for i in range(k)):
        ways.append({v: tuple(dict.fromkeys(gaps[i][::-1])) for i, (_, v) in enumerate(at)})
    if not any(gaps[1:k]) and len(gaps[k]) == k:
        ways.append({v: (gaps[k][i],) for i, (_, v) in enumerate(at)})
    if not any(gaps[1 : k + 1]) and len(gaps[0]) == k:
        ways.append({v: (gaps[0][i],) for i, (_, v) in enumerate(at)})
    return ways[0] if len(ways) == 1 else {}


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


def unsourced(
    mappings: Sequence[Mapping], given: Sequence[str], snapshot: KnowledgeSnapshot | None = None
) -> list[Unsourced]:
    """Each mapping some of whose numbers no piece of `given` (nor of the catalog's words of
    its column) writes beside one of its values or the column's name or label, or one of
    whose values such a piece pairs with another number (`paired`); a mapping of 0 and 1
    alone is none."""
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
        listed = {n for _, n in mapping.pairs}
        missing = tuple(n for n in numbers if n not in said and (n != 0 or n in listed))
        # A value given with its number is read as that number, the pair exactly.
        moved = tuple(
            (v, n, given_pairs[v])
            for v, n in mapping.pairs
            if v in given_pairs and n not in given_pairs[v]
        )
        if missing or moved:
            found.append(Unsourced(mapping, missing, moved))
    return found
